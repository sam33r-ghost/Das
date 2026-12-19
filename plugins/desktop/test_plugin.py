"""
Tests for the desktop plugin.

THE CONSTRAINT, AGAIN

Nothing in the default suite clicks, types, focuses or launches anything. This
plugin drives the machine it is running on: a check that clicked would click
whatever the person running the suite happens to have in front of them, and a
check that typed would type into it. That is not a risk worth any amount of
coverage.

So what is tested is every decision made BEFORE the click:

  * that the assistant refuses to map its own window, which is the bug that
    made the original list its own chat box and report that Spotify had
    nothing in it
  * that an out-of-range or un-mapped index is refused without touching the
    mouse
  * that a descriptor matches the control it came from and not a similar one
  * that the tree walk stays inside both of its budgets, checked against a
    synthetic tree deep and wide enough to blow past them
  * that the listing is published for macros to resolve against
  * that typing is refused when the target window is our own source in an
    editor

Mapping a real window is read-only and genuinely useful, but it costs seconds
and reads whatever is in front of the user, so it is opt-in:

    set PROJECTOS_TEST_DESKTOP=1 && python selftest.py
"""
import os
import time

import plugin as subject

LIVE = os.environ.get("PROJECTOS_TEST_DESKTOP") == "1"


class _swap:
    def __init__(self, name, value):
        self.name, self.value = name, value

    def __enter__(self):
        self.previous = getattr(subject, self.name)
        setattr(subject, self.name, self.value)
        return self.value

    def __exit__(self, *_exc):
        setattr(subject, self.name, self.previous)
        return False


class _Rect:
    def __init__(self, left=0, top=0, right=100, bottom=40):
        self.left, self.top, self.right, self.bottom = left, top, right, bottom

    def width(self):
        return self.right - self.left

    def height(self):
        return self.bottom - self.top


class _FakeNode:
    """
    A stand-in UI element, with the exact surface the walk actually touches:
    a sibling chain rather than a child list, plus BoundingRectangle and
    IsOffscreen.

    Children are generated ON DEMAND, and that is not an optimisation. The
    first version of this fixture built the tree eagerly -- thirty children,
    eight deep, which is 30^8 nodes -- and hung the suite building it before a
    single assertion ran. Generating lazily models an effectively unbounded
    tree for nothing, which is precisely the condition the budgets exist for.
    """

    def __init__(self, name="", control_type="Button", automation_id="",
                 breadth=0, depth=0, siblings=(), index=0):
        self.Name = name
        self.ControlTypeName = control_type
        self.AutomationId = automation_id
        self.IsOffscreen = False
        self.BoundingRectangle = _Rect()
        self._breadth = breadth
        self._depth = depth
        self._siblings = siblings
        self._index = index

    def GetFirstChildControl(self):
        if self._depth <= 0 or self._breadth <= 0:
            return None
        return _FakeNode(f"n{self._depth}-0", breadth=self._breadth,
                         depth=self._depth - 1,
                         siblings=(self._breadth, self._depth - 1), index=0)

    def GetNextSiblingControl(self):
        if not self._siblings:
            return None
        breadth, depth = self._siblings
        nxt = self._index + 1
        if nxt >= breadth:
            return None
        return _FakeNode(f"n{depth}-{nxt}", breadth=breadth, depth=depth,
                         siblings=self._siblings, index=nxt)


def _wide_deep_tree(breadth=30, depth=8):
    """A tree far past both budgets, so the walk has to stop rather than finish."""
    return _FakeNode("root", "Window", breadth=breadth, depth=depth)


