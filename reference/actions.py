import os
import sys
import re
import time
import shutil
import tempfile
import textwrap
import ctypes
import subprocess
import threading
import webbrowser
import urllib.parse

import requests
from bs4 import BeautifulSoup
import pyautogui
from tkinter import Tk

import controls
import guard
from vision import (
    capture_screen_base64, capture_screen_to_file,
    build_screen_context, extract_screen_text, ocr_status,
)

from browser import (
    browser_open, browser_close,
    browser_go_to, browser_go_back, browser_go_forward, browser_refresh,
    browser_search_youtube, browser_search_google, browser_type_in_search_box,
    browser_get_page_text, browser_map_dom,
    browser_click_id, browser_type_id,
    browser_type_active, browser_press_key, browser_scroll,
    browser_list_clickable_items, browser_click_item_by_index,
    browser_restart_with_debugging, browser_list_tabs, browser_switch_tab,
    browser_status,
)

# Optional Graceful Imports
try:
    import psutil
except ImportError:
    psutil = None

try:
    import pygetwindow as gw
except ImportError:
    gw = None

try:
    from plyer import notification as plyer_notification
except ImportError:
    plyer_notification = None

try:
    from send2trash import send2trash
except ImportError:
    send2trash = None

try:
    import uiautomation as auto
except ImportError:
    auto = None

PROTECTED_PROCESSES = {
    "system", "system idle process", "csrss.exe", "wininit.exe",
    "winlogon.exe", "services.exe", "lsass.exe", "smss.exe",
    "explorer.exe", "dwm.exe", "svchost.exe", "registry"
}

# Resolved by controls.py by ASKING WINDOWS where these folders are, not by
# gluing the username onto "C:\\Users\\...". When OneDrive is backing up the
# Desktop, the guessed path does not exist, and every file command quietly
# operates on a folder the user cannot see.
SAFE_BASE_DIRS = list(getattr(controls, "USER_FOLDERS", None) or [
    os.path.join(os.path.expanduser("~"), "Desktop"),
    os.path.join(os.path.expanduser("~"), "Downloads"),
    os.path.join(os.path.expanduser("~"), "Documents"),
])


# ==========================================
# CLIPBOARD & TYPING
# ==========================================
def send_to_clipboard(text: str):
    try:
        root = Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
    except Exception:
        subprocess.run(['powershell', '-Command', f'Set-Clipboard "{text}"'], check=True)


def get_clipboard() -> str:
    """Returns whatever text is currently on the Windows clipboard."""
    try:
        root = Tk()
        root.withdraw()
        value = root.clipboard_get()
        root.destroy()
        return value
    except Exception as e:
        return f"Could not read clipboard: {str(e)}"


def type_text_into_active_window(text: str) -> str:
    """Types text into whichever window currently has focus, by pasting it."""
    # Whichever window has focus is not always the one that was meant. A macro
    # replayed while an editor sits in front will type into the editor, and if
    # that editor is showing our own source, it corrupts it -- which is exactly
    # how assistant.py was broken on 27 August.
    refusal = guard.check_typing_target()
    if refusal:
        return refusal
    try:
        send_to_clipboard(text)
        time.sleep(0.1)
        pyautogui.hotkey('ctrl', 'v')
        return "Text injected into active window."
    except Exception as e:
        return f"Failed to type text: {str(e)}"


# ==========================================
# MOUSE & KEYBOARD
# ==========================================
def click_at(x: int, y: int) -> str:
    """Clicks the mouse at exact screen coordinates. Use only when no element-based tool applies."""
    try:
        pyautogui.click(x, y)
        return f"Clicked at ({x}, {y})."
    except Exception as e:
        return f"Click failed: {str(e)}"


def double_click_at(x: int, y: int) -> str:
    """Double-clicks at exact screen coordinates, e.g. to open a file in Explorer."""
    try:
        pyautogui.doubleClick(x, y)
        return f"Double-clicked at ({x}, {y})."
    except Exception as e:
        return f"Double-click failed: {str(e)}"


def right_click_at(x: int, y: int) -> str:
    """Right-clicks at exact screen coordinates to open a context menu."""
    try:
        pyautogui.rightClick(x, y)
        return f"Right-clicked at ({x}, {y})."
    except Exception as e:
        return f"Right-click failed: {str(e)}"


