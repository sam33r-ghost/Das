"""
================================================================
NAVIGATOR - doing a job on a website, one look and one action at a time
================================================================
"Like the video Loser by Tame Impala on YouTube" took a minute and a half and
failed. Not for want of a clever model: the brain's tool loop is the wrong
instrument for web work. Every step re-read ~7,000 tokens of skills and
instructions, wrote out a tool call, and needed three hops -- list the page,
pick a number, click it -- each a full model call. On a GPU that holds only
part of the model, that is fifteen seconds a step before anything happens.

So a job on a website is handed over whole -- browser_do(goal) -- and done by
a loop of its own:

    look     the page as roles, names, states and refs, from the browser
             plugin ("e12 button 'like this video...' [not pressed]")
    decide   one action, as about twenty tokens of JSON, from a prompt of
             about 1,500
    act      the plugin does it and says what changed ("it is now pressed")

until the goal is met. What makes it fast:

  * the instructions are the same on every step and every call, so a local
    model reads them once and keeps them cached;
  * the answer is tiny, and writing is the slow part on a small GPU;
  * the action that finishes the job is marked "last", so when it visibly
    works there is no extra call just to say so.

What makes it safe: it never types passwords or card numbers, and it stops to
ask before anything that spends money, sends, posts or deletes. When the user
says yes, the call is repeated with allow= naming that one button.

The loop knows nothing about browsers. It drives a SURFACE -- a plugin's
snapshot() and act() -- shared as registry.shared("browser", "surface"), so
another kind of surface can be driven the same way.
"""
import re
import json
import time

import brains
from brains import ProviderError
from pluginapi import Outcome

MAX_STEPS = 12
SHOWN_ELEMENTS = 50

# Things a click must not do without the user's say-so for that one button.
_ASK_FIRST = re.compile(
    r"\b(buy|purchase|pay|payment|place (?:your |the )?order|order now|checkout|check ?out|"
    r"proceed to (?:checkout|buy|pay|payment)|confirm (?:order|purchase|payment|booking)|"
    r"book now|send|post|publish|tweet|share now|reply|comment|delete|remove|discard|"
    r"unsubscribe|cancel (?:subscription|order|membership|plan|booking)|close (?:my )?account|"
    r"transfer|donate|sign out|log ?out)\b", re.IGNORECASE)

# Clicking into a box only opens it for writing -- "Add a comment...", "Join
# the discussion" -- and publishes nothing. The click that posts is the one
# that asks first; asking twice for one comment would teach the user to say
# yes without reading.
_OPENS_A_BOX = re.compile(r"^(?:add|write|leave|start|join)\s+(?:a|an|the|your)\b|(?:\.\.\.|…)\s*$",
                          re.IGNORECASE)
_BOX_ROLES = ("textbox", "searchbox", "combobox")

# Goals that are about changing something's state: like, subscribe, star...
# Such a goal is finished when the page SHOWS the change ("it is now
# pressed"), not when the model thinks the last click was the one.
# A goal that asks for something to be DONE, not only looked at.
_DOES_SOMETHING = re.compile(
    r"\b(search|open|play|watch|like|dislike|subscribe|star|follow|upvote|add|go|click|press|"
    r"comment|post|reply|send|buy|order|book|type|fill|select|choose|download|save|share|join|"
    r"sort|filter|find)\b", re.IGNORECASE)
_GOAL_FILLER = set("the a an this that it its my your to on in of for and then please can you could "
                   "would me i some at with from by up down version page site".split())


