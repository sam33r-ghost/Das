"""
================================================================
KEYBOARD & MOUSE - the lowest level there is, used last
================================================================
Everything here acts on whatever window is in front, by position or by
keystroke. That is exactly what makes it fragile -- a window that moved, a
dialog that opened, focus that went somewhere else -- so every higher-level
skill (open the app by name, click the control by name, type into the field by
number) should be preferred, and is, in the playbooks.

It still has to exist. Recordings of your own clicks and typing replay through
these functions, and some apps expose nothing but pixels.

Two protections apply to every keystroke:

  DAS'S OWN WINDOW.  You asked Das to type something, so Das is in front.
  The window you were using before is put back first (windowfocus), or the
  text would land in Das's own message box.

  YOUR SOURCE CODE.  A replay that types into an editor showing assistant.py
  corrupts it -- that has happened. guard.check_typing_target refuses.
"""
import time

_app = None


def _pyautogui():
    import pyautogui
    pyautogui.PAUSE = 0.02
    return pyautogui


def _ready_to_type():
    """None when keystrokes may go to the window in front, else why not."""
    try:
        import windowfocus
        problem = windowfocus.ensure_external_focus()
        if problem:
            return problem
    except Exception:
        pass
    return _app.guard.check_typing_target()


# ================================================================
# THE CLIPBOARD
# ================================================================
def _read_clipboard():
    import win32clipboard
    for _attempt in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
                return None
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05)          # another program has it open; it is brief
    return None


def _write_clipboard(text):
    import win32clipboard
    for _attempt in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, str(text))
                return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05)
    return False


def get_clipboard() -> str:
    """Returns the text currently on the Windows clipboard."""
    value = _read_clipboard()
    if value is None:
        return _app.fail("There is no text on the clipboard.")
    return _app.ok(value if len(value) <= 4000 else value[:4000] + "\n... [truncated]")


def set_clipboard(text: str) -> str:
    """Puts text on the Windows clipboard, ready to paste anywhere."""
    if _write_clipboard(text):
        return _app.ok(f"Copied {len(str(text))} characters to the clipboard.")
    return _app.fail("Windows would not let me use the clipboard just now.")


# ================================================================
# TYPING AND KEYS
# ================================================================
def type_text_into_active_window(text: str) -> str:
    """Types text into whichever window is in front, by pasting it -- works for any
    language and any length. Use the desktop or browser typing skills instead when you
    know which field you mean; this one only knows about the window in front."""
    problem = _ready_to_type()
    if problem:
        return _app.fail(problem)
    previous = _read_clipboard()
    if not _write_clipboard(text):
        return _app.fail("Windows would not let me use the clipboard to type that.")
    try:
        time.sleep(0.05)
        _pyautogui().hotkey("ctrl", "v")
        time.sleep(0.15)
    except Exception as e:
        return _app.fail(f"Could not type: {e}")
    finally:
        # Your clipboard is yours. Whatever was on it goes back.
        if previous is not None:
            time.sleep(0.1)
            _write_clipboard(previous)
    return _app.ok(f"Typed {len(str(text))} characters into the window in front.")


def press_key(key: str) -> str:
    """Presses one key in the window in front: 'enter', 'esc', 'tab', 'space', 'f5',
    'up', 'down', 'backspace', and so on."""
    problem = _ready_to_type()
    if problem:
        return _app.fail(problem)
    name = str(key or "").strip().lower()
    name = {"return": "enter", "escape": "esc", "spacebar": "space"}.get(name, name)
    pyautogui = _pyautogui()
    if name not in pyautogui.KEYBOARD_KEYS:
        return _app.fail(f"'{key}' is not a key I know. Try enter, esc, tab, space or f5.")
    try:
        pyautogui.press(name)
    except Exception as e:
        return _app.fail(f"Could not press {key}: {e}")
    return _app.ok(f"Pressed {name}.")


