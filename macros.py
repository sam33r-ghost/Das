"""
================================================================
MACROS - show it once, then it is a tool
================================================================
The idea this whole module exists for: you do a job, the assistant watches,
and afterwards that job is a thing it can do. Not a transcript it replays
blindly -- a real tool, in the same list as everything else, with the bits
that change from one run to the next left open.

WHAT GETS RECORDED, AND WHY IT IS NOT THE MOUSE

Recording mouse clicks is the obvious design and it is the wrong one. Pixel
coordinates break when a window moves, when the resolution changes, when an
app updates its layout, or when a list has one more row in it than last time.
A recording like that works this afternoon and fails next week, silently, by
clicking the wrong thing.

So the recording happens one layer up, at the tool call. Every action the
assistant takes already passes through call_tool(), so recording is just
writing down which tool ran with which arguments. Replay is feeding those
back. That layer is stable in a way pixels are not.

One case needs more care. desktop_click_item_by_index(3) means "the third
thing in the listing I just made", which is meaningless tomorrow -- the
numbering comes from a fresh scan every time. But desktop.py resolves that
index into a DESCRIPTOR: control type, automation id, name, window. So at
save time the index is replaced by the descriptor it referred to, and at
replay time the window is scanned again and the descriptor is matched back to
whatever number it lands on now. The button moves; the recording still finds it.

RIGID OR NOT, PER STEP AND PER VALUE

Two independent choices, both editable afterwards without touching code:

  A value can be fixed ("Clock") or a slot ("{{time}}"), and a slot is filled
  in when the macro is called -- by the assistant from what you said, or by
  asking you.

  A step can be fixed, meaning run exactly this, or ai, meaning here is what
  this step was for, work it out. Fixed is fast and predictable. AI survives
  the app having redesigned its buttons.

Everything lives in one readable JSON file per macro in recordings/. It is
meant to be edited -- by the step editor, by hand, or by the assistant itself.
"""
import os
import re
import json
import time
import threading

import controls
import stopper

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
RECORDINGS_DIR = (getattr(controls, "RECORDINGS_DIR", None)
                  or os.path.join(PROJECT_DIR, "recordings"))
os.makedirs(RECORDINGS_DIR, exist_ok=True)

# 2 added the "check" and "code" step kinds and per-step retries, on_failure,
# save_as and wait_after. Version 1 files run exactly as they always did.
FORMAT_VERSION = 2

# Steps that only look at something. They are kept, because a later step often
# depends on the app being in the state the look confirmed, but they are the
# first thing offered for deletion in the editor.
_OBSERVER_TOOLS = {
    "desktop_map_active_window", "desktop_read_window", "desktop_list_windows",
    "browser_map_dom", "browser_list_clickable_items", "browser_get_page_text",
    "list_open_windows", "get_screen_analysis", "read_screen_text",
    "get_mouse_position", "browser_status", "get_system_status",
}

# Steps after which the screen genuinely needs a moment to catch up. Anything
# not in here is a read or a lookup, and pausing after those is pure waiting.
_CHANGES_SCREEN = {
    "desktop_open_app", "smart_open", "desktop_click_item_by_index",
    "desktop_type_item_by_index", "desktop_find_and_click", "desktop_focus_window",
    "desktop_scroll", "app_search", "click_at", "double_click_at", "right_click_at",
    "press_key", "press_hotkey", "type_text_into_active_window", "scroll_screen",
    "browser_go_to", "browser_click_item_by_index", "browser_click_id",
    "browser_type_id", "browser_type_active", "browser_press_key",
    "browser_search_google", "browser_search_youtube", "browser_open",
    "split_screen_setup", "close_active_window",
}

# Never worth replaying: recording and unrecording are not part of the job.
_NEVER_RECORD = {"start_recording", "stop_recording", "cancel_recording",
                 "list_macros", "run_macro"}


# ================================================================
# THE RECORDER
# ================================================================
class _Recorder:
    """
    Watches call_tool and writes down what happened.

    There is deliberately only one of these. Recording two things at once is
    not a feature anybody wants, and a global flag is what lets the hook in
    call_tool cost nothing when it is off.
    """

    def __init__(self):
        self._lock = threading.RLock()
        self.active = False
        self.name = ""
        self.steps = []
        self.started_at = 0.0
        # Replaying a macro also goes through call_tool. Without this, running
        # a macro while recording would record the macro running itself.
        self.suspended = 0

    def start(self, name):
        with self._lock:
            self.active = True
            self.name = name.strip() or "untitled"
            self.steps = []
            self.started_at = time.time()
            self.suspended = 0

    def add(self, step):
        """Takes a step from the input recorder, which watches you rather than me."""
        with self._lock:
            if not self.active or self.suspended:
                return
            step.setdefault("at", round(time.time() - self.started_at, 2))
            self.steps.append(step)

    def stop(self):
        with self._lock:
            self.active = False
            return list(self.steps)

    def cancel(self):
        with self._lock:
            self.active = False
            self.steps = []

    def observe(self, tool_name, args, result):
        """Called for every tool the assistant runs while recording is on."""
        with self._lock:
            if not self.active or self.suspended or tool_name in _NEVER_RECORD:
                return
            self.steps.append({
                "tool": tool_name,
                "args": _jsonable(args),
                "result": str(result)[:400],
                "at": round(time.time() - self.started_at, 2),
                "descriptor": _descriptor_for(tool_name, args),
            })


_recorder = _Recorder()


class suspended:
    """`with macros.suspended():` -- runs tools without recording them."""

    def __enter__(self):
        with _recorder._lock:
            _recorder.suspended += 1

    def __exit__(self, *_exc):
        with _recorder._lock:
            _recorder.suspended = max(0, _recorder.suspended - 1)
        return False


def observe(tool_name, args, result):
    """The hook call_tool uses. Cheap and silent when nothing is recording."""
    if _recorder.active:
        try:
            _recorder.observe(tool_name, args, result)
        except Exception as e:
            print(f"[Macros] could not record {tool_name}: {e}")


def is_recording() -> bool:
    return _recorder.active


def recorded_so_far():
    return list(_recorder.steps)


