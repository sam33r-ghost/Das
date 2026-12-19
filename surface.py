"""
================================================================
SURFACE - reading whatever is actually in front of you
================================================================
"What is on screen" has no single answer, because a web page and a native
window expose themselves in completely different ways. A page has a DOM and
can be asked directly. A Windows app has an accessibility tree, and when it
does not -- Spotify, Discord, anything Electron -- there is nothing left but
reading the pixels.

The rest of the assistant should not have to care. Both paths already end in
the same shape: a numbered list of things, and a way to click number N. So
this module is that shape, and only that shape:

    read()          -> what is in front of you, as numbered items
    click(n)        -> act on one of them
    choose(want)    -> pick the one that matches a description

choose() is the interesting one, and it is what makes a recording survive
contact with reality. A recorded click cannot say "the third row" and mean
anything tomorrow -- search results are not in the same order twice. What it
can say is "whichever row is the song I asked for", and that is a question
that can be answered fresh each time, against the list that is actually there.

Matching is done arithmetically first, because it is instant and usually
right. Only when the top two candidates are genuinely close is the local model
asked, and then it is asked the narrowest possible question -- here is a
numbered list, which one is X -- rather than being handed the whole job.
"""
import re
import time

import controls
import registry

# Both listings number their items and put a label after the number. The
# desktop one adds a control type in brackets, which is useful to keep as a
# separate field rather than as part of the name.
_LINE_RE = re.compile(r"^\s*(\d+)\.\s*(?:\[([^\]]+)\]\s*)?(.+?)\s*$")

_BROWSER_TITLE_WORDS = ("brave", "chrome", "chromium", "firefox", "edge")


def _looks_like_browser_window() -> bool:
    listing = registry.call("desktop_list_windows")
    if not registry.have("desktop_list_windows"):
        return False
    first = (listing or "").splitlines()
    return any(any(word in line.lower() for word in _BROWSER_TITLE_WORDS)
               for line in first[:3])


def detect() -> str:
    """
    Whether to read the page or the window.

    Asked of the browser first, because a live automated page is a much
    stronger signal than a window title -- a browser can be open and in front
    while the thing being automated is a native app behind it.
    """
    if registry.have("browser_status"):
        status = str(registry.call("browser_status") or "").lower()
        if "no page" not in status and ("connected" in status or "page" in status):
            if _looks_like_browser_window():
                return "browser"
    return "desktop"


def _browser_dom(limit: int):
    """
    The page's own clickable elements, or None if the DOM cannot be reached.

    detect() only reports what is already connected. This goes one step
    further and asks the browser layer to connect, because "the debug port is
    closed right now" is a fixable state, not a reason to fall back to reading
    pixels. It never raises: a browser that will not attach returns None and
    the caller decides what to say about it.
    """
    if not registry.have("browser_list_clickable_items"):
        return None

    listing = str(registry.call("browser_list_clickable_items", limit=limit) or "")
    if parse(listing):
        return listing

    # Nothing parsed. Distinguish "the page really has no links" from "there
    # was never a page", because only one of those is worth reporting as a
    # broken setup.
    status = str(registry.call("browser_status") or "").lower()
    if "no page" in status or "not installed" in status or "closed" in status:
        return None
    return listing


def parse(listing: str):
    """Turns either kind of numbered listing into [(number, type, label)]."""
    items = []
    for line in (listing or "").splitlines():
        match = _LINE_RE.match(line)
        if not match:
            continue
        number, kind, label = match.groups()
        label = label.strip()
        if label.endswith("(disabled)"):
            continue                     # never worth choosing
        items.append((int(number), (kind or "").strip(), label))
    return items


def read(kind: str = None, limit: int = 40) -> dict:
    """
    Reads the current surface. Returns kind, the raw listing, and the items.

    The raw text is kept alongside the parsed items because when nothing
    matches, the honest thing to report is what was actually seen.
    """
    kind = kind or detect()
    try:
        if kind == "browser":
            listing = registry.call("browser_list_clickable_items", limit=limit)
        elif _looks_like_browser_window():
            # A browser window. The page is only properly readable through the
            # DOM: the accessibility tree here is the browser's own toolbar,
            # and OCR guesses at rendered text -- it turns 'Blackbird' into
            # 'Blackbird The Beatles (The White Album) The Beatles' run
            # together with whatever was beside it, and cannot tell a link from
            # a caption. So the DOM is attempted first, properly, rather than
            # being skipped because the debug port happened to be closed.
            listing = _browser_dom(limit)
            if listing is None:
                if getattr(controls, "SURFACE_OCR_FALLBACK", False):
                    listing = registry.call("map_window_by_ocr", limit=limit)
                else:
                    return {"kind": "browser", "items": [], "listing": (
                        "This is a browser window, but its page cannot be read: "
                        "Brave is not running with automation enabled, so there is "
                        "no DOM to look at. Reading the screen instead would be "
                        "guesswork. Ask me to restart Brave in automation mode, or "
                        "set SURFACE_OCR_FALLBACK = True in controls.py to allow "
                        "the less reliable route.")}
            else:
                kind = "browser"
        else:
            listing = registry.call("desktop_map_active_window")
    except Exception as e:
        return {"kind": kind, "listing": f"Could not read the screen: {e}", "items": []}

    return {"kind": kind, "listing": listing, "items": parse(listing)}


