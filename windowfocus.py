"""
================================================================
WINDOW FOCUS - keystrokes go to your window, not to Das's
================================================================
You type "type hello into notepad" into Das, and at that moment the window in
front is Das. A tool that presses keys or pastes text into "the active window"
would put the text straight back into Das's own message box.

So the window you were using before Das took focus is remembered, and every
tool that sends keystrokes asks for it back first. Ownership is decided by
process id rather than by window title: a title can say anything, the process
that owns a window cannot.
"""
import os
import time
import ctypes
import ctypes.wintypes
import threading

_last_external = None
_lock = threading.Lock()
_OUR_PID = os.getpid()

try:
    _user32 = ctypes.windll.user32
except Exception:          # not Windows
    _user32 = None


def _pid_of(hwnd):
    if _user32 is None or not hwnd:
        return None
    pid = ctypes.wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def foreground():
    return _user32.GetForegroundWindow() if _user32 is not None else None


def is_ours(hwnd=None) -> bool:
    hwnd = hwnd if hwnd is not None else foreground()
    return bool(hwnd) and _pid_of(hwnd) == _OUR_PID


def title_of(hwnd) -> str:
    if _user32 is None or not hwnd:
        return ""
    length = _user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value or ""


def note_foreground():
    """Called on a timer by the UI: remembers the last window that is not ours."""
    global _last_external
    hwnd = foreground()
    if hwnd and not is_ours(hwnd) and title_of(hwnd).strip():
        with _lock:
            _last_external = hwnd


def last_external():
    with _lock:
        return _last_external


def ensure_external_focus(settle: float = 0.25) -> str:
    """
    Puts the user's own window back in front if one of ours is there now.

    Returns None when keystrokes can go ahead, or a sentence explaining why the
    target window could not be brought back.
    """
    if _user32 is None or not is_ours():
        return None
    target = last_external()
    if not target or not _user32.IsWindow(target):
        return ("Das's own window is in front and there is no other window to send the "
                "keys to. Click the window you mean, then ask again.")
    try:
        if _user32.IsIconic(target):
            _user32.ShowWindow(target, 9)          # SW_RESTORE
        _user32.SetForegroundWindow(target)
        time.sleep(settle)
    except Exception as e:
        return f"Could not bring your window back to the front: {e}"
    if is_ours():
        return ("Windows would not let me switch away from Das's window. Click the window "
                "you mean, then ask again.")
    return None