def move_mouse_to(x: int, y: int) -> str:
    """Moves the mouse pointer to screen coordinates without clicking."""
    try:
        pyautogui.moveTo(x, y, duration=0.2)
        return f"Mouse moved to ({x}, {y})."
    except Exception as e:
        return f"Mouse move failed: {str(e)}"


def drag_mouse(start_x: int, start_y: int, end_x: int, end_y: int) -> str:
    """Drags the mouse from one screen position to another with the left button held."""
    try:
        pyautogui.moveTo(start_x, start_y, duration=0.2)
        pyautogui.dragTo(end_x, end_y, duration=0.4, button='left')
        return f"Dragged from ({start_x}, {start_y}) to ({end_x}, {end_y})."
    except Exception as e:
        return f"Drag failed: {str(e)}"


def get_mouse_position() -> str:
    """Returns the mouse pointer's current screen coordinates."""
    try:
        pos = pyautogui.position()
        return f"Mouse is at ({pos.x}, {pos.y})."
    except Exception as e:
        return f"Failed to get mouse position: {str(e)}"


def _keyboard_is_safe() -> str:
    """
    Shared by the raw keyboard tools.

    A single keystroke is enough to corrupt a source file -- press_key('a')
    into an editor inserts a character exactly like typing a paragraph does,
    and a macro replaying Enter into the wrong window is the cheap version of
    the same accident. See guard.check_typing_target.
    """
    return guard.check_typing_target()


def press_key(key: str) -> str:
    """Presses a single keyboard key, e.g. 'enter', 'esc', 'tab', 'f5'."""
    refusal = _keyboard_is_safe()
    if refusal:
        return refusal
    try:
        pyautogui.press(key.lower())
        return f"Pressed '{key}'."
    except Exception as e:
        return f"Key press failed: {str(e)}"


def press_hotkey(keys: str) -> str:
    """Presses a keyboard combination, e.g. 'ctrl+s' or 'alt+tab'."""
    refusal = _keyboard_is_safe()
    if refusal:
        return refusal
    try:
        parts = [k.strip() for k in keys.replace('+', ' ').split() if k.strip()]
        if not parts:
            return "No keys provided."
        pyautogui.hotkey(*parts)
        return f"Pressed hotkey: {' + '.join(parts)}."
    except Exception as e:
        return f"Hotkey failed: {str(e)}"


def scroll_screen(amount: int) -> str:
    """Scrolls the focused window; positive scrolls up, negative scrolls down."""
    try:
        pyautogui.scroll(amount)
        return f"Scrolled {'up' if amount > 0 else 'down'}."
    except Exception as e:
        return f"Scroll failed: {str(e)}"


# ==========================================
# APP & WINDOW CONTROL
# ==========================================
def smart_open(target: str) -> str:
    """Launches an application or opens a file by name. Use desktop_open_app instead when you intend to control the app afterwards."""
    app_lower = target.lower().strip()
    direct_mappings = {
        "brave": "brave.exe",
        "chrome": "chrome.exe",
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "explorer": "explorer.exe",
        "cmd": "cmd.exe",
        "task manager": "taskmgr.exe",
        "settings": "ms-settings:",
        "spotify": "spotify.exe",
        "apple music": "AppleMusic.exe",
    }

    if app_lower in direct_mappings:
        try:
            os.startfile(direct_mappings[app_lower])
            return f"Directly launched {target} system process."
        except Exception:
            pass

    try:
        pyautogui.FAILSAFE = False
        for key in ['win', 'ctrl', 'alt', 'shift']:
            pyautogui.keyUp(key)

        send_to_clipboard(target)
        time.sleep(0.1)
        pyautogui.press('win')
        time.sleep(0.4)
        pyautogui.hotkey('ctrl', 'v')
        time.sleep(0.5)
        pyautogui.press('enter')
        return f"Opened '{target}' via Windows Search Index."
    except Exception as e:
        return f"Failed to launch app: {str(e)}"


def split_screen_setup(app_left: str, app_right: str) -> str:
    """Opens two applications side by side, each filling half the screen."""
    try:
        smart_open(app_left)
        time.sleep(2.0)
        pyautogui.hotkey('win', 'left')
        time.sleep(0.3)
        pyautogui.press('esc')

        smart_open(app_right)
        time.sleep(2.0)
        pyautogui.hotkey('win', 'right')
        time.sleep(0.3)
        pyautogui.press('esc')

        return f"Arranged {app_left} (Left) and {app_right} (Right) 50/50."
    except Exception as e:
        return f"Layout failure: {str(e)}"