def press_hotkey(keys: str) -> str:
    """Presses a key combination in the window in front, written like 'ctrl+s',
    'alt+tab' or 'ctrl+shift+esc'."""
    problem = _ready_to_type()
    if problem:
        return _app.fail(problem)
    parts = [p.strip().lower() for p in str(keys or "").replace(" ", "+").split("+") if p.strip()]
    parts = [{"control": "ctrl", "windows": "win", "cmd": "win", "return": "enter",
              "escape": "esc"}.get(p, p) for p in parts]
    if not parts:
        return _app.fail("No keys were given.")
    pyautogui = _pyautogui()
    unknown = [p for p in parts if p not in pyautogui.KEYBOARD_KEYS]
    if unknown:
        return _app.fail(f"I do not know the key(s) {', '.join(unknown)}.")
    try:
        pyautogui.hotkey(*parts)
    except Exception as e:
        return _app.fail(f"Could not press {keys}: {e}")
    return _app.ok(f"Pressed {' + '.join(parts)}.")


# ================================================================
# THE MOUSE
# ================================================================
def _click(x, y, clicks=1, button="left"):
    try:
        x, y = int(x), int(y)
    except (TypeError, ValueError):
        return _app.fail("The position has to be two whole numbers.")
    pyautogui = _pyautogui()
    width, height = pyautogui.size()
    if not (0 <= x < width and 0 <= y < height):
        return _app.fail(f"({x}, {y}) is off the screen, which is {width}x{height}.")
    try:
        pyautogui.click(x, y, clicks=clicks, interval=0.08, button=button)
    except Exception as e:
        return _app.fail(f"The click failed: {e}")
    what = {1: "Clicked", 2: "Double-clicked"}.get(clicks, "Clicked")
    if button == "right":
        what = "Right-clicked"
    return _app.ok(f"{what} at ({x}, {y}).")


def click_at(x: int, y: int) -> str:
    """Clicks at exact screen coordinates. A last resort: prefer clicking a control by
    its name or number, which still works after a window moves."""
    return _click(x, y)


def double_click_at(x: int, y: int) -> str:
    """Double-clicks at exact screen coordinates, e.g. to open a file in Explorer."""
    return _click(x, y, clicks=2)


def right_click_at(x: int, y: int) -> str:
    """Right-clicks at exact screen coordinates to open a context menu."""
    return _click(x, y, button="right")


def scroll_screen(amount: int = -3) -> str:
    """Scrolls the window under the mouse: positive scrolls up, negative scrolls down."""
    try:
        clicks = int(amount)
    except (TypeError, ValueError):
        return _app.fail("Scroll by a whole number, positive for up or negative for down.")
    try:
        _pyautogui().scroll(clicks * 120)
    except Exception as e:
        return _app.fail(f"Could not scroll: {e}")
    return _app.ok(f"Scrolled {'up' if clicks > 0 else 'down'} {abs(clicks)}.")


def get_mouse_position() -> str:
    """Says where the mouse pointer is, in screen coordinates."""
    try:
        position = _pyautogui().position()
    except Exception as e:
        return _app.fail(f"Could not read the mouse position: {e}")
    return _app.ok(f"The mouse is at ({position.x}, {position.y}).")


# ================================================================
def register(app):
    global _app
    _app = app

    for func in (type_text_into_active_window, press_key, press_hotkey, click_at,
                 double_click_at, right_click_at, scroll_screen, set_clipboard):
        app.add_function(func, changes_screen=True)
    app.add_function(get_clipboard, read_only=True)
    app.add_function(get_mouse_position, read_only=True)

    app.add_playbook(
        "keyboard shortcuts and typing",
        ["press", "shortcut", "hotkey", "type", "paste", "copy", "clipboard"],
        "1. press_hotkey for a combination ('ctrl+s'), press_key for one key.\n"
        "2. type_text_into_active_window types into whatever is in front -- only when no "
        "skill can type into the named field (desktop_type_item_by_index).\n"
        "3. click_at is a last resort: coordinates break when windows move.")

    app.log("ready -- keystrokes go to your window, never into Das's own")
