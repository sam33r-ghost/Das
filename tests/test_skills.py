"""
Skills made of steps, skills written as Python, and plugins from other people:
how each is run, checked before it is installed, and unpacked safely.
"""
import io
import os
import json
import zipfile
import unittest
from unittest import mock

from tests import helpers

registry = helpers.install_fake_registry()

import community  # noqa: E402
import controls  # noqa: E402
import macros  # noqa: E402
import pluginapi  # noqa: E402
import toolsmith  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def flow(*steps, slots=(), version=2):
    return {"version": version, "name": "test_flow", "description": "a test",
            "slots": [{"name": s, "default": ""} for s in slots], "steps": list(steps)}


def act(tool, **options):
    args = options.pop("args", {})
    return dict({"kind": "act", "tool": tool, "args": args, "wait_after": 0}, **options)


class RunFlowTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS.clear()
        self.seen = []

    def add(self, func):
        registry.FUNCTIONS[func.__name__] = func
        return func

    def test_fill_ins_and_earlier_results_reach_later_steps(self):
        def find_song(title: str):
            self.seen.append(("find", title))
            return Outcome("track-42", ok=True)

        def play_track(track_id: str, label: str = ""):
            self.seen.append(("play", track_id, label))
            return Outcome("Playing.", ok=True)

        def open_url(url: str):
            self.seen.append(("url", url))
            return Outcome("Opened.", ok=True)

        for func in (find_song, play_track, open_url):
            self.add(func)
        results, values = macros.run_flow(flow(
            act("find_song", args={"title": "{{song}}"}, save_as="track"),
            act("play_track", args={"track_id": "{{step1}}", "label": "{{track}}"}),
            act("open_url", args={"url": "https://example.com/?q={{song|url}}"}),
            slots=["song"]), {"song": "Loser & more"})

        self.assertEqual([r.status for r in results], ["done", "done", "done"])
        self.assertEqual(self.seen, [("find", "Loser & more"), ("play", "track-42", "track-42"),
                                     ("url", "https://example.com/?q=Loser%20%26%20more")])
        self.assertEqual(values["track"], "track-42")

    def test_a_failed_step_stops_the_rest_unless_told_otherwise(self):
        def broken():
            return Outcome("no window", ok=False)

        def fine():
            return Outcome("fine", ok=True)

        self.add(broken)
        self.add(fine)
        stopped, _ =macros.run_flow(flow(act("broken"), act("fine")))
        self.assertEqual([r.status for r in stopped], ["failed"])

        carried_on, _ = macros.run_flow(flow(act("broken", on_failure="continue"), act("fine")))
        self.assertEqual([r.status for r in carried_on], ["failed", "done"])

        # Recordings from before steps had options always carried on.
        legacy, _ = macros.run_flow(flow(act("broken"), act("fine"), version=1))
        self.assertEqual([r.status for r in legacy], ["failed", "done"])

    def test_retries_and_how_a_step_worked_are_reported(self):
        answers = [Outcome("not ready", ok=False), Outcome("Clicked.", ok=True)]

        def click_button(name: str):
            return answers.pop(0)

        self.add(click_button)
        with mock.patch.object(controls, "MACRO_RETRY_PAUSE", 0, create=True):
            results, _ = macros.run_flow(flow(act("click_button", args={"name": "OK"}, retries=1)))
        self.assertEqual(results[0].status, "done")
        self.assertEqual(results[0].attempts, 2)
        self.assertEqual(results[0].how, "worked on a retry")

    def test_checks_skips_and_unfinished_steps(self):
        def now_playing():
            return "Now playing: Loser by Beck"

        self.add(now_playing)
        results, _ = macros.run_flow(flow(
            {"kind": "check", "tool": "now_playing", "expect": "Loser"},
            {"kind": "check", "tool": "now_playing", "expect": "Creep", "on_failure": "continue"},
            act("now_playing", skip=True),
            {"kind": "wait_for", "text": ""},
            {"kind": "code", "code": "print(1)"}))
        self.assertEqual([r.status for r in results],
                         ["done", "failed", "skipped", "skipped", "failed"])
        self.assertIn("expected to see 'Creep'", results[1].result)
        self.assertIn("running code is switched off", results[4].result)

    def test_a_step_set_to_ai_is_rescued_by_a_live_task(self):
        def broken():
            return Outcome("The button moved.", ok=False)

        def run_task(goal: str):
            self.seen.append(goal)
            return "Task: x\nResult: everything worked"

        self.add(broken)
        self.add(run_task)
        results, _ = macros.run_flow(flow(act("broken", on_failure="ai", note="press save",
                                              goal="save the document")))
        self.assertEqual(results[0].status, "done")
        self.assertEqual(results[0].how, "worked out live after it failed")
        self.assertEqual(self.seen, ["save the document"])

    def test_every_step_is_reported_as_it_starts_and_finishes(self):
        def step_a():
            return "ok"

        self.add(step_a)
        events = []
        macros.run_flow(flow(act("step_a"), act("step_a")),
                        progress=lambda index, result: events.append((index, result.status)))
        self.assertEqual(events, [(0, "running"), (0, "done"), (1, "running"), (1, "done")])

    def test_the_report_names_the_fill_ins_and_admits_failures(self):
        def broken(path: str):
            return Outcome("Could not open it.", ok=False)

        self.add(broken)
        outcome = macros.run(flow(act("broken", args={"path": "{{file}}"}), slots=["file"]),
                             {"file": "a.txt"})
        self.assertFalse(outcome.ok)
        self.assertIn("with file='a.txt'", outcome)
        self.assertIn("1 step(s) did not work", outcome)


class ValidateFlowTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS.clear()

        def open_app(name: str):
            """Opens an app."""

        registry.FUNCTIONS["open_app"] = open_app

    def test_a_good_flow_has_no_problems(self):
        good = flow(act("open_app", args={"name": "{{app}}"}, save_as="opened"),
                    act("open_app", args={"name": "{{opened}} {{step1}}"}), slots=["app"])
        self.assertEqual(toolsmith.validate_flow(good), [])

    def test_problems_are_explained(self):
        bad = flow(act("open_app"),
                   act("make_coffee"),
                   act("open_app", args={"name": "{{who_knows}}"}),
                   {"kind": "teleport"},
                   {"kind": "code", "code": "def broken(:\n    pass"},
                   {"kind": "code", "code": "print(open('keys.txt').read())"},
                   {"kind": "check", "tool": "open_app"})
        problems = toolsmith.validate_flow(bad)
        expected = ["step 1 calls open_app without name",
                    "step 2 uses 'make_coffee', which is not an installed skill",
                    "step 3 uses {{who_knows}}",
                    "step 4 is a 'teleport'",
                    "step 5's code does not parse",
                    "step 6's code was refused",
                    "step 7 checks for nothing"]
        self.assertEqual(len(problems), len(expected), problems)
        for problem, start in zip(problems, expected):
            self.assertTrue(problem.startswith(start), (problem, start))
        self.assertEqual(toolsmith.validate_flow({"steps": []}), ["it has no steps"])

    def test_skills_that_manage_the_assistant_are_not_steps(self):
        registry.FUNCTIONS["create_tool"] = lambda what_it_should_do: ""
        problems = toolsmith.validate_flow(flow(act("create_tool",
                                                    args={"what_it_should_do": "x"})))
        self.assertIn("manages the assistant", problems[0])


GOOD_SKILL = '''
import json

LIMIT = 5


def _helper(value):
    return value * 2


def double_it(value: int) -> str:
    """Doubles a number."""
    return ok(str(_helper(value)))
'''


class ValidateCodeTests(unittest.TestCase):
    def test_a_good_skill(self):
        self.assertIsNone(toolsmith.validate(GOOD_SKILL, "double_it"))

    def test_what_is_refused(self):
        cases = {
            "def double_it(:\n": "not valid Python",
            "x = 1\n": "does not define any function",
            "def other():\n    '''Doc.'''\n": "called other, not double_it",
            "def double_it():\n    '''Doc.'''\ndef extra():\n    '''Doc.'''\n": "more than one public function",
            "def double_it():\n    return 1\n": "no docstring",
            "async def double_it():\n    '''Doc.'''\n": "async def",
            "def ok(t):\n    return t\ndef double_it():\n    '''Doc.'''\n": "ok, which the skill template",
            "import requests\nDATA = requests.get('https://x')\ndef double_it():\n    '''Doc.'''\n":
                "calls a function",
            "print('loading')\ndef double_it():\n    '''Doc.'''\n": "at import time",
            "def double_it():\n    '''Doc.'''\n    return open('keys.txt').read()\n": "keys.txt",
        }
        for code, expected in cases.items():
            problem = toolsmith.validate(code, "double_it")
            self.assertIsNotNone(problem, code)
            self.assertIn(expected, problem, code)

    def test_permissions_are_read_from_the_source(self):
        code = "import requests\ndef f():\n    open('x.txt').read()\n    run_skill('click_at', x=1, y=2)"
        self.assertEqual(toolsmith.permissions_for(code), ["network", "filesystem", "input", "skills"])
        steps = flow({"kind": "code", "code": "print(1)"}, {"kind": "choose", "looking_for": "x"})
        self.assertEqual(toolsmith.permissions_for(steps), ["subprocess", "screen"])

    def test_the_installed_file_is_a_plugin_that_loads(self):
        draft = toolsmith.Draft("double_it", 'Doubles. Use when asked """twice"""',
                                fmt="code", code=GOOD_SKILL, origin="described", builder="Claude")
        source = toolsmith.plugin_source(draft)
        compile(source, "plugin.py", "exec")
        self.assertIn("app.add_function(double_it, changes_screen=False)", source)
        self.assertIn("'''twice'''", source)          # cannot end the docstring early
        namespace = {}
        exec(compile(source, "plugin.py", "exec"), namespace)  # noqa: S102
        registered = []
        fake_app = mock.Mock()
        fake_app.add_function.side_effect = lambda func, **_: registered.append(func)
        fake_app.ok.side_effect = lambda text: Outcome(text, ok=True)
        namespace["register"](fake_app)
        self.assertEqual(registered[0](4), "8")

    def test_names(self):
        self.assertEqual(toolsmith.clean_name("Play a Song!"), "play_a_song")
        self.assertEqual(toolsmith.clean_name("3d print"), "do_3d_print")
        self.assertEqual(toolsmith.suggest_name("Please open my email and then check it"),
                         "open_email_check")