def click(number: int, kind: str = None) -> str:
    kind = kind or detect()
    name = ("browser_click_item_by_index" if kind == "browser"
            else "desktop_click_item_by_index")
    return registry.call(name, index=number)


# ================================================================
# CHOOSING
# ================================================================
_NOISE = {"the", "a", "an", "of", "and", "by", "feat", "ft", "official",
          "video", "audio", "lyrics", "hd", "remastered"}


def _words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in _NOISE]


def score(label, wanted) -> float:
    """
    How well one listed item matches what was asked for.

    Whole-phrase containment counts for a lot, because "loser" appearing
    inside "Loser - Tame Impala" is exactly the case this exists for. Word
    overlap carries the rest, normalised so that a short exact match is not
    beaten by a long row that happens to contain every word somewhere.
    """
    label_lower = (label or "").lower()
    wanted_lower = (wanted or "").strip().lower()
    if not wanted_lower or not label_lower:
        return 0.0

    points = 0.0
    if wanted_lower == label_lower:
        return 1.0

    # Word overlap carries the weight; the whole phrase appearing is a bonus on
    # top. It used to be the other way round, and that quietly punished every
    # multi-word request: 'all of me john legend' does not appear verbatim in
    # 'All of Me · Song · John Legend' -- the artist is at the other end of the
    # label -- so a perfect match could never score above 0.4 and sat a hair
    # above CHOOSE_MIN_SCORE. One more word in the request and the right answer
    # was rejected for being too weak.
    wanted_words = _words(wanted_lower)
    label_words = set(_words(label_lower))
    if wanted_words:
        hit = sum(1 for w in wanted_words if w in label_words)
        points += 0.6 * (hit / len(wanted_words))

    if wanted_lower in label_lower:
        points += 0.4

    points = min(points, 0.99)

    # How much of the label the query actually accounts for.
    #
    # Without this, 'Bohemian Rhapsody · Song · Queen' and 'Bohemian Rhapsody
    # (Operatic Section / 2011 A Cappella Mix) · Song · Queen' both contain the
    # whole phrase and every word, so both score a flat 1.0 and the tie gets
    # settled by asking a small model to split hairs -- which is the least
    # repeatable step available and picks the a cappella mix.
    #
    # A row that is MOSTLY the thing you asked for is a better answer than one
    # that merely contains it, so each unexplained word costs a little. The
    # penalty is capped: a long row that genuinely matches should slip below a
    # tight one, not below everything.
    surplus = max(0, len(label_words) - len(set(wanted_words)))
    points -= min(0.30, 0.04 * surplus)

    return max(0.0, points)


# Element kinds you never want to CLICK as a result, however well they match.
#
# The search box is the trap, and it gets more convincing the better everything
# else works: it contains exactly the text that was typed into it, so it scores
# a perfect match and beats the thing actually being looked for. This belongs
# here rather than in any one caller -- every 'look and click the right one'
# step walks into it otherwise.
_NEVER_CLICK_KINDS = ("input", "textbox", "textarea", "combobox", "searchbox")


def _clickable(items):
    kept = []
    for number, kind, label in items:
        text = (label or "").strip()
        if not text:
            continue
        if any(bad in (kind or "").lower() for bad in _NEVER_CLICK_KINDS):
            continue
        if text.endswith("(nav)"):      # the DOM listing marks menus for us
            continue
        kept.append((number, kind, text))
    return kept


