"""
Tests for the keyboard and mouse plugin. Nothing here presses a key, moves the
mouse or touches the clipboard: the input library, the focus check and the
clipboard are replaced for the length of each check, and what is tested is
what the plugin decides -- which key a name means, what is refused, and that
your clipboard is given back after typing.
"""
import types

import plugin as subject


class _FakeInput:
    """Records what would have been pressed or clicked, and does none of it."""

    KEYBOARD_KEYS = ["enter", "esc", "tab", "space", "f5", "ctrl", "shift", "alt", "s", "v",
                     "win", "backspace", "up", "down"]

    def __init__(self):
        self.done = []

    def press(self, key):
        self.done.append(("press", key))

    def hotkey(self, *keys):
        self.done.append(("hotkey",) + keys)

    def click(self, x, y, clicks=1, interval=0.0, button="left"):
        self.done.append(("click", x, y, clicks, button))

    def size(self):
        return 1920, 1080

    def scroll(self, amount):
        self.done.append(("scroll", amount))


def _with_fakes(body, ready=None, clipboard="what you had copied"):
    """Runs body(fake, writes) with every real input path replaced."""
    fake, writes = _FakeInput(), []
    saved = {name: getattr(subject, name) for name in
             ("_pyautogui", "_ready_to_type", "_read_clipboard", "_write_clipboard", "time")}
    subject._pyautogui = lambda: fake
    subject._ready_to_type = lambda: ready
    subject._read_clipboard = lambda: clipboard
    subject._write_clipboard = lambda text: writes.append(text) or True
    subject.time = types.SimpleNamespace(sleep=lambda seconds: None)
    try:
        return body(fake, writes)
    finally:
        for name, value in saved.items():
            setattr(subject, name, value)


def _key_names_are_understood():
    def body(fake, _writes):
        results = [subject.press_key("Return"), subject.press_hotkey("Control + S"),
                   subject.press_key("notakey"), subject.press_hotkey("ctrl+nope")]
        if fake.done != [("press", "enter"), ("hotkey", "ctrl", "s")]:
            return "fail", f"pressed {fake.done}"
        if [getattr(r, "ok", None) for r in results] != [True, True, False, False]:
            return "fail", f"unknown keys were not refused: {[str(r) for r in results]}"
        return "pass", "'Return' is enter, 'Control + S' is ctrl+s, made-up keys are refused"
    return _with_fakes(body)


def _clicks_off_the_screen_are_refused():
    def body(fake, _writes):
        refused = subject.click_at(-5, 10)
        done = subject.double_click_at(100, 200)
        if getattr(refused, "ok", None) is not False:
            return "fail", f"a click off the screen was not refused: {refused!r}"
        if fake.done != [("click", 100, 200, 2, "left")] or not done.ok:
            return "fail", f"clicked {fake.done}"
        return True
    return _with_fakes(body)


def _typing_gives_your_clipboard_back():
    def body(fake, writes):
        result = subject.type_text_into_active_window("hello")
        if not getattr(result, "ok", False):
            return "fail", f"typing failed: {result!r}"
        if writes != ["hello", "what you had copied"]:
            return "fail", f"the clipboard went through {writes}"
        if fake.done != [("hotkey", "ctrl", "v")]:
            return "fail", f"pressed {fake.done}"
        return "pass", "it pastes, then puts back what you had copied"
    return _with_fakes(body)


def _nothing_is_typed_where_it_must_not_be():
    def body(fake, writes):
        results = [subject.type_text_into_active_window("loser"), subject.press_key("enter"),
                   subject.press_hotkey("ctrl+s")]
        if any(getattr(r, "ok", None) is not False for r in results):
            return "fail", f"something was allowed: {[str(r) for r in results]}"
        if fake.done or writes:
            return "fail", f"it still acted: {fake.done} {writes}"
        return "pass", "a refused window gets no keystrokes and no paste"
    return _with_fakes(body, ready="Refused: that window is the assistant's own source code.")


def _the_editor_with_das_code_is_refused():
    """The real check, with only the window in front made up."""
    import windowfocus
    guard = subject._app.guard
    saved = (windowfocus.ensure_external_focus, guard.check_typing_target)
    windowfocus.ensure_external_focus = lambda *a, **k: None
    real_check = saved[1]
    guard.check_typing_target = lambda title=None: real_check("assistant.py - Das - PyCharm")
    try:
        problem = subject._ready_to_type()
    finally:
        windowfocus.ensure_external_focus, guard.check_typing_target = saved
    if not problem:
        return "fail", "keystrokes would have gone into an editor showing assistant.py"
    return "pass", "an editor showing Das's source gets no keystrokes"


CHECKS = [
    ("input: key names are understood", _key_names_are_understood),
    ("input: clicks off the screen are refused", _clicks_off_the_screen_are_refused),
    ("input: typing gives the clipboard back", _typing_gives_your_clipboard_back),
    ("input: refused windows get nothing", _nothing_is_typed_where_it_must_not_be),
    ("input: Das's own source is protected", _the_editor_with_das_code_is_refused),
]