def minimize_all_windows() -> str:
    """Minimises every window to show the desktop."""
    try:
        pyautogui.hotkey('win', 'd')
        return "All windows minimized."
    except Exception as e:
        return f"Failed: {str(e)}"


def close_active_window() -> str:
    """Closes the window that currently has focus."""
    try:
        pyautogui.hotkey('alt', 'f4')
        return "Sent close command to active window."
    except Exception as e:
        return f"Failed: {str(e)}"


def list_open_windows() -> str:
    """Lists the titles of all open windows."""
    if gw is None:
        return "pygetwindow is not installed."
    try:
        titles = [w.title for w in gw.getAllWindows() if w.title.strip()]
        return "Open windows: " + " | ".join(titles) if titles else "No visible windows."
    except Exception as e:
        return f"Failed: {str(e)}"


def switch_to_window(title_keyword: str) -> str:
    """Brings a window to the front by a keyword in its title."""
    if gw is None:
        return "pygetwindow is not installed."
    try:
        matches = [w for w in gw.getAllWindows() if title_keyword.lower() in w.title.lower() and w.title.strip()]
        if not matches:
            return f"No open window matching '{title_keyword}'."
        win = matches[0]
        win.restore()
        win.activate()
        return f"Switched focus to '{win.title}'."
    except Exception as e:
        return f"Failed: {str(e)}"


def close_app(app_name: str) -> str:
    """Closes an application by name, ending its process."""
    if psutil is None:
        return "psutil is not installed."
    try:
        target = app_name.lower().strip()
        target_variants = [target, target + ".exe"] if not target.endswith(".exe") else [target]
        killed = []
        for proc in psutil.process_iter(['name']):
            name = (proc.info['name'] or "").lower()
            if name in PROTECTED_PROCESSES:
                continue
            if any(v in name for v in target_variants):
                proc.terminate()
                killed.append(name)
        return f"Closed process(es): {', '.join(set(killed))}." if killed else f"No process matching '{app_name}'."
    except Exception as e:
        return f"Failed: {str(e)}"


# ==========================================
# FILE SYSTEM
# ==========================================
def _resolve_path(path: str) -> str:
    expanded = os.path.expanduser(path)
    if os.path.isabs(expanded) or os.path.dirname(expanded):
        return expanded
    for base in SAFE_BASE_DIRS:
        candidate = os.path.join(base, expanded)
        if os.path.exists(candidate):
            return candidate
    return os.path.join(SAFE_BASE_DIRS[0], expanded)


def _resolve_dest_path(path: str) -> str:
    """Resolves a DESTINATION path for create_folder/move_file/copy_file.

    Bug this fixes: the old code did `os.path.expanduser(destination)` for
    destinations, which for a relative name (e.g. "Images" or "Sorted\\PDFs")
    resolves against the process's current working directory - NOT the
    Desktop that list_directory/_resolve_path use. So "organize my desktop"
    would create folders and move files into whatever folder the assistant
    happened to be launched from, while the model (and user) kept looking on
    the Desktop and seeing nothing happen.

    Now: absolute paths are used as-is; relative paths are placed under the
    same default base as list_directory (the Desktop), so newly created
    category folders land right next to the files being sorted.
    """
    expanded = os.path.expanduser(path)
    if os.path.isabs(expanded):
        return expanded
    return os.path.join(SAFE_BASE_DIRS[0], expanded)


def get_user_folders() -> str:
    """Returns the real paths of the user's Desktop, Downloads and Documents
    folders, and their Windows username. Call this if a file path is unclear or
    a file operation cannot find something, rather than guessing at C:\\Users."""
    lines = [f"Windows user: {getattr(controls, 'USER_NAME', '?')}",
             f"Home: {getattr(controls, 'USER_HOME', '?')}"]
    for label in ("DESKTOP_DIR", "DOWNLOADS_DIR", "DOCUMENTS_DIR"):
        value = getattr(controls, label, None)
        if value:
            exists = "" if os.path.isdir(value) else "  (does not exist)"
            lines.append(f"{label.replace('_DIR', '').title()}: {value}{exists}")
    return "\n".join(lines)


