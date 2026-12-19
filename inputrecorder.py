"""
================================================================
INPUT RECORDER - watching what you actually do
================================================================
The tool-call recorder can only see what the assistant does. This one watches
you: the clicks and the typing, so "show me once" means showing, not narrating.

ACTIONS, NOT MOVEMENTS

Mouse movement is discarded entirely. Nobody wants a recording that replays a
path across the screen; what matters is that a thing was clicked, and which
thing. So every click is resolved, at the moment it happens, into a control
DESCRIPTOR -- type, automation id, name, window -- exactly the shape
desktop.py already knows how to find again later. Coordinates are kept only
as a last-resort fallback, never as the primary way back.

Keystrokes are coalesced. Typing "loser by tame impala" is one step that types
a phrase, not twenty steps that each press a letter, and the phrase is what
you would later want to turn into a fill-in.

THE LATENCY BUDGET, WHICH IS THE WHOLE DESIGN

Resolving a point to a UI control costs anywhere from 50ms to half a second,
because it walks an accessibility tree. Doing that inside the event callback
would be fatal: pynput delivers events on one thread, so a slow callback does
not merely lag -- it backs up the queue and starts losing clicks. A recorder
that drops the third click of five is worse than no recorder.

So the hot path does the least possible work:

    callback thread   grab (x, y, button, time) and a small screen region
                      around the cursor, push to a queue, return   ~10-15ms

    worker thread     resolve the control, crop and annotate the picture,
                      write it to disk                             off the clock

The region grab is on the hot path on purpose. It is the one thing that
cannot be deferred -- half a second later the screen has already changed and
the picture would show the result of the click rather than its target.
"""
import os
import re
import time
import queue
import threading

import controls

# How much of the screen to keep around a click, for the step picture.
SHOT_WIDTH = int(getattr(controls, "STEP_SHOT_WIDTH", 720))
SHOT_HEIGHT = int(getattr(controls, "STEP_SHOT_HEIGHT", 420))

# Typing is flushed into one step after this long without a keystroke, or when
# a key that means "done" is pressed.
#
# 1.2s was too eager. Anyone typing a URL or a search term pauses longer than
# that watching autocomplete, so a single entry came out as three steps and
# three separate slots to fill in. Adjacent typing is now rejoined in
# macros.condense() regardless, which is the real fix -- this is just no longer
# fighting it.
TYPING_IDLE = float(getattr(controls, "TYPING_FLUSH_SECONDS", 2.5))

_TERMINATORS = {"enter", "tab", "esc"}

_SPECIAL = {
    "enter": "enter", "return": "enter", "tab": "tab", "esc": "escape",
    "escape": "escape", "backspace": "backspace", "delete": "delete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "space": "space",
}