# ================================================================
# WHICH WINDOW
# ================================================================
def _our_own_window_is_never_mapped():
    """
    The original bug: GetForegroundControl returns whatever has focus, and
    while the user is typing a command that is the assistant's own chat
    window. It listed its own text box and reported that Spotify was empty.
    """
    ignored = subject._setting("DESKTOP_IGNORED_WINDOW_KEYWORDS", [])
    if not ignored:
        return "fail", "no window keywords are ignored, so we can map ourselves"

    for title in ("OS Core Assistant (Local)", "Assistant Dashboard"):
        if not subject._is_ignored(title):
            return "fail", f"{title!r} would be mapped"
    for title in ("Spotify", "Untitled - Notepad", "Settings"):
        if subject._is_ignored(title):
            return "fail", f"an ordinary window {title!r} was wrongly ignored"
    return "pass", f"{len(ignored)} keyword(s) keep us out of our own window"


def _a_blank_title_is_ignored():
    """Windows with no title are shell furniture, not applications."""
    if not all(subject._is_ignored(t) for t in ("", "   ", None)):
        return "fail", "a blank window title was treated as a real window"
    return "pass", "blank titles are not mappable windows"


def _listing_windows_is_read_only_and_bounded():
    started = time.time()
    listing = subject.desktop_list_windows()
    elapsed = time.time() - started
    if not isinstance(listing, str):
        return "fail", "did not return a string"
    if elapsed > 3.0:
        return "fail", f"enumerating windows took {elapsed:.1f}s"
    return "pass", f"listed the open windows in {elapsed * 1000:.0f}ms"


# ================================================================
# THE TREE WALK
# ================================================================
def _the_walk_respects_its_time_budget():
    """
    Reading a property off a UI element is a cross-process call, and a real
    app has tens of thousands of them. Without a wall-clock budget the tool
    looks hung and the agent gives up.
    """
    if not hasattr(subject, "_walk_pruned"):
        return "skip", "this build has no _walk_pruned to check"

    tree = _wide_deep_tree()
    started = time.time()
    deadline = started + 0.3
    # Consumed with list(): _walk_pruned is a generator and does nothing at all
    # until something iterates it.
    walked = list(subject._walk_pruned(tree, deadline, max_nodes=10 ** 9,
                                       max_depth=99))
    elapsed = time.time() - started
    if elapsed > 2.0:
        return "fail", f"walked for {elapsed:.1f}s past a 0.3s deadline"
    return ("pass", f"stopped at the deadline after {len(walked)} nodes "
                    f"({elapsed * 1000:.0f}ms)")


def _the_walk_respects_its_node_budget():
    if not hasattr(subject, "_walk_pruned"):
        return "skip", "this build has no _walk_pruned to check"

    tree = _wide_deep_tree()
    found = list(subject._walk_pruned(tree, time.time() + 30, max_nodes=50,
                                      max_depth=99))
    if len(found) > 250:
        return "fail", f"returned {len(found)} nodes against a 50 node budget"
    return "pass", f"stopped at the node budget ({len(found)} nodes)"


def _both_budgets_are_configured():
    """Whichever comes first wins, so both have to actually be set."""
    seconds = subject._setting("DESKTOP_WALK_SECONDS", 0)
    nodes = subject._setting("DESKTOP_MAX_NODES", 0)
    depth = subject._setting("DESKTOP_WALK_MAX_DEPTH", 0)
    if not (0 < float(seconds) <= 30):
        return "fail", f"implausible wall-clock budget: {seconds}"
    if not (0 < int(nodes) <= 100000):
        return "fail", f"implausible node budget: {nodes}"
    if int(depth) < 8:
        return "fail", f"depth {depth} is too shallow for modern nested apps"
    return "pass", f"{seconds}s / {nodes} nodes / depth {depth}"


# ================================================================
# CLICKING BY NUMBER
# ================================================================
def _clicking_without_a_listing_is_refused():
    with _swap("_last_elements", []):
        out = subject.desktop_click_item_by_index(1)
    if "map_active_window first" not in out:
        return "fail", f"did not ask for a listing: {out!r}"
    return "pass", "refuses to click before anything has been mapped"