def list_directory(path: str = None) -> str:
    """Lists file and folder names in a directory. Call this FIRST before
    organizing, moving, or searching files, so you know what actually exists
    and can pass real filenames to move_file/create_folder. Defaults to Desktop."""
    try:
        target = os.path.expanduser(path) if path else SAFE_BASE_DIRS[0]
        entries = os.listdir(target)
        return f"Contents of {target}: " + ", ".join(entries[:100]) if entries else f"'{target}' is empty."
    except Exception as e:
        return f"Failed: {str(e)}"


def create_file(filename: str, content: str = "") -> str:
    """Creates a new text file with the given content, on the Desktop unless a full path is given."""
    try:
        path = _resolve_path(filename)
        refusal = guard.check(path, action="create or overwrite")
        if refusal:
            return refusal
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Created file: {path}"
    except Exception as e:
        return f"Failed: {str(e)}"


def read_file(filename: str) -> str:
    """Reads and returns the contents of a text file."""
    try:
        path = _resolve_path(filename)
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(5000)
        return content if content else "(File is empty)"
    except Exception as e:
        return f"Failed: {str(e)}"


def append_to_file(filename: str, content: str) -> str:
    """Adds text to the end of an existing text file."""
    try:
        path = _resolve_path(filename)
        refusal = guard.check(path, action="append to")
        if refusal:
            return refusal
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)
        return f"Appended content to {path}"
    except Exception as e:
        return f"Failed: {str(e)}"


def delete_file(filename: str) -> str:
    """Sends a file to the Recycle Bin."""
    try:
        path = _resolve_path(filename)
        refusal = guard.check(path, action="delete")
        if refusal:
            return refusal
        if not os.path.exists(path):
            return f"'{path}' does not exist."
        if send2trash:
            send2trash(path)
            return f"Moved '{path}' to Recycle Bin."
        os.remove(path)
        return f"Deleted '{path}'."
    except Exception as e:
        return f"Failed: {str(e)}"


def move_file(source: str, destination: str) -> str:
    """Moves a file from source to destination. To organize a folder: call
    list_directory to see the files, create_folder for each category, then
    call move_file once per file into the matching folder."""
    try:
        src = _resolve_path(source)
        dst = _resolve_dest_path(destination)
        # Both ends matter: moving a source file AWAY deletes it just as surely
        # as unlink does, and moving anything ONTO one overwrites it.
        refusal = guard.check_all(src, dst, action="move")
        if refusal:
            return refusal
        if not os.path.exists(src):
            return f"'{src}' does not exist - call list_directory first to get real filenames."
        # If dst is (or looks like) a directory, make sure it exists so
        # shutil.move drops the file inside it instead of erroring out.
        dst_as_dir = dst if os.path.isdir(dst) or not os.path.splitext(dst)[1] else os.path.dirname(dst)
        if dst_as_dir and dst_as_dir == dst:
            os.makedirs(dst, exist_ok=True)
        shutil.move(src, dst)
        return f"Moved '{src}' to '{dst}'."
    except Exception as e:
        return f"Failed: {str(e)}"


def copy_file(source: str, destination: str) -> str:
    """Copies a file to another location, leaving the original in place."""
    try:
        src = _resolve_path(source)
        dst = _resolve_dest_path(destination)
        refusal = guard.check(dst, action="copy over")
        if refusal:
            return refusal
        if not os.path.exists(src):
            return f"'{src}' does not exist - call list_directory first to get real filenames."
        if os.path.isdir(dst):
            os.makedirs(dst, exist_ok=True)
        else:
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
        shutil.copy2(src, dst)
        return f"Copied '{src}' to '{dst}'."
    except Exception as e:
        return f"Failed: {str(e)}"


def create_folder(path: str) -> str:
    """Creates a new folder at the given path (relative names go under Desktop,
    matching where list_directory looks by default).
    Use this before moving files into a new category folder while organizing."""
    try:
        target = _resolve_dest_path(path)
        refusal = guard.check(target, action="create a folder at")
        if refusal:
            return refusal
        os.makedirs(target, exist_ok=True)
        return f"Created folder: {target}"
    except Exception as e:
        return f"Failed: {str(e)}"