def _already_shown(goal, snap):
    """
    Whether the page as it is already shows the goal met -- the only way "done"
    with nothing done can be true. Not a model's say-so: asked to open the live
    version, a model on the studio version said twice that it was open.
    """
    text = str(goal or "").lower()
    if re.search(r"\bsearch\b", text):
        return False                                # a search is something done, never found done
    wants = _WANTS_STATE.search(text)
    if wants:
        stem = wants.group(1).split()[0][:4]
        return any(set(e.get("state") or []) & {"pressed", "checked", "selected"}
                   and stem in (e.get("name") or "").lower()
                   for e in snap.get("elements") or [])
    import urllib.parse
    words = [w for w in re.findall(r"[a-z0-9]+", text)
             if w not in _GOAL_FILLER and not _DOES_SOMETHING.fullmatch(w)]
    if not words:
        return True
    seen = f"{snap.get('title') or ''} {urllib.parse.unquote(str(snap.get('url') or ''))}".lower()
    return sum(1 for w in words if w in seen) >= 0.7 * len(words)


_WANTS_STATE = re.compile(
    r"\b(like|dislike|upvote|downvote|subscribe|unsubscribe|star|unstar|follow|unfollow|"
    r"save|bookmark|favou?rite|check|tick|untick|enable|disable|turn (?:on|off)|"
    r"switch (?:on|off)|add (?:it |this )?to (?:cart|basket|playlist|library|wishlist|"
    r"watch later)|mute|unmute|join)\b", re.IGNORECASE)

# Controls that change something on the user's account. A small model shown a
# Like button tends to press it: asked to play a video, it played it and liked
# it too. Pressing one is allowed only when the goal itself asks for that.
_ACCOUNT_ACTIONS = (
    ("like", re.compile(r"^like\b", re.I)), ("dislike", re.compile(r"^dislike\b", re.I)),
    ("subscribe", re.compile(r"^subscribe\b", re.I)), ("star", re.compile(r"^star\b", re.I)),
    ("follow", re.compile(r"^follow\b", re.I)), ("upvote", re.compile(r"^upvote\b", re.I)),
    ("downvote", re.compile(r"^downvote\b", re.I)), ("save", re.compile(r"^save\b", re.I)),
    ("share", re.compile(r"^share\b", re.I)), ("comment", re.compile(r"^comment\b", re.I)),
    ("join", re.compile(r"^join\b", re.I)),
    ("cart", re.compile(r"^add to (?:cart|basket)\b", re.I)),
    ("wishlist", re.compile(r"^add to (?:wish ?list|list)\b", re.I)),
)

# Boxes nothing is ever typed into on the user's behalf.
_NEVER_TYPE = re.compile(r"\b(password|passcode|pin|otp|card number|card no|cvv|cvc|"
                         r"security code|expiry|expiration|iban|account number)\b",
                         re.IGNORECASE)

# Signing in is the user's to do. Handed a sign-in page, a 4B model typed an
# invented address ("user@example.com") and pressed Enter -- so no sign-in
# control is pressed and no sign-in box filled unless the user supplied that
# exact text in the request.
_SIGN_IN_CONTROL = re.compile(r"^(?:sign ?in|log ?in|login|sign ?up|create (?:an |your )?"
                              r"account|register)\b", re.IGNORECASE)
_SIGN_IN_FIELD = re.compile(r"\b(e-?mail|username|user name|user id|login|phone|mobile)\b",
                            re.IGNORECASE)
_SIGN_IN_PAGE = re.compile(r"accounts\.google\.|/(?:login|signin|sign[-_]in|auth|oauth|sso)"
                           r"(?:\b|/)|//login\.|//signin\.|//auth\.", re.IGNORECASE)

_SYNONYMS = {"open": "go", "goto": "go", "go_to": "go", "navigate": "go", "visit": "go",
             "press": "key", "fill": "type", "enter": "type", "choose": "select",
             "finish": "done", "finished": "done", "complete": "done", "stop": "fail",
             "question": "ask"}
_ACTIONS = ("go", "click", "type", "select", "scroll", "back", "key", "wait", "done", "ask",
            "fail")

