"""
Stopping, and replaying what was recorded.

A replay once kept clicking after its window was closed, and a recording once
ended with a click on Das's own Stop button that the replay then pressed. These
tests pin the fixes: one switch stops every runner, Das never records or
replays clicks on itself, and a click inside a big control lands where it was
recorded, not in the control's middle.
"""
import threading
import time
import unittest

from tests import helpers

registry = helpers.install_fake_registry()

import agent  # noqa: E402
import inputrecorder  # noqa: E402
import macros  # noqa: E402
import pluginapi  # noqa: E402
import stopper  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def flow(*steps):
    return {"version": 2, "name": "test_flow", "description": "a test", "slots": [],
            "steps": list(steps)}


def act(tool):
    return {"kind": "act", "tool": tool, "args": {}, "wait_after": 0}


class StopSwitchTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS.clear()

    def test_a_stopped_switch_wakes_a_sleep_at_once(self):
        with stopper.work():
            threading.Timer(0.05, stopper.request, args=("test",)).start()
            began = time.time()
            slept_through = stopper.sleep(5)
        self.assertFalse(slept_through)
        self.assertLess(time.time() - began, 2)

    def test_nested_work_keeps_the_stop_and_the_next_request_resets_it(self):
        with stopper.work():
            stopper.request("test")
            with stopper.work():
                self.assertTrue(stopper.requested(), "nested work must not clear a stop")
        with stopper.work():
            self.assertFalse(stopper.requested(), "a new request starts unstopped")

    def test_no_skill_starts_once_stopped(self):
        ran = []

        def press_button():
            """Presses a button."""
            ran.append(True)
            return Outcome("pressed", ok=True)

        with stopper.work():
            stopper.request("test")
            outcome = agent.call_tool("press_button", press_button, {})
        self.assertEqual(ran, [])
        self.assertIn("stopped", str(outcome).lower())

    def test_a_replay_stops_between_steps(self):
        ran = []

        def first():
            """First step."""
            ran.append("first")
            stopper.request("test")
            return Outcome("done", ok=True)

        def second():
            """Second step."""
            ran.append("second")
            return Outcome("done", ok=True)

        registry.FUNCTIONS.update(first=first, second=second)
        macros.run_flow(flow(act("first"), act("second")))
        self.assertEqual(ran, ["first"])


class ReplayingRecordingsTests(unittest.TestCase):
    def test_clicks_on_das_itself_are_recognised(self):
        self.assertTrue(macros.is_das_itself({"window": "Das Assistant - Recording"}))
        self.assertTrue(macros.is_das_itself(
            {"window": "x", "automation_id": "QApplication.RecordingBar.QFrame.Button"}))
        self.assertFalse(macros.is_das_itself({"window": "Clock", "automation_id": "AlarmButton"}))

    def test_a_qt_class_path_is_not_an_identity(self):
        """Every Qt button's id is 'QApplication.QWidget.QPushButton': it finds no one button."""
        self.assertFalse(inputrecorder.identifying_id("QApplication.QWidget.QPushButton"))
        self.assertTrue(inputrecorder.identifying_id("SaveButton"))
        self.assertTrue(inputrecorder.identifying_id("num7Button"))
        self.assertFalse(inputrecorder.identifying_id(""))

    def test_a_click_is_recorded_as_what_was_under_it_when_pressed(self):
        """A dropdown's list closes on release: the press-time look-up is the one kept."""
        recorder = inputrecorder.InputRecorder()
        early = {"point": (10, 10), "done": threading.Event(),
                 "descriptor": {"type": "ListItemControl", "name": "Weekly",
                                "automation_id": "", "window": "Pad"}}
        early["done"].set()
        recorder._resolve = lambda x, y: {"type": "CheckBoxControl", "name": "Shared",
                                          "automation_id": "", "window": "Pad"}
        step = recorder._to_step({"type": "click", "point": (11, 10), "at": 0, "button": "left",
                                  "shot": None, "early": early}, 1)
        self.assertEqual(step["descriptor"]["name"], "Weekly")
        dragged = recorder._to_step({"type": "click", "point": (200, 10), "at": 0,
                                     "button": "left", "shot": None, "early": early}, 2)
        self.assertEqual(dragged["descriptor"]["name"], "Shared")      # released elsewhere

    def test_another_qt_app_is_not_das(self):
        """Every Qt app's ids start 'QApplication.': OBS's clicks were dropped as Das's."""
        self.assertFalse(macros.is_das_itself(
            {"window": "OBS 30", "automation_id": "QApplication.QWidget.QPushButton"}))
        self.assertTrue(macros.is_das_itself(
            {"window": "", "automation_id": "QApplication.MainWindow.ChatPage.Composer.QTextEdit"}))

    def test_a_click_inside_a_big_control_keeps_its_spot(self):
        picker = (100, 100, 300, 400)              # 200 x 300 px, like the hour picker
        self.assertEqual(inputrecorder.point_within(picker, (150, 160)), (0.25, 0.2))
        self.assertIsNone(inputrecorder.point_within(picker, (200, 250)), "middle: no spot")
        self.assertIsNone(inputrecorder.point_within((0, 0, 80, 30), (5, 5)), "small control")

    def test_the_spot_is_found_again_wherever_the_control_is_now(self):
        registry.shared = lambda plugin, key, default=None: [
            {"rect": (500, 0, 700, 300)}] if key == "last_elements" else default
        try:
            self.assertEqual(macros._spot_in({"point_in": (0.25, 0.2)}, 1), (550, 60))
            self.assertIsNone(macros._spot_in({}, 1))
        finally:
            del registry.shared

    def test_names_that_carry_the_time_still_match(self):
        self.assertEqual(macros._name_skeleton("Clock 02:40\n19-12-2026"),
                         macros._name_skeleton("Clock 16:05 20-12-2026"))
        self.assertEqual(inputrecorder.clean_name("\u200eAdd an\nalarm"), "Add an alarm")


class CallingAnotherSkillTests(unittest.TestCase):
    def test_a_skill_with_a_name_argument_can_be_called_by_name(self):
        """app_search called open_app(name=...), and call(name, **kw) took it twice."""
        received = {}

        def open_app(name: str):
            """Opens an app."""
            received["name"] = name
            return Outcome("opened", ok=True)

        import ast
        import inspect
        import os
        parameters = list(inspect.signature(pluginapi.PluginAPI.call).parameters.values())
        self.assertEqual(parameters[1].kind, inspect.Parameter.POSITIONAL_ONLY)
        # The real registry (the tests run against a fake one), read from its source.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for path, name in (("registry.py", "call"),):
            with open(os.path.join(root, path), encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name]
            self.assertTrue(found and found[0].args.posonlyargs, f"{path}: {name}")
        registry.FUNCTIONS["open_app"] = open_app
        registry.call("open_app", name="Clock")
        self.assertEqual(received, {"name": "Clock"})


if __name__ == "__main__":
    unittest.main()
