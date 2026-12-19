"""
The builder: skills made for jobs Das has no skill for.

Six skills a 9B builder wrote for such jobs were tried, and none worked: code
steps that never printed, fill-ins written into code as {{folder}}, a browser
"driver" that does not exist, "a folder" hardcoded as the Desktop -- and none
was ever run, so the builder never found out. These tests pin the fixes: the
mistakes are caught or mended before a skill runs, and a new skill is tried on
the request that needed it and mended from what went wrong.
"""
import tempfile
import unittest
from unittest import mock

from tests import helpers

registry = helpers.install_fake_registry()

import toolsmith  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def steps_flow(*steps, slots=(), try_now=None):
    flow = {"version": 2, "name": "made", "description": "a test",
            "slots": [{"name": s, "default": "", "label": s, "example": ""} for s in slots],
            "steps": list(steps)}
    if try_now is not None:
        flow["try_now"] = try_now
    return flow


def act(tool, **args):
    return {"kind": "act", "tool": tool, "args": args, "wait_after": 0}


class ChangeAndCheckTests(unittest.TestCase):
    def test_code_that_changes_things_is_told_from_code_that_reads(self):
        changes = ["open(p, 'w').write('x')", "f.rename(f.with_suffix('.jpg'))",
                   "shutil.copy2(a, b)", "os.makedirs(d)", "Path(p).write_text(t)",
                   "img.save(path)", "subprocess.run(['x'])", "os.remove(p)",
                   "zipfile.ZipFile(z, 'w')"]
        reads = ["print(len(open(p).read().split()))", "text.replace('cat', 'dog')",
                 "print(sorted(os.listdir(d)))", "requests.get(url).text",
                 "zipfile.ZipFile(z).namelist()"]
        for code in changes:
            self.assertTrue(toolsmith.code_changes_things(code), code)
        for code in reads:
            self.assertFalse(toolsmith.code_changes_things(code), code)

    def test_a_check_looks_for_text_not_a_description(self):
        self.assertEqual(toolsmith.literal_expectation("backup_report.txt found"), "backup_report.txt")
        self.assertEqual(toolsmith.literal_expectation("File content found"), "")
        self.assertEqual(toolsmith.literal_expectation("buy milk"), "buy milk")
        flow = toolsmith._normalise_flow(steps_flow(
            act("lookup", city="x"),
            {"kind": "check", "tool": "lookup", "args": {}, "expect": "File content found"}),
            "made", "a test")
        self.assertEqual(len(flow["steps"]), 1)                     # a check that could never pass
        echo = {"kind": "check", "tool": "lookup", "args": {"city": "{{f}}"}, "expect": "{{f}}"}
        self.assertTrue(toolsmith._idle_check(echo, None))         # looks for its own input


class StaysInTheFolderTests(unittest.TestCase):
    def test_a_bare_file_name_goes_in_the_folder_the_request_named(self):
        """It landed on the user's real Desktop."""
        flow = toolsmith._normalise_flow(steps_flow(
            act("create_file", filename="shopping.txt", content="buy milk"),
            slots=["folder"], try_now={"folder": r"C:\\x\\notes"}), "made", "a test")
        self.assertEqual(flow["steps"][0]["args"]["filename"], "{{folder}}\\shopping.txt")
        self.assertEqual(flow["steps"][0]["args"]["content"], "buy milk")      # content untouched

    def test_two_folders_is_not_a_guess(self):
        flow = toolsmith._normalise_flow(steps_flow(
            act("copy_file", source="a.txt", destination="{{to}}"),
            slots=["source_folder", "to"], try_now={"source_folder": r"C:\\a", "to": r"C:\\b"}),
            "made", "a test")
        self.assertEqual(flow["steps"][0]["args"]["source"], "a.txt")

    def test_a_check_for_a_fill_ins_name_is_dropped(self):
        check = {"kind": "check", "tool": "lookup", "args": {}, "expect": "folder_path.zip"}
        self.assertTrue(toolsmith._idle_check(check, None, ["folder_path"]))
        self.assertFalse(toolsmith._idle_check(dict(check, expect="tozip.zip"), None, ["folder_path"]))


