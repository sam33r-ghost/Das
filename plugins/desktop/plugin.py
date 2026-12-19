"""
================================================================
DESKTOP - automating native Windows applications
================================================================
Ported rather than rewritten. The two-tier strategy below is the whole value
of this module, and it was arrived at by watching the single-tier version fail.

WHY THE OBVIOUS VERSION DOES NOT WORK

The first implementation used UI Automation, walked the tree, and clicked
things. It worked on a couple of Win32 apps and nothing else, for four
separate reasons:

  * It mapped the WRONG WINDOW. GetForegroundControl() returns whatever has
    focus, and while the user is typing a command that is the assistant's own
    chat window -- so it listed its own text box and reported that Spotify had
    nothing to click.
  * COM was never initialised on the calling thread. Every command runs in a
    fresh QThread and UI Automation is a COM API, so those calls were
    undefined behaviour.
  * It walked the whole tree unpruned. Reading a property off a UI element is
    a cross-process call and a real application has tens of thousands of them,
    so the tool looked hung and the agent gave up.
  * Above all, it assumed every app HAS an accessibility tree. Electron and
    CEF apps -- Spotify, Discord, Slack -- build one only when they detect a
    screen reader, and games, installers and custom-drawn UIs never do. For
    those, UI Automation returns an empty window however well you walk it.

TWO TIERS, AND THE SECOND IS WHAT MAKES IT GENERAL

    Tier 1  UI Automation, pruned and bounded by BOTH a wall-clock budget and
            a node count. Exact, fast, clicks through real accessibility
            patterns.
    Tier 2  OCR. When a window exposes nothing useful the screen is read
            directly, and every visible label becomes a clickable target at
            real coordinates.

Both produce the same numbered list, so the model learns one workflow:
    desktop_map_active_window -> desktop_click_item_by_index / _type_item_by_index

WHAT THE LISTING IS SHARED FOR

Every mapping publishes its elements through app.share("last_elements", ...).
A recorded macro replaying "click item 3" has to know WHICH CONTROL that was:
the numbering comes from a fresh scan every time, so the index alone means
nothing tomorrow. macros.py reads the descriptor back through
registry.shared() and re-finds the control by name and automation id.

Only plain data is shared. A live COM pointer belongs to the thread that
created it and blows up when touched from the next command's thread, which is
the same lesson as the second bullet above.
"""
import os
import time
import ctypes
import contextlib
import subprocess

import pyautogui

_app = None


def _setting(name, default=None):
    """Plugin settings first, then the user's global configuration, then the default."""
    if _app is not None:
        value = _app.config.get(name)
        if value is not None:
            return value
        return getattr(_app.settings, name, default)
    return default


def _ocr_region(left, top, right, bottom, **kwargs):
    """
    OCR for tier two, reached through the plugin API rather than imported.

    Screen reading is core, so this is always present -- but going through the
    API means a machine whose OCR engine will not load degrades to "this window
    exposes nothing readable" rather than raising ImportError halfway through
    a mapping.
    """
    return _app.vision.extract_text_items_in_region(left, top, right, bottom, **kwargs)

try:
    import uiautomation as auto
except ImportError:
    auto = None

try:
    import psutil
except ImportError:
    psutil = None


# The list the model most recently saw. Plain data only -- never live COM
# pointers, which belong to the thread that created them and blow up when
# touched from the next command's thread.
_last_elements = []
_last_window_title = None
_last_source = None


def _paste(text):
    """
    Pastes text into the focused control, putting your clipboard back after.

    This used to import send_to_clipboard from actions.py, which stopped
    existing when the capabilities became plugins -- so every app whose field
    has no accessibility value pattern failed to be typed into at all.
    """
    import win32clipboard

    def read():
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            return None
        return None

    def write(value):
        for _attempt in range(5):
            try:
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, str(value))
                    return True
                finally:
                    win32clipboard.CloseClipboard()
            except Exception:
                time.sleep(0.05)
        return False

    previous = read()
    if not write(text):
        raise RuntimeError("Windows would not let me use the clipboard")
    time.sleep(0.08)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.15)
    if previous is not None:
        write(previous)


# ================================================================
# ENVIRONMENT
# ================================================================
def _ensure_dpi_aware():
    """
    Screen coordinates only line up with captured pixels when the process is
    DPI aware. Qt normally sets this for us; calling it twice is harmless and
    calling it never means every click on a scaled display is offset.
    """
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


_ensure_dpi_aware()