def _an_out_of_range_index_is_refused():
    fake = [{"name": "OK", "type": "Button", "automation_id": "ok",
             "source": "uia", "window": "Test"}]
    with _swap("_last_elements", fake):
        for index in (0, -1, 2, 99):
            out = subject.desktop_click_item_by_index(index)
            if "out of range" not in out:
                return "fail", f"index {index} was not refused: {out!r}"
    return "pass", "0, negative and past-the-end indices are all refused"


def _the_listing_is_one_based():
    """
    The numbered lists start at 1 and the model reaches for 0 out of habit.
    Index 1 must be the first element, not the second.
    """
    fake = [{"name": "First", "type": "Button", "automation_id": "a",
             "source": "uia", "window": "Test"},
            {"name": "Second", "type": "Button", "automation_id": "b",
             "source": "uia", "window": "Test"}]
    with _swap("_last_elements", fake):
        out = subject.desktop_click_item_by_index(0)
    if "out of range" not in out:
        return "fail", "index 0 was accepted, so the listing is not 1-based"
    return "pass", "index 0 is refused; the listing starts at 1"


# ================================================================
# DESCRIPTORS - what makes a recording survive
# ================================================================
def _a_descriptor_matches_its_own_control():
    node = _FakeNode(name="Add alarm", control_type="Button", automation_id="AddAlarmButton")
    descriptor = {"type": "Button", "automation_id": "AddAlarmButton",
                  "name": "Add alarm", "real_name": "Add alarm"}
    if not subject._matches(node, descriptor):
        return "fail", "a control did not match the descriptor taken from it"
    return "pass", "a descriptor matches the control it came from"


def _a_descriptor_rejects_a_similar_control():
    descriptor = {"type": "Button", "automation_id": "AddAlarmButton",
                  "name": "Add alarm", "real_name": "Add alarm"}
    wrong = [
        _FakeNode("Add alarm", "Text", "AddAlarmButton"),        # wrong type
        _FakeNode("Add alarm", "Button", "DeleteAlarmButton"),   # wrong id
    ]
    for node in wrong:
        if subject._matches(node, descriptor):
            return ("fail", f"matched the wrong control "
                            f"({node.ControlTypeName}/{node.AutomationId})")
    return "pass", "type and automation id both have to agree"


def _the_automation_id_beats_the_name():
    """
    An id is stable across relabelling and translation; a name is not. When
    there is an id it must be what decides, or a recording breaks the day the
    app is used in another language.
    """
    descriptor = {"type": "Button", "automation_id": "SubmitButton",
                  "name": "Submit", "real_name": "Submit"}
    renamed = _FakeNode("Absenden", "Button", "SubmitButton")
    if not subject._matches(renamed, descriptor):
        return "fail", "a renamed control with the same id did not match"
    return "pass", "the automation id decides when there is one"


def _the_listing_is_published_for_macros():
    """
    macros.py resolves a recorded "click item 3" back to a control descriptor
    through registry.shared. If nothing is published, every recording that
    clicks anything silently stops working.
    """
    import registry

    fake = [{"name": "Play", "type": "Button", "automation_id": "play",
             "source": "uia", "window": "Test"}]
    with _swap("_last_elements", fake), _swap("_last_window_title", "Test"), \
            _swap("_last_source", "uia"):
        subject._publish_listing()
        shared = registry.shared("desktop", "last_elements", None)

    if shared is None:
        return "fail", "nothing was published, so recordings cannot resolve"
    if not shared or shared[0].get("name") != "Play":
        return "fail", f"published the wrong thing: {shared}"
    if shared is fake:
        return "fail", "published the live list rather than a copy of it"
    return "pass", "the listing is published as plain data for macros"