def search_files(keyword: str, search_path: str = None) -> str:
    """Searches Desktop/Downloads/Documents (or a given path) for filenames
    containing keyword. Returns full matching paths."""
    try:
        roots = [os.path.expanduser(search_path)] if search_path else SAFE_BASE_DIRS
        matches = []
        for root_dir in roots:
            for dirpath, _, filenames in os.walk(root_dir):
                for fname in filenames:
                    if keyword.lower() in fname.lower():
                        matches.append(os.path.join(dirpath, fname))
                    if len(matches) >= 25:
                        break
                if len(matches) >= 25:
                    break
        return "Matches: " + " | ".join(matches) if matches else f"No files matching '{keyword}'."
    except Exception as e:
        return f"Search failed: {str(e)}"


# ==========================================
# AD-HOC SCRIPTING (fixes "it just refuses to do it" for tasks with
# no dedicated tool - the model previously had no way to actually run
# a script/command even when it wanted to)
# ==========================================
def run_shell_command(command: str, timeout: int = 30) -> str:
    """Runs one command line via cmd.exe and returns its combined
    stdout/stderr. Use this for a single OS/CLI command that has no
    dedicated tool (e.g. checking a version, running a quick utility)."""
    refusal = guard.scan_command(command)
    if refusal:
        return refusal
    try:
        result = subprocess.run(
            ["cmd.exe", "/c", command],
            capture_output=True, text=True, timeout=timeout
        )
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if not output:
            output = "(command finished with no output)"
        return f"[exit {result.returncode}] {output[:4000]}"
    except subprocess.TimeoutExpired:
        return f"Command timed out after {timeout}s."
    except Exception as e:
        return f"Failed to run command: {str(e)}"


# The preamble every generated script gets. Two jobs:
#   * make print() survive non-ASCII filenames. On Windows the default console
#     encoding is cp1252, so one accented or emoji filename raises
#     UnicodeEncodeError and the whole script dies partway through -- after it
#     has already moved half the files.
#   * hand the script the REAL user folders. A model writing
#     os.path.expanduser("~/Desktop") is wrong whenever OneDrive is backing the
#     Desktop up, and the script then works on a folder nobody can see.
_SCRIPT_PREAMBLE = """# -*- coding: utf-8 -*-
import sys, os, io, shutil, glob, re, json, math, time, pathlib
from pathlib import Path
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HOME = r"{home}"
DESKTOP = r"{desktop}"
DOWNLOADS = r"{downloads}"
DOCUMENTS = r"{documents}"
# ---- your code below ----
"""


def _normalise_code(code) -> str:
    """
    Takes whatever the model actually sent and turns it into runnable source.

    Small models are inconsistent about this: sometimes a list of lines,
    sometimes wrapped in a markdown fence, sometimes with the newlines still
    escaped as literal backslash-n because the JSON was built by hand. All of
    those used to arrive as a syntax error or an empty file.
    """
    if isinstance(code, (list, tuple)):
        code = "\n".join(str(line) for line in code)
    code = str(code or "")

    fence = re.match(r'^\s*```[a-zA-Z]*\s*\n(.*?)```\s*$', code, re.DOTALL)
    if fence:
        code = fence.group(1)
    code = code.replace("```python", "").replace("```py", "").replace("```", "")

    # One long line whose only line breaks are the two characters \ and n.
    if "\n" not in code and "\\n" in code:
        code = code.replace("\\n", "\n").replace("\\t", "\t")

    return textwrap.dedent(code).strip() + "\n"


