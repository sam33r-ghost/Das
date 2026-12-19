"""
One conversation turn: the brain is a stub, the skills are small functions,
and what is checked is the loop around them -- calling tools, recovering the
calls small models write as prose, keeping the history valid for whichever
model reads it next, and the tree of every call a skill makes.
"""
import json
import os
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import StubBrain, call

registry = helpers.install_fake_registry()

import agent  # noqa: E402
import controls  # noqa: E402
import tasks  # noqa: E402
from brains import ProviderError  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def open_app(name: str):
    """Opens an app by name."""
    return Outcome(f"Opened {name}.", ok=True)


class _Events(agent.Events):
    def __init__(self):
        self.finished, self.missing, self.statuses = [], [], []

    def status(self, text):
        self.statuses.append(text)

    def tool_finished(self, call_id, name, result, seconds, ok, trace=None):
        self.finished.append((name, ok, trace))

    def capability_missing(self, goal, name):
        self.missing.append(name)


class ArgumentParsingTests(unittest.TestCase):
    def test_well_formed_and_already_parsed(self):
        self.assertEqual(agent.parse_tool_arguments({"a": 1}), {"a": 1})
        self.assertEqual(agent.parse_tool_arguments('{"a": 1}'), {"a": 1})
        self.assertEqual(agent.parse_tool_arguments(None), {})
        self.assertEqual(agent.parse_tool_arguments(""), {})

    def test_a_script_with_real_newlines_inside_the_json_survives(self):
        raw = '{"code": "import os\nprint(os.getcwd())"}'
        self.assertEqual(agent.parse_tool_arguments(raw),
                         {"code": "import os\nprint(os.getcwd())"})

    def test_fences_and_python_literals(self):
        self.assertEqual(agent.parse_tool_arguments('```json\n{"path": "C:/x"}\n```'),
                         {"path": "C:/x"})
        self.assertEqual(agent.parse_tool_arguments("{'name': 'notepad'}"), {"name": "notepad"})

    def test_the_script_is_rescued_from_broken_json(self):
        rescued = agent.parse_tool_arguments('{"code": "print("hi")"')
        self.assertEqual(rescued, {"code": 'print("hi")'})


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS.clear()
        registry.FUNCTIONS["open_app"] = open_app

    def test_calls_written_as_prose_are_recovered(self):
        for text in ('Sure! <tool_call>{"name": "open_app", "arguments": {"name": "notepad"}}</tool_call>',
                     'functools[{"name": "open_app", "arguments": {"name": "notepad"}}]',
                     '```json\n{"name": "open_app", "parameters": {"name": "notepad"}}\n```',
                     '<function=open_app>{"name": "notepad"}</function>'):
            calls = agent.extract_tool_calls(text)
            self.assertEqual([(c["name"], c["arguments"]) for c in calls],
                             [("open_app", {"name": "notepad"})], text)

    def test_only_real_tools_and_no_duplicates(self):
        text = ('<tool_call>{"name": "make_coffee", "arguments": {}}</tool_call>'
                '<tool_call>{"name": "open_app", "arguments": {"name": "x"}}</tool_call>'
                '<tool_call>{"name": "open_app", "arguments": {"name": "x"}}</tool_call>')
        self.assertEqual([c["name"] for c in agent.extract_tool_calls(text)], ["open_app"])

    def test_plumbing_never_reaches_the_user(self):
        text = ('I will open it now.\n{"name": "open_app", "arguments": {"name": "notepad"}}\n'
                '"parameters": {"type": "object"}\nopen_app(name)\n'
                '```python\nprint("kept")\n```')
        cleaned = agent.strip_tool_noise(text)
        self.assertIn("I will open it now.", cleaned)
        self.assertIn('print("kept")', cleaned)
        for noise in ('"arguments"', '"parameters"', "open_app(name)"):
            self.assertNotIn(noise, cleaned)

    def test_refusals_need_more_than_one_marker(self):
        self.assertFalse(agent.looks_like_refusal("Here's how you can do that."))
        self.assertTrue(agent.looks_like_refusal(
            "As an AI I can't run programs. Here's how you can do it: open Notepad."))