SYSTEM = """You operate a web browser to reach the user's goal. Each turn you get the goal, what was done so far, and the current page: one line per element, written as ref role "name" [state].

Reply with ONE action, as JSON and nothing else:
{"do":"go","url":"https://..."}
{"do":"click","ref":"e12"}
{"do":"type","ref":"e7","text":"...","enter":true}
{"do":"select","ref":"e9","option":"..."}
{"do":"scroll","dir":"down"}
{"do":"back"}
{"do":"key","key":"Escape"}
{"do":"done","say":"<one short sentence for the user: what was done>"}
{"do":"ask","say":"<the question for the user>"}
{"do":"fail","say":"<why it cannot be done>"}
Add "last":true and a "say" sentence only to the action that itself makes the goal true -- for "like the video" that is the click on the like button, not the click that opens the video.

How to do it well:
- Do exactly what the goal asks and nothing more: never like, subscribe, star, follow, comment, share or add to a cart unless the goal says so. When the goal is met, reply done.
- To find something on a site, go straight to its search address: https://www.youtube.com/results?search_query=WORDS, https://www.google.com/search?q=WORDS, https://github.com/search?q=WORDS, https://www.amazon.in/s?k=WORDS, https://en.wikipedia.org/w/index.php?search=WORDS, https://www.reddit.com/search/?q=WORDS. Words joined by +.
- Use refs exactly as listed. Never invent one. If what you need is not listed -- a comment box, a button further down the page -- name it instead of giving a ref: {"do":"click","target":"Add a comment"} or {"do":"type","target":"Add a comment","text":"..."}. The page is searched for it, scrolling as far as needed.
- If a dialog is open, deal with it first: close it, or use it.
- If the goal is already met on this page (the button already shows pressed, the item is already there), reply done.
- Judge the goal by DONE SO FAR as well as by the page now. "The second result", "this video", "the first link" mean the page the goal started on: once a step has opened it, that page is gone and the goal is met, so reply done.
- If an action changed nothing, do not repeat it; try another way.
- Never type passwords or card details. If a sign-in page appears, ask the user to sign in."""


def _surface():
    import registry
    return registry.shared("browser", "surface")


# A request whose every part happens on websites. Several steps of it are one
# browser_do -- not a plan of separate browser calls, each a full model call
# and an audit -- so the assistant can hand it straight over.
_ON_THE_WEB = re.compile(
    r"\b(?:youtube|github|amazon|flipkart|google|gmail|wikipedia|reddit|instagram|facebook|"
    r"twitter|linkedin|netflix|imdb|stack ?overflow|website|web ?page|web ?site|online)\b|"
    r"https?://|\bwww\.|\.(?:com|org|net|in|io)\b", re.IGNORECASE)
_OFF_THE_WEB = re.compile(
    r"\b(?:volume|mute|notepad|calculator|files?|folders?|desktop|downloads|documents|"
    r"screenshot|clipboard|bluetooth|wi-?fi|settings|apps?|application|window|excel|word|"
    r"powerpoint|outlook|teams|discord|vs ?code|pycharm|terminal|cmd|powershell|remind|"
    r"reminder|timer|alarm|notification|remember|forget)\b", re.IGNORECASE)
# ...and asks for something done there, not something read and explained,
# which the brain answers better from the page's text.
_READING = re.compile(
    r"\b(?:summari[sz]e|summary|read|tell me|explain|translate|compare|extract|copy|"
    r"download|what does|what is|what are|how many|how much|list the|find out)\b",
    re.IGNORECASE)


def looks_like_a_web_job(text) -> bool:
    """True when everything a request asks to be DONE happens on websites."""
    text = str(text or "")
    return bool(_ON_THE_WEB.search(text)) and not _OFF_THE_WEB.search(text) \
        and not _READING.search(text)