@contextlib.contextmanager
def _uia():
    """
    Initialises COM for the current thread for the duration of the block.
    Without this, every uiautomation call made from one of the assistant's
    per-command worker threads is undefined behaviour.
    """
    if auto is None:
        yield False
        return
    initializer = None
    try:
        initializer = auto.UIAutomationInitializerInThread()
        initializer.__enter__()
    except Exception:
        initializer = None
    try:
        try:
            auto.SetGlobalSearchTimeout(float(_setting("DESKTOP_SEARCH_TIMEOUT", 1)))
        except Exception:
            pass
        yield True
    finally:
        if initializer is not None:
            try:
                initializer.__exit__(None, None, None)
            except Exception:
                pass


def _unavailable() -> str:
    return ("uiautomation is not installed, so I cannot inspect desktop apps. "
            "Run: pip install uiautomation")


# ================================================================
# WINDOW RESOLUTION
# ================================================================
def _is_ignored(title: str) -> bool:
    if not title or not title.strip():
        return True
    lowered = title.lower()
    for keyword in _setting("DESKTOP_IGNORED_WINDOW_KEYWORDS", []):
        if keyword.lower() in lowered:
            return True
    return False


def _top_level_windows():
    """Top-level windows in roughly z-order, newest/frontmost first."""
    windows = []
    try:
        root = auto.GetRootControl()
        child = root.GetFirstChildControl()
        while child:
            try:
                name = (child.Name or "").strip()
                rect = child.BoundingRectangle
                if name and rect.width() > 40 and rect.height() > 40 and not child.IsOffscreen:
                    windows.append(child)
            except Exception:
                pass
            child = child.GetNextSiblingControl()
    except Exception:
        pass
    return windows


def _resolve_window(window_title: str = None):
    """
    Picks the window the user actually means.

    With a title, matches it case-insensitively. Without one: the foreground
    window, unless that is the assistant itself, in which case the frontmost
    other window wins.
    """
    if window_title:
        needle = window_title.lower().strip()
        candidates = _top_level_windows()
        for win in candidates:                      # exact-ish match first
            try:
                if needle == (win.Name or "").lower().strip():
                    return win
            except Exception:
                continue
        for win in candidates:
            try:
                if needle in (win.Name or "").lower():
                    return win
            except Exception:
                continue
        return None

    try:
        foreground = auto.GetForegroundControl()
    except Exception:
        foreground = None

    if foreground is not None:
        try:
            top = foreground.GetTopLevelControl() or foreground
        except Exception:
            top = foreground
        try:
            if not _is_ignored(top.Name):
                return top
        except Exception:
            pass

    for win in _top_level_windows():
        try:
            if not _is_ignored(win.Name):
                return win
        except Exception:
            continue
    return None


def _window_rect(window):
    rect = window.BoundingRectangle
    return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)


# ================================================================
# TIER 1 - UI AUTOMATION
# ================================================================
def _interactive_types():
    names = [
        "ButtonControl", "EditControl", "ListItemControl", "TabItemControl",
        "MenuItemControl", "HyperlinkControl", "CheckBoxControl",
        "RadioButtonControl", "ComboBoxControl", "TreeItemControl",
        "SplitButtonControl", "SliderControl", "DataItemControl",
        "HeaderItemControl", "MenuItemControl",
    ]
    out = set()
    for n in names:
        value = getattr(auto.ControlType, n, None)
        if value is not None:
            out.add(value)
    return out


def _walk_pruned(window, deadline, max_nodes, max_depth):
    """
    Depth-first walk that skips whole subtrees it cannot see.

    Pruning is the entire point. A modern app has tens of thousands of
    elements, almost all of them inside collapsed menus, virtualised lists and
    hidden panels. Descending into those is what made the old version take
    long enough to look hung. Skipping any node that is offscreen, has no
    area, or falls outside the window's own rectangle removes the vast
    majority of the tree before a single property is read from it.
    """
    try:
        win_rect = window.BoundingRectangle
        win_box = (win_rect.left, win_rect.top, win_rect.right, win_rect.bottom)
    except Exception:
        win_box = None

    def _children_of(node, depth):
        """
        Enumerating siblings is itself a cross-process call per child, so a
        node with thousands of children (a long list view) can burn the whole
        budget before a single one is pruned. Bound the fan-out too.
        """
        out = []
        try:
            child = node.GetFirstChildControl()
            while child is not None:
                out.append((child, depth))
                if len(out) >= max_fanout or time.time() > deadline:
                    break
                child = child.GetNextSiblingControl()
        except Exception:
            pass
        out.reverse()
        return out

    max_fanout = int(_setting("DESKTOP_MAX_SIBLINGS", 400))

    stack = _children_of(window, 1)
    if not stack:
        return

    visited = 0
    while stack:
        if visited >= max_nodes or time.time() > deadline:
            return
        node, depth = stack.pop()
        visited += 1

        try:
            rect = node.BoundingRectangle
            width, height = rect.width(), rect.height()
        except Exception:
            continue

        if width <= 0 or height <= 0:
            continue
        try:
            if node.IsOffscreen:
                continue
        except Exception:
            pass
        if win_box is not None:
            if rect.right < win_box[0] or rect.left > win_box[2] \
                    or rect.bottom < win_box[1] or rect.top > win_box[3]:
                continue

        yield node, depth

        if depth < max_depth:
            stack.extend(_children_of(node, depth + 1))