def run_python_script(code: str, timeout: int = None, working_dir: str = None) -> str:
    """Writes Python code to a file and runs it, returning everything it
    printed plus any error. This is the best tool for jobs that touch many
    files at once -- sorting or organising a folder, bulk renaming, finding
    duplicates, summarising a spreadsheet, any loop or calculation. Prefer one
    script over many individual tool calls. The script already has os, shutil,
    glob, re, json, pathlib imported, and the variables HOME, DESKTOP,
    DOWNLOADS and DOCUMENTS set to the user's real folders. Always print() what
    you did so the result can be reported back."""
    if timeout is None:
        timeout = int(getattr(controls, "PYTHON_SCRIPT_TIMEOUT", 120))

    body = _normalise_code(code)

    # Checked against the NORMALISED source, not the raw argument. The model
    # sends code fenced, escaped and occasionally as a list of lines, so
    # scanning what arrived would be scanning a different string from the one
    # that actually runs.
    refusal = guard.scan_code(body)
    if refusal:
        return refusal

    if not body.strip():
        return ("No code was received. Send the script as the 'code' argument, "
                "as a single string with real newlines.")

    # Check the syntax before running. The model's scripts are frequently one
    # unclosed brace away from valid -- the failure that produced the "here is
    # the script, now run it yourself" reply had an unterminated dict literal.
    # A precise "'{' was never closed at line 2" is something it can fix in one
    # go; a raw traceback from a file it never saw is not.
    try:
        compile(body, "script.py", "exec")
    except SyntaxError as e:
        pointer = ""
        if e.text:
            pointer = f"\n    {e.text.rstrip()}"
            if e.offset:
                pointer += "\n    " + " " * max(0, e.offset - 1) + "^"
        return (f"The script has a syntax error and was not run: {e.msg} "
                f"(line {e.lineno}).{pointer}\nFix that line and send the whole "
                "script again.")

    preamble = _SCRIPT_PREAMBLE.format(
        home=getattr(controls, "USER_HOME", os.path.expanduser("~")),
        desktop=getattr(controls, "DESKTOP_DIR", ""),
        downloads=getattr(controls, "DOWNLOADS_DIR", ""),
        documents=getattr(controls, "DOCUMENTS_DIR", ""),
    )
    offset = preamble.count("\n")

    # Kept on disk rather than deleted, so a failing script can be inspected.
    path = os.path.join(tempfile.gettempdir(), "boss_last_script.py")
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(preamble + body)
    except Exception as e:
        return f"Could not write the script: {e}"

    cwd = working_dir or getattr(controls, "SCRIPT_WORKING_DIR", None) \
        or getattr(controls, "DESKTOP_DIR", None) or os.path.expanduser("~")
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    try:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, cwd=cwd, env=env,
        )
    except subprocess.TimeoutExpired:
        return (f"The script was still running after {timeout}s and was stopped. "
                "Make it do less work, or print progress as it goes.")
    except Exception as e:
        return f"Failed to run the script: {e}"

    stdout = (result.stdout or "").strip()
    stderr = (result.stderr or "").strip()

    if result.returncode == 0:
        if not stdout:
            return ("The script ran successfully but printed nothing, so I cannot tell "
                    "the user what changed. Add print() statements and run it again.")
        return _clip(stdout)

    # Report line numbers against the code the model wrote, not the file we
    # built, otherwise every traceback points at a line it never saw.
    if offset:
        stderr = re.sub(
            r'(File "[^"]*boss_last_script\.py", line )(\d+)',
            lambda m: f'{m.group(1)}{max(1, int(m.group(2)) - offset)}',
            stderr,
        )
    detail = "\n".join(part for part in (stdout, stderr) if part)
    return (f"The script failed (exit {result.returncode}). Read the error, fix the "
            f"code and run it again:\n{_clip(detail)}")


def _clip(text: str) -> str:
    limit = int(getattr(controls, "PYTHON_SCRIPT_MAX_OUTPUT", 6000))
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [{len(text) - limit} more characters]"


# ==========================================
# SYSTEM & MEDIA
# ==========================================
def lock_screen() -> str:
    """Locks the computer, requiring the user to sign in again."""
    try:
        ctypes.windll.user32.LockWorkStation()
        return "Screen locked."
    except Exception as e:
        return f"Failed: {str(e)}"


def sleep_system() -> str:
    """Puts the computer to sleep."""
    try:
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=True)
        return "System going to sleep."
    except Exception as e:
        return f"Failed: {str(e)}"


def shutdown_system(confirm: bool = False, delay_seconds: int = 30) -> str:
    """Shuts the computer down. Requires confirm=True; always ask the user first."""
    if not confirm:
        return "Shutdown NOT executed. Ask user to explicitly confirm first."
    try:
        subprocess.run(["shutdown", "/s", "/t", str(delay_seconds)], check=True)
        return f"Shutdown scheduled in {delay_seconds} seconds."
    except Exception as e:
        return f"Failed: {str(e)}"


def restart_system(confirm: bool = False, delay_seconds: int = 30) -> str:
    """Restarts the computer. Requires confirm=True; always ask the user first."""
    if not confirm:
        return "Restart NOT executed. Ask user to explicitly confirm first."
    try:
        subprocess.run(["shutdown", "/r", "/t", str(delay_seconds)], check=True)
        return f"Restart scheduled in {delay_seconds} seconds."
    except Exception as e:
        return f"Failed: {str(e)}"