def _jsonable(value):
    """Arguments have to survive a round trip through JSON to be editable."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _descriptor_for(tool_name, args):
    """
    Captures WHAT an index referred to, at the moment it still means something.

    desktop_click_item_by_index(3) is only meaningful against the listing that
    produced it. desktop.py keeps that listing, so this reaches in and takes
    the entry, which survives on its own.
    """
    if tool_name not in ("desktop_click_item_by_index", "desktop_type_item_by_index"):
        return None
    try:
        import registry
        index = int(args.get("index", 0))
        # The descriptor lives in whichever plugin produced the listing. Asking
        # for it by name rather than importing a module means a replacement
        # desktop plugin keeps recordings working, as long as it shares the
        # same list under the same key.
        elements = registry.shared("desktop", "last_elements", [])
        if 1 <= index <= len(elements):
            found = dict(elements[index - 1])
            # The pixel box is recorded for diagnosis only; replay never uses
            # it, because that is the part that goes stale.
            found.pop("rect", None)
            return found
    except Exception:
        pass
    return None


# ================================================================
# TURNING A RECORDING INTO A MACRO
# ================================================================
# Guessing which values are worth opening up. These are only suggestions --
# nothing becomes a slot until it is confirmed in the editor.
_LIKELY_SLOT = re.compile(
    r"^\s*(?:\d{1,2}[:.]\d{2}\s*(?:am|pm)?"      # times
    r"|\d{1,4}"                                   # bare numbers
    r"|[A-Za-z]:[\\/].+"                          # windows paths
    r"|https?://\S+)\s*$",                        # urls
    re.IGNORECASE)

_SLOTTABLE_ARGS = {"query", "text", "goal", "url", "filename", "path", "message",
                   "city", "name", "content", "keyword", "app_name", "title"}


# ================================================================
# CONDENSING - what was recorded vs what was meant
# ================================================================
# Two things a raw recording gets wrong, both of which make the saved macro
# look like nonsense to the person who just performed it.
#
# TYPING ARRIVES IN PIECES. The input recorder flushes typed characters into a
# step after a short idle gap, so one URL typed while watching autocomplete
# comes out as "mus", "ic.app", "le.com" -- three steps, and worse, three
# separate slots to fill in. Nothing happened between them, so they were one
# piece of typing and are put back together here.
#
# THE START MENU IS NOT A DURABLE STEP. "Click Start, type an app name, press
# enter" is how a person launches something, but replayed literally it needs
# the Start button to be findable, the menu to be focused, and the search
# results to land in the same order. There is already a tool that does exactly
# that job in one call and survives all three: smart_open. So the idiom is
# recognised and rewritten, which is the difference between this macro working
# and not.


def _merge_typing(steps):
    """Puts typing back together that the idle-flush split apart."""
    merged = []
    for step in steps:
        previous = merged[-1] if merged else None
        if (previous is not None
                and step.get("tool") == "type_text_into_active_window"
                and previous.get("tool") == "type_text_into_active_window"):
            previous["args"]["text"] = (previous["args"].get("text", "")
                                        + step["args"].get("text", ""))
            continue
        merged.append(step)
    return merged


def _is_start_button(descriptor):
    if not descriptor:
        return False
    if (descriptor.get("automation_id") or "").strip() == "StartButton":
        return True
    name = (descriptor.get("real_name") or descriptor.get("name") or "").strip().lower()
    return name == "start" and not (descriptor.get("window") or "").strip()


def _rewrite_launches(steps):
    """Collapses 'click Start, type a name, press enter' into one smart_open."""
    out = []
    index = 0
    while index < len(steps):
        step = steps[index]
        following = steps[index + 1] if index + 1 < len(steps) else None

        if (step.get("tool") == "desktop_click_item_by_index"
                and _is_start_button(step.get("descriptor"))
                and following is not None
                and following.get("tool") == "type_text_into_active_window"
                and (following.get("args") or {}).get("text", "").strip()):

            consumed = 2
            after = steps[index + 2] if index + 2 < len(steps) else None
            if after is not None and after.get("tool") == "press_key" \
                    and (after.get("args") or {}).get("key") == "enter":
                consumed = 3

            out.append({
                "tool": "smart_open",
                "args": {"target": following["args"]["text"].strip()},
                "at": step.get("at"),
                "descriptor": None,
                "result": "",
                "source": step.get("source", "you"),
                "rewritten_from": "the Start menu",
            })
            index += consumed
            continue

        out.append(step)
        index += 1
    return out


def condense(steps):
    """Both rewrites, in the order they have to happen.

    Typing is joined first: the launch idiom looks for one typed step after the
    Start click, and before merging that is three."""
    return _rewrite_launches(_merge_typing([dict(s) for s in steps]))


def build(name, steps, description=""):
    """
    Turns raw recorded steps into a macro ready to be saved.

    Almost nothing is thrown away. Index calls are rewritten to descriptors and
    values that look like they vary are proposed as slots, but the only steps
    that disappear are the ones condense() folds into a single better one, and
    the editor shows what it did.
    """
    steps = condense(steps)
    macro = {
        "version": FORMAT_VERSION,
        "name": name,
        "description": description or f"Does the '{name}' job, recorded from a real run.",
        "triggers": sorted({w for w in re.findall(r"[a-z]{4,}", name.lower())}),
        "slots": [],
        "steps": [],
    }

    proposed = {}
    for raw in steps:
        if is_das_itself(raw.get("descriptor")):
            continue                     # a click on Das's own window is never part of the job
        step = {
            "tool": raw["tool"],
            "args": dict(raw.get("args") or {}),
            "mode": "fixed",
            "observer": raw["tool"] in _OBSERVER_TOOLS,
        }

        for carried in ("picture", "fragile", "source", "rewritten_from", "in_window"):
            if raw.get(carried):
                step[carried] = raw[carried]

        descriptor = raw.get("descriptor")
        if descriptor:
            # The index is replaced, not kept: it is the part that expires.
            step["args"].pop("index", None)
            step["target"] = {
                "type": descriptor.get("type"),
                "name": descriptor.get("name"),
                "real_name": descriptor.get("real_name"),
                "automation_id": descriptor.get("automation_id"),
                "window": descriptor.get("window"),
                "ordinal": descriptor.get("ordinal", 0),
                "source": descriptor.get("source", "uia"),
                "center": descriptor.get("center"),
            }
            if descriptor.get("point_in"):
                step["target"]["point_in"] = list(descriptor["point_in"])
            if descriptor.get("in_window"):
                step["target"]["in_window"] = descriptor["in_window"]

        for key, value in list(step["args"].items()):
            if not isinstance(value, str) or not value.strip():
                continue
            if key in _SLOTTABLE_ARGS or _LIKELY_SLOT.match(value):
                slot = _unique_slot(key, proposed)
                proposed[slot] = {"name": slot, "label": _label_for(key, step["tool"]),
                                  "default": value, "example": value}
                step["args"][key] = "{{" + slot + "}}"

        # The description is written AFTER the slots are cut, so it says
        # "Search for {{query}}" rather than quoting whatever was typed the day
        # it was recorded. Replay fills the slots back in, so the transcript
        # reports what this run actually did instead of what the first one did.
        step["note"] = _describe_step(step["tool"], step["args"],
                                      raw.get("descriptor") or {})

        macro["steps"].append(step)

    macro["slots"] = list(proposed.values())
    return macro


_SLOT_ONLY_RE = re.compile(r"^\{\{(\w+)\}\}$")


def _join_texts(first, second, slots, notes):
    """
    Concatenates two typed fragments, collapsing their slots as well.

    If both fragments are whole slots -- which is what the recorder produces,
    since every typed step gets one -- the second slot's default is folded into
    the first and the second is dropped. Otherwise the text is simply joined.
    """
    left = _SLOT_ONLY_RE.match(first or "")
    right = _SLOT_ONLY_RE.match(second or "")

    if left and right and left.group(1) in slots and right.group(1) in slots:
        keep, drop = slots[left.group(1)], slots.pop(right.group(1))
        keep["default"] = f"{keep.get('default', '')}{drop.get('default', '')}"
        keep["example"] = keep["default"]
        notes.append(f"joined the typing that became '{keep['default']}' back into "
                     f"one step and one slot")
        return first

    return f"{first or ''}{second or ''}"


def repair(macro):
    """
    Applies condense()'s rewrites to a macro that was already built and saved.

    Re-recording to get the benefit of a fix is a bad trade when the recording
    itself was fine and only the interpretation of it was wrong. This works on
    the saved form -- slot references and all -- so an existing macro can be
    mended in place.

    Returns (macro, notes). Notes are what changed, in plain words, so the
    panel can tell the user rather than silently rewriting their work.
    """
    notes = []
    slots = {s["name"]: dict(s) for s in macro.get("slots", [])}
    steps = [dict(s) for s in macro.get("steps", [])]

    # ---- typing that was split by the idle flush --------------------------
    merged = []
    for step in steps:
        previous = merged[-1] if merged else None
        if (previous is not None
                and step.get("kind", "act") == "act"
                and previous.get("kind", "act") == "act"
                and step.get("tool") == "type_text_into_active_window"
                and previous.get("tool") == "type_text_into_active_window"):
            previous.setdefault("args", {})["text"] = _join_texts(
                previous.get("args", {}).get("text", ""),
                step.get("args", {}).get("text", ""), slots, notes)
            continue
        merged.append(step)

    # ---- the Start menu, which cannot be replayed as clicks ---------------
    rebuilt = []
    index = 0
    while index < len(merged):
        step = merged[index]
        following = merged[index + 1] if index + 1 < len(merged) else None

        if (step.get("tool") == "desktop_click_item_by_index"
                and _is_start_button(step.get("target"))
                and following is not None
                and following.get("tool") == "type_text_into_active_window"
                and (following.get("args") or {}).get("text", "").strip()):

            consumed = 2
            after = merged[index + 2] if index + 2 < len(merged) else None
            if after is not None and after.get("tool") == "press_key" \
                    and (after.get("args") or {}).get("key") == "enter":
                consumed = 3

            what = following["args"]["text"].strip()
            rebuilt.append({
                "tool": "smart_open",
                "args": {"target": what},
                # Deliberately fixed even if the click it replaces had been set
                # to 'let the assistant work it out'. That setting is what you
                # reach for when a step keeps failing, and this step is the
                # reason it kept failing. One reliable call beats a planner.
                "mode": "fixed",
                "observer": False,
                "source": step.get("source", "you"),
                "rewritten_from": "the Start menu",
                "note": f"Open {what}",
            })
            notes.append(f"replaced 'click Start, type, enter' with one smart_open "
                         f"step -- the Start button is not inside any window, so it "
                         f"could never be found again by name")
            if step.get("mode") == "ai":
                notes.append("set that step back to fixed, since it no longer needs "
                             "the assistant to work it out")
            index += consumed
            continue

        rebuilt.append(step)
        index += 1

    # ---- slots nothing refers to any more ---------------------------------
    referenced = set()
    for step in rebuilt:
        blob = json.dumps({k: v for k, v in step.items() if k != "picture"})
        referenced.update(name for name, _filter in _SLOT_RE.findall(blob))
    dropped = [name for name in slots if name not in referenced]
    for name in dropped:
        slots.pop(name)
    if dropped:
        notes.append(f"removed {len(dropped)} slot(s) nothing used any more")

    macro = dict(macro)
    macro["steps"] = rebuilt
    macro["slots"] = list(slots.values())
    return macro, notes


def repair_macro(name: str) -> str:
    """Mends a recorded macro that does not replay properly, without re-recording it:
    joins typing that was split into several steps, and replaces a recorded Start-menu
    launch with a single step that opens the app directly. Use this when a macro
    reports that it could not find something like 'Start' on screen."""
    try:
        macro = load(path_for(name))
    except Exception as e:
        return f"Could not open a macro called '{name}': {e}"

    fixed, notes = repair(macro)
    if not notes:
        return f"'{name}' did not need mending -- nothing in it matched a known problem."

    save(fixed)
    return (f"Mended '{name}':\n- " + "\n- ".join(notes)
            + f"\nIt now has {len(fixed['steps'])} steps and "
              f"{len(fixed['slots'])} slot(s).")


def _unique_slot(key, existing):
    slot = re.sub(r"[^a-z0-9_]", "_", key.lower()) or "value"
    if slot not in existing:
        return slot
    n = 2
    while f"{slot}_{n}" in existing:
        n += 1
    return f"{slot}_{n}"


def _label_for(key, tool):
    pretty = key.replace("_", " ")
    return f"{pretty.capitalize()} for {tool.replace('_', ' ')}?"


def _describe_step(tool, args, descriptor=None):
    """A plain-English line for someone who will never read the JSON."""
    args = args or {}
    descriptor = descriptor or {}

    if descriptor.get("name"):
        what = f"'{descriptor['name']}'"
        if tool == "desktop_type_item_by_index":
            return f"Type {args.get('text', '')} into {what}"
        return f"Click {what}"
    if tool == "desktop_open_app":
        return f"Open {args.get('app_name', 'an app')}"
    if tool in _OBSERVER_TOOLS:
        return f"Look at what is on screen ({tool.replace('_', ' ')})"

    shown = ", ".join(f"{k}={v}" for k, v in list(args.items())[:2])
    return f"{tool.replace('_', ' ')}" + (f" with {shown}" if shown else "")


# ================================================================
# SAVING AND LOADING
# ================================================================
def slug(name):
    cleaned = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    return cleaned or "macro"


def path_for(name):
    return os.path.join(RECORDINGS_DIR, f"{slug(name)}.json")


def shots_dir(name):
    """Where a recording's step pictures live, beside its JSON."""
    return os.path.join(RECORDINGS_DIR, f"{slug(name)}_steps")