class PathFillInTests(unittest.TestCase):
    def test_a_path_fill_in_also_works_as_a_path_in_code(self):
        """'str' object has no attribute 'exists' -- the commonest first-try failure."""
        import macros
        import os
        folder = tempfile.mkdtemp()
        scope = {}
        exec(macros._variables_preamble({"folder": folder, "word": "cat"})  # noqa: S102
             + "out = (folder.exists(), str(folder / 'a'), folder.replace('\\\\', '/'), word)",
             scope)
        exists, joined, replaced, word = scope["out"]
        self.assertTrue(exists)
        self.assertEqual(joined, os.path.join(folder, "a"))
        self.assertNotIn("\\", replaced)            # str.replace, never Path.replace (a rename)
        self.assertEqual(word, "cat")

    def test_a_bare_name_of_the_requested_file_means_that_file(self):
        """copy_file('report.txt') copied the Desktop's report.txt, not the one asked for."""
        flow = {"slots": [{"name": "source_file"}, {"name": "backup_folder"}],
                "try_now": {"source_file": "C:\\work\\report.txt", "backup_folder": "C:\\work\\backups"}}
        step = {"kind": "act", "tool": "copy_file",
                "args": {"source": "report.txt", "destination": "backup_report.txt"}}
        toolsmith._pin_to_folder(step, flow)
        self.assertEqual(step["args"]["source"], "{{source_file}}")
        self.assertEqual(step["args"]["destination"], "{{backup_folder}}\\backup_report.txt")

    def test_a_check_before_the_work_is_moved_after_it(self):
        steps = [{"kind": "check", "tool": "list_directory", "args": {}, "expect": "shopping.txt"},
                 {"kind": "act", "tool": "create_file", "args": {"filename": "x"}}]
        moved = toolsmith._checks_after_the_work(steps)
        self.assertEqual([s["kind"] for s in moved], ["act", "check"])

    def test_code_runs_in_the_folder_the_request_named(self):
        """os.rename(path, 'a.jpg') wrote a.jpg onto the Desktop."""
        import macros
        import os
        folder = tempfile.mkdtemp()
        note = os.path.join(folder, "n.txt")
        open(note, "w").close()
        self.assertEqual(macros._working_folder({"word": "cat", "folder": folder}), folder)
        self.assertEqual(macros._working_folder({"file": note}), folder)
        self.assertEqual(macros._working_folder({"word": "cat"}), "")

    def test_a_rehearsal_reports_what_changed_on_disk(self):
        import os
        report = toolsmith._disk_change({"mess" + os.sep, os.path.join("mess", "e1") + os.sep,
                                         os.path.join("mess", "e2") + os.sep},
                                        {"mess" + os.sep, os.path.join("mess", "e2") + os.sep}, "")
        self.assertIn("removed: e1", report.replace(os.sep, ""))
        self.assertIn("empty folders now", report)                 # e2 is still there, empty

    def test_a_full_path_pasted_after_a_folder_means_the_folder(self):
        import importlib.util
        import os
        spec = importlib.util.spec_from_file_location(
            "files_plugin_under_test", os.path.join(os.path.dirname(__file__), "..",
                                                    "plugins", "files", "plugin.py"))
        files = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(files)
        self.assertEqual(files._unpasted(r"C:\x\backups\C:\x\report.txt"),
                         os.path.join(r"C:\x\backups", "report.txt"))
        self.assertEqual(files._unpasted(r"C:\x\backups\report.txt"), r"C:\x\backups\report.txt")


class CodeStepTests(unittest.TestCase):
    def test_fill_ins_written_into_code_become_variables(self):
        cases = {
            "p = Path('{{folder}}')": "p = Path(folder)",
            "source = {{folder}}": "source = folder",
            'z = f"{{name}}.zip"': 'z = f"{name}.zip"',
            'out = "{{folder}}/Screenshots"': 'out = f"{folder}/Screenshots"',
            "print(b'{{folder}}')": "print(b'{{folder}}')",
            "d = {'a': 1}": "d = {'a': 1}",
        }
        for written, meant in cases.items():
            self.assertEqual(toolsmith.code_without_templates(written), meant)

    def test_code_that_could_not_work_is_caught_before_it_runs(self):
        def problems(code):
            return " ".join(toolsmith.code_problems(code, known={"folder"}))

        self.assertIn("never defined", problems("driver.get('x')\nprint(1)"))
        self.assertIn("drives a browser", problems("import webbrowser\nwebbrowser.open('x')\nprint(1)"))
        self.assertIn("prints nothing", problems("x = 1"))
        self.assertIn("never calls them", problems("def count(p):\n    print(p)"))
        self.assertIn("no fill-in", problems("print('{{desktop_path}}' + '/x')"))
        self.assertIn("not a dict", " ".join(toolsmith.code_problems(
            "print(step1['file_content'])", known={"step1"})))
        self.assertEqual(toolsmith.code_problems(
            "for f in os.listdir(folder):\n    print(f, DESKTOP)", known={"folder"}), [])

    def test_a_function_that_is_never_called_is_called(self):
        code = toolsmith.call_lonely_function(
            "def count(file_path):\n    return 6\n", {"file_path"})
        self.assertIn("_result = count(file_path=file_path)", code)
        self.assertEqual(toolsmith.code_problems(code, known={"file_path"}), [])
        untouched = "def f(x):\n    return x\nprint(f(1))"
        self.assertEqual(toolsmith.call_lonely_function(untouched), untouched)

    def test_making_a_skill_may_take_longer_than_a_request(self):
        from brains import meter
        gauge, token = meter.start(max_seconds=240)
        try:
            gauge.allow_more_time(300)
            self.assertEqual(gauge.max_seconds, 540)
        finally:
            meter.finish(token)

    def test_a_code_step_may_use_earlier_results(self):
        registry.FUNCTIONS.clear()
        registry.FUNCTIONS["lookup"] = lambda city: Outcome("sunny", ok=True)
        flow = toolsmith._normalise_flow(steps_flow(
            act("lookup", city="{{city}}"),
            {"kind": "code", "code": "print(step1.upper(), '{{city}}')"}, slots=["city"]),
            "made", "a test")
        self.assertEqual(toolsmith.validate_flow(flow), [])
        self.assertIn("print(step1.upper(), city)", flow["steps"][1]["code"])