def cancel_shutdown() -> str:
    """Cancels a shutdown or restart that was scheduled but has not happened yet."""
    try:
        subprocess.run(["shutdown", "/a"], check=True)
        return "Shutdown cancelled."
    except Exception as e:
        return f"No pending shutdown: {str(e)}"


def _tap(key: str, times: int) -> None:
    """
    Presses a media key repeatedly, without pyautogui's courtesy pause.

    pyautogui sleeps PAUSE (0.1s by default) after every single call, so five
    volume steps spent half a second asleep and none of it doing anything. That
    pause exists to give ordinary applications time to keep up with synthetic
    input; the system volume is handled by the shell and needs no such help.
    """
    previous = getattr(pyautogui, "PAUSE", 0.1)
    try:
        pyautogui.PAUSE = 0
        for _ in range(max(1, times)):
            pyautogui.press(key)
    finally:
        pyautogui.PAUSE = previous


def volume_up(steps: int = 5) -> str:
    """Raises the system volume."""
    try:
        _tap('volumeup', steps)
        return "Volume increased."
    except Exception as e:
        return f"Failed: {str(e)}"


def volume_down(steps: int = 5) -> str:
    """Lowers the system volume."""
    try:
        _tap('volumedown', steps)
        return "Volume decreased."
    except Exception as e:
        return f"Failed: {str(e)}"


def toggle_mute() -> str:
    """Mutes or unmutes the system audio."""
    try:
        pyautogui.press('volumemute')
        return "Toggled mute."
    except Exception as e:
        return f"Failed: {str(e)}"


# Transport control goes through the system media session first, and only
# falls back to the keyboard.
#
# The media keys are a broadcast: they go to whichever player Windows last
# decided was in charge, which is not always the one you mean and is affected
# by focus. The session API names the player, reports whether it is playing or
# paused, and acts on that exact session. The keypress stays as the fallback
# because a few players never register a session and answer only the keyboard.
_MEDIA_KEYS = {"play_pause": "playpause", "next": "nexttrack",
               "previous": "prevtrack", "stop": "stop"}


def _transport(action: str, said: str) -> str:
    try:
        import windows
        if windows.media(action):
            return said
    except Exception:
        pass                     # fall through to the key

    key = _MEDIA_KEYS.get(action)
    if key is None:
        return f"Failed: no way to {action}."
    try:
        pyautogui.press(key)
        return f"{said} (by media key -- no app reported a media session)"
    except Exception as e:
        return f"Failed: {str(e)}"


def media_play_pause() -> str:
    """Plays or pauses whatever media is currently playing, in whichever app is
    playing it, without needing that app to be in front."""
    return _transport("play_pause", "Toggled media play/pause.")


def media_next_track() -> str:
    """Skips to the next track in whichever app is playing."""
    return _transport("next", "Skipped to next track.")


def media_previous_track() -> str:
    """Goes back to the previous track in whichever app is playing."""
    return _transport("previous", "Previous track.")


def list_running_processes(limit: int = 15) -> str:
    """Lists the running processes using the most memory."""
    if psutil is None:
        return "psutil not installed."
    try:
        procs = []
        for p in psutil.process_iter(['name', 'memory_percent']):
            try:
                procs.append((p.info['name'], p.info['memory_percent'] or 0))
            except Exception:
                continue
        procs.sort(key=lambda x: x[1], reverse=True)
        return "Top processes: " + ", ".join(f"{name} ({mem:.1f}%)" for name, mem in procs[:limit])
    except Exception as e:
        return f"Failed: {str(e)}"


def kill_process(name: str) -> str:
    """Force-closes a process by name. Refuses to touch critical Windows processes."""
    return close_app(name)


def _prime_cpu_reading():
    """First cpu_percent(interval=None) call always reads 0.0; spend that here."""
    try:
        if psutil is not None:
            psutil.cpu_percent(interval=None)
    except Exception:
        pass


_prime_cpu_reading()


def get_system_status() -> str:
    """Reports CPU, memory, disk and battery usage."""
    if psutil is None:
        return "psutil not installed."
    try:
        # interval=None returns the load since the last call instead of
        # blocking to sample a fresh window. Blocking for 0.3s made this the
        # slowest cheap tool in the app, for a number that does not need to be
        # that precise. _prime_cpu_reading() below gives the first call
        # something to compare against.
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory()
        disk = psutil.disk_usage(os.path.expanduser("~"))
        battery = psutil.sensors_battery()
        bat = f"{battery.percent}%" if battery else "N/A"
        return f"CPU: {cpu}% | RAM: {mem.percent}% | Disk: {disk.percent}% | Battery: {bat}"
    except Exception as e:
        return f"Failed: {str(e)}"