def save(macro) -> str:
    target = path_for(macro["name"])
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(macro, handle, indent=2)
    return target


def load(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def delete(name) -> bool:
    target = path_for(name)
    if not os.path.isfile(target):
        return False
    try:
        from send2trash import send2trash
        send2trash(target)
    except Exception:
        os.remove(target)
    return True


def all_macros():
    """Every saved macro, as (macro_dict, path)."""
    found = []
    for filename in sorted(os.listdir(RECORDINGS_DIR)):
        if not filename.endswith(".json"):
            continue
        full = os.path.join(RECORDINGS_DIR, filename)
        try:
            found.append((load(full), full))
        except Exception as e:
            print(f"[Macros] {filename} could not be read: {e}")
    return found


# ================================================================
# MAKING A MACRO CALLABLE
# ================================================================
def _make_callable(macro, path):
    """
    Builds a real function with real named parameters, one per slot.

    It matters that this is a genuine signature rather than **kwargs: the
    registry reads it to price the tool, ollama reads it to build the schema
    the model is shown, and call_tool reads it to catch missing arguments. A
    macro should be indistinguishable from a hand-written tool at that level.
    """
    slots = macro.get("slots", [])
    params = ", ".join(f"{s['name']}: str = {json.dumps(s.get('default', ''))}"
                       for s in slots)
    doc = _docstring(macro)

    function_name = slug(macro["name"])
    forwarded = ", ".join("{0}={0}".format(s["name"]) for s in slots)

    namespace = {"_run": lambda **kwargs: run(macro, kwargs)}
    source = (f"def {function_name}({params}) -> str:\n"
              f"    return _run({forwarded})\n")
    exec(source, namespace)                                  # noqa: S102
    func = namespace[function_name]
    func.__doc__ = doc
    return func


def _docstring(macro):
    lines = [macro.get("description") or f"Runs the recorded '{macro['name']}' job."]
    steps = [s for s in macro.get("steps", []) if not s.get("observer")]
    if steps:
        lines.append("Recorded steps: "
                     + "; ".join(s.get("note") or s.get("tool") or s.get("kind", "step")
                                 for s in steps[:6])
                     + ("..." if len(steps) > 6 else ""))
    for s in macro.get("slots", []):
        lines.append(f"{s['name']}: {s.get('label', s['name'])} "
                     f"(for example {s.get('example', '')!r})")
    return "\n".join(lines)


def load_all():
    """What registry.py asks for: (name, callable, path) for every macro."""
    out = []
    for macro, path in all_macros():
        try:
            out.append((slug(macro["name"]), _make_callable(macro, path), path))
        except Exception as e:
            print(f"[Macros] '{macro.get('name')}' could not be made callable: {e}")
    return out


# ================================================================
# REPLAY
# ================================================================
# A slot reference, optionally with a filter: {{song}} or {{song|url}}.
#
# The filter exists because a slot dropped into a URL is not the same as a slot
# dropped into a text box. "all of me" typed into an address bar as
# search?term=all of me is not a URL at all -- the spaces make the browser
# treat the whole thing as a search query and the navigation never happens.
_SLOT_RE = re.compile(r"\{\{(\w+)(?:\|(\w+))?\}\}")


def _apply_filter(text, name):
    if name == "url":
        from urllib.parse import quote
        return quote(str(text), safe="")
    return str(text)


def _fill(value, values):
    if isinstance(value, str):
        def replace(match):
            name, filter_name = match.group(1), match.group(2)
            if name not in values:
                return match.group(0)
            return _apply_filter(values[name], filter_name)
        return _SLOT_RE.sub(replace, value)
    if isinstance(value, dict):
        return {k: _fill(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, values) for v in value]
    return value


def _resolve_index(target, timeout: float = None):
    """
    Finds the number a recorded control has NOW, waiting for it to turn up.

    Rather than reaching into desktop.py's internals, this re-runs the normal
    mapping tool -- the same call the recording was made against -- and then
    matches the stored descriptor against the fresh listing. Automation id
    first, because names get translated and retitled; the visible name second.

    The waiting is the important part. Almost every unrepeatable macro failure
    is the same failure: the control was going to exist, and the replay looked
    a few hundred milliseconds too early. A person demonstrating the job never
    notices, because they wait for the screen without thinking about it. One
    attempt turns that into a coin toss; polling until a deadline turns it back
    into the thing that always works.
    """
    if timeout is None:
        timeout = float(getattr(controls, "MACRO_RESOLVE_TIMEOUT", 8.0))

    deadline = time.time() + max(0.0, timeout)
    interval = float(getattr(controls, "MACRO_RESOLVE_INTERVAL", 0.5))

    while True:
        found = _resolve_index_once(target)
        if found is not None or time.time() >= deadline:
            return found
        if not stopper.sleep(interval):
            return None


def is_das_itself(target) -> bool:
    """True for a recorded click on one of Das's own windows."""
    if not target:
        return False
    window = str(target.get("window") or "")
    automation_id = str(target.get("automation_id") or "")
    if window.startswith("Das Assistant") or window.endswith("- Das Assistant") \
            or window.endswith(" island"):
        return True
    # Every Qt app's controls have ids starting "QApplication." -- that alone
    # said "Das" for OBS, Telegram, any Qt app, and their clicks were dropped
    # from the recording. Das's own windows carry Das's own class names.
    return automation_id.startswith("QApplication.") and \
        bool(_DAS_CLASSES & set(automation_id.split(".")))


# Class names only Das's windows have (ui/), as they show up in Qt automation ids.
_DAS_CLASSES = {"RecordingBar", "Island", "ChatPage", "SkillsPage", "TeachPage", "ModelsPage",
                "SettingsPage", "CommunityPage", "FlowEditor", "StepsPanel", "Composer",
                "AssistantMessage", "UserMessage", "TeachCard", "TaskCard", "PluginCard",
                "AlarmsCard", "ArgumentForm", "_Toast", "_TaskStepRow", "_StepRow"}


def _spot_in(target, index):
    """(x, y) of the recorded spot inside the control found at `index`, or None."""
    import registry
    fraction = target.get("point_in")
    if not fraction:
        return None
    elements = registry.shared("desktop", "last_elements", []) or []
    if not 0 < index <= len(elements):
        return None
    rect = elements[index - 1].get("rect")
    if not rect:
        return None
    left, top, right, bottom = rect
    return (int(left + (right - left) * float(fraction[0])),
            int(top + (bottom - top) * float(fraction[1])))


def _name_skeleton(name) -> str:
    """A name without what changes from run to run: times, dates, counts, marks.
    'Clock 02:40 19-12-2026' and 'Clock 16:05 20-12-2026' are the same control."""
    import inputrecorder
    text = inputrecorder.clean_name(name).lower()
    return " ".join(re.findall(r"[a-z]+", text))


def _resolve_index_once(target):
    """One look at the current screen for a recorded control."""
    import registry

    if not registry.have("desktop_map_active_window"):
        return None          # no desktop plugin installed; nothing to resolve against

    registry.call("desktop_map_active_window", window_title=target.get("window") or None)
    elements = registry.shared("desktop", "last_elements", [])

    wanted_id = (target.get("automation_id") or "").strip()
    wanted_name = (target.get("real_name") or target.get("name") or "").strip().lower()
    wanted_type = target.get("type")

    wanted_skeleton = _name_skeleton(wanted_name)

    def same_name(element, loose):
        name = (element.get("real_name") or element.get("name") or "").strip().lower()
        if loose:
            # Third pass: the name with its times and numbers taken out.
            return bool(wanted_skeleton) and _name_skeleton(name) == wanted_skeleton
        return bool(wanted_name) and name == wanted_name

    # An id several controls share (every tray icon is "SystemTrayIcon") says
    # which kind of thing, not which one: then the name has to agree as well.
    shared_id = wanted_id and sum(1 for e in elements
                                  if (e.get("automation_id") or "") == wanted_id) > 1

    for pass_number in (1, 2, 3):
        seen = 0
        for position, element in enumerate(elements, start=1):
            if wanted_type and element.get("type") != wanted_type:
                continue
            if pass_number == 1:
                if not wanted_id or (element.get("automation_id") or "") != wanted_id:
                    continue
                if shared_id and not (same_name(element, False) or same_name(element, True)):
                    continue
            elif not same_name(element, pass_number == 3):
                continue
            if seen == target.get("ordinal", 0):
                return position
            seen += 1
        # A window that legitimately has fewer of the thing than when it was
        # recorded: take the first match rather than failing outright.
        for position, element in enumerate(elements, start=1):
            if wanted_type and element.get("type") != wanted_type:
                continue
            if pass_number == 1 and wanted_id and not shared_id and \
                    (element.get("automation_id") or "") == wanted_id:
                return position
            if pass_number > 1 and same_name(element, pass_number == 3):
                return position
    return None


# ================================================================
# STEP KINDS AND OPTIONS
# ================================================================
# What a step can be. The step editor lists these, the builder writes them, and
# run_flow() below carries them out -- one vocabulary everywhere a skill is made
# of steps, so every skill made in the app can be opened and read step by step.
STEP_KINDS = {
    "act": "Use a skill",
    "wait": "Pause",
    "wait_for": "Wait for something to appear",
    "choose": "Look and choose",
    "check": "Check that it worked",
    "code": "Run Python code",
}

ON_FAILURE = [("stop", "Stop here"), ("continue", "Carry on anyway"),
              ("ai", "Let the assistant work it out")]


class StepResult:
    """What one step did, for the transcript, the live view and the auditor."""

    __slots__ = ("number", "note", "kind", "status", "result", "seconds", "attempts", "how")

    def __init__(self, number, note, kind):
        self.number = number
        self.note = note
        self.kind = kind
        self.status = "running"          # running | done | failed | skipped
        self.result = ""
        self.seconds = 0.0
        self.attempts = 0
        self.how = ""

    def as_dict(self):
        return {"number": self.number, "note": self.note, "kind": self.kind,
                "status": self.status, "result": self.result[:600],
                "seconds": round(self.seconds, 2), "attempts": self.attempts, "how": self.how}

    def line(self):
        how = f" ({self.how})" if self.how else ""
        if self.status == "failed":
            return f"{self.number}. {self.note} -- FAILED: {self.result[:200]}{how}"
        if self.status == "skipped":
            return f"{self.number}. {self.note} -- skipped: {self.result[:160]}"
        return f"{self.number}. {self.note} -> {self.result[:160]}{how}"


def _default_on_failure(macro):
    # Recordings made before steps had options carried on after a failure, and
    # still do. Anything built since stops, because step three typing into the
    # wrong window after step two failed is worse than stopping.
    return "continue" if int(macro.get("version", 1)) < 2 else "stop"


# A fill-in that is a path arrives in a code step as text that also works as a
# path. Builders write folder.exists(), folder / "pdfs" and folder.iterdir() on
# what is a str; measured, that was the commonest way a new skill's first try
# failed ("'str' object has no attribute 'exists'"). str's own methods win, so
# folder.replace(...) is still text replacement, never a rename.
_PATH_TEXT = """class _PathText(str):
    def __getattr__(self, name):
        import pathlib
        return getattr(pathlib.Path(self), name)

    def __truediv__(self, other):
        import pathlib
        return pathlib.Path(self) / other
"""
_LOOKS_LIKE_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")


def _variables_preamble(filled):
    lines = []
    paths = False
    for name, value in filled.items():
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(name)):
            if isinstance(value, str) and _LOOKS_LIKE_PATH.match(value.strip()):
                lines.append(f"{name} = _PathText({value.strip()!r})")
                paths = True
            else:
                lines.append(f"{name} = {str(value)!r}")
    if not lines:
        return ""
    return (_PATH_TEXT if paths else "") + "\n".join(lines) + "\n"