class InputRecorder:
    """Hooks the real mouse and keyboard while a recording is running."""

    def __init__(self):
        self._lock = threading.RLock()
        self.active = False
        self._queue = queue.Queue()
        self._worker = None
        self._mouse = None
        self._keyboard = None
        self._sink = None
        self._shot_dir = None

        self._typed = []
        self._typed_at = 0.0
        self._typing_timer = None
        self._early = {}

    # ------------------------------------------------------------------
    def available(self):
        try:
            import pynput  # noqa: F401
            return True
        except ImportError:
            return False

    def start(self, sink, shot_dir=None) -> str:
        """
        Begins watching. `sink(step)` is called for each captured action.

        Returns a sentence about what is being captured, because a recorder
        you cannot tell is running is a recorder you will not trust.
        """
        if not self.available():
            return ("I cannot watch your clicks -- pynput is not installed "
                    "(pip install pynput). I will still record what I do myself.")
        with self._lock:
            if self.active:
                return "Already watching."
            self._sink = sink
            self._shot_dir = shot_dir
            if shot_dir:
                os.makedirs(shot_dir, exist_ok=True)
            self.active = True

        self._worker = threading.Thread(target=self._drain, daemon=True,
                                        name="input-recorder")
        self._worker.start()
        self._hook()
        return "Watching your clicks and typing."

    def stop(self):
        with self._lock:
            if not self.active:
                return
            self.active = False
        self._flush_typing()
        for listener in (self._mouse, self._keyboard):
            try:
                if listener is not None:
                    listener.stop()
            except Exception:
                pass
        self._mouse = self._keyboard = None
        self._queue.put(None)                 # let the worker finish and exit

    # ------------------------------------------------------------------
    # The hot path
    # ------------------------------------------------------------------
    def _hook(self):
        from pynput import mouse, keyboard

        def on_click(x, y, button, pressed):
            # Movement never reaches here at all -- no on_move handler is
            # registered, so it costs nothing rather than being captured and
            # thrown away.
            if not self.active:
                return
            name = getattr(button, "name", "left")
            if pressed:
                # What is under the cursor is looked up from the moment the
                # button goes DOWN, on a thread of its own. A dropdown's list or
                # a menu closes on release: looked up afterwards, the click on
                # "Weekly" was recorded as whatever lay beneath the list.
                self._early[name] = self.resolve_early(x, y)
                return
            self._flush_typing()
            self._queue.put({
                "type": "click",
                "at": time.time(),
                "point": (int(x), int(y)),
                "button": name,
                "shot": self._grab_around(x, y),
                "early": self._early.pop(name, None),
            })

        def on_press(key, injected=False):
            # Keys typed into Das itself -- naming the recording, the chat box --
            # are not part of the job being shown.
            if not self.active or injected or _foreground_is_ours():
                return
            self._note_key(key)

        self._mouse = mouse.Listener(on_click=on_click)
        self._keyboard = keyboard.Listener(on_press=on_press)
        self._mouse.start()
        self._keyboard.start()

    def _grab_around(self, x, y):
        """
        A small region around the cursor, taken now.

        Deliberately on the hot path: a moment later the screen shows the
        consequence of the click rather than the thing that was clicked, which
        makes the picture actively misleading.
        """
        try:
            import mss
            half_w, half_h = SHOT_WIDTH // 2, SHOT_HEIGHT // 2
            with mss.mss() as sct:
                bounds = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
                left = max(bounds["left"], int(x) - half_w)
                top = max(bounds["top"], int(y) - half_h)
                region = {"left": left, "top": top,
                          "width": min(SHOT_WIDTH, bounds["width"]),
                          "height": min(SHOT_HEIGHT, bounds["height"])}
                raw = sct.grab(region)
                return {"size": raw.size, "bgra": raw.bgra,
                        "origin": (left, top), "point": (int(x), int(y))}
        except Exception:
            return None

    def _note_key(self, key):
        from pynput import keyboard as kb

        name = None
        char = None
        if isinstance(key, kb.KeyCode) and key.char:
            char = key.char
        elif isinstance(key, kb.Key):
            name = _SPECIAL.get(key.name)

        with self._lock:
            if char is not None:
                self._typed.append(char)
                self._typed_at = time.time()
                self._arm_flush()
                return
            if name == "space":
                self._typed.append(" ")
                self._typed_at = time.time()
                self._arm_flush()
                return
            if name == "backspace" and self._typed:
                self._typed.pop()
                return

        if name:
            # A key that means something on its own. Whatever was typed before
            # it belongs to the step before it.
            self._flush_typing()
            if name in _TERMINATORS or name in ("up", "down", "left", "right"):
                self._queue.put({"type": "key", "at": time.time(), "key": name})

    def _arm_flush(self):
        if self._typing_timer is not None:
            self._typing_timer.cancel()
        self._typing_timer = threading.Timer(TYPING_IDLE, self._flush_typing)
        self._typing_timer.daemon = True
        self._typing_timer.start()

    def _flush_typing(self):
        with self._lock:
            if self._typing_timer is not None:
                self._typing_timer.cancel()
                self._typing_timer = None
            if not self._typed:
                return
            text = "".join(self._typed)
            self._typed = []
        if text.strip():
            self._queue.put({"type": "typed", "at": time.time(), "text": text})

    # ------------------------------------------------------------------
    # The worker -- everything expensive lives here
    # ------------------------------------------------------------------
    def _drain(self):
        index = 0
        while True:
            event = self._queue.get()
            if event is None:
                return
            index += 1
            try:
                step = self._to_step(event, index)
            except Exception as e:
                print(f"[Input] could not turn {event.get('type')} into a step: {e}")
                continue
            if step and self._sink:
                try:
                    self._sink(step)
                except Exception as e:
                    print(f"[Input] sink rejected a step: {e}")

    def _to_step(self, event, index):
        kind = event["type"]

        if kind == "typed":
            return {"tool": "type_text_into_active_window",
                    "args": {"text": event["text"]},
                    "at": event["at"], "descriptor": None, "result": "",
                    "source": "you"}

        if kind == "key":
            return {"tool": "press_key", "args": {"key": event["key"]},
                    "at": event["at"], "descriptor": None, "result": "",
                    "source": "you"}

        descriptor = None
        early = event.get("early")
        if early and max(abs(a - b) for a, b in zip(early["point"], event["point"])) <= 6:
            early["done"].wait(1.5)
            descriptor = early["descriptor"]
        if descriptor is None:
            descriptor = self._resolve(*event["point"])
        if descriptor is not None and descriptor.get("ours"):
            # A click on Das itself -- the recording bar's Stop, the main window.
            # Recorded once, and the replay clicked Das's own controls.
            return None
        picture = self._save_shot(event.get("shot"), descriptor, index)

        # A descriptor with neither a name nor an automation id cannot be found
        # again -- there is nothing to match on, so re-resolving it later would
        # pick an arbitrary control of the same type. Better to admit that now
        # and fall back to position, which at least fails visibly, than to store
        # something that looks findable and is not.
        if descriptor is not None and not (descriptor.get("name")
                                           or identifying_id(descriptor.get("automation_id"))):
            descriptor = None

        if descriptor is None:
            # Nothing identifiable under the cursor. Coordinates are all there
            # is, and the step is marked so the editor can say it is the
            # fragile kind and offer to replace it. Kept relative to its window
            # too, so a replay after the window has moved still hits the spot.
            step = {"tool": "click_at",
                    "args": {"x": event["point"][0], "y": event["point"][1]},
                    "at": event["at"], "descriptor": None, "result": "",
                    "source": "you", "fragile": True, "picture": picture}
            placed = window_offset(*event["point"])
            if placed:
                step["in_window"] = placed
            return step

        return {"tool": "desktop_click_item_by_index", "args": {"index": 1},
                "at": event["at"], "descriptor": descriptor, "result": "",
                "source": "you", "picture": picture}

    def resolve_early(self, x, y):
        """Starts looking up the control at (x, y) now; the result comes in a holder."""
        holder = {"point": (int(x), int(y)), "descriptor": None, "done": threading.Event()}

        def work():
            try:
                try:
                    import uiautomation as auto
                    with auto.UIAutomationInitializerInThread():
                        holder["descriptor"] = self._resolve(x, y)
                except ImportError:
                    pass
            finally:
                holder["done"].set()
        threading.Thread(target=work, daemon=True, name="input-resolve").start()
        return holder

    def _resolve(self, x, y):
        """
        What was under the cursor, in the form desktop.py can find again.

        This is the expensive call, which is exactly why it happens here and
        not in the callback.
        """
        try:
            import uiautomation as auto
        except ImportError:
            return None
        try:
            node = auto.ControlFromPoint(int(x), int(y))
            if node is None:
                return None
            try:
                if int(node.ProcessId) == os.getpid():
                    return {"ours": True}
            except Exception:
                pass

            # The deepest control under the cursor is often an unnamed inner
            # element. Walk up until something has a name worth matching on --
            # that is what will still be recognisable next time.
            best, hops = node, 0
            while best is not None and hops < 4:
                name = (getattr(best, "Name", "") or "").strip()
                if name or (getattr(best, "AutomationId", "") or "").strip():
                    break
                best = best.GetParentControl()
                hops += 1
            node = best or node

            window = node
            while window is not None:
                try:
                    if window.ControlTypeName in ("WindowControl", "PaneControl"):
                        break
                    window = window.GetParentControl()
                except Exception:
                    break

            rect = node.BoundingRectangle
            name = clean_name(node.Name)
            descriptor = {
                "source": "uia",
                "type": node.ControlTypeName,
                "name": name,
                "real_name": name,
                "automation_id": (getattr(node, "AutomationId", "") or ""),
                "ordinal": 0,
                "window": clean_name(getattr(window, "Name", "")) if window else "",
                "center": (int((rect.left + rect.right) / 2),
                           int((rect.top + rect.bottom) / 2)),
                "box": (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
                "enabled": True,
            }
            placed = window_offset(*descriptor["center"])
            if placed:
                descriptor["in_window"] = placed
            spot = point_within(descriptor["box"], (int(x), int(y)))
            if spot is not None:
                descriptor["point_in"] = spot
            return descriptor
        except Exception:
            return None

    def _save_shot(self, shot, descriptor, index):
        """Writes the step's picture, with the thing that was clicked ringed."""
        if not shot or not self._shot_dir:
            return None
        try:
            from PIL import Image, ImageDraw
            image = Image.frombytes("RGB", shot["size"], shot["bgra"], "raw", "BGRX")
            draw = ImageDraw.Draw(image)
            origin_x, origin_y = shot["origin"]

            box = (descriptor or {}).get("box")
            if box:
                left, top, right, bottom = box
                draw.rectangle(
                    [left - origin_x, top - origin_y, right - origin_x, bottom - origin_y],
                    outline=(124, 108, 255), width=3)
            else:
                px, py = shot["point"]
                cx, cy = px - origin_x, py - origin_y
                draw.ellipse([cx - 18, cy - 18, cx + 18, cy + 18],
                             outline=(124, 108, 255), width=3)

            path = os.path.join(self._shot_dir, f"step_{index:03d}.png")
            image.save(path, "PNG", optimize=True)
            return os.path.basename(path)
        except Exception as e:
            print(f"[Input] could not save the step picture: {e}")
            return None


def window_offset(x, y):
    """{"title", "offset"}: a point as a place inside its top-level window."""
    try:
        import uiautomation as auto
        node = auto.ControlFromPoint(int(x), int(y))
        top = node.GetTopLevelControl() if node is not None else None
        if top is None or not (top.Name or "").strip():
            return None
        rect = top.BoundingRectangle
        return {"title": clean_name(top.Name), "offset": [int(x) - rect.left, int(y) - rect.top]}
    except Exception:
        return None


def identifying_id(automation_id) -> bool:
    """
    True when an automation id could find this control again, and only this one.

    Qt gives every widget an id that is just its class path --
    "QApplication.QWidget.QPushButton" -- shared by every button in the window.
    Taken as an identity, a replay clicked whichever button came first.
    """
    text = str(automation_id or "").strip()
    if not text:
        return False
    parts = text.split(".")
    return not (len(parts) > 1 and all(re.fullmatch(r"Q?[A-Z][A-Za-z0-9]*", p) for p in parts)
                and any(p.startswith("Q") for p in parts))


def clean_name(name) -> str:
    """A control's name as it can be matched: no invisible marks, one line."""
    text = str(name or "")
    for mark in ("\u200e", "\u200f", "\u202a", "\u202c", "\u200b"):
        text = text.replace(mark, "")
    return " ".join(text.split())


def point_within(box, point):
    """
    Where in a large control the click landed, as fractions of its size -- or
    None when the control is small or the click was near its middle.

    Walking up to a named control turns "clicked 4 in the hour picker" into
    "clicked the hour picker"; replaying that clicked the picker's middle, a
    different hour every time. With the spot kept, the replay clicks where you
    did, wherever the control is now.
    """
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    x, y = point
    near_middle = abs(x - (left + right) / 2) <= 12 and abs(y - (top + bottom) / 2) <= 12
    if near_middle or (width < 120 and height < 60):
        return None
    return (round((x - left) / width, 3), round((y - top) / height, 3))


def _foreground_is_ours() -> bool:
    """True when the window in front belongs to Das (cheap: two Win32 calls)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        return pid.value == os.getpid()
    except Exception:
        return False


recorder = InputRecorder()


def start(sink, shot_dir=None) -> str:
    return recorder.start(sink, shot_dir)


def stop():
    recorder.stop()


def available() -> bool:
    return recorder.available()