# Something done TO a page with your account: like, comment, subscribe, star.
# Only the browser can do it -- yet "give let down by radiohead a like on
# youtube" names a song, and a small brain offered a music skill played the
# song on Apple Music instead. So such a request never reaches that choice.
# "Like" alone is not enough: "play songs like the beatles" is about music.
_PAGE_ACTION = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:like|dislike|subscribe|unsubscribe|star|"
    r"follow|upvote|downvote|comment|reply|retweet|repost|bookmark)\b|"
    r"\b(?:give|leave|drop|hit|smash|put)\b[^.?!]{0,80}?\b(?:a |the )?(?:like|thumbs? up|dislike|"
    r"upvote|star|comment)\b|"
    r"\b(?:and|then|to)\s+(?:like|dislike|subscribe|star|follow|upvote|comment|reply)\b|"
    r"\b(?:like|dislike|upvote|star|follow|subscribe to|comment on|reply to) (?:the|this|that|his|her|"
    r"their|my|its) (?:video|song|track|post|tweet|photo|picture|reel|short|comment|repo|"
    r"repository|channel|page|account|answer|question)\b|"
    r"\badd (?:it |this |that )?to (?:the |my )?(?:cart|basket|wishlist|watch later|playlist)\b",
    re.IGNORECASE)


def wants_a_page_action(text) -> bool:
    """True when the request is to like, comment, subscribe, star... -- an act on a page."""
    return bool(_PAGE_ACTION.search(str(text or "")))


def _events():
    try:
        import agent
        return agent.current_events.get()
    except Exception:
        return None


def _status(text):
    events = _events()
    if events is not None:
        try:
            events.status(text)
        except Exception:
            pass


def _cancelled():
    events = _events()
    try:
        return bool(events is not None and events.cancelled())
    except Exception:
        return False


def _trace(name, args, result, ok, seconds):
    """Each web action as a step inside browser_do's own trace, so it can be inspected."""
    try:
        import agent
        parent = agent.current_trace.get()
        if parent is None:
            return
        node = agent.TraceNode(name, args)
        node.result, node.ok, node.seconds = str(result)[:2000], ok, seconds
        parent.children.append(node)
    except Exception:
        pass


def _site_notes(url, goal):
    """What the guidelines know about the site being used, or about the goal's site."""
    try:
        import guidelines
        return guidelines.for_site(url, goal)
    except Exception:
        return ""


def _parse(text):
    """The model's action as a dict, forgiving the usual slips."""
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    for candidate in (raw, (re.search(r"\{.*\}", raw, re.DOTALL) or [None])[0]):
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
        except Exception:
            continue
        if isinstance(value, list) and value and isinstance(value[0], dict):
            value = value[0]
        if isinstance(value, dict):
            do = str(value.get("do") or value.get("action") or "").strip().lower()
            value["do"] = _SYNONYMS.get(do, do)
            return value
    return None


def _describe(action):
    do = action.get("do")
    if do == "go":
        return f"go to {action.get('url')}"
    if do == "type":
        return f"type \"{action.get('text')}\" into {action.get('ref') or action.get('target')}" \
               + (" and press Enter" if action.get("enter") else "")
    if do == "select":
        return f"choose \"{action.get('option')}\" in {action.get('ref')}"
    if do in ("click",):
        return f"click {action.get('ref') or action.get('target')}"
    if do == "scroll":
        return f"scroll {action.get('dir') or 'down'}"
    if do == "key":
        return f"press {action.get('key')}"
    return do or "?"


