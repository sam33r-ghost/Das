"""
Teaching by recording: is each click recorded as the control it was on, and does
a recorded job replay -- after the window has moved?

A test window (testbench/apps/pad.py) runs in its own process, always on top,
for a few seconds per case. Recording is judged without touching the mouse:
each control's point is handed to the recorder exactly as a click would be.

Replaying drives the real mouse and keyboard, so it runs only with --live, and
should be run when nobody is using the PC: a keystroke meant for the test
window goes wherever the focus is.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

TITLE = "Recorder: clicks recorded as the right control; with --live, recorded jobs replayed"
MODEL = False
REPEAT = 3                   # replays depend on timing; each is run three times
NEEDS = ("registry",)

PAD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "apps", "pad.py")
# What a click on each control should be recorded as: (control type, name) -- or
# None where there is no name to find it by, and the step must say so (fragile).
EXPECTED = {
    "New list": ("ButtonControl", "New list"),
    "List name": ("EditControl", "List name"),
    "How often": ("ComboBoxControl", "How often"),
    "Shared": ("CheckBoxControl", "Shared"),
    "Save": ("ButtonControl", "Save"),
    "star": None,
}


class Pad:
    def __init__(self, x, y):
        folder = tempfile.mkdtemp(prefix="das-pad-")
        self.state_path = os.path.join(folder, "state.json")
        self.controls_path = os.path.join(folder, "controls.json")
        python = sys.executable.replace("python.exe", "pythonw.exe") \
            if sys.executable.endswith("python.exe") else sys.executable
        self.process = subprocess.Popen([python, PAD, self.state_path, self.controls_path,
                                         str(x), str(y)])
        deadline = time.time() + 15
        while not os.path.exists(self.controls_path) and time.time() < deadline:
            time.sleep(0.1)
        time.sleep(0.3)
        with open(self.controls_path, encoding="utf-8") as f:
            self.controls = json.load(f)

    def state(self):
        with open(self.state_path, encoding="utf-8") as f:
            return json.load(f)

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(5)
        except Exception:
            self.process.kill()


_OURS_ENDED = [0.0]          # when the last replay of ours stopped moving the mouse


def _someone_else_active():
    """Real input since our own replay finished, or recently if there was none."""
    since_input = _idle_seconds()
    since_ours = time.time() - _OURS_ENDED[0]
    return since_input < IDLE_NEEDED and since_input < since_ours - 0.5


def _idle_seconds():
    """How long since the last real mouse or key input on this PC."""
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


# Replays take the mouse and keyboard: never while someone is using the PC.
IDLE_NEEDED = 20


def _record(recorder, pad, sequence):
    """Raw recorded steps for clicks (and typing) on the pad, as the recorder makes them."""
    steps = []
    for index, item in enumerate(sequence, 1):
        if callable(item):
            # As a real click goes: the look-up starts on the press, then
            # whatever the click closes (a dropdown's list) is gone.
            x, y = item()
            early = recorder.resolve_early(x, y)
            early["done"].wait(2)
            getattr(item, "after", lambda: None)()
            steps.append(recorder._to_step({"type": "click", "point": (x, y), "at": time.time(),
                                            "button": "left", "shot": None, "early": early},
                                           index))
            continue
        if item.startswith("type:"):
            steps.append(recorder._to_step({"type": "typed", "text": item[5:],
                                            "at": time.time()}, index))
            continue
        if item.startswith("key:"):
            steps.append(recorder._to_step({"type": "key", "key": item[4:],
                                            "at": time.time()}, index))
            continue
        x, y = pad.controls[item]
        steps.append(recorder._to_step({"type": "click", "point": (x, y), "at": time.time(),
                                        "button": "left", "shot": None}, index))
    return [s for s in steps if s]


def cases(bench):
    bench.registry
    import inputrecorder

    def recorded_as_itself():
        pad = Pad(240, 180)
        transcript, wrong = [], []
        try:
            recorder = inputrecorder.InputRecorder()
            for index, (key, expected) in enumerate(EXPECTED.items(), 1):
                step = _record(recorder, pad, [key])[0]
                descriptor = step.get("descriptor") or {}
                got = (descriptor.get("type"), descriptor.get("name")) if descriptor else None
                transcript.append(f"{key}: {step['tool']} {got or ''}"
                                  + (" (fragile: found by position)" if step.get("fragile") else ""))
                if expected is None:
                    if not step.get("fragile"):
                        wrong.append(f"{key} should be marked fragile")
                elif got != expected:
                    wrong.append(f"{key} recorded as {got}")
        finally:
            pad.close()
        return (not wrong, "; ".join(wrong) or f"{len(EXPECTED)} controls recorded right",
                transcript)

    def dropdown_item(pad, name):
        """Where a dropdown's item is once it is open -- opened without the mouse."""
        def point():
            import uiautomation as auto
            window = auto.WindowControl(searchDepth=1, Name="Das Test Pad")
            combo = window.ComboBoxControl(Name="How often")
            combo.GetExpandCollapsePattern().Expand()
            time.sleep(0.4)
            item = auto.ListItemControl(searchDepth=4, Name=name)
            if not item.Exists(2, 0.1):
                raise RuntimeError(f"the open dropdown has no '{name}'")
            rect = item.BoundingRectangle
            point.combo = combo
            return (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
        point.after = lambda: point.combo.GetExpandCollapsePattern().Collapse()
        return point

    def replayed(where, sequence=None, expected=None, label=""):
        sequence = sequence or ["New list", "List name", "type:Groceries", "Shared", "star", "Save"]
        expected = expected or ({"name": "Groceries", "often": "Daily", "shared": True}, True)

        def check():
            if not bench.live:
                return None, "needs --live (drives the real mouse and keyboard)", []
            if _someone_else_active():
                return None, (f"someone is using the PC (input in the last {IDLE_NEEDED}s); "
                              f"a replay would take their mouse"), []
            import macros
            recorder = inputrecorder.InputRecorder()
            # Recorded with the window in one place...
            pad = Pad(240, 180)
            try:
                raw = _record(recorder, pad, [dropdown_item(pad, x[5:]) if x.startswith("pick:")
                                              else x for x in sequence])
            finally:
                pad.close()
            macro = macros.build("pad test", raw)
            transcript = [f"recorded {len(raw)} steps; the skill has {len(macro['steps'])}"]
            # ...replayed with it somewhere else.
            pad = Pad(*where)
            try:
                values = {s["name"]: s.get("default", "") for s in macro.get("slots", [])}
                try:
                    results, _filled = macros.run_flow(macro, values)
                finally:
                    _OURS_ENDED[0] = time.time()
                transcript += [r.line() for r in results]
                time.sleep(0.5)
                state = pad.state()
                saved = state.get("saved")
            finally:
                pad.close()
            transcript.append(f"the pad saved: {saved}; star clicked: {state.get('starred')}")
            right = saved == expected[0] and bool(state.get("starred")) == expected[1]
            return right, (f"replayed right with the window at {where}" if right
                           else f"saved {saved}"), transcript
        return check

    def calculator():
        if not bench.live:
            return None, "needs --live (drives the real mouse and keyboard)", []
        if _someone_else_active():
            return None, "someone is using the PC; a replay would take their mouse", []
        if _calculators():
            return None, "Calculator is already open -- it is the user's, so not used", []
        import uiautomation as auto
        import macros
        subprocess.Popen(["calc.exe"])
        transcript = []
        try:
            window = auto.WindowControl(searchDepth=1, Name="Calculator")
            if not window.Exists(10, 0.2):
                return False, "Calculator did not open", []
            time.sleep(1.0)

            def button(name):
                def point():
                    found = window.ButtonControl(Name=name)
                    if not found.Exists(3, 0.1):
                        raise RuntimeError(f"no '{name}' button")
                    rect = found.BoundingRectangle
                    return (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
                return point

            recorder = inputrecorder.InputRecorder()
            raw = _record(recorder, None, [button(n) for n in ("Clear", "Seven", "Plus", "Two",
                                                               "Equals")])
            macro = macros.build("calculator test", raw)
            transcript.append(f"recorded: {[s.get('note') for s in macro['steps']]}")
            window.SetFocus()
            try:
                results, _filled = macros.run_flow(macro, {})
            finally:
                _OURS_ENDED[0] = time.time()
            transcript += [r.line() for r in results]
            time.sleep(0.5)
            shown = window.TextControl(AutomationId="CalculatorResults").Name
            transcript.append(f"Calculator shows: {shown}")
            right = shown.strip().endswith(" 9")
            return right, f"Calculator shows '{shown}'", transcript
        finally:
            for pid in _calculators():
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)

    return [
        ("each click is recorded as the control it was on", recorded_as_itself),
        ("a dropdown choice replays (its list is a separate window)",
         replayed((240, 180), ["New list", "How often", "pick:Weekly", "Save"],
                  ({"name": "", "often": "Weekly", "shared": False}, False))),
        ("typing then Enter replays",
         replayed((500, 300), ["List name", "type:Trip", "key:enter"],
                  ({"name": "Trip", "often": "Daily", "shared": False}, False))),
        ("a recorded job in a real app (Calculator: 7 + 2) replays", calculator),
        ("a recorded job replays, window in the same place", replayed((240, 180))),
        ("a recorded job replays, window moved", replayed((700, 380))),
        ("a recorded job replays, window moved far", replayed((60, 520))),
    ]


def _calculators():
    """Process ids of running Calculators."""
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CalculatorApp.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    return [int(line.split('","')[1]) for line in out.splitlines() if line.startswith('"Calculator')]