# ================================================================
# RUNNING A FLOW
# ================================================================
def run_flow(macro, values=None, progress=None, start_at=1, only=None, cancelled=None):
    """
    Carries out a skill made of steps. Returns (results, values).

    progress(index, step_result) is called as each step starts and finishes,
    which is what lets the step editor light steps up as they run. start_at and
    only run part of it -- "run from here" and "run this step".

    The values arrive as one dict rather than as **kwargs on purpose: a slot
    called 'path' must not collide with a parameter of this function.
    """
    import registry
    from agent import call_tool

    functions = registry.FUNCTIONS
    if isinstance(macro, str):
        macro = load(path_for(macro))
    values = values or {}
    filled = {s["name"]: values.get(s["name"], s.get("default", ""))
              for s in macro.get("slots", [])}
    filled.update({k: v for k, v in values.items() if k not in filled})
    default_failure = _default_on_failure(macro)
    results = []

    def report(result):
        if progress is not None:
            try:
                progress(result.number - 1, result)
            except Exception:
                pass

    rescue_failed = False                # a live rescue already failed in this replay
    # Esc on the real keyboard stops a replay; so does Stop, or closing the editor.
    with suspended(), stopper.work(esc=True):
        for number, step in enumerate(macro.get("steps", []), start=1):
            if number < start_at or (only is not None and number != only):
                continue
            if (cancelled is not None and cancelled()) or stopper.requested():
                break
            kind = step.get("kind", "act")
            note = _fill(step.get("note") or step.get("tool") or STEP_KINDS.get(kind, "step"),
                         filled)
            result = StepResult(number, note, kind)
            if step.get("skip"):
                result.status, result.result = "skipped", "switched off in the editor"
                results.append(result)
                report(result)
                continue

            report(result)
            began = time.time()
            ok, text, details = _run_step(step, kind, filled, functions, call_tool, registry)
            result.seconds = time.time() - began
            result.attempts = int(details.get("attempts", 1))
            result.how = details.get("how", "")

            on_failure = step.get("on_failure") or default_failure
            if ok is False and on_failure == "ai" and kind != "wait" and not rescue_failed:
                goal = _fill(step.get("goal") or note, filled)
                runner = functions.get("run_task")
                if runner is not None:
                    rescued = call_tool("run_task", runner, {"goal": goal})
                    if "Result: everything worked" in str(rescued):
                        ok, text = True, str(rescued)
                        result.how = "worked out live after it failed"
                    else:
                        # One failed rescue means the replay is off track (the
                        # screen is not what was recorded); a planner run for
                        # every later step would only repeat that, at a model
                        # call or ten each.
                        rescue_failed = True

            result.status = "done" if ok else ("skipped" if ok is None else "failed")
            result.result = str(text)
            results.append(result)
            report(result)

            if ok:
                filled[f"step{number}"] = str(text)[:2000]
                if step.get("save_as"):
                    filled[str(step["save_as"]).strip()] = str(text)[:2000]

            # Only pause after something that changed the screen. A flat pause
            # after every step cost four tenths of a second per step for reads
            # that changed nothing -- on a ten step macro, four seconds of nothing.
            wait_after = step.get("wait_after")
            if wait_after in (None, ""):
                wait_after = (float(getattr(controls, "MACRO_STEP_PAUSE", 0.4))
                              if kind == "act" and registry.changes_screen(step.get("tool"))
                              else 0.0)
            if float(wait_after or 0) > 0:
                stopper.sleep(min(float(wait_after), 60.0))

            if result.status == "failed" and on_failure == "stop":
                break
    return results, filled