def choose(wanted: str, items, prefer_type: str = None, exclude_inputs: bool = True):
    """
    Picks the item that best matches a description.

    Returns (number, label, why) or (None, None, why-not). The reason is
    always populated, because "it clicked the wrong thing" is only debuggable
    if the assistant can say what it thought it was clicking.

    exclude_inputs keeps text boxes and menus out of the running. Pass False
    only when the thing being looked for really is a field to type into.
    """
    if exclude_inputs:
        items = _clickable(items)
    if not items:
        return None, None, "there was nothing on screen to choose from"

    ranked = []
    for number, kind, label in items:
        value = score(label, wanted)
        if prefer_type and kind and prefer_type.lower() in kind.lower():
            value += 0.15
        ranked.append((value, number, label))

    # Best score first, and on a tie the EARLIER item wins.
    #
    # sort(reverse=True) on the whole tuple looked right and was not: when
    # scores tied it fell through to comparing the number, descending, and so
    # preferred whichever match was furthest down the page. Every 'Blackbird ·
    # Song · <somebody>' scores identically, so searching for the Beatles track
    # reliably returned the last cover version instead.
    #
    # The list already arrives in the page's own relevance order. That ordering
    # is real information -- it is the site's answer to the same question -- and
    # breaking ties by position keeps it instead of overturning it with a
    # bag-of-words score that cannot tell those candidates apart anyway.
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))

    best, runner_up = ranked[0], (ranked[1] if len(ranked) > 1 else None)
    floor = float(getattr(controls, "CHOOSE_MIN_SCORE", 0.35))

    if best[0] < floor:
        return None, None, (f"nothing on screen looked like '{wanted}' -- the closest "
                            f"was '{best[2]}'")

    # Comfortably ahead: no need to involve a model at all.
    if runner_up is None or best[0] - runner_up[0] >= 0.2:
        return best[1], best[2], f"'{best[2]}' was the clear match for '{wanted}'"

    # The model settles a tie. It does not get to overturn the ranking.
    #
    # It used to be handed the top eight whatever their scores, so it could --
    # and did -- reach past a clear 0.91 leader and pick a 0.71: searching for
    # 'bohemian rhapsody' returned the 2011 a cappella mix while 'Bohemian
    # Rhapsody · Song · Queen' sat at the top of the list. A 4B model asked to
    # split hairs is also the least repeatable step available, so the same
    # search could answer differently twice.
    #
    # So only candidates genuinely level with the best are offered. Everything
    # else is decided by score, then by the page's own ordering, both of which
    # give the same answer every time.
    band = float(getattr(controls, "CHOOSE_TIE_BAND", 0.0))
    contenders = [entry for entry in ranked[:8] if best[0] - entry[0] <= band + 1e-9]

    if len(contenders) > 1:
        picked = _ask_model(wanted, contenders)
        if picked is not None:
            for value, number, label in contenders:
                if number == picked:
                    return number, label, f"chose '{label}' for '{wanted}'"
    if len(contenders) > 1:
        return best[1], best[2], (f"'{best[2]}' and '{runner_up[2]}' looked equally "
                                  f"likely; took the one the page ranked first")
    return best[1], best[2], (f"'{best[2]}' scored highest for '{wanted}', ahead of "
                              f"'{runner_up[2]}'")


def _ask_model(wanted, ranked):
    """
    The narrow question: given this list, which number is it?

    Deliberately not a conversation and deliberately not given tools. A small
    model is reliable at picking from a short list and unreliable at almost
    everything around it, so this is the only part handed over.
    """
    import json
    import brains

    options = "\n".join(f"{number}. {label}" for _value, number, label in ranked)
    prompt = (f"Which one of these is '{wanted}'?\n\n{options}\n\n"
              'Reply with JSON only: {"number": <the number>}. '
              'If none of them is, reply {"number": null}.')
    try:
        raw = brains.complete("planner", prompt, json_mode=True, temperature=0.0).text
        match = re.search(r"\{.*\}", raw or "", re.DOTALL)
        value = json.loads(match.group(0) if match else raw).get("number")
        return int(value) if value is not None else None
    except Exception:
        return None


# ================================================================
# WAITING
# ================================================================
def wait_for(text: str, timeout: float = 15.0, kind: str = None) -> str:
    """
    Waits until something appears, rather than waiting a fixed guess.

    A recorded delay is a guess about how slow an app was the day it was
    recorded. Waiting for the thing you are actually waiting for is both
    faster when the app is quick and safer when it is not.
    """
    kind = kind or detect()
    started = time.time()
    deadline = started + float(timeout)
    wanted = (text or "").strip().lower()
    seen = ""

    # Each check is a full accessibility walk, which is the most expensive
    # thing in a replay. Polling that on a fixed short interval burns most of
    # the wait on scanning rather than waiting, so the gap grows: quick at the
    # start when the thing is most likely about to appear, relaxed later when
    # it clearly is not. A ten second wait costs about six scans, not seventeen.
    gap = 0.25
    while time.time() < deadline:
        found = read(kind)
        seen = found["listing"]
        if wanted and any(wanted in label.lower() for _n, _k, label in found["items"]):
            return f"'{text}' appeared after {time.time() - started:.1f}s."
        time.sleep(min(gap, max(0.0, deadline - time.time())))
        gap = min(gap * 1.6, 2.0)

    return (f"Waited {timeout:.0f}s but '{text}' never appeared. What was on screen: "
            f"{seen[:300]}")