def _describe(node, ordinal, window_title, display_name):
    rect = node.BoundingRectangle
    try:
        automation_id = node.AutomationId or ""
    except Exception:
        automation_id = ""
    real_name = (node.Name or "").strip()
    return {
        "source": "uia",
        "type": node.ControlTypeName,
        "name": display_name or real_name,
        "real_name": real_name,
        "automation_id": automation_id,
        "ordinal": ordinal,
        "window": window_title,
        "rect": (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
        "center": (int((rect.left + rect.right) / 2), int((rect.top + rect.bottom) / 2)),
        "enabled": bool(getattr(node, "IsEnabled", True)),
    }


def _collect_uia(window, limit):
    title = (window.Name or "Untitled window").strip()
    wanted = _interactive_types()
    budget = float(_setting("DESKTOP_WALK_SECONDS", 6))
    deadline = time.time() + budget
    max_nodes = int(_setting("DESKTOP_MAX_NODES", 4000))
    max_depth = int(_setting("DESKTOP_WALK_MAX_DEPTH", 14))

    elements, counters, seen = [], {}, set()
    truncated = False

    for node, _depth in _walk_pruned(window, deadline, max_nodes, max_depth):
        if len(elements) >= limit:
            truncated = True
            break
        try:
            if node.ControlType not in wanted:
                continue

            name = (node.Name or "").strip()
            if not name:
                # An unnamed edit box is almost always the search field the
                # model is looking for, so keep those.
                if node.ControlType != auto.ControlType.EditControl:
                    continue
                name = "(unnamed text field)"

            rect = node.BoundingRectangle
            key = (node.ControlTypeName, name, rect.left, rect.top, rect.right, rect.bottom)
            if key in seen:
                continue
            seen.add(key)

            ident = (node.ControlTypeName, (node.AutomationId or "") or name)
            ordinal = counters.get(ident, 0)
            counters[ident] = ordinal + 1

            elements.append(_describe(node, ordinal, title, name))
        except Exception:
            continue

    if time.time() > deadline:
        truncated = True
    return elements, title, truncated


# ================================================================
# TIER 2 - OCR
# ================================================================
def _collect_ocr(window, limit):
    """
    Reads the window's pixels and turns every visible label into a clickable
    target. This is the tier that makes Electron and custom-drawn apps work.
    """
    title = (window.Name or "Untitled window").strip()
    try:
        left, top, right, bottom = _window_rect(window)
    except Exception:
        return [], title

    items = _ocr_region(left, top, right, bottom)
    elements = []
    for i, item in enumerate(items):
        text = item["text"].strip()
        if len(text) < 2:
            continue
        elements.append({
            "source": "ocr",
            "type": "Text",
            "name": text,
            "real_name": text,
            "automation_id": "",
            "ordinal": i,
            "window": title,
            "rect": item["rect"],
            "center": item["center"],
            "enabled": True,
        })
        if len(elements) >= limit:
            break
    return elements, title


# ================================================================
# RE-RESOLUTION AND ACTIONS
# ================================================================
def _matches(node, descriptor) -> bool:
    try:
        if node.ControlTypeName != descriptor["type"]:
            return False
        if descriptor["automation_id"]:
            return (node.AutomationId or "") == descriptor["automation_id"]
        return (node.Name or "").strip() == descriptor.get("real_name", descriptor["name"])
    except Exception:
        return False


def _reresolve(descriptor):
    """
    Finds the live control matching a stored descriptor by walking the window
    again. Re-walking costs a fraction of a second and is the only safe way to
    act on an element found by a different thread.
    """
    window = _resolve_window(descriptor.get("window"))
    if window is None:
        return None

    deadline = time.time() + float(_setting("DESKTOP_WALK_SECONDS", 6))
    max_nodes = int(_setting("DESKTOP_MAX_NODES", 4000))
    max_depth = int(_setting("DESKTOP_WALK_MAX_DEPTH", 14))

    seen, fallback = 0, None
    for node, _depth in _walk_pruned(window, deadline, max_nodes, max_depth):
        if not _matches(node, descriptor):
            continue
        if fallback is None:
            fallback = node
        if seen == descriptor.get("ordinal", 0):
            return node
        seen += 1
    return fallback


# uiautomation sleeps half a second after every focus, invoke and click by
# default: five of a recorded six-click job's ten seconds. A short settle here,
# and run_flow's pause after each step, are what a screen really needs.
_SETTLE = 0.1


def _bring_forward(window):
    """Puts a window in front -- unless it already is, which costs nothing."""
    try:
        import ctypes
        if ctypes.windll.user32.GetForegroundWindow() == window.NativeWindowHandle:
            return
    except Exception:
        pass
    window.SetActive(waitTime=0.05)
    time.sleep(0.15)


def _focus_window_of(descriptor):
    window = _resolve_window(descriptor.get("window"))
    if window is None:
        return False
    try:
        _bring_forward(window)
        return True
    except Exception:
        return False


def _click_item_for_real(node) -> bool:
    """
    A visible list item is clicked, not Select()ed.

    Select() only highlights an item: in an open dropdown the choice was never
    made and the list stayed open, while a click chooses it and closes the list
    -- what the person did when they recorded it.
    """
    try:
        if node.ControlTypeName not in ("ListItemControl", "DataItemControl") or node.IsOffscreen:
            return False
        if not _in_a_dropdown(node):
            try:
                if node.GetInvokePattern() is not None:
                    return False                # it can be invoked: that is a real click
            except Exception:
                pass
        # In a dropdown even Invoke (Qt's) only highlights: only a click chooses.
        rect = node.BoundingRectangle
        if rect.width() <= 0 or rect.height() <= 0:
            return False
        _click_point((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        return True
    except Exception:
        return False


def _in_a_dropdown(node) -> bool:
    try:
        parent = node.GetParentControl()
        for _ in range(3):
            if parent is None:
                return False
            if parent.ControlTypeName == "ComboBoxControl":
                return True
            parent = parent.GetParentControl()
    except Exception:
        pass
    return False


def _click_point(x, y) -> None:
    pyautogui.FAILSAFE = False
    pyautogui.click(int(x), int(y))


def _invoke(node) -> bool:
    """Tries every accessibility pattern that means 'activate this', then a click."""
    if _click_item_for_real(node):
        return True
    for getter, action in (
        ("GetInvokePattern", lambda p: p.Invoke(waitTime=_SETTLE)),
        ("GetTogglePattern", lambda p: p.Toggle(waitTime=_SETTLE)),
        ("GetSelectionItemPattern", lambda p: p.Select(waitTime=_SETTLE)),
        ("GetExpandCollapsePattern", lambda p: p.Expand(waitTime=_SETTLE)),
    ):
        try:
            pattern = getattr(node, getter)()
            if pattern is not None:
                action(pattern)
                return True
        except Exception:
            continue
    try:
        node.Click(simulateMove=False, waitTime=_SETTLE)
        return True
    except Exception:
        return False


# ================================================================
# PUBLIC TOOLS
# ================================================================
def desktop_list_windows() -> str:
    """
    Lists the titles of every open native application window. Use this to find
    out what is running before targeting a specific app.
    """
    if auto is None:
        return _unavailable()
    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        try:
            titles = []
            for win in _top_level_windows():
                try:
                    name = (win.Name or "").strip()
                    if name and not _is_ignored(name) and name not in titles:
                        titles.append(name)
                except Exception:
                    continue
            if not titles:
                return "No visible application windows."
            return "Open windows:\n" + "\n".join(f"- {t}" for t in titles)
        except Exception as e:
            return f"Failed to list windows: {e}"


def desktop_focus_window(title_keyword: str, wait_seconds: int = 8) -> str:
    """
    Brings a native application window to the front by a keyword in its title
    and makes it the target for the following desktop commands. Waits for the
    window to appear if it is still starting up.
    """
    if auto is None:
        return _unavailable()
    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."

        deadline = time.time() + max(0, int(wait_seconds))
        window = None
        while True:
            window = _resolve_window(title_keyword)
            if window is not None or time.time() > deadline:
                break
            time.sleep(0.5)

        if window is None:
            return (f"No window matching '{title_keyword}' is open. "
                    "Open the app first with desktop_open_app.")
        try:
            _bring_forward(window)
            try:
                window.SetTopmost(True)
                window.SetTopmost(False)
            except Exception:
                pass
            time.sleep(0.3)
            return f"Focused '{window.Name}'."
        except Exception as e:
            return f"Found '{window.Name}' but could not focus it: {e}"


def desktop_open_app(app_name: str, wait_seconds: int = 20) -> str:
    """
    Opens a native desktop application by name and waits until its window is
    actually on screen, then focuses it. Prefer this over smart_open when you
    intend to control the app afterwards, because it will not return until the
    app is ready to be mapped.
    """
    known = {
        "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
        "explorer": "explorer.exe", "file explorer": "explorer.exe",
        "cmd": "cmd.exe", "command prompt": "cmd.exe",
        "task manager": "taskmgr.exe", "settings": "ms-settings:",
        "paint": "mspaint.exe", "wordpad": "write.exe",
        "spotify": "spotify.exe", "apple music": "AppleMusic.exe",
    }
    target = app_name.lower().strip()
    launched = False

    if target in known:
        try:
            os.startfile(known[target])
            launched = True
        except Exception:
            launched = False

    if not launched:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", app_name], shell=False,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            launched = True
        except Exception:
            launched = False

    if not launched:
        # Last resort: the Start menu. Least reliable, so it is not the default.
        try:
            pyautogui.FAILSAFE = False
            pyautogui.press("win")
            time.sleep(0.6)
            pyautogui.typewrite(app_name, interval=0.02)
            time.sleep(0.8)
            pyautogui.press("enter")
        except Exception as e:
            return f"Could not launch '{app_name}': {e}"

    if auto is None:
        return f"Launched '{app_name}'."

    with _uia() as ready:
        if not ready:
            return f"Launched '{app_name}'."
        deadline = time.time() + max(1, int(wait_seconds))
        while time.time() < deadline:
            window = _resolve_window(app_name)
            if window is not None:
                try:
                    _bring_forward(window)
                except Exception:
                    pass
                time.sleep(0.4)
                return f"Opened and focused '{window.Name}'."
            time.sleep(0.6)

    return (f"Launched '{app_name}', but no window with that title appeared within "
            f"{wait_seconds}s. Call desktop_list_windows to see what is actually open.")


# The controls every window has regardless of what is inside it. They are worth
# listing -- closing a window is a real thing to want -- but they are not
# evidence that the application told us anything about its contents.
_WINDOW_FURNITURE = {"minimize", "maximize", "restore", "close", "system menu",
                     "application", "move", "size", "back", "forward"}


def _content_count(elements) -> int:
    """How many of these elements are actually the app, rather than its frame."""
    return sum(1 for element in elements
               if (element.get("name") or "").strip().lower() not in _WINDOW_FURNITURE)


def desktop_map_active_window(window_title: str = None, limit: int = None) -> str:
    """
    Lists every clickable and typable thing in a native desktop application
    window, numbered, so it can be acted on by index. Works on normal Windows
    apps through the accessibility tree, and falls back to reading the screen
    for apps that expose nothing (Spotify, Discord, Slack and other
    Electron apps). Pass window_title to target a specific window; leave it
    empty for the app the user is currently looking at. Call this before
    desktop_click_item_by_index or desktop_type_item_by_index.
    """
    if auto is None:
        return _unavailable()

    global _last_elements, _last_window_title, _last_source
    if limit is None:
        limit = int(_setting("DESKTOP_MAX_ELEMENTS", 60))

    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        try:
            window = _resolve_window(window_title)
            if window is None:
                if window_title:
                    return (f"No window matching '{window_title}' is open. "
                            "Use desktop_list_windows to see what is available.")
                return ("No application window is in front. Open the app first with "
                        "desktop_open_app.")

            try:
                _bring_forward(window)
            except Exception:
                pass

            elements, title, truncated = _collect_uia(window, limit)
            source = "uia"
            note = ""

            # Count what the app actually exposed, not the title bar. Every
            # window has Minimize/Maximize/Restore/Close whether or not it has
            # told us anything useful, and four of those cleared a threshold of
            # three -- so a Chromium window, which exposes its buttons and
            # nothing of the page inside, looked successfully mapped and the
            # OCR fallback never ran. That is precisely the case it exists for.
            threshold = int(_setting("DESKTOP_MIN_UIA_ELEMENTS", 3))
            if _content_count(elements) < threshold \
                    and _setting("DESKTOP_OCR_FALLBACK", True):
                ocr_elements, title = _collect_ocr(window, limit)
                if len(ocr_elements) > len(elements):
                    elements, source = ocr_elements, "ocr"
                    note = ("\n(This app exposes no accessibility information, so I read the "
                            "window on screen instead. Items are clicked by position.)")

            _last_elements = elements
            _last_window_title = title
            _last_source = source
            _publish_listing()

            if not elements:
                return (f"Found no interactive elements in '{title}'. "
                        + ("Install an OCR engine (pip install rapidocr-onnxruntime) so I can "
                           "read windows that expose no accessibility data."
                           if not _setting("DESKTOP_OCR_FALLBACK", True)
                              or not _ocr_available()
                           else "Try get_screen_analysis and click_at with coordinates."))

            lines = []
            for i, el in enumerate(elements):
                label = f"{i + 1}. [{el['type']}] {el['name']}"
                if not el["enabled"]:
                    label += " (disabled)"
                lines.append(label)

            header = f"Interactive elements in '{title}'"
            if truncated:
                header += f" (showing the first {len(elements)})"
            return f"{header}:\n" + "\n".join(lines) + note
        except Exception as e:
            return f"Failed to map window: {e}"


def map_window_by_ocr(window_title: str = None, limit: int = None) -> str:
    """
    Maps a window by reading its pixels, skipping the accessibility tree entirely.

    For most apps the accessibility tree is the better answer and
    desktop_map_active_window should be used instead. A browser is the case
    where it is not: Chromium exposes its own toolbar -- the address bar, the
    extension buttons, 'Open Gemini in Brave' -- and nothing whatsoever of the
    page inside it. So a search results page maps to a handful of browser
    buttons, and anything looking for a result on that page concludes the
    result is not there.

    Counting elements cannot tell those apart, because the toolbar is real and
    numerous. Only knowing that it is a browser can.
    """
    if auto is None:
        return _unavailable()

    global _last_elements, _last_window_title, _last_source
    if limit is None:
        limit = int(_setting("DESKTOP_MAX_ELEMENTS", 60))

    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        try:
            window = _resolve_window(window_title)
            if window is None:
                return ("No application window is in front. Open the app first with "
                        "desktop_open_app.")
            try:
                _bring_forward(window)
            except Exception:
                pass

            elements, title = _collect_ocr(window, limit)
            _last_elements = elements
            _last_window_title = title
            _last_source = "ocr"
            _publish_listing()

            if not elements:
                return (f"Could not read anything in '{title}'. "
                        "Install an OCR engine with: pip install rapidocr-onnxruntime")

            lines = [f"{i + 1}. [{el['type']}] {el['name']}"
                     for i, el in enumerate(elements)]
            return (f"Text read from '{title}':\n" + "\n".join(lines)
                    + "\n(Read from the screen, so items are clicked by position.)")
        except Exception as e:
            return f"Failed to read window: {e}"


def _ocr_available() -> bool:
    try:
        from vision import _load_ocr_engine
        engine, _ = _load_ocr_engine()
        return engine is not None
    except Exception:
        return False


def desktop_click_item_by_index(index: int) -> str:
    """
    Clicks one of the numbered items from desktop_map_active_window.
    The index is 1-based and refers to the most recent listing.
    """
    if not _last_elements:
        return "Call desktop_map_active_window first to see what is on screen."
    if index < 1 or index > len(_last_elements):
        return f"Index {index} is out of range (1-{len(_last_elements)})."

    descriptor = _last_elements[index - 1]

    if descriptor["source"] == "ocr":
        with _uia() as _ready:
            _focus_window_of(descriptor)
        try:
            _click_point(*descriptor["center"])
            return f"Clicked '{descriptor['name']}' at {descriptor['center']}."
        except Exception as e:
            return f"Failed to click '{descriptor['name']}': {e}"

    if auto is None:
        return _unavailable()

    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        try:
            _focus_window_of(descriptor)
            node = _reresolve(descriptor)
            if node is not None and _invoke(node):
                return f"Clicked {descriptor['type']} '{descriptor['name']}'."

            # The element moved or vanished from the tree, but the pixels are
            # probably still where we last saw them.
            _click_point(*descriptor["center"])
            return (f"Clicked '{descriptor['name']}' at its last known position "
                    f"{descriptor['center']} -- re-map the window if that missed.")
        except Exception as e:
            return f"Failed to click: {e}"


def desktop_type_item_by_index(index: int, text: str, submit: bool = True) -> str:
    """
    Types text into one of the numbered items from desktop_map_active_window,
    usually a search box or text field. Set submit to True to press Enter
    afterwards.
    """
    if not _last_elements:
        return "Call desktop_map_active_window first to see what is on screen."
    if index < 1 or index > len(_last_elements):
        return f"Index {index} is out of range (1-{len(_last_elements)})."

    descriptor = _last_elements[index - 1]

    # The mapped window may well be the user's editor -- nothing stops
    # desktop_map_active_window from mapping PyCharm. Typing into it is how
    # assistant.py was corrupted on 27 August.
    refusal = _app.guard.check_typing_target(descriptor.get("window", ""))
    if refusal:
        return refusal

    def _type_by_keyboard():
        # Clipboard paste handles every character safely, including the ones
        # uiautomation's SendKeys would interpret as commands: {}()+^%~
        pyautogui.FAILSAFE = False
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "a")
        _paste(text)
        if submit:
            time.sleep(0.2)
            pyautogui.press("enter")

    if descriptor["source"] == "ocr" or auto is None:
        with _uia() as _ready:
            _focus_window_of(descriptor)
        try:
            _click_point(*descriptor["center"])
            _type_by_keyboard()
            return f"Typed '{text}' into '{descriptor['name']}'."
        except Exception as e:
            return f"Failed to type: {e}"

    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        try:
            _focus_window_of(descriptor)
            node = _reresolve(descriptor)

            if node is not None:
                # ValuePattern writes the whole string atomically: no per-key
                # timing races and no escaping problems.
                try:
                    pattern = node.GetValuePattern()
                    if pattern is not None and not pattern.IsReadOnly:
                        node.SetFocus()
                        pattern.SetValue(text)
                        if submit:
                            time.sleep(0.15)
                            auto.SendKeys("{Enter}", waitTime=0)
                        return f"Typed '{text}' into {descriptor['type']} '{descriptor['name']}'."
                except Exception:
                    pass
                try:
                    node.SetFocus()
                except Exception:
                    _click_point(*descriptor["center"])
            else:
                _click_point(*descriptor["center"])

            _type_by_keyboard()
            return f"Typed '{text}' into {descriptor['type']} '{descriptor['name']}'."
        except Exception as e:
            return f"Failed to type: {e}"


def desktop_find_and_click(name_keyword: str, window_title: str = None) -> str:
    """
    Finds a button, link, menu item or on-screen label by (part of) its visible
    text and clicks it, mapping the window first automatically. This is the
    quickest way to press something whose label you already know.
    """
    listing = desktop_map_active_window(window_title=window_title)
    if not _last_elements:
        return listing

    needle = name_keyword.lower().strip()
    for i, el in enumerate(_last_elements):
        if needle == el["name"].lower().strip():
            return desktop_click_item_by_index(i + 1)
    for i, el in enumerate(_last_elements):
        if needle in el["name"].lower():
            return desktop_click_item_by_index(i + 1)
    return f"Nothing matching '{name_keyword}' is visible.\n{listing}"


def desktop_scroll(direction: str = "down", amount: int = 3) -> str:
    """
    Scrolls the focused desktop application window up or down, so more of a
    list or page becomes visible before mapping it again.
    """
    try:
        pyautogui.FAILSAFE = False
        clicks = abs(int(amount)) * 300
        pyautogui.scroll(-clicks if direction.lower().startswith("d") else clicks)
        time.sleep(0.3)
        return f"Scrolled {direction} in the active window."
    except Exception as e:
        return f"Scroll failed: {e}"


def desktop_read_window(window_title: str = None) -> str:
    """
    Reads all the text visible in a native application window, in reading
    order. Use this to understand what an app is showing before acting on it.
    """
    if auto is None:
        return _unavailable()
    with _uia() as ready:
        if not ready:
            return "Could not initialise UI Automation on this thread."
        window = _resolve_window(window_title)
        if window is None:
            return "No matching application window is open."
        try:
            left, top, right, bottom = _window_rect(window)
        except Exception as e:
            return f"Could not measure the window: {e}"

    items = _ocr_region(left, top, right, bottom)
    if not items:
        return (f"No text could be read from '{window.Name}'. "
                "Install an OCR engine with: pip install rapidocr-onnxruntime")
    body = "\n".join(item["text"] for item in items)
    limit = int(_setting("OCR_MAX_CHARS", 6000))
    if len(body) > limit:
        body = body[:limit] + "\n... [truncated]"
    return f"Text visible in '{window.Name}':\n---\n{body}\n---"


# ================================================================
def _publish_listing():
    """
    Hands the current listing to anything that needs the structure behind it.

    macros.py is the caller that matters: a recording replaying "click item 3"
    resolves that index back to a control descriptor, because the numbering
    comes from a fresh scan and means nothing on the next run. Plain data only
    -- a live COM pointer belongs to the thread that made it.
    """
    if _app is None:
        return
    _app.share("last_elements", list(_last_elements))
    _app.share("last_window_title", _last_window_title)
    _app.share("last_source", _last_source)


# ================================================================
# APP SEARCH - the sequence small models reliably got wrong
# ================================================================
_MUSIC_APPS = {"apple music": "Apple Music", "applemusic": "Apple Music",
               "itunes": "iTunes", "spotify": "Spotify", "music": None}

# Apps whose search box is custom-drawn and invisible to UI Automation, where
# the app's own shortcut is the reliable way in.
_SEARCH_SHORTCUTS = {"spotify": ("ctrl", "l"), "apple music": ("ctrl", "f"),
                     "itunes": ("ctrl", "f"), "file explorer": ("ctrl", "e"),
                     "explorer": ("ctrl", "e")}


def _looks_like_search_box(element) -> bool:
    if element.get("type") == "Edit":
        return True
    name = (element.get("name") or "").lower()
    return any(word in name for word in ("search", "find", "what do you want"))


def app_search(app_name: str, query: str, wait_seconds: int = 3) -> str:
    """Opens a desktop application, finds its search box, searches for something and
    returns the numbered list of what is then on screen. Use this for any "find or
    play X in <app>" request -- a song in Apple Music or Spotify, a setting, a folder.
    It replaces opening the app, waiting, locating the search field and typing, which
    is where multi-step attempts go wrong. Follow it with desktop_click_item_by_index
    on whichever numbered result is right."""
    resolved = _MUSIC_APPS.get((app_name or "").lower().strip(), app_name)
    if resolved is None:
        resolved = _setting("DEFAULT_MUSIC_APP", "Apple Music")
    resolved = resolved or app_name

    # The windows plugin opens apps by their real launch identifier, which
    # cannot pick the wrong program. Fall back to this plugin's own launcher.
    opened = str(_app.call("open_app", name=resolved)) if _app.has("open_app") else ""
    if not opened.startswith("Opened"):
        opened = desktop_open_app(resolved)
        if "Could not launch" in opened:
            return _app.fail(opened)
    else:
        desktop_focus_window(resolved, wait_seconds=12)
    time.sleep(max(0.0, float(_setting("APP_SETTLE_SECONDS", 1.5))))

    listing = desktop_map_active_window(window_title=resolved)
    typed = False

    # 1. A real search field in the accessibility tree is the cleanest route.
    for index, element in enumerate(_last_elements):
        if _looks_like_search_box(element):
            result = desktop_type_item_by_index(index + 1, query, submit=True)
            typed = not str(result).startswith(("Failed", "Refused"))
            break

    # 2. The app's own search shortcut, which works even when the field is
    #    custom-drawn and invisible to UI Automation.
    if not typed:
        shortcut = _SEARCH_SHORTCUTS.get(resolved.lower())
        if shortcut:
            refusal = _app.guard.check_typing_target()
            if refusal:
                return _app.fail(refusal)
            try:
                pyautogui.FAILSAFE = False
                pyautogui.hotkey(*shortcut)
                time.sleep(0.6)
                pyautogui.hotkey("ctrl", "a")
                _paste(query)
                time.sleep(0.2)
                pyautogui.press("enter")
                typed = True
            except Exception as e:
                return _app.fail(f"Opened {resolved} but could not type into it: {e}")

    # 3. Last resort: an on-screen label that says "search".
    if not typed:
        clicked = desktop_find_and_click("search", window_title=resolved)
        if not str(clicked).startswith(("Nothing matching", "Failed")):
            time.sleep(0.4)
            try:
                _paste(query)
                time.sleep(0.2)
                pyautogui.press("enter")
                typed = True
            except Exception:
                typed = False

    if not typed:
        return _app.fail(f"Opened {resolved} but could not find anywhere to search. What is "
                         f"on screen:\n{listing}")

    time.sleep(max(1.0, float(wait_seconds)))
    results = desktop_map_active_window(window_title=resolved)
    return _app.ok(f"Searched {resolved} for '{query}'. What is on screen now:\n{results}\n"
                   "Pick the number that best matches what was asked for and click it with "
                   "desktop_click_item_by_index.")


def register(app):
    global _app
    _app = app

    for func in (desktop_list_windows, desktop_map_active_window, map_window_by_ocr,
                 desktop_read_window):
        app.add_function(func, read_only=True)
    for func in (desktop_focus_window, desktop_open_app, desktop_click_item_by_index,
                 desktop_type_item_by_index, desktop_find_and_click, desktop_scroll,
                 app_search):
        app.add_function(func, changes_screen=True)

    app.share("last_elements", [])

    app.add_playbook(
        "play music or video in a desktop app",
        ["play", "song", "track", "album", "artist", "listen", "music", "put on", "queue"],
        "Playing something in a desktop music app (Apple Music, Spotify, iTunes):\n"
        "1. play_music if it is installed -- it finds the exact track and confirms it "
        "started. Otherwise:\n"
        "2. app_search with app_name set to the app and query to the song or artist. It "
        "opens the app, finds the search box, types and submits in one call.\n"
        "3. desktop_click_item_by_index on the numbered result that names the track.\n"
        "4. If nothing plays, press_key 'enter' or click a Play control.\n"
        "5. Check with now_playing that it is really playing before saying so.")
    app.add_playbook(
        "do something inside an application",
        ["open", "search", "find", "in spotify", "in explorer", "settings", "app",
         "window", "click", "type", "button", "menu"],
        "Working inside a desktop application:\n"
        "1. open_app to launch it (exact), or app_search if you need to search in it.\n"
        "2. desktop_map_active_window to see the numbered list of what is on screen.\n"
        "3. desktop_click_item_by_index / desktop_type_item_by_index on a number, or "
        "desktop_find_and_click when you know the label.\n"
        "Map again after anything that changes the screen -- the numbers from an earlier "
        "listing no longer mean the same thing.")

    # No fast path. Everything here depends on what is on screen right now,
    # and a regex cannot know that -- "click the second one" is meaningless
    # without the listing that produced the numbering.

    tiers = "UI Automation" + (" + OCR fallback" if _setting("DESKTOP_OCR_FALLBACK", True)
                               else " only")
    app.log(f"ready -- {tiers}")