def _a_recorded_click_becomes_a_durable_descriptor():
    """
    The end-to-end contract with macros.py, and the reason share() exists.

    A recording of "click item 2" is worthless tomorrow: the numbering comes
    from a fresh scan every time. macros resolves the index against what this
    plugin shared and keeps the CONTROL instead. If that link breaks, every
    recording that clicks anything silently stops working, and the failure
    looks like the app having changed rather than like a bug here.
    """
    import macros
    import registry

    app = registry.PLUGINS.get("desktop")
    if app is None:
        return "skip", "the plugin is not loaded"

    previous = app.shared("last_elements", [])
    app.share("last_elements", [
        {"name": "Play", "type": "Button", "automation_id": "playBtn",
         "source": "uia", "window": "Apple Music", "rect": (10, 20, 30, 40)},
        {"name": "Shuffle", "type": "Button", "automation_id": "shuffleBtn",
         "source": "uia", "window": "Apple Music"},
    ])
    try:
        found = macros._descriptor_for("desktop_click_item_by_index", {"index": 2})
        if not found or found.get("name") != "Shuffle":
            return "fail", f"index 2 did not resolve to the second control: {found}"
        if "rect" in found:
            return "fail", "kept the pixel box, which is the part that goes stale"
        if macros._descriptor_for("desktop_click_item_by_index", {"index": 9}) is not None:
            return "fail", "an out-of-range index produced a descriptor anyway"
    finally:
        app.share("last_elements", previous)
    return "pass", "a recorded click keeps the control, not the number"


# ================================================================
# THE GUARD
# ================================================================
def _typing_into_our_own_source_is_refused():
    """
    desktop_map_active_window will happily map the user's editor, and typing
    into one holding our source is how assistant.py was corrupted.
    """
    fake = [{"name": "Editor", "type": "Edit", "automation_id": "",
             "source": "uia", "window": "assistant.py - ProjectOS - PyCharm"}]
    with _swap("_last_elements", fake):
        out = subject.desktop_type_item_by_index(1, "destroyed")
    if not out.startswith("Refused"):
        return "fail", f"would have typed into our own source: {out!r}"
    return "pass", "refuses to type into an editor holding our own source"


# ================================================================
# LIVE - opt in with PROJECTOS_TEST_DESKTOP=1
# ================================================================
def _live_map_the_active_window():
    if not LIVE:
        return "skip", "set PROJECTOS_TEST_DESKTOP=1 to map a real window"

    started = time.time()
    listing = subject.desktop_map_active_window()
    elapsed = time.time() - started

    if not isinstance(listing, str) or not listing.strip():
        return "fail", "mapping returned nothing"
    budget = float(subject._setting("DESKTOP_WALK_SECONDS", 6)) + 4
    if elapsed > budget:
        return "fail", f"mapping took {elapsed:.1f}s, past its own budget"

    import registry
    shared = registry.shared("desktop", "last_elements", [])
    if "1." in listing and not shared:
        return "fail", "listed items but published nothing for macros"
    return "pass", f"mapped a real window in {elapsed:.1f}s, {len(shared)} element(s)"


CHECKS = [
    ("desktop: never maps our own window", _our_own_window_is_never_mapped),
    ("desktop: blank titles are not windows", _a_blank_title_is_ignored),
    ("desktop: listing windows is bounded", _listing_windows_is_read_only_and_bounded),
    ("desktop: walk respects the time budget", _the_walk_respects_its_time_budget),
    ("desktop: walk respects the node budget", _the_walk_respects_its_node_budget),
    ("desktop: both walk budgets are set", _both_budgets_are_configured),
    ("desktop: no listing means no click", _clicking_without_a_listing_is_refused),
    ("desktop: out-of-range index refused", _an_out_of_range_index_is_refused),
    ("desktop: the listing is 1-based", _the_listing_is_one_based),
    ("desktop: descriptor matches its control", _a_descriptor_matches_its_own_control),
    ("desktop: descriptor rejects a near miss", _a_descriptor_rejects_a_similar_control),
    ("desktop: automation id beats the name", _the_automation_id_beats_the_name),
    ("desktop: listing published for macros", _the_listing_is_published_for_macros),
    ("desktop: recorded click survives renumbering", _a_recorded_click_becomes_a_durable_descriptor),
    ("desktop: will not type into our source", _typing_into_our_own_source_is_refused),
    ("desktop: LIVE map the active window", _live_map_the_active_window),
]