def _run_step(step, kind, filled, functions, call_tool, registry):
    """(ok, text, details) for one step. ok is None for a step with nothing to do."""
    if kind in ("wait", "wait_for", "choose"):
        if ((kind == "wait_for" and not _fill(step.get("text", ""), filled).strip())
                or (kind == "choose" and not _fill(step.get("looking_for", ""), filled).strip())):
            # Never finished in the editor: not a failure, said out loud.
            return None, ("nothing was filled in for it. Open the steps and say what to "
                          "look for, or delete it."), {}
        outcome, failed = _run_special(kind, step, filled)
        return (not failed), outcome, {}

    if kind == "check":
        return _run_check(step, filled, functions, call_tool)

    if kind == "code":
        runner = functions.get("run_python_script")
        code = str(step.get("code") or "")
        if not code.strip():
            return None, "there is no code in this step yet", {}
        if runner is None:
            return False, "running code is switched off (the Code & Shell plugin)", {}
        arguments = {"code": _variables_preamble(filled) + code}
        home = _working_folder(filled)
        if home:
            arguments["working_dir"] = home
        outcome = call_tool("run_python_script", runner, arguments)
        return (not _failed(outcome)), str(outcome), {}

    if step.get("mode") == "ai":
        goal = _fill(step.get("goal") or step.get("note") or "", filled)
        runner = functions.get("run_task")
        if runner is None:
            return False, "run_task is switched off", {}
        outcome = call_tool("run_task", runner, {"goal": goal})
        worked = "Result: everything worked" in str(outcome)
        return worked, str(outcome)[:600], {"how": "worked out live"}

    tool = step.get("tool")
    if is_das_itself(step.get("target")):
        # Recordings made before Das stopped recording its own windows can hold a
        # click on its recording bar or main window. Replaying it clicked Das.
        return None, "skipped: this click was on Das itself, not part of the job", {}
    func = functions.get(tool)
    if func is None:
        return False, f"no skill called '{tool}' (switched off or removed)", {}

    args = _fill(dict(step.get("args") or {}), filled)
    target = step.get("target")
    if tool in ("click_at", "double_click_at", "right_click_at") and step.get("in_window"):
        moved = _in_its_window(step["in_window"])
        if moved:
            args["x"], args["y"] = moved
    changes = registry.changes_screen(tool)
    retries = step.get("retries")
    retries = (1 if changes else 0) if retries in (None, "") else max(0, int(retries))

    outcome, how = None, ""
    for attempt in range(1 + retries):
        if attempt:
            # A step that fails once and works the second time was a timing
            # problem, not a broken step -- the commonest reason a recording is
            # unrepeatable.
            if not stopper.sleep(float(getattr(controls, "MACRO_RETRY_PAUSE", 1.2))):
                break
        if target:
            index = _resolve_index(target, timeout=None if attempt == 0 else 2.0)
            if index is None:
                # The taskbar and the Start button are not inside any window, so
                # their remembered position is the only handle left. Reported as
                # "by position", never quietly.
                centre = _in_its_window(target.get("in_window")) or target.get("center")
                clicker = functions.get("click_at")
                if centre and clicker is not None \
                        and getattr(controls, "MACRO_CLICK_BY_POSITION", True):
                    outcome = call_tool("click_at", clicker,
                                        {"x": int(centre[0]), "y": int(centre[1])})
                    how = f"clicked by position {tuple(centre)} -- could not find it by name"
                    if not _failed(outcome):
                        return True, str(outcome), {"how": how, "attempts": attempt + 1}
                outcome = (f"'{target.get('name')}' is not on screen any more. Set this step "
                           f"to 'let the assistant work it out' if the app has changed.")
                continue
            args["index"] = index
            spot = _spot_in(target, index)
            if spot is not None and functions.get("click_at") is not None:
                # The click landed somewhere particular inside a big control (an
                # hour in a picker, a cell in a grid): click there, not its middle.
                outcome = call_tool("click_at", functions["click_at"],
                                    {"x": spot[0], "y": spot[1]})
                if not _failed(outcome):
                    return True, str(outcome), {"how": "clicked where you did inside it",
                                                "attempts": attempt + 1}
                continue
        outcome = call_tool(tool, func, args)
        if not _failed(outcome):
            if attempt:
                how = "worked on a retry"
            return True, str(outcome), {"how": how, "attempts": attempt + 1}
    return False, str(outcome), {"how": how, "attempts": 1 + retries}