class Navigator:
    """Reaches one goal on the web with a surface's snapshot() and act()."""

    def __init__(self, goal, surface, allow="", max_steps=MAX_STEPS):
        self.goal = " ".join(str(goal or "").split())
        self.surface = surface
        self.allow = str(allow or "").strip().lower()
        self.max_steps = max_steps
        self.done = []                 # (description, outcome message, ok)
        self.calls = 0

    # ---- the loop ---------------------------------------------------------------
    def run(self) -> Outcome:
        failures_in_a_row = 0
        repeats = {}
        challenged = 0
        doubted_fail = False
        for step in range(1, self.max_steps + 1):
            if _cancelled():
                return Outcome("Stopped.", ok=False)
            snap = self.surface["snapshot"](self.goal, SHOWN_ELEMENTS)
            if snap.get("error"):
                return Outcome(f"Could not read the browser: {snap['error']}", ok=False)

            action = self._decide(snap, pushed=bool(challenged) and not any(ok for _w, _s, ok in self.done))
            if action is None:
                return Outcome("The model did not give a usable next step for this page."
                               + self._so_far(), ok=False)
            do = action.get("do")
            if do == "done":
                # "Done" before anything was done is a claim, not a result: asked to
                # search a site and open the live version, the model looked once and
                # said it was open. Once, it is sent back to act -- or to say done
                # again because the page itself already shows the goal met.
                if not any(ok for _what, _said, ok in self.done) and _DOES_SOMETHING.search(self.goal) \
                        and not _already_shown(self.goal, snap):
                    if challenged >= 2:
                        return Outcome("I couldn't get this done: the page doesn't show it, and "
                                       "nothing was done to reach it." + self._so_far(), ok=False,
                                       data={"steps": self.done})
                    challenged += 1
                    self.done.append(("done", "not accepted: nothing has been done yet, and this "
                                      f"page (\"{snap.get('title') or snap.get('url')}\") does not "
                                      "show the goal met. Do what the goal asks", False))
                    continue
                return self._finish(action.get("say") or "Done.", snap)
            if do == "ask":
                return Outcome((action.get("say") or "I need your help to carry on.")
                               + self._so_far(), ok=False, data={"ask": True, "steps": self.done})
            if do == "fail":
                # "Cannot be done" straight after a step that worked is a claim too,
                # the mirror of the early "done" above. Asked to open the second
                # result, the model clicked it, looked at the video page that
                # opened, found no list of results there and said it could not be
                # done. Once, it is reminded of what it already did.
                if not doubted_fail and self.done and self.done[-1][2]:
                    doubted_fail = True
                    self.done.append(("fail", "not accepted yet: the step above worked. If the "
                                      "steps so far already did what the goal asks -- 'the "
                                      "second result' or 'this video' means the page the goal "
                                      "started on -- reply done; if something is still "
                                      "missing, do it", False))
                    continue
                return Outcome((action.get("say") or "That could not be done.")
                               + self._so_far(), ok=False, data={"steps": self.done})

            stop = self._needs_permission(action, snap)
            if stop:
                return Outcome(stop + self._so_far(), ok=False,
                               data={"ask": True, "steps": self.done})
            unasked = self._not_asked_for(action, snap)
            if unasked:
                # Not done, and said so in the history, so the next decision
                # sees why and moves on to what the goal does ask.
                self.done.append((_describe(action),
                                  f"not done -- the goal does not ask to {unasked} anything",
                                  False))
                repeats_key = ("unasked", unasked)
                repeats[repeats_key] = repeats.get(repeats_key, 0) + 1
                if repeats[repeats_key] > 2:
                    return Outcome("I kept being drawn to a button the request did not ask "
                                   "for, so I stopped." + self._so_far(), ok=False,
                                   data={"steps": self.done})
                continue

            key = (snap.get("url"), json.dumps({k: action.get(k) for k in
                                                ("do", "ref", "url", "text", "dir")},
                                               sort_keys=True))
            repeats[key] = repeats.get(key, 0) + 1
            if repeats[key] > 2:
                return Outcome("I kept trying the same thing on this page without getting "
                               "anywhere." + self._so_far(), ok=False, data={"steps": self.done})

            described = _describe(action)
            _status(f"On the web: {described}")
            consequential = self._approved_press(action, snap)
            started = time.time()
            outcome = self.surface["act"](action)
            worked = bool(outcome.get("ok"))
            message = str(outcome.get("message") or "")
            if consequential and worked:
                # The yes was for one press. Told it could post, the model posted
                # the comment, then typed it again and posted it a second time.
                self.done.append((described, message, worked))
                return self._finish(action.get("say") or f"Done: pressed \"{consequential}\" -- {message}",
                                    None, evidence=message)
            _trace(f"web: {action.get('do')}", {k: v for k, v in action.items()
                                                if k in ("ref", "url", "text", "dir", "key",
                                                         "option", "enter")},
                   message, worked, time.time() - started)
            self.done.append((described, message, worked))

            if worked and action.get("last") and action.get("do") in ("click", "type", "select"):
                # Finished without another look only when the page shows it.
                # "Opened the video" is not "liked the video": for a goal that
                # changes something's state, the change itself is the proof.
                shown = "it is now" in message or not _WANTS_STATE.search(self.goal)
                if shown:
                    return self._finish(action.get("say") or message, None, evidence=message)
                self.done[-1] = (described, message + " (the goal is not shown as met yet)",
                                 worked)
            failures_in_a_row = 0 if worked else failures_in_a_row + 1
            if failures_in_a_row >= 3:
                return Outcome("Three actions in a row did not work." + self._so_far(),
                               ok=False, data={"steps": self.done})
        return Outcome(f"I stopped after {self.max_steps} steps without reaching the goal."
                       + self._so_far(), ok=False, data={"steps": self.done})

    # ---- one decision ------------------------------------------------------------
    def _prompt(self, snap):
        notes = _site_notes(snap.get("url") or "", self.goal)
        history = "\n".join(f"{n}. {what} -> {said}" for n, (what, said, _ok)
                            in enumerate(self.done[-8:], start=max(1, len(self.done) - 7)))
        page = self.surface.get("render", lambda s: str(s))(snap)
        return (f"GOAL: {self.goal}\n"
                + (f"\nWHAT IS KNOWN ABOUT THIS SITE:\n{notes}\n" if notes else "")
                + f"\nDONE SO FAR:\n{history or '(nothing yet)'}\n"
                + f"\nPAGE NOW:\n{page}\n\nYour next action, as JSON:")

    def _decide(self, snap, pushed=False):
        prompt = self._prompt(snap)
        if pushed:
            # Sent back from a "done" that wasn't: at temperature 0 the same
            # prompt gets the same claim, word for word. So "done" is taken off
            # the table, the first step is shown, and the answer may vary.
            box = next((e for e in snap.get("elements") or []
                        if e.get("role") in ("searchbox", "combobox", "textbox")
                        and "search" in (e.get("name") or "").lower()), None)
            hint = ""
            if box is not None and re.search(r"\b(search|find|look up|look for)\b", self.goal, re.I):
                hint = (f' Start with the search: {{"do":"type","ref":"{box["ref"]}",'
                        f'"text":"<the words to search for>","enter":true}}.')
            prompt += (f"\n\nThe goal is NOT met on this page and nothing has been done yet. "
                       f"Reply with an action that works toward it -- not done.{hint}")
        for attempt in range(2):
            try:
                result = brains.complete("planner", prompt, system=SYSTEM, json_mode=True,
                                         temperature=0.4 if pushed else 0.0, max_tokens=160)
            except ProviderError as e:
                return {"do": "fail", "say": f"The model is unavailable: {e.message}"}
            self.calls += 1
            action = _parse(result.text)
            if action and action.get("do") in _ACTIONS:
                if action["do"] in ("click", "type", "select") and not (
                        action.get("ref") or action.get("target")):
                    action = None
                elif action["do"] == "go" and not action.get("url"):
                    action = None
            if action is not None and action.get("do") in _ACTIONS:
                return action
            prompt += ("\n\nThat was not a usable action. Reply with exactly one JSON object "
                       "from the list, using a ref from the page.")
        return None

    # ---- safety -------------------------------------------------------------------
    def _needs_permission(self, action, snap):
        element = None
        ref = str(action.get("ref") or "").strip().lower()
        if ref:
            element = next((e for e in snap.get("elements") or [] if e.get("ref") == ref), None)
        name = (element or {}).get("name") or str(action.get("target") or "")
        site = re.sub(r"^https?://(?:www\.)?([^/]+).*$", r"\1", str(snap.get("url") or ""))
        sign_in = (f"This needs you to sign in to {site or 'the site'} yourself -- I never "
                   f"enter sign-in details. Sign in in your browser, then ask me again.")
        if action.get("do") == "type":
            if _NEVER_TYPE.search(name) or "password" in ((element or {}).get("state") or []):
                return (f"The next step would type into \"{name}\". Passwords and payment "
                        f"details are never typed for you -- please fill that in yourself, "
                        f"then ask me to carry on.")
            text = str(action.get("text") or "").strip().lower()
            supplied = bool(text) and text in self.goal.lower()
            if (_SIGN_IN_FIELD.search(name) or _SIGN_IN_PAGE.search(str(snap.get("url") or ""))) \
                    and not supplied:
                return sign_in
            return ""
        if action.get("do") != "click" or not name:
            return ""
        if _SIGN_IN_CONTROL.match(name.strip()) and not (self.allow and self.allow in name.lower()):
            return sign_in
        opens_a_box = (element or {}).get("role") in _BOX_ROLES or bool(_OPENS_A_BOX.search(name.strip()))
        if _ASK_FIRST.search(name) and not opens_a_box and not (self.allow and self.allow in name.lower()):
            return (f"The next step is to click \"{name}\", which can't be undone. Should I "
                    f"go ahead? (Say yes and I'll do it.)")
        return ""

    def _approved_press(self, action, snap):
        """The name of the can't-be-undone button this click presses with the user's yes, or ''."""
        if action.get("do") != "click" or not self.allow:
            return ""
        ref = str(action.get("ref") or "").strip().lower()
        element = next((e for e in snap.get("elements") or [] if e.get("ref") == ref), None)
        name = ((element or {}).get("name") or str(action.get("target") or "")).strip()
        if (element or {}).get("role") in _BOX_ROLES or _OPENS_A_BOX.search(name):
            return ""
        if _ASK_FIRST.search(name) and self.allow in name.lower():
            return name
        return ""

    def _not_asked_for(self, action, snap):
        """The account action a click would take that the goal does not ask for, or ''."""
        if action.get("do") != "click":
            return ""
        ref = str(action.get("ref") or "").strip().lower()
        element = next((e for e in snap.get("elements") or [] if e.get("ref") == ref), None)
        name = ((element or {}).get("name") or str(action.get("target") or "")).strip()
        goal = self.goal.lower()
        for verb, pattern in _ACCOUNT_ACTIONS:
            if pattern.match(name) and not re.search(r"\b" + verb, goal) \
                    and not (self.allow and self.allow in name.lower()):
                return verb
        return ""

    # ---- reporting --------------------------------------------------------------
    def _so_far(self):
        """What was done, to follow a sentence that has just been closed or not."""
        if not self.done:
            return ""
        return " (What I did: " + "; ".join(f"{what} -- {'ok' if ok else 'did not work'}"
                                            for what, _said, ok in self.done[-6:]) + ".)"

    def _finish(self, say, snap, evidence=""):
        say = " ".join(str(say or "Done.").split())
        if evidence and "it is now" in evidence:
            state = evidence.split("it is now", 1)[1].split(";")[0].strip(" .")
            if state and state not in say.lower():
                say += f" (It now shows as {state}.)"
        return Outcome(say, ok=True, data={"steps": self.done, "model_calls": self.calls})


# ================================================================
# THE SKILL THE BRAIN CALLS
# ================================================================
def browser_do(goal: str, allow: str = "") -> str:
    """Does a whole job on a website in one call -- 'like the video Loser by Tame Impala on
    YouTube', 'star the repo rn-svnit on GitHub', 'open the cheapest USB-C cable on Amazon'.
    It searches, clicks and types in the user's own browser until the goal is met, checks
    each step, and says what it did. Give the goal in the user's words. It asks before
    buying, paying, sending, posting or deleting anything; when the user agrees, call it
    again with allow set to the name of that button."""
    surface = _surface()
    if not surface:
        return Outcome("Nothing provides a browser right now -- the browser plugin is "
                       "missing, switched off or waiting for approval.", ok=False)
    started = time.time()
    outcome = Navigator(goal, surface, allow=allow).run()
    calls = (getattr(outcome, "data", None) or {}).get("model_calls")
    print(f"[Navigator] {time.time() - started:.1f}s, "
          f"{calls if calls is not None else '?'} model call(s): {str(outcome)[:120]}")
    return outcome