class HistoryTests(unittest.TestCase):
    def test_trimming_keeps_whole_turns(self):
        history = []
        for n in range(4):
            history += [{"role": "user", "content": f"q{n}"},
                        {"role": "assistant", "content": "", "tool_calls": [
                            {"id": f"c{n}", "name": "open_app", "arguments": {}}]},
                        {"role": "tool", "tool_call_id": f"c{n}", "name": "open_app",
                         "content": "ok"},
                        {"role": "assistant", "content": f"a{n}"}]
        with mock.patch.object(controls, "MAX_HISTORY_MESSAGES", 9):
            trimmed = agent.trim_history([{"role": "system", "content": "s"}] + history)
        self.assertEqual(len(trimmed), 8)
        self.assertEqual(trimmed[0], {"role": "user", "content": "q2"})

    def test_settled_history_carries_nothing_provider_specific(self):
        settled = agent.settle([
            {"role": "user", "content": "what is this?", "images": ["QUJD"]},
            {"role": "assistant", "content": "a cat", "_raw": {"provider": "anthropic", "data": []}}])
        self.assertEqual(settled[0], {"role": "user",
                                      "content": "what is this?\n[a screenshot was attached]"})
        self.assertEqual(settled[1], {"role": "assistant", "content": "a cat"})


class CallToolTests(unittest.TestCase):
    def test_mistakes_models_make_with_arguments(self):
        self.assertEqual(str(agent.call_tool("open_app", open_app,
                                             {"name": "paint", "colour": "red"})), "Opened paint.")
        missing = agent.call_tool("open_app", open_app, {})
        self.assertFalse(missing.ok)
        self.assertIn("needs name", missing)

    def test_a_crash_is_a_failure_and_nothing_is_done(self):
        def broken(path: str):
            raise OSError("disk on fire")

        def silent(path: str):
            return None

        outcome = agent.call_tool("broken", broken, {"path": "x"})
        self.assertFalse(outcome.ok)
        self.assertIn("disk on fire", outcome)
        self.assertEqual(agent.call_tool("silent", silent, {"path": "x"}), "Done.")

    def test_every_call_inside_a_skill_is_in_its_trace(self):
        def inner(name: str):
            return Outcome(f"inner {name}", ok=True)

        def outer():
            agent.call_tool("inner", inner, {"name": "a"})
            agent.call_tool("inner", inner, {"name": "b"})
            return "outer done"

        agent.call_tool("outer", outer, {})
        tree = agent.last_trace().as_dict()
        self.assertEqual(tree["name"], "outer")
        self.assertEqual([(c["name"], c["args"], c["ok"]) for c in tree["children"]],
                         [("inner", {"name": "a"}, True), ("inner", {"name": "b"}, True)])


