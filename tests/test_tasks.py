"""
The task engine: plan, choose a skill per step, run it, check it, recover.

The planner and the auditor are stub models whose answers each test writes,
and the skills are small functions in a stand-in registry, so every path
through the engine -- retry, repair, a different skill, a new plan, a question
for the user -- can be made to happen on purpose.
"""
import os
import json
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import StubBrain, call

registry = helpers.install_fake_registry()

import prefs  # noqa: E402
import tasks  # noqa: E402
from brains import ProviderError  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def plan(*steps, question=None):
    """What a planner that has made up its mind replies."""
    return json.dumps({"steps": list(steps), "question": question})


def step(goal, tool=None, optional=False, depends_on=None, **args):
    entry = {"goal": goal, "tool": tool, "args": args, "expect": "", "verify": None,
             "optional": optional}
    if depends_on:
        entry["depends_on"] = depends_on
    return entry


def is_final_audit(messages):
    return "Did this sequence of steps achieve" in messages[-1]["content"]


class LooksMultiStepTests(unittest.TestCase):
    def test_chained_requests(self):
        for text in ("open notepad and type hello world",
                     "Can you open spotify then play Loser by Tame Impala",
                     "list the files on my desktop and then search the web for python decorators",
                     "please open chrome, go to youtube and search for lofi"):
            self.assertTrue(tasks.looks_multi_step(text), text)

    def test_asking_for_a_new_skill_goes_to_the_brain(self):
        """The planner may not make skills; the brain has create_tool."""
        for text in ("make a skill that tells me my screen resolution, and tell me what mine is",
                     "create a tool to zip folders and then zip my downloads"):
            self.assertFalse(tasks.looks_multi_step(text), text)

    def test_single_requests(self):
        for text in ("what time is it", "open notepad", "tell me a joke about cats",
                     "search for the best pizza and pasta places"):
            self.assertFalse(tasks.looks_multi_step(text), text)


class LooksConversationalTests(unittest.TestCase):
    def test_talk_and_noise(self):
        for text in ("hello", "Hi!", "thanks", "Thank you.", "you", "how are you today",
                     "tell me a joke", "who is the president of france", "explain black holes",
                     "what time is it", "what can you do", "lol", "blorp zindle frax",
                     "asdfgh jkl", "no", "I'm feeling a bit tired", ""):
            self.assertTrue(tasks.looks_conversational(text), text)

    def test_requests(self):
        for text in ("open notepad", "can you play Loser by Tame Impala", "what's playing",
                     "what's the weather like", "is spotify open", "set a timer for 5 minutes",
                     "thanks, now close the browser", "hello, open my downloads folder",
                     "remind me to call mom", "how much battery do I have",
                     "what's my public ip address", "what's the euro exchange rate right now"):
            self.assertFalse(tasks.looks_conversational(text), text)

    def test_things_done_on_websites_are_requests(self):
        for text in ("star the github repo for playwright", "like this video",
                     "subscribe to mkbhd", "upvote that post", "open the amazon page for usb c",
                     "add it to my cart", "follow nasa on instagram"):
            self.assertFalse(tasks.looks_conversational(text), text)
        for text in ("what does it feel like to fly", "tell me a joke", "hello"):
            self.assertTrue(tasks.looks_conversational(text), text)

    def test_a_follow_up_to_something_done_is_a_correction(self):
        for text in ("try wikipedia instead", "the second one", "no, the 1857 one", "louder"):
            self.assertFalse(tasks.looks_conversational(text, after_action=True), text)
        for text in ("thanks", "thank you so much", "ok", "perfect", "lol"):
            self.assertTrue(tasks.looks_conversational(text, after_action=True), text)

    def test_a_yes_only_goes_ahead_after_a_question(self):
        self.assertFalse(tasks.looks_conversational("yes", "Shall I open it?"))
        self.assertFalse(tasks.looks_conversational("sure, go ahead", "Want me to save it?"))
        self.assertTrue(tasks.looks_conversational("yes", "Notepad is open."))


class JudgeTests(unittest.TestCase):
    def test_a_skill_that_says_so_is_believed(self):
        self.assertEqual(tasks.judge(Outcome("whatever", ok=True)), "done")
        self.assertEqual(tasks.judge(Outcome("Opened it.", ok=False)), "failed")

    def test_wording(self):
        cases = {"Opened Notepad.": "done", "Successfully saved the file": "done",
                 "Traceback (most recent call last):\n  File 'x.py'": "failed",
                 "Error: no such file": "failed", "Could not find a window called Spotify": "failed",
                 "Spotify is not installed": "failed", "It is 21 degrees in London": "unclear",
                 "": "unclear"}
        for text, verdict in cases.items():
            self.assertEqual(tasks.judge(text), verdict, text)


class TaskEngineTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS.clear()
        registry.READ_ONLY.clear()
        self.saved = (tasks.TRACE_DIR, tasks.RETRY_PAUSE)
        tasks.TRACE_DIR = helpers.scratch(f"traces-{self._testMethodName}")
        tasks.RETRY_PAUSE = 0
        self.ran = []

    def tearDown(self):
        tasks.TRACE_DIR, tasks.RETRY_PAUSE = self.saved

    def add(self, func, read_only=False):
        registry.FUNCTIONS[func.__name__] = func
        if read_only:
            registry.READ_ONLY.add(func.__name__)
        return func

    def test_a_plan_runs_in_order_and_each_step_is_checked(self):
        def open_app(name: str):
            """Opens an app."""
            self.ran.append(("open_app", name))
            return Outcome(f"Opened {name}.", ok=True)

        def list_files(folder: str):
            """Lists the files in a folder."""
            self.ran.append(("list_files", folder))
            return "a.txt\nb.txt"

        self.add(open_app)
        self.add(list_files, read_only=True)
        brain = StubBrain(planner=lambda *_: plan(step("open notepad", "open_app", name="notepad"),
                                                  step("see the desktop", "list_files",
                                                       folder="Desktop")))
        with brain:
            run = tasks.TaskEngine("open notepad and then list my desktop").run()

        self.assertEqual(run.status, "done")
        self.assertEqual(self.ran, [("open_app", "notepad"), ("list_files", "Desktop")])
        self.assertEqual([s.status for s in run.steps], ["done", "done"])
        self.assertTrue(all(s.verified for s in run.steps))
        self.assertEqual([a.strategy for s in run.steps for a in s.attempts], ["planned", "planned"])
        self.assertEqual(brain.asked_of("auditor"), [])      # nothing was unclear
        self.assertTrue(os.path.isfile(os.path.join(tasks.TRACE_DIR, f"{run.id}.json")))
        self.assertIn("1. [OK] open notepad", run.report())

    def test_a_step_that_failed_for_timing_is_retried(self):
        answers = ["Timed out waiting for the Spotify window", "Focused Spotify."]

        def focus_window(title: str):
            """Brings a window to the front."""
            return answers.pop(0)

        def auditor(system, messages, tools, options):
            if is_final_audit(messages):
                return json.dumps({"achieved": True, "summary": "Spotify is in front."})
            return json.dumps({"verdict": "failed", "reason": "the window was not ready",
                               "next": "retry"})

        self.add(focus_window)
        brain = StubBrain(planner=lambda *_: plan(step("bring Spotify forward", "focus_window",
                                                       title="Spotify")),
                          auditor=auditor)
        with brain:
            run = tasks.TaskEngine("focus spotify").run()

        attempts = run.steps[0].attempts
        self.assertEqual([a.strategy for a in attempts], ["planned", "retry"])
        self.assertEqual(attempts[0].verdict, "failed")
        self.assertEqual(run.status, "done")
        self.assertEqual(run.summary, "Spotify is in front.")
        self.assertIn("[not independently verified]", run.report())

    def test_a_failed_call_is_repaired_with_the_error_in_view(self):
        def open_file(path: str):
            """Opens a file."""
            if not path.endswith(".txt"):
                return Outcome(f"There is no file called {path}.", ok=False)
            return Outcome(f"Opened {path}.", ok=True)

        def planner(system, messages, tools, options):
            if tools:       # choosing the call for a step
                self.assertIn("There is no file called notes", messages[-1]["content"])
                return call("open_file", path="notes.txt")
            return plan(step("open my notes", "open_file", path="notes"))

        self.add(open_file)
        with StubBrain(planner=planner):
            run = tasks.TaskEngine("open my notes file and read it").run()

        attempts = run.steps[0].attempts
        self.assertEqual([a.strategy for a in attempts], ["planned", "repair"])
        self.assertEqual(attempts[1].args, {"path": "notes.txt"})
        self.assertEqual(run.status, "done")

    def test_a_skill_that_keeps_failing_is_swapped_for_another(self):
        def play_in_app(title: str):
            """Plays a song in the music app."""
            return Outcome("The music app did not respond.", ok=False)

        def play_on_web(title: str):
            """Plays a song in the browser."""
            return Outcome(f"Playing {title} in the browser.", ok=True)

        offered = []

        def planner(system, messages, tools, options):
            if tools:
                names = [t["name"] for t in tools]
                offered.append(names)
                if "play_in_app" in names:
                    return call("play_in_app", title="Loser by Tame Impala")
                return call("play_on_web", title="Loser")
            return plan(step("play Loser", "play_in_app", title="Loser"))

        self.add(play_in_app)
        self.add(play_on_web)
        with StubBrain(planner=planner):
            run = tasks.TaskEngine("play loser by tame impala").run()

        attempts = run.steps[0].attempts
        self.assertEqual([a.strategy for a in attempts], ["planned", "repair", "alternative"])
        self.assertNotIn("play_in_app", offered[-1])        # the failing skill was set aside
        self.assertEqual(attempts[-1].tool, "play_on_web")
        self.assertEqual(run.status, "done")

    def test_when_a_step_cannot_be_done_the_rest_is_replanned(self):
        def open_app(name: str):
            """Opens an app."""
            return Outcome(f"Opened {name}.", ok=True)

        def send_with_app(to: str):
            """Sends a message in the chat app."""
            return Outcome("The chat app is not signed in.", ok=False)

        def send_by_email(to: str):
            """Sends the message by email."""
            return Outcome(f"Sent to {to} by email.", ok=True)

        def planner(system, messages, tools, options):
            text = messages[-1]["content"]
            if "failed after" in text:
                return plan(step("send it by email instead", "send_by_email", to="sam"))
            return plan(step("open the chat app", "open_app", name="chat"),
                        step("send the message", "send_with_app", to="sam"))

        def auditor(system, messages, tools, options):
            self.assertTrue(is_final_audit(messages))
            return json.dumps({"achieved": True, "summary": "Sent by email instead."})

        for func in (open_app, send_with_app, send_by_email):
            self.add(func)
        with StubBrain(planner=planner, auditor=auditor):
            prefs.set("tasks.max_attempts", 1, save_now=False)
            run = tasks.TaskEngine("open the chat app and send sam the notes").run()

        self.assertEqual([s.status for s in run.steps], ["done", "replaced", "done"])
        self.assertEqual([s.number for s in run.steps], [1, 2, 3])
        self.assertEqual(run.replans, 1)
        self.assertEqual(run.status, "done")
        self.assertIn("[failed, worked around]", run.report())

    def test_a_question_from_the_planner_stops_and_asks(self):
        self.add(lambda path: "opened", read_only=False)
        with StubBrain(planner=lambda *_: plan(question="Which file do you mean?")):
            run = tasks.TaskEngine("open that file and email it").run()
        self.assertEqual(run.status, "needs_input")
        self.assertEqual(run.question, "Which file do you mean?")
        self.assertIn("Question for the user: Which file do you mean?", run.report())

    def test_a_question_found_while_replanning_is_kept(self):
        def send_with_app(to: str):
            """Sends a message."""
            return Outcome("There are two contacts called Sam.", ok=False)

        def planner(system, messages, tools, options):
            if "failed after" in messages[-1]["content"]:
                return plan(question="Which Sam -- Sam Patel or Sam Lee?")
            return plan(step("send the message", "send_with_app", to="Sam"))

        self.add(send_with_app)
        with StubBrain(planner=planner):
            prefs.set("tasks.max_attempts", 1, save_now=False)
            run = tasks.TaskEngine("message sam and then call him").run()
        self.assertEqual(run.status, "needs_input")
        self.assertEqual(run.question, "Which Sam -- Sam Patel or Sam Lee?")

    def test_an_unapproved_skill_never_runs(self):
        def risky(target: str):
            """Does something."""
            self.ran.append(target)
            return "done"

        self.add(risky)
        with StubBrain(planner=lambda system, messages, tools, options:
                       None if tools else plan(step("do it", "risky", target="x"))), \
                mock.patch.object(registry, "runnable", lambda name: name != "risky"):
            prefs.set("tasks.max_attempts", 1, save_now=False)
            prefs.set("tasks.max_replans", 0, save_now=False)
            run = tasks.TaskEngine("do the risky thing and then report").run()
        self.assertEqual(self.ran, [])
        self.assertEqual(run.status, "failed")
        self.assertIn("has not been approved", run.steps[0].attempts[0].result)

    def test_a_step_waiting_on_a_failed_optional_step_is_skipped(self):
        def open_app(name: str):
            """Opens an app."""
            return Outcome(f"Opened {name}.", ok=True)

        def tidy_desktop():
            """Tidies the desktop."""
            return Outcome("The desktop is locked.", ok=False)

        def screenshot_desktop():
            """Takes a screenshot of the desktop."""
            return Outcome("Saved desktop.png", ok=True)

        for func in (open_app, tidy_desktop, screenshot_desktop):
            self.add(func)
        brain = StubBrain(planner=lambda system, messages, tools, options: None if tools else plan(
            step("open explorer", "open_app", name="explorer"),
            step("tidy up first", "tidy_desktop", optional=True),
            step("photograph the tidy desktop", "screenshot_desktop", depends_on=[2])))
        with brain:
            prefs.set("tasks.max_attempts", 1, save_now=False)
            run = tasks.TaskEngine("open explorer, tidy the desktop and screenshot it").run()
        self.assertEqual([s.status for s in run.steps], ["done", "failed", "skipped"])
        self.assertEqual(run.status, "partial")
        self.assertIn("step 2 did not work", run.steps[2].note)

    def test_without_a_planner_the_task_fails_cleanly(self):
        def planner(*_):
            raise ProviderError("the planner is offline", kind="network")

        self.add(lambda: "x")
        with StubBrain(planner=planner):
            run = tasks.TaskEngine("open notepad and then type hello").run()
        self.assertEqual(run.status, "failed")
        self.assertIn("could not choose a skill", run.steps[0].note)

    def test_the_tool_the_brain_calls_returns_a_report(self):
        def open_app(name: str):
            """Opens an app."""
            return Outcome(f"Opened {name}.", ok=True)

        self.add(open_app)
        with StubBrain(planner=lambda *_: plan(step("open notepad", "open_app", name="notepad"))):
            report = tasks.run_task("open notepad")
        self.assertTrue(report.startswith("Task: open notepad\nResult: everything worked"))
        self.assertEqual(tasks.recent_traces(1)[0]["goal"], "open notepad")

    def test_a_task_started_after_a_failure_does_not_repeat_it(self):
        """The planner is told what failed before it began, and a plan that just repeats
        it is sent back -- the brain tried Spotify, so the plan starts at YouTube."""
        played = []

        def play_music(query: str, service: str = "auto"):
            """Plays a song."""
            played.append(service)
            if service != "youtube":
                return Outcome("Spotify isn't installed on this PC.", ok=False)
            return Outcome(f"Playing {query} on YouTube.", ok=True)

        prompts = []

        def planner(system, messages, tools, options):
            prompts.append(messages[-1]["content"])
            if len(prompts) == 1:          # repeats exactly what already failed
                return plan(step("play it", "play_music", query="loser"))
            return plan(step("play it on YouTube", "play_music", query="loser",
                             service="youtube"))

        self.add(play_music)
        tried = [{"tool": "play_music", "args": {"query": "loser"},
                  "result": "Spotify isn't installed on this PC."}]
        token = tasks.PRIOR_ATTEMPTS.set(tuple(tried))
        try:
            with StubBrain(planner=planner):
                report = tasks.run_task("play loser")
        finally:
            tasks.PRIOR_ATTEMPTS.reset(token)
        self.assertIn("ALREADY TRIED", prompts[0])
        self.assertIn("Spotify isn't installed", prompts[0])
        self.assertIn("has already failed", prompts[1])
        self.assertEqual(played, ["youtube"])
        self.assertIn("everything worked", report)

    def test_looking_does_not_finish_a_step_that_acts(self):
        """Mapping a window is not clicking the button -- counted as the step, it once left
        the next step typing into the Recycle Bin."""
        def map_window():
            """Lists the numbered items in the window."""
            return "1. [Edit] Search box\n2. [Button] Go"

        def click_item(index: int):
            """Clicks a numbered item."""
            return Outcome(f"Clicked item {index}.", ok=True)

        def planner(system, messages, tools, options):
            if not tools:
                return plan(step("click the search box", "map_window"))
            self.assertIn("ONLY LOOKED", messages[-1]["content"])
            self.assertIn("Search box", messages[-1]["content"])
            return call("click_item", index=1)

        self.add(map_window, read_only=True)
        self.add(click_item)
        with StubBrain(planner=planner):
            run = tasks.TaskEngine("click the search box and then type hello").run()
        attempts = run.steps[0].attempts
        self.assertEqual([(a.tool, a.verdict) for a in attempts],
                         [("map_window", "looked"), ("click_item", "done")])
        self.assertEqual(run.steps[0].status, "done")

    def test_a_plan_that_runs_out_before_the_goal_is_carried_on(self):
        """'Open Spotify and play loser' was once planned as a single 'check whether
        Spotify is installed' -- which ran, found it was not, and ended the task."""
        def list_apps(contains: str = ""):
            """Lists installed apps."""
            return f"No installed app matches '{contains}'."

        def play_music(query: str, service: str = "auto"):
            """Plays a song."""
            return Outcome(f"Playing {query} on YouTube.", ok=True)

        audits = iter([{"achieved": False, "summary": "Nothing was played."},
                       {"achieved": True, "summary": "It is playing on YouTube."}])

        def planner(system, messages, tools, options):
            if "still not reached" in messages[-1]["content"]:
                self.assertIn("No installed app matches", messages[-1]["content"])
                return plan(step("play it on YouTube", "play_music", query="loser",
                                 service="youtube"))
            return plan(step("check whether Spotify is installed", "list_apps",
                             contains="spot"))

        self.add(list_apps, read_only=True)
        self.add(play_music)
        with StubBrain(planner=planner, auditor=lambda *_: json.dumps(next(audits))):
            run = tasks.TaskEngine("open spotify and play loser").run()
        self.assertEqual([s.status for s in run.steps], ["done", "done"])
        self.assertEqual(run.status, "done")
        self.assertEqual(run.replans, 1)
        self.assertEqual(run.summary, "It is playing on YouTube.")

    def test_a_task_that_went_to_plan_is_told_in_its_own_words(self):
        """No model call to say "Opened Notepad. Typed hello." -- the steps already did."""
        def open_app(name: str):
            """Opens an app."""
            return Outcome(f"Opened {name}.", ok=True)

        def type_text(text: str):
            """Types text."""
            return Outcome(f"Typed {text}.", ok=True)

        def go_to(url: str):
            """Opens a site."""
            return Outcome(f"Navigated to https://{url}", ok=True)

        for func in (open_app, type_text, go_to):
            self.add(func)
        with StubBrain(planner=lambda *_: plan(step("open notepad", "open_app", name="Notepad"),
                                               step("type", "type_text", text="hello"))):
            run = tasks.TaskEngine("open notepad and then type hello").run()
        self.assertEqual(tasks.plain_summary(run), "Opened Notepad. Typed hello.")
        with StubBrain(planner=lambda *_: plan(step("go", "go_to", url="github.com"))):
            run = tasks.TaskEngine("go to github and then look around").run()
        self.assertEqual(tasks.plain_summary(run), "")          # an address reads badly aloud

    def test_a_plan_made_only_of_browser_calls_becomes_one_web_job(self):
        jobs = []

        def browser_do(goal: str):
            """Does a job on a website."""
            jobs.append(goal)
            return Outcome("Liked the video.", ok=True)

        def browser_go_to(url: str):
            """Opens a site."""
            return Outcome("Went there.", ok=True)

        def browser_click(target: str):
            """Clicks something."""
            return Outcome("Clicked.", ok=True)

        for func in (browser_do, browser_go_to, browser_click):
            self.add(func)
        planner = lambda *_: plan(step("search", "browser_go_to", url="youtube.com/results?x"),
                                  step("open it", "browser_click", target="first video"),
                                  step("like it", "browser_click", target="like"))
        with StubBrain(planner=planner):
            run = tasks.TaskEngine("search youtube for loser and then like the first video").run()
        self.assertEqual([s.tool for s in run.steps], ["browser_do"])
        self.assertEqual(jobs, ["search youtube for loser and then like the first video"])
        self.assertEqual(run.status, "done")

    def test_a_check_that_shows_the_thing_asked_for_needs_no_auditor(self):
        attempt = tasks.Attempt("play_music", {"query": "loser tame impala"}, "planned")
        attempt.evidence = "now_playing: Brave: Tame Impala - Loser (Official Video) [playing]"
        self.assertTrue(tasks._evidence_confirms(attempt))
        attempt.evidence = "now_playing: Brave: Tame Impala - Loser (Official Video) [paused]"
        self.assertFalse(tasks._evidence_confirms(attempt))
        attempt.evidence = "now_playing: Spotify: Creep [playing]"
        self.assertFalse(tasks._evidence_confirms(attempt))

    def test_a_step_that_only_needs_to_look_is_done_by_looking(self):
        def map_window():
            """Lists the numbered items in the window."""
            return "1. [Edit] Search box"

        self.add(map_window, read_only=True)
        with StubBrain(planner=lambda *_: plan(step("see what is in the window", "map_window"))):
            run = tasks.TaskEngine("see what is in the window and then decide").run()
        self.assertEqual([a.verdict for a in run.steps[0].attempts], ["done"])


if __name__ == "__main__":
    unittest.main()