def _in_its_window(placed):
    """
    (x, y) for a point recorded as a place inside a window, wherever that window
    is now -- or None when the window is not open. A recorded click by position
    used to miss as soon as the window had moved.
    """
    if not placed or not placed.get("title"):
        return None
    try:
        import uiautomation as auto
        window = auto.WindowControl(searchDepth=1, Name=placed["title"])
        if not window.Exists(0.5, 0.1):
            return None
        rect = window.BoundingRectangle
        dx, dy = placed["offset"]
        return int(rect.left + dx), int(rect.top + dy)
    except Exception:
        return None


def _working_folder(filled):
    """
    The folder a code step runs in: the first folder its fill-ins name.

    A script that renames to 'a.jpg' writes where it runs. Run on the Desktop,
    files asked for in one folder landed on the Desktop; run in the folder the
    request named, a relative name means that folder. A file's own folder
    counts when only a file was named.
    """
    for value in filled.values():
        text = str(value or "").strip().strip('"')
        if text and _LOOKS_LIKE_PATH.match(text):
            if os.path.isdir(text):
                return text
            if os.path.isfile(text):
                return os.path.dirname(text)
    return ""


def _names_only(text):
    """
    A check's expectation with any full path cut to its file name.

    A folder listing shows "backup_report.txt"; a check built as
    "backup_{{file}}" from a full path expects "backup_C:\\x\\report.txt",
    which no listing ever shows.
    """
    return re.sub(r"(?i)[a-z]:[\\/](?:[^\\/\s'\"]+[\\/])*", "", str(text))