class TurnTests(unittest.TestCase):
    """The loop itself, so the brain always words the reply (see the test at the end)."""

    def setUp(self):
        registry.FUNCTIONS.clear()
        registry.FUNCTIONS["open_app"] = open_app
        self.patches = [mock.patch("fastpath.run", return_value=None),
                        mock.patch.object(controls, "SKILL_RESULT_IS_REPLY", False)]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_an_act_on_a_web_page_goes_to_the_browser_without_a_model_choice(self):
        """'Give X a like on youtube' once had the song played instead: it never reaches that choice."""
        goals, played = [], []
        registry.FUNCTIONS["browser_do"] = lambda goal, allow="": goals.append(goal) or Outcome("Liked it.", ok=True)
        registry.FUNCTIONS["play_music"] = lambda query, service="auto": played.append(query) or "Playing."

        def brain(system, messages, tools, options):
            raise AssertionError("the brain was asked to choose")

        with StubBrain(brain=brain):
            first = agent.run_turn("give let down by radiohead a like on youtube", [], "sys")
            second = agent.run_turn("I asked you to like the video", first.history, "sys")
        self.assertEqual(first.route, "web")
        self.assertEqual(second.route, "web")
        self.assertEqual(goals[0], "give let down by radiohead a like on youtube")
        self.assertIn("let down by radiohead", goals[1])        # the correction keeps what it corrects
        self.assertEqual(played, [])

    def test_each_turn_is_recorded_with_what_its_skills_were_given(self):
        log = agent.TURN_LOG
        before = 0
        if os.path.exists(log):
            with open(log, encoding="utf-8") as f:
                before = f.read().count("\n")
        with StubBrain(brain=lambda *a: call("open_app", name="notepad")):
            agent.run_turn("open notepad for me please", [], "sys")
        with open(log, encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(len(lines), before + 1)
        entry = json.loads(lines[-1])
        self.assertEqual(entry["prompt"], "open notepad for me please")
        self.assertEqual(entry["calls"][0]["name"], "open_app")
        self.assertEqual(entry["calls"][0]["args"], {"name": "notepad"})

    def test_a_result_that_says_it_all_is_the_reply(self):
        """No second model call to say "Opened notepad." in other words."""
        asked = []

        def brain(system, messages, tools, options):
            asked.append(messages[-1]["role"])
            return call("open_app", name="notepad")

        with mock.patch.object(controls, "SKILL_RESULT_IS_REPLY", True), \
                StubBrain(brain=brain):
            result = agent.run_turn("open notepad for me please", [], "sys")
        self.assertEqual(result.reply, "Opened notepad.")
        self.assertEqual(asked, ["user"])                      # one model call, not two
        self.assertEqual([m["role"] for m in result.history],
                         ["user", "assistant", "tool", "assistant"])
        self.assertTrue(result.history[-1].get("acted"))

    def test_a_result_that_needs_explaining_still_goes_back_to_the_brain(self):
        def find_files(word: str):
            """Finds files."""
            return Outcome('Found 3 files: "a.txt", "b.txt", "c.txt"', ok=True)

        registry.FUNCTIONS["find_files"] = find_files
        registry.READ_ONLY.add("find_files")

        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return "There are three: a, b and c."
            return call("find_files", word="report")

        try:
            with mock.patch.object(controls, "SKILL_RESULT_IS_REPLY", True), \
                    StubBrain(brain=brain):
                result = agent.run_turn("find my report files please", [], "sys")
        finally:
            registry.READ_ONLY.discard("find_files")
        self.assertEqual(result.reply, "There are three: a, b and c.")

    def test_the_same_question_twice_is_not_asked_again(self):
        """A small brain asked web_search the same thing ten times and ran out of steps."""
        searched = []

        def web_search(query: str):
            """Searches the web."""
            searched.append(query)
            return Outcome("1. What is my IP -- whatismyip.com", ok=True)

        registry.FUNCTIONS["web_search"] = web_search
        registry.READ_ONLY.add("web_search")

        def brain(system, messages, tools, options):
            if not tools:                     # its tools taken away: it must answer
                return "Your IP is shown on whatismyip.com."
            return call("web_search", query="what is my ip")

        try:
            with StubBrain(brain=brain):
                result = agent.run_turn("what is my public ip please", [], "sys")
        finally:
            registry.READ_ONLY.discard("web_search")
        self.assertEqual(searched, ["what is my ip"])               # run once, not ten times
        self.assertEqual(result.reply, "Your IP is shown on whatismyip.com.")

    def test_a_call_that_failed_is_not_run_again_unchanged(self):
        """The same failing script was run five times in one turn."""
        ran = []

        def run_python_script(code: str):
            """Runs a script."""
            ran.append(code)
            return Outcome("The script failed: NameError", ok=False)

        registry.FUNCTIONS["run_python_script"] = run_python_script

        def brain(system, messages, tools, options):
            if not tools:
                return "I could not get it to work."
            return call("run_python_script", code="print(x)")

        with StubBrain(brain=brain):
            result = agent.run_turn("work out my screen resolution please", [], "sys")
        self.assertEqual(len(ran), 1)
        self.assertEqual(result.reply, "I could not get it to work.")

    def test_conversation_is_answered_with_no_tools_at_all(self):
        def brain(system, messages, tools, options):
            self.assertIn("no tools", system)
            return "Hello! How can I help?"

        for prompt in ("hi there", "thanks", "Thank you.", "blorp zindle frax", "tell me a joke"):
            with StubBrain(brain=brain) as stub:
                result = agent.run_turn(prompt, [], "system prompt")
            self.assertEqual(result.route, "chat", prompt)
            self.assertEqual(result.reply, "Hello! How can I help?")
            self.assertEqual([m["role"] for m in result.history], ["user", "assistant"])
            self.assertEqual(stub.asked_of("brain")[0][2], [], prompt)    # offered nothing

    def test_chat_keeps_earlier_tool_use_as_notes(self):
        history = [{"role": "user", "content": "open notepad"},
                   {"role": "assistant", "content": "", "tool_calls": [
                       {"id": "c1", "name": "open_app", "arguments": {"name": "notepad"}}]},
                   {"role": "tool", "tool_call_id": "c1", "name": "open_app", "content": "Opened notepad."},
                   {"role": "assistant", "content": "Done."}]
        seen = []

        def brain(system, messages, tools, options):
            seen.extend(messages)
            return "You're welcome!"

        with StubBrain(brain=brain):
            agent.run_turn("thanks", history, "sys")
        self.assertFalse(any(m.get("role") == "tool" or m.get("tool_calls") for m in seen))
        self.assertIn("open_app", " ".join(str(m.get("content")) for m in seen))

    def test_a_correction_after_a_command_keeps_the_skills(self):
        history = [{"role": "user", "content": "open spotfyy"},
                   {"role": "assistant", "content": "There is no app called spotfyy.",
                    "acted": True, "used": ["open_app"]}]
        offered = []

        def brain(system, messages, tools, options):
            offered.append([t["name"] for t in tools or []])
            if messages[-1]["role"] == "tool":
                return "Opened Spotify."
            return call("open_app", name="Spotify")

        with StubBrain(brain=brain):
            result = agent.run_turn("i meant spotify", history, "sys")
        self.assertEqual(result.route, "brain")
        self.assertIn("open_app", offered[0])
        self.assertTrue(result.history[-1].get("acted"))

    def test_a_chat_reply_that_claims_to_act_gets_the_skills_instead(self):
        def brain(system, messages, tools, options):
            if not tools:
                return "I've opened the page for you."       # it cannot have
            if messages[-1]["role"] == "tool":
                return "It's open now."
            return call("open_app", name="notepad")

        with StubBrain(brain=brain) as stub:
            result = agent.run_turn("blorp zindle", [], "sys")
        self.assertEqual(result.route, "brain")
        self.assertEqual(result.reply, "It's open now.")
        self.assertEqual([len(t) > 0 for _role, _text, t in stub.asked_of("brain")][:2],
                         [False, True])

    def test_a_yes_to_a_question_is_a_request(self):
        history = [{"role": "user", "content": "I need my notes"},
                   {"role": "assistant", "content": "Shall I open notepad?"}]

        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return "Opened it."
            return call("open_app", name="notepad")

        with StubBrain(brain=brain):
            result = agent.run_turn("yes", history, "sys")
        self.assertEqual(result.route, "brain")
        self.assertEqual(result.reply, "Opened it.")

    def test_an_invented_task_goal_is_replaced_by_what_was_said(self):
        seen = []

        def run_task(goal: str):
            """Runs a task."""
            seen.append(goal)
            return Outcome("Task: done", ok=True)

        registry.FUNCTIONS["run_task"] = run_task

        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return "Done."
            return call("run_task", goal="Open notes.txt on the Desktop and summarise it")

        with StubBrain(brain=brain):
            agent.run_turn("message sam on whatsapp saying hi", [], "sys")
        self.assertEqual(seen, ["message sam on whatsapp saying hi"])

    def test_tool_calls_run_and_their_results_go_back(self):
        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return f"Done: {messages[-1]['content']}"
            return call("open_app", name="notepad")

        events = _Events()
        with StubBrain(brain=brain):
            result = agent.run_turn("open notepad for me please", [], "sys", events=events)
        self.assertEqual(result.reply, "Done: Opened notepad.")
        self.assertEqual([m["role"] for m in result.history],
                         ["user", "assistant", "tool", "assistant"])
        self.assertEqual(events.finished[0][:2], ("open_app", True))
        self.assertTrue(all("_raw" not in m for m in result.history))

    def test_a_tool_that_does_not_exist_offers_to_learn_it(self):
        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                self.assertIn("There is no tool called 'make_coffee'", messages[-1]["content"])
                return "I can't make coffee yet."
            return call("make_coffee", strength="strong")

        events = _Events()
        with StubBrain(brain=brain):
            result = agent.run_turn("make me a coffee", [], "sys", events=events)
        self.assertEqual(events.missing, ["make_coffee"])
        self.assertEqual(result.reply, "I can't make coffee yet.")

    def test_small_models_get_their_prose_calls_run(self):
        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return "Notepad is open."
            return 'Opening it. <tool_call>{"name": "open_app", "arguments": {"name": "notepad"}}</tool_call>'

        with StubBrain(brain=brain, guardrails=True):
            result = agent.run_turn("open notepad for me please", [], "sys")
        self.assertEqual(result.reply, "Notepad is open.")
        self.assertEqual(result.history[1]["tool_calls"][0]["name"], "open_app")

    def test_a_frontier_brain_is_taken_at_its_word(self):
        prose = 'The call would be <tool_call>{"name": "open_app", "arguments": {"name": "x"}}</tool_call>'
        with StubBrain(brain=lambda *_: prose, guardrails=False):
            result = agent.run_turn("how would you open x", [], "sys")
        self.assertEqual([m["role"] for m in result.history], ["user", "assistant"])

    def test_a_brain_that_will_not_stop_is_stopped_with_valid_history(self):
        with StubBrain(brain=lambda *_: call("open_app", name="again")), \
                mock.patch.object(controls, "MAX_TOOL_HOPS", 2):
            result = agent.run_turn("open every app one by one", [], "sys")
        self.assertIn("too many steps", result.reply)
        calls = [c["id"] for m in result.history for c in m.get("tool_calls") or []]
        answered = [m["tool_call_id"] for m in result.history if m["role"] == "tool"]
        self.assertEqual(sorted(calls), sorted(answered))

    def test_a_brain_that_is_down_says_what_to_do(self):
        def brain(*_):
            raise ProviderError("Ollama is not running.", kind="network")

        with StubBrain(brain=brain):
            result = agent.run_turn("hello", [], "sys")
        self.assertEqual(result.error, "network")
        self.assertIn("Ollama is not running.", result.reply)
        self.assertIn("switch to a local brain", result.reply)

    def test_several_jobs_in_one_sentence_become_a_task(self):
        def type_text(text: str):
            """Types text into the focused window."""
            return Outcome(f"Typed {text!r}.", ok=True)

        registry.FUNCTIONS["type_text"] = type_text
        registry.FUNCTIONS["run_task"] = tasks.run_task
        saved = tasks.TRACE_DIR
        tasks.TRACE_DIR = helpers.scratch("agent-traces")
        def planner(system, messages, tools, options):
            # Each part is its own step, and its skill is chosen when it is reached.
            text = messages[-1]["content"]
            if "THIS STEP: Open notepad" in text:
                return call("open_app", name="notepad")
            self.assertIn("THIS STEP: Type hello", text)
            self.assertIn("Opened notepad", text)          # what step 1 did is in view
            return call("type_text", text="hello")
        try:
            with StubBrain(brain=lambda *_: "I opened Notepad and typed hello.",
                           planner=planner):
                result = agent.run_turn("open notepad and then type hello", [], "sys")
        finally:
            tasks.TRACE_DIR = saved
        self.assertEqual(result.route, "task")
        self.assertEqual(result.task["status"], "done")
        self.assertEqual(result.task["parts"], ["Open notepad", "Type hello"])
        self.assertEqual([s["status"] for s in result.task["steps"]], ["done", "done"])
        self.assertIn("hello", result.reply)


def play_music(query: str, service: str = "auto"):
    """Plays a song."""
    if service != "youtube":
        return Outcome("Spotify isn't installed on this PC.", ok=False)
    return Outcome(f"Playing {query} on YouTube.", ok=True)


def browser_go_to(url: str):
    """Opens a site in the browser."""
    return Outcome(f"Navigated to {url}.", ok=True)


def close_app(app_name: str):
    """Closes an app."""
    return Outcome(f"Nothing called '{app_name}' is running.", ok=False)


class GuidelineTurnTests(unittest.TestCase):
    """
    What happens when a skill fails, with the shipped guidelines in force: the next
    route is put in front of the brain, and if it gives up anyway the planner takes
    over, told what failed.
    """

    def setUp(self):
        registry.FUNCTIONS.clear()
        registry.READ_ONLY.clear()
        for func in (open_app, play_music, browser_go_to, close_app):
            registry.FUNCTIONS[func.__name__] = func
        self.planned = []

        def run_task(goal: str):
            """Runs a task."""
            self.planned.append((goal, list(tasks.PRIOR_ATTEMPTS.get())))
            return Outcome("Task: done. Opened youtube.com in the browser.", ok=True)

        registry.FUNCTIONS["run_task"] = run_task
        self.patches = [mock.patch("fastpath.run", return_value=None),
                        mock.patch("fastpath.resolve", return_value=None),
                        mock.patch.object(controls, "SKILL_RESULT_IS_REPLY", False)]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    def test_the_brain_is_handed_the_guidelines_and_their_skills(self):
        seen = {}

        def brain(system, messages, tools, options):
            seen["system"], seen["tools"] = system, [t["name"] for t in tools or []]
            seen["asked"] = messages[-1]["content"]
            return "Which song would you like?"

        with StubBrain(brain=brain):
            result = agent.run_turn("play something by tame impala", [], "sys")
        # The standing rules in the instructions, which stay the same (and so
        # cached); the job's guideline with the request itself.
        self.assertIn("HOW YOU WORK", seen["system"])
        self.assertNotIn("play_music(query=", seen["system"])
        self.assertIn("play_music(query=", seen["asked"])
        self.assertTrue(seen["asked"].endswith("THE REQUEST: play something by tame impala"))
        self.assertIn("play_music", seen["tools"])
        # ...and only for this turn: the history keeps what was actually said.
        self.assertEqual(result.history[0]["content"], "play something by tame impala")
        self.assertEqual(result.history[-1].get("guidelines"), ["media"])

    def test_a_fast_command_that_fails_is_taken_up_by_the_brain(self):
        """'play loser' on a PC without Spotify used to end at the failure."""
        failed = Outcome("Spotify isn't installed on this PC.", ok=False)
        match = type("Match", (), {"tool": "play_music", "args": {"query": "loser"}})()
        shown = []

        def brain(system, messages, tools, options):
            last = messages[-1]
            if last["role"] == "tool" and "YouTube." in last["content"]:
                return "Playing Loser on YouTube -- Spotify isn't installed."
            shown.append(last["content"])
            return call("play_music", query="loser", service="youtube")

        with mock.patch("fastpath.resolve", return_value=match), \
                mock.patch("fastpath.run", return_value=(failed, 0.05)), \
                StubBrain(brain=brain):
            result = agent.run_turn("play loser", [], "sys")
        self.assertEqual(result.route, "brain")
        self.assertIn("YouTube", result.reply)
        self.assertIn("service='youtube'", shown[0])            # the next route, in view
        self.assertTrue(all(guidelines_note not in str(m.get("content"))
                            for m in result.history
                            for guidelines_note in ("[That did not work",)))
        self.assertEqual(self.planned, [])

    def test_a_brain_that_gives_up_after_a_failure_hands_it_to_the_planner(self):
        def brain(system, messages, tools, options):
            last = messages[-1]
            if last["role"] == "tool" and last["name"] == "run_task":
                return "Opened YouTube in your browser."
            if last["role"] == "tool":
                return "YouTube isn't installed on this PC."     # giving up
            return call("open_app", name="YouTube")

        def open_app_missing(name: str):
            """Opens an app."""
            return Outcome(f"There is no installed app called '{name}'.", ok=False)

        registry.FUNCTIONS["open_app"] = open_app_missing
        events = _Events()
        with StubBrain(brain=brain):
            result = agent.run_turn("open youtube for me please", [], "sys", events=events)
        self.assertEqual(result.reply, "Opened YouTube in your browser.")
        self.assertEqual(len(self.planned), 1)
        goal, tried = self.planned[0]
        self.assertEqual(goal, "open youtube for me please")
        self.assertEqual([(t["tool"], t["args"]) for t in tried],
                         [("open_app", {"name": "YouTube"})])
        self.assertIn("run_task", [name for name, _ok, _tree in events.finished])

    def test_a_follow_up_goes_to_the_planner_with_what_it_follows(self):
        """'no, try apple music instead' means nothing to a planner on its own."""
        history = [{"role": "user", "content": "play shape of you"},
                   {"role": "assistant", "content": "Playing it on YouTube.", "acted": True,
                    "used": ["play_music"]}]

        def brain(system, messages, tools, options):
            last = messages[-1]
            if last["role"] == "tool" and last["name"] == "run_task":
                return "Done."
            if last["role"] == "tool":
                return "Apple Music didn't work."
            return call("open_app", name="Apple Music")

        registry.FUNCTIONS["open_app"] = lambda name: Outcome(
            f"There is no installed app called '{name}'.", ok=False)
        registry.FUNCTIONS["open_app"].__doc__ = "Opens an app."
        with StubBrain(brain=brain):
            agent.run_turn("no, try apple music instead", history, "sys")
        self.assertEqual(len(self.planned), 1)
        self.assertIn("play shape of you", self.planned[0][0])
        self.assertIn("try apple music instead", self.planned[0][0])

    def test_a_question_for_the_user_is_not_taken_over(self):
        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                return "I couldn't find that one -- which app did you mean?"
            return call("open_app", name="that thing")

        registry.FUNCTIONS["open_app"] = lambda name: Outcome("There is no installed app "
                                                              "called 'that thing'.", ok=False)
        registry.FUNCTIONS["open_app"].__doc__ = "Opens an app."
        with StubBrain(brain=brain):
            result = agent.run_turn("open that thing for me", [], "sys")
        self.assertTrue(result.reply.endswith("?"))
        self.assertEqual(self.planned, [])

    def test_a_failure_the_guidelines_call_final_is_reported(self):
        notes = []

        def brain(system, messages, tools, options):
            if messages[-1]["role"] == "tool":
                notes.append(messages[-1]["content"])
                return "Spotify isn't running, so there was nothing to close."
            return call("close_app", app_name="Spotify")

        with StubBrain(brain=brain):
            result = agent.run_turn("close spotify for me please", [], "sys")
        self.assertIn("nothing to close", result.reply)
        self.assertIn("where to stop", notes[0])
        self.assertEqual(self.planned, [])


if __name__ == "__main__":
    unittest.main()