class ValuesFromTheRequestTests(unittest.TestCase):
    def test_a_path_in_the_request_fills_a_folder_slot(self):
        flow = steps_flow(act("x"), slots=["folder_path"], try_now={})
        values = toolsmith._values_for(flow, r"Find the biggest files in D:\Photos\2026.")
        self.assertEqual(values, {"folder_path": r"D:\Photos\2026"})

    def test_what_the_builder_said_comes_first(self):
        flow = steps_flow(act("x"), slots=["city"], try_now={"city": "Mumbai"})
        self.assertEqual(toolsmith._values_for(flow, "weather in Mumbai"), {"city": "Mumbai"})


class ResultOfTests(unittest.TestCase):
    def test_a_numbered_answer_is_kept_whole(self):
        output = ("1. Lists the folder -> Top files:\n1. a.bin (9 MB)\n2. b.bin (3 MB)\n"
                  "Everything worked.")
        self.assertEqual(toolsmith._result_of(output), "Top files:\n1. a.bin (9 MB)\n2. b.bin (3 MB)")


class BuildAndTryTests(unittest.TestCase):
    """A new skill is tried on the request at once, and mended from what happened."""

    def setUp(self):
        registry.FUNCTIONS.clear()
        self.drafts = mock.patch.object(toolsmith, "DRAFTS_DIR", tempfile.mkdtemp())
        self.drafts.start()
        self.prefs = helpers.temp_prefs()
        self.prefs.__enter__()
        self.verdicts = []          # what the auditor would say, in order; empty = answered
        self.judge = mock.patch.object(
            toolsmith, "_answers_request",
            side_effect=lambda d, o: self.verdicts.pop(0) if self.verdicts else (True, ""))
        self.judge.start()
        import brains            # no real model is ever asked from these tests

        def no_model(*a, **k):
            raise brains.ProviderError("no models in tests", kind="not_configured")

        self.no_models = mock.patch.object(brains, "complete", side_effect=no_model)
        self.no_models.start()
        self.calls = []

        def broken_lookup(city: str):
            """Looks up the weather, badly."""
            self.calls.append(("broken", city))
            return Outcome("That page did not load.", ok=False)

        def lookup(city: str):
            """Looks up the weather."""
            self.calls.append(("lookup", city))
            return Outcome(f"{city}: 27 C, humid", ok=True)

        def rename_files(folder: str):
            """Renames files -- changes things, so must never run twice."""
            self.calls.append(("rename", folder))
            return Outcome(f"Renamed 2 files in {folder}.", ok=True)

        registry.FUNCTIONS.update(broken_lookup=broken_lookup, lookup=lookup,
                                  rename_files=rename_files)
        registry.READ_ONLY.update({"broken_lookup", "lookup"})

    def tearDown(self):
        registry.READ_ONLY.difference_update({"broken_lookup", "lookup"})
        self.no_models.stop()
        self.judge.stop()
        self.prefs.__exit__(None, None, None)
        self.drafts.stop()

    def test_a_skill_that_changed_things_is_never_run_twice(self):
        """A second try renamed nothing -- the first had -- and was called a failure.
        For an alarm or a message, a second try would do it twice."""
        self.verdicts = [(False, "it does not say which files")]
        changer = toolsmith.Draft("renamer", "rename my jpegs", flow=steps_flow(
            act("rename_files", folder="C:/pics")))
        revise = mock.Mock(return_value=self.draft("lookup"))
        with mock.patch.object(toolsmith, "generate", return_value=changer), \
                mock.patch.object(toolsmith, "revise", revise):
            _draft, worked, output = toolsmith.build_and_try("rename the jpegs in C:/pics")
        self.assertEqual(self.calls, [("rename", "C:/pics")])          # once
        self.assertFalse(worked)
        self.assertIn("not run again", output)
        revise.assert_not_called()

    def test_a_file_job_is_rehearsed_on_a_copy_then_done_once_for_real(self):
        """Mended as often as it needs on a scratch copy; the real folder is changed once."""
        import os
        real = tempfile.mkdtemp()
        open(os.path.join(real, "a.jpeg"), "w").close()
        written = []

        def create_file(filename: str, content: str = ""):
            """Writes a file."""
            written.append(filename)
            with open(filename, "w") as f:
                f.write(content)
            return Outcome(f"Wrote {filename}.", ok=True)

        registry.FUNCTIONS["create_file"] = create_file
        first = toolsmith.Draft("note", "a note", flow=steps_flow(
            act("create_file", filename="{{folder}}\\note.txt", content="wrong"),
            slots=["folder"], try_now={"folder": real}))
        second = toolsmith.Draft("note", "a note", flow=steps_flow(
            act("create_file", filename="{{folder}}\\note.txt", content="buy milk"),
            slots=["folder"], try_now={"folder": real}))
        self.verdicts = [(False, "it wrote the wrong words"), (True, "")]
        with mock.patch.object(toolsmith, "generate", return_value=first), \
                mock.patch.object(toolsmith, "revise", return_value=second), \
                mock.patch.object(toolsmith, "_values_for",
                                  side_effect=lambda f, d: dict(f.get("try_now") or {})):
            _draft, worked, output = toolsmith.build_and_try(f"write buy milk in {real}")
        self.assertTrue(worked, output)
        on_real = [w for w in written if os.path.dirname(w) == real]
        self.assertEqual(len(written), 3)                 # two rehearsals and the real one
        self.assertEqual(len(on_real), 1)                 # the real folder, once
        with open(os.path.join(real, "note.txt")) as f:
            self.assertEqual(f.read(), "buy milk")        # the mended version, not "wrong"
        self.assertIn("scratch copy", output)

    def test_what_cannot_be_kept_to_a_copy_is_not_rehearsed(self):
        import os
        real = tempfile.mkdtemp()
        values = {"folder": real}
        reaches_out = steps_flow({"kind": "code", "code": "open(DESKTOP + '/x', 'w').write('x')"},
                                 slots=["folder"])
        notifies = steps_flow(act("send_notification", message="hi"), slots=["folder"])
        bare_name = steps_flow(act("create_file", filename="notes.txt", content="x"),
                               slots=["folder"])
        for flow in (reaches_out, notifies, bare_name):
            self.assertIsNone(toolsmith.scratch_copy(flow, values), flow["steps"][0])
        fine = steps_flow({"kind": "code", "code": f"open(r'{real}\\n.txt', 'w').write('x')"},
                          slots=["folder"])
        box = toolsmith.scratch_copy(fine, values)
        try:
            self.assertNotIn(real, box.flow["steps"][0]["code"])          # pointed at the copy
            self.assertTrue(box.values["folder"].startswith(box.root))
        finally:
            box.close()

    def test_reading_only_is_tried_again_after_a_mend(self):
        revise = mock.Mock(return_value=self.draft("lookup"))
        with mock.patch.object(toolsmith, "generate", return_value=self.draft("broken_lookup")), \
                mock.patch.object(toolsmith, "revise", revise):
            _draft, worked, _output = toolsmith.build_and_try("the weather in Mumbai")
        self.assertTrue(worked)
        self.assertEqual([c[0] for c in self.calls], ["broken", "lookup"])

    def test_steps_that_work_but_do_not_answer_are_mended(self):
        """Asked for the weather, a skill found no weather widget -- successfully."""
        self.verdicts = [(False, "it looked for a widget instead of the weather")]
        notes = []

        def revise(draft, feedback, output):
            notes.append(feedback)
            mended = self.draft("lookup")
            mended.flow["steps"][0]["note"] = "reads the weather itself"
            return mended

        with mock.patch.object(toolsmith, "generate", return_value=self.draft("lookup")), \
                mock.patch.object(toolsmith, "revise", side_effect=revise):
            _draft, worked, _output = toolsmith.build_and_try("the weather in Mumbai")
        self.assertTrue(worked)
        self.assertIn("widget", notes[0])

    def test_a_slot_the_request_cannot_fill_is_sent_back(self):
        """The builder made the answer itself (the IP address) a fill-in."""
        asks_for_answer = toolsmith.Draft("ip", "my ip", flow=steps_flow(
            act("lookup", city="{{ip_address}}"), slots=["ip_address"], try_now={}))
        notes = []

        def revise(draft, feedback, output):
            notes.append(feedback)
            return self.draft("lookup")

        with mock.patch.object(toolsmith, "generate", return_value=asks_for_answer), \
                mock.patch.object(toolsmith, "_values_for",
                                  side_effect=lambda f, d: dict(f.get("try_now") or {})), \
                mock.patch.object(toolsmith, "revise", side_effect=revise):
            _draft, worked, _output = toolsmith.build_and_try("tell me my ip")
        self.assertTrue(worked)
        self.assertIn("only for something the user says", notes[0])

    def draft(self, tool, fmt="steps"):
        return toolsmith.Draft("weather", "the weather in a city", fmt=fmt,
                               flow=steps_flow(act(tool, city="{{city}}"), slots=["city"],
                                               try_now={"city": "Mumbai"}),
                               code="def weather():\n    '''x'''\n" if fmt == "code" else "")

    def test_a_failing_skill_is_mended_and_tried_again(self):
        mended = []

        def revise(draft, feedback, output):
            mended.append(output)
            return self.draft("lookup")

        with mock.patch.object(toolsmith, "generate", return_value=self.draft("broken_lookup")), \
                mock.patch.object(toolsmith, "revise", side_effect=revise):
            draft, worked, output = toolsmith.build_and_try("the weather in Mumbai")
        self.assertTrue(worked)
        self.assertEqual(self.calls, [("broken", "Mumbai"), ("lookup", "Mumbai")])
        self.assertIn("did not load", mended[0])
        self.assertEqual(toolsmith._result_of(output), "Mumbai: 27 C, humid")

    def test_mending_stops_after_a_few_rounds(self):
        with mock.patch.object(toolsmith, "generate", return_value=self.draft("broken_lookup")), \
                mock.patch.object(toolsmith, "revise",
                                  side_effect=lambda d, f, o: self.draft("broken_lookup")) as revise:
            revise.side_effect = lambda d, f, o: toolsmith.Draft(
                "weather", "x", flow=steps_flow(act("broken_lookup", city="{{city}}", n=len(self.calls)),
                                                slots=["city"]))
            _draft, worked, _output = toolsmith.build_and_try("the weather in Mumbai")
        self.assertFalse(worked)
        self.assertEqual(revise.call_count, toolsmith.MAX_MENDS)

    def test_python_skills_never_run_before_approval(self):
        with mock.patch.object(toolsmith, "generate", return_value=self.draft("lookup", "code")):
            _draft, worked, why = toolsmith.build_and_try("the weather in Mumbai")
        self.assertIsNone(worked)
        self.assertIn("never runs before it is approved", why)
        self.assertEqual(self.calls, [])

    def test_trying_can_be_switched_off(self):
        import prefs
        prefs.set("teach.try_new_skills", False, save_now=False)
        with mock.patch.object(toolsmith, "generate", return_value=self.draft("lookup")):
            _draft, worked, why = toolsmith.build_and_try("the weather in Mumbai")
        self.assertIsNone(worked)
        self.assertEqual(self.calls, [])

    def test_create_tool_answers_with_what_the_skill_found(self):
        import cloud
        with mock.patch.object(toolsmith, "generate", return_value=self.draft("lookup")), \
                mock.patch.object(cloud, "available", return_value=True):
            reply = toolsmith.create_tool("the weather in Mumbai")
        self.assertTrue(reply.ok)
        self.assertIn("Mumbai: 27 C, humid", str(reply))
        self.assertIn("Teach", str(reply))


class PlanTests(unittest.TestCase):
    def test_asking_what_skills_exist_is_not_a_step_of_the_job(self):
        """A task planned "check if a timer tool exists" as its step and stopped there."""
        import tasks
        registry.FUNCTIONS.clear()
        registry.FUNCTIONS["list_tools"] = lambda about="": "Nothing matches."
        step = tasks.Step(1, "check for a timer skill", tool="list_tools", args={"about": "timer"})
        problems = tasks.TaskEngine._check([step], {}, goal="set an alarm for 4 pm")
        self.assertTrue(any("manages the assistant" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