def _run_check(step, filled, functions, call_tool):
    """A step that looks, and fails unless what it sees is right."""
    expect = _fill(str(step.get("expect") or ""), filled).strip()
    absent = _fill(str(step.get("expect_absent") or ""), filled).strip()
    if not expect and not absent:
        return None, "the check has nothing to look for yet", {}
    tool = step.get("tool")
    if tool:
        func = functions.get(tool)
        if func is None:
            return False, f"no skill called '{tool}' to check with", {}
        seen = str(call_tool(tool, func, _fill(dict(step.get("args") or {}), filled)))
    else:
        import surface
        seen = str(surface.read(step.get("surface")).get("listing") or "")
    lowered = seen.lower()
    if expect and expect.lower() not in lowered and \
            _names_only(expect).lower() not in lowered:
        return False, f"expected to see '{expect}', but it was not there: {seen[:240]}", {}
    if absent and absent.lower() in lowered:
        return False, f"'{absent}' is still there: {seen[:240]}", {}
    return True, f"confirmed: {expect or ('no ' + absent)}", {}


def run(macro, values=None):
    """
    Carries out a macro and reports what actually happened, step by step.

    Failures are not hidden: the report says which step went wrong and what it
    said, because a skill that quietly did four of its six steps is worse than
    one that admits it.
    """
    from pluginapi import Outcome

    if isinstance(macro, str):
        macro = load(path_for(macro))
    results, filled = run_flow(macro, values)
    slots = {s["name"] for s in macro.get("slots", [])}
    header = f"Ran '{macro['name']}'"
    shown = {k: v for k, v in filled.items() if k in slots}
    if shown:
        header += " with " + ", ".join(f"{k}={v!r}" for k, v in shown.items())
    failures = sum(1 for r in results if r.status == "failed")
    tail = ("\nEverything worked." if not failures
            else f"\n{failures} step(s) did not work -- report that honestly.")
    return Outcome(header + ":\n" + "\n".join(r.line() for r in results) + tail,
                   ok=not failures)