def send_notification(title: str, message: str) -> str:
    """Shows a Windows desktop notification with a title and message."""
    try:
        if plyer_notification:
            plyer_notification.notify(title=title, message=message, timeout=6)
            return f"Notification sent: {title}"
        return "Plyer notification library missing."
    except Exception as e:
        return f"Failed: {str(e)}"


def set_timer_reminder(seconds: int, message: str) -> str:
    """Sets a timer that shows a notification after a number of seconds."""
    try:
        def fire():
            send_notification("Reminder", message)
        timer = threading.Timer(seconds, fire)
        timer.daemon = True
        timer.start()
        return f"Reminder set for {seconds}s: '{message}'"
    except Exception as e:
        return f"Failed: {str(e)}"


def scrape_web_answer(query: str) -> str:
    """Looks up a quick factual answer on the web without opening a browser window."""
    try:
        url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}"
        headers = {'User-Agent': 'Mozilla/5.0'}
        resp = requests.get(url, headers=headers, timeout=5)
        soup = BeautifulSoup(resp.text, 'html.parser')
        snippets = [s.text.strip() for s in soup.find_all('a', class_='result__snippet')[:3]]
        return "Web Results: " + " | ".join(snippets) if snippets else "No snippets found."
    except Exception as e:
        return f"Error: {str(e)}"


def open_url(url: str) -> str:
    """Opens a URL in the user's default browser. Use browser_open instead when you need to interact with the page."""
    try:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        return f"Opened {url}"
    except Exception as e:
        return f"Failed: {str(e)}"


def get_weather(city: str) -> str:
    """Returns the current weather for a city."""
    try:
        resp = requests.get(f"https://wttr.in/{urllib.parse.quote(city)}?format=3", timeout=5)
        return resp.text.strip()
    except Exception as e:
        return f"Failed: {str(e)}"


def download_file(url: str, filename: str) -> str:
    """Downloads a file from a URL into the Downloads folder."""
    try:
        path = os.path.join(getattr(controls, "DOWNLOADS_DIR", None)
                            or os.path.join(os.path.expanduser('~'), 'Downloads'), filename)
        refusal = guard.check(path, action="download over")
        if refusal:
            return refusal
        with requests.get(url, stream=True, timeout=15) as r:
            r.raise_for_status()
            with open(path, 'wb') as f:
                for chunk in r.iter_content(16384):
                    f.write(chunk)
        return f"Saved to {path}"
    except Exception as e:
        return f"Failed: {str(e)}"


# ==========================================
# LOCAL DESKTOP APP AUTOMATION
# ==========================================
# The implementation lives in desktop.py now. It grew a two-tier strategy
# (accessibility tree first, OCR of the actual pixels second) plus per-thread
# COM initialisation and a pruned, time-bounded tree walk, which is far too
# much machinery to keep wedged in the middle of this file.
from tasks import run_task, app_search, web_search
from desktop import (
    desktop_list_windows, desktop_focus_window, desktop_open_app,
    desktop_map_active_window, desktop_click_item_by_index,
    desktop_type_item_by_index, desktop_find_and_click,
    desktop_scroll, desktop_read_window,
)


# ==========================================
# SCREEN ANALYSIS
# ==========================================
def get_screen_analysis(question: str = None) -> str:
    """
    Takes a screenshot of the screen and returns what is on it: a visual
    description from the local vision model PLUS every piece of text read off
    the screen by OCR. Use this to answer questions about what the user is
    looking at, to read error messages, code, articles or chat windows, and to
    check the result of an action.
    """
    try:
        context = build_screen_context(question)
        return context["text"]
    except Exception as e:
        return f"Error reading screen: {str(e)}"


def read_screen_text() -> str:
    """
    Returns only the text currently visible on screen, read by OCR, in reading
    order. Faster than get_screen_analysis when the visual layout does not
    matter and you just need to read what is written.
    """
    try:
        text = extract_screen_text()
        if not text:
            return f"No text found on screen. {ocr_status()}"
        return f"Text currently on screen:\n---\n{text}\n---"
    except Exception as e:
        return f"Error reading screen text: {str(e)}"