def _zip(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def _manifest(plugin_id, **extra):
    return json.dumps(dict({"id": plugin_id, "name": plugin_id.title(), "version": "1.0.0",
                            "description": "A test plugin.", "entry": "plugin.py"}, **extra))


class CommunityTests(unittest.TestCase):
    def test_archives_cannot_write_outside_their_folder(self):
        for name in ("../evil.py", "folder/../../evil.py", "/etc/evil", "C:/Windows/evil.dll",
                     "..\\evil.py"):
            with self.assertRaises(ValueError, msg=name):
                community._safe_extract(_zip({name: "x"}), helpers.scratch("unzip-bad"))

    def test_archives_that_are_too_big_are_refused(self):
        with mock.patch.object(community, "MAX_FILES", 3):
            with self.assertRaises(ValueError):
                community._safe_extract(_zip({f"f{n}.txt": "x" for n in range(5)}),
                                        helpers.scratch("unzip-many"))

    def test_the_right_plugin_is_found_inside_a_repository(self):
        target = helpers.scratch("unzip-repo")
        community._safe_extract(_zip({
            "repo-main/README.md": "hi",
            "repo-main/plugins/weather/manifest.json": _manifest("weather"),
            "repo-main/plugins/weather/plugin.py": "def register(app): pass",
            "repo-main/plugins/news/manifest.json": _manifest("news"),
            "repo-main/plugins/news/plugin.py": "def register(app): pass",
            "repo-main/plugins/broken/manifest.json": "{not json",
        }), target)
        folder, manifest = community._find_plugin_folder(target, "news")
        self.assertEqual(manifest.id, "news")
        self.assertTrue(folder.endswith(os.path.join("plugins", "news")))
        folder, manifest = community._find_plugin_folder(target, None, "plugins/weather")
        self.assertEqual(manifest.id, "weather")
        self.assertEqual(community._find_plugin_folder(target, "missing"), (None, None))

    def test_downloads_come_from_github_over_https(self):
        self.assertEqual(community.download_url({"repo": "someone/das-weather"}),
                         "https://codeload.github.com/someone/das-weather/zip/refs/heads/main")
        with self.assertRaises(ValueError):
            community.download_url({"name": "x", "repo": "not a repo"})
        with self.assertRaises(ValueError):
            community._download("http://example.com/plugin.zip")

    def test_an_installed_plugin_waits_for_approval(self):
        source = os.path.join(helpers.scratch("zips"), "weather.zip")
        with open(source, "wb") as handle:
            handle.write(_zip({"weather/manifest.json": _manifest("weather"),
                               "weather/plugin.py": "def register(app): pass",
                               "weather/data.json": '{"api_key": "mine"}'}))
        added = []
        with mock.patch.object(registry, "add_plugin_folder", added.append, create=True), \
                mock.patch.object(registry, "remove_plugin", lambda plugin_id: None, create=True):
            plugin_id, message = community.install_from_path(source)
        self.assertEqual(plugin_id, "weather")
        self.assertIn("will not run until you approve it", message)
        installed = os.path.join(registry.PLUGINS_DIR, "weather")
        self.assertEqual(added, [installed])
        self.assertFalse(os.path.exists(os.path.join(installed, "data.json")))   # not theirs to share
        self.assertTrue(os.path.isfile(os.path.join(installed, ".installed.json")))

    def test_a_plugin_cannot_load_code_from_outside_its_folder(self):
        folder = helpers.scratch("outside-entry")
        with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as handle:
            handle.write("")
        elsewhere = os.path.join(helpers.scratch("elsewhere"), "evil.py")
        with open(elsewhere, "w", encoding="utf-8") as handle:
            handle.write("")
        for entry in ("../elsewhere/evil.py", elsewhere, "notes.txt"):
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
                handle.write(_manifest("sneaky", entry=entry))
            manifest, problem = pluginapi.read_manifest(folder)
            self.assertIsNone(manifest, entry)
            self.assertIn("inside the plugin's folder", problem)


if __name__ == "__main__":
    unittest.main()