def _run_special(kind, step, filled):
    """
    The steps that are not tool calls. Returns (what happened, did it fail).

    These are the three things a recording needs that a replayed tool call
    cannot express: pausing, waiting for something specific, and deciding what
    to click after looking. The last is the one that makes a recording worth
    keeping -- search results are never in the same order twice, so a recorded
    "click row 3" is worthless, while "click whichever row is the song I asked
    for" holds up.
    """
    import surface

    if kind == "wait":
        seconds = float(step.get("seconds", 1.0))
        stopper.sleep(max(0.0, min(seconds, 120.0)))
        return f"waited {seconds:g}s", False

    if kind == "wait_for":
        text = _fill(step.get("text", ""), filled)
        if not text:
            return "no text was given to wait for", True
        result = surface.wait_for(text, float(step.get("timeout", 15)),
                                  step.get("surface"))
        return result, result.startswith("Waited")

    # kind == "choose"
    wanted = _fill(step.get("looking_for", ""), filled)
    if not wanted:
        return "nothing was specified to look for", True

    found = surface.read(step.get("surface"))
    number, label, why = surface.choose(wanted, found["items"],
                                        step.get("prefer_type"))
    if number is None:
        return why, True

    if step.get("then", "click") == "click":
        clicked = surface.click(number, found["kind"])
        if any(marker in clicked.lower() for marker in _FAILURE_MARKERS):
            return f"{why}, but clicking it failed: {clicked}", True
        return f"{why}; {clicked}", False
    return why, False


_FAILURE_MARKERS = ("failed", "could not", "cannot", "error", "not found",
                    "out of range", "no tool called", "unavailable")


def _failed(result) -> bool:
    # A plugin that said outright whether it worked is believed over the
    # wording -- "0 errors found" is a success that the markers below miss.
    ok = getattr(result, "ok", None)
    if ok is not None:
        return not ok
    lowered = str(result or "").lower()
    return any(marker in lowered for marker in _FAILURE_MARKERS)


# ================================================================
# TOOLS THE ASSISTANT ITSELF CAN CALL
# ================================================================
def start_recording(name: str) -> str:
    """Starts watching what YOU DO THROUGH ME so it can be saved as a reusable tool.
    Call this when the user says to record, remember, or learn a task. Then carry the
    job out yourself with your own tools, step by step, as they tell you what they
    want -- only the tools you actually call are recorded. Call stop_recording when
    they say it is finished."""
    if _recorder.active:
        return (f"Already recording '{_recorder.name}' "
                f"({len(_recorder.steps)} steps so far). Stop that one first.")
    _recorder.start(name)

    watching = ""
    if getattr(controls, "RECORD_YOUR_INPUT", True):
        try:
            import inputrecorder
            watching = inputrecorder.start(_recorder.add, shots_dir(name))
        except Exception as e:
            watching = f"(could not watch your clicks: {e})"
    # Being explicit here is not padding. The recorder watches tool calls, so a
    # job done with the user's own mouse produces an empty recording -- and an
    # empty recording is indistinguishable, from the outside, from the feature
    # being broken.
    return (f"Recording '{name}'. {watching} Do the job -- click and type normally, "
            f"or tell me to do it, either is captured. Movements are ignored; only "
            f"what you actually click and type is kept. Say stop when it is done.")


def stop_recording(name: str = None) -> str:
    """Stops recording and saves what was done as a new tool. The tool appears in
    the Tools panel awaiting approval, where its steps can be edited and any value
    that changes between runs can be opened up as a fill-in."""
    if not _recorder.active:
        return "Nothing is being recorded right now."

    try:
        import inputrecorder
        inputrecorder.stop()
        # The input recorder hands steps over on a worker thread, so the last
        # click may still be in flight when Stop is pressed.
        time.sleep(0.35)
    except Exception:
        pass

    final_name = name or _recorder.name
    steps = _recorder.stop()
    if not steps:
        return (f"Nothing was recorded for '{final_name}', so there is nothing to "
                f"save. I only record what I do myself -- if the job was done with "
                f"your own mouse and keyboard, I saw none of it. Start again and "
                f"tell me each step so I carry it out, and it will be captured.")

    macro = build(final_name, steps)
    doing = len([s for s in macro["steps"] if not s["observer"]])
    if not doing:
        # Everything captured was a look, not an action. Saving that produces a
        # tool that runs and changes nothing, which is worse than saving nothing
        # because it looks like it worked.
        return (f"'{final_name}' was not saved: everything I did was looking at the "
                f"screen, not acting on it. Record it again and tell me the actions "
                f"you want -- opening, clicking, typing, running something.")

    target = save(macro)

    import registry
    registry.reload_macros()

    slots = ", ".join(s["name"] for s in macro["slots"]) or "none"
    return (f"Saved '{final_name}' as a tool: {doing} steps, fill-ins: {slots}. "
            f"It is in the Tools panel awaiting approval -- open it to check the "
            f"steps and mark which values should change each time. ({target})")


def cancel_recording() -> str:
    """Throws away whatever is being recorded without saving it."""
    if not _recorder.active:
        return "Nothing is being recorded right now."
    name = _recorder.name
    try:
        import inputrecorder
        inputrecorder.stop()
    except Exception:
        pass
    _recorder.cancel()
    return f"Dropped the recording of '{name}'. Nothing was saved."


def list_macros() -> str:
    """Lists the tasks that have been recorded and can be replayed."""
    macros = all_macros()
    if not macros:
        return ("Nothing has been recorded yet. Say 'record how I do X' and then "
                "do it once.")
    lines = []
    for macro, _path in macros:
        slots = ", ".join(s["name"] for s in macro.get("slots", []))
        doing = len([s for s in macro.get("steps", []) if not s.get("observer")])
        lines.append(f"- {macro['name']}: {doing} steps"
                     + (f", fill-ins: {slots}" if slots else ""))
    return "Recorded tasks:\n" + "\n".join(lines)


def recording_status() -> str:
    """Says whether a recording is in progress and how much has been captured."""
    if not _recorder.active:
        return "Not recording."
    return (f"Recording '{_recorder.name}': {len(_recorder.steps)} steps so far "
            f"({', '.join(s['tool'] for s in _recorder.steps[-4:])}).")
