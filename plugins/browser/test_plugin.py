"""
Tests for the browser plugin.

THE CONSTRAINT THAT SHAPES ALL OF THIS

Nothing here may open a browser. The suite is meant to be run before changes,
casually, on a working machine -- and a test run that hijacks the foreground,
restarts Brave, or drops a window on top of what someone is reading is a test
run nobody does twice. That is not a compromise: the SAFE rule in selftest.py
exists precisely because a suite you are wary of stops being run.

So what is tested is everything the browser is not needed for, which turns out
to be most of what actually breaks:

  * the decisions -- which URL a name resolves to, which setting wins, where
    Brave was found, which key name maps to which
  * the worker thread's contract -- that a wedged job times out, poisons the
    worker and comes back as a sentence rather than hanging forever. This is
    exercised against the REAL run() method with a stand-in worker, so it is
    the shipped code path and not a reimplementation of it.
  * the error funnel -- that a browser tool never raises into the agent loop,
    whatever went wrong underneath

THE LIVE CHECKS

At the bottom there is a group that does drive a real browser, and it is
skipped unless PROJECTOS_TEST_BROWSER=1 is set. That is the honest split: they
are genuinely useful and they are genuinely disruptive, so they are available
and deliberate rather than automatic.

    set PROJECTOS_TEST_BROWSER=1 && python selftest.py
"""
import os
import queue
import re
import threading
import time

import plugin as subject

LIVE = os.environ.get("PROJECTOS_TEST_BROWSER") == "1"


class _swap:
    """Temporarily replaces an attribute on the plugin module."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def __enter__(self):
        self.previous = getattr(subject, self.name)
        setattr(subject, self.name, self.value)
        return self.value

    def __exit__(self, *_exc):
        setattr(subject, self.name, self.previous)
        return False


# ================================================================
# DECISIONS
# ================================================================
def _urls_resolve():
    cases = {
        "youtube": "https://www.youtube.com",
        "github": "https://www.github.com",
        "example.com": "https://example.com",
        "https://already.example": "https://already.example",
        "http://plain.example": "http://plain.example",
        "about:blank": "about:blank",
    }
    wrong = [f"{given} -> {subject._resolve_url(given)}, expected {expected}"
             for given, expected in cases.items()
             if subject._resolve_url(given) != expected]
    if wrong:
        return "fail", "; ".join(wrong[:3])
    return "pass", f"{len(cases)} forms resolve, bare names get https"


def _every_site_alias_is_a_real_url():
    bad = [name for name, url in subject.SITE_ALIASES.items()
           if not url.startswith("https://")]
    if bad:
        return "fail", f"aliases that are not https URLs: {bad}"
    return "pass", f"{len(subject.SITE_ALIASES)} site aliases, all https"


def _key_names_map_to_playwright():
    """Selenium's Keys.XYZ names are what the model tends to say."""
    wrong = [f"{given}->{subject.KEY_NAME_MAP.get(given)}"
             for given, expected in (("ENTER", "Enter"), ("ESC", "Escape"),
                                     ("ARROW_DOWN", "ArrowDown"), ("SPACE", " "))
             if subject.KEY_NAME_MAP.get(given) != expected]
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(subject.KEY_NAME_MAP)} key names mapped"


def _the_selectors_are_valid():
    """A malformed regex or selector fails at the worst possible moment --
    mid-request, inside the page, as an unreadable JS error."""
    try:
        re.compile(subject.CHROME_KEYWORD_RE)
    except re.error as e:
        return "fail", f"the chrome keyword regex does not compile: {e}"
    if "a[href]" not in subject.CLICKABLE_SELECTOR:
        return "fail", "the clickable selector no longer matches links"
    if not all(len(pair) == 2 for pair in subject.LANDMARK_SELECTOR_MAP):
        return "fail", "a landmark entry is not a (name, selector) pair"
    return "pass", "selectors and the chrome regex are well formed"


def _settings_come_from_the_most_specific_place():
    """
    Plugin data.json beats controls.py beats the default. This is what lets
    someone install from a community list and point the plugin at their
    browser without editing a core file they did not write.
    """
    class FakeConfig:
        def __init__(self, data):
            self._data = data

        def get(self, key, default=None):
            return self._data.get(key, default)

    class FakeApp:
        def __init__(self, data, settings):
            self.config = FakeConfig(data)
            self.settings = settings

    class Settings:
        BROWSER_DEBUG_PORT = 4444
        BROWSER_MODE = "attach"

    with _swap("_app", FakeApp({"BROWSER_DEBUG_PORT": 9999}, Settings)):
        if subject._setting("BROWSER_DEBUG_PORT") != 9999:
            return "fail", "the plugin's own setting did not win"
        if subject._setting("BROWSER_MODE") != "attach":
            return "fail", "did not fall back to controls.py"
        if subject._setting("NOT_SET_ANYWHERE", "fallback") != "fallback":
            return "fail", "did not fall back to the default"
    return "pass", "data.json beats controls.py beats the default"


def _brave_is_found_or_honestly_absent():
    found = subject._find_brave_binary()
    if found is None:
        return "skip", "no Brave or Chrome on this machine to find"
    if not os.path.isfile(found):
        return "fail", f"returned a path that does not exist: {found}"
    if not found.lower().endswith(".exe"):
        return "fail", f"returned something that is not an executable: {found}"
    return "pass", f"found {os.path.basename(found)}"


def _the_debug_endpoint_is_loopback_only():
    """
    The automation port must never be reachable from off the machine. It is a
    full remote-control channel for a browser holding the user's logged-in
    sessions.
    """
    endpoint = subject._cdp_endpoint()
    if not endpoint.startswith("http://127.0.0.1:"):
        return "fail", f"the debug endpoint is not loopback: {endpoint}"
    if not (1024 <= subject._debug_port() <= 65535):
        return "fail", f"implausible debug port: {subject._debug_port()}"
    return "pass", f"CDP bound to {endpoint}"


# ================================================================
# THE WORKER THREAD CONTRACT
# ================================================================
class _StandInWorker:
    """
    Enough of a worker to exercise the real run() method.

    Deliberately borrows _PlaywrightWorker.run rather than reimplementing it:
    a test that reimplements the thing it is testing proves only that the test
    agrees with itself.
    """

    def __init__(self, handler):
        self.poisoned = False
        self._start_error = None
        self._q = queue.Queue()
        self._handler = handler
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    run = subject._PlaywrightWorker.run

    def _loop(self):
        while True:
            job = self._q.get()
            if job is None:
                return
            func, args, kwargs, box, done = job
            try:
                box["result"] = self._handler(self, func, args, kwargs, done)
            except Exception as e:
                box["error"] = e
            finally:
                if self._handler.__name__ != "wedge":
                    done.set()


def _a_wedged_job_times_out_rather_than_hanging():
    def wedge(worker, func, args, kwargs, done):
        time.sleep(30)          # never finishes; done is never set

    worker = _StandInWorker(wedge)
    started = time.time()
    try:
        worker.run(lambda w: None, _timeout=1)
        return "fail", "a wedged job returned instead of timing out"
    except subject._WorkerBusy as e:
        elapsed = time.time() - started
        if elapsed > 4:
            return "fail", f"took {elapsed:.1f}s to give up on a 1s timeout"
        if "try again" not in str(e).lower():
            return "fail", f"the message does not tell the model what to do: {e}"
        if not worker.poisoned:
            return "fail", "the worker was not poisoned, so the next call reuses it"
    return "pass", "times out, poisons the worker, returns an actionable sentence"


def _a_poisoned_worker_refuses_rather_than_reusing():
    worker = _StandInWorker(lambda *a: None)
    worker.poisoned = True
    try:
        worker.run(lambda w: None, _timeout=1)
        return "fail", "a poisoned worker accepted a job"
    except subject._WorkerBusy:
        pass
    return "pass", "a poisoned worker refuses so a clean one gets built"


def _a_normal_job_returns_its_result():
    def handle(worker, func, args, kwargs, done):
        return func(worker, *args, **kwargs)

    worker = _StandInWorker(handle)
    result = worker.run(lambda w, n: n * 2, 21, _timeout=5)
    if result != 42:
        return "fail", f"got {result!r}"
    if worker.poisoned:
        return "fail", "a successful job poisoned the worker"
    return "pass", "results come back and the worker stays healthy"


# ================================================================
# THE ERROR FUNNEL
# ================================================================
def _a_browser_tool_never_raises():
    """
    Every public function goes through _tool, which must turn anything at all
    into a readable sentence. A tool that raises inside the agent loop turns
    one bad page into a dead conversation.
    """
    class Boom:
        def run(self, *_a, **_k):
            raise RuntimeError("the browser exploded")

    cases = {
        "generic": RuntimeError("the browser exploded"),
        "timeout": TimeoutError("Timeout 30000ms exceeded"),
        "closed": Exception("Target page, context or browser has been closed"),
    }
    for label, error in cases.items():
        class Raiser:
            def run(self, *_a, **_k):
                raise error

        with _swap("_get_worker", lambda: Raiser()), \
                _swap("_reset_worker", lambda: None):
            out = subject._tool(lambda w: None)
        if not isinstance(out, str):
            return "fail", f"{label} produced {type(out).__name__}, not a string"
        if not out.strip():
            return "fail", f"{label} produced an empty message"
    return "pass", "exceptions become sentences the model can act on"


def _a_missing_playwright_is_explained():
    with _swap("PLAYWRIGHT_AVAILABLE", False):
        out = subject._tool(lambda w: None)
    if "playwright" not in out.lower():
        return "fail", f"did not name the missing dependency: {out!r}"
    return "pass", "a missing Playwright is explained rather than crashed on"


def _every_public_function_goes_through_the_funnel():
    """
    Checked by reading the source rather than by calling them, because calling
    them is precisely what would open a browser.
    """
    import inspect
    unfunnelled = []
    for name, func in vars(subject).items():
        if not name.startswith("browser_") or not callable(func):
            continue
        try:
            body = inspect.getsource(func)
        except (OSError, TypeError):
            continue
        if "_tool(" not in body:
            unfunnelled.append(name)
    if unfunnelled:
        return "fail", f"do not go through _tool: {', '.join(unfunnelled)}"
    count = sum(1 for name, func in vars(subject).items()
                if name.startswith("browser_") and callable(func))
    return "pass", f"all {count} public functions return through the error funnel"


# ================================================================
# FINDING WHAT WAS ASKED FOR -- no browser needed
# ================================================================
def _el(ref, role, name, state=(), region="", in_view=True, lead=False):
    return {"ref": ref, "role": role, "name": name, "state": list(state), "region": region,
            "inView": in_view, "lead": lead, "card": ""}


_PAGE = [
    _el("e1", "searchbox", "Search", ["empty"], "header"),
    _el("e2", "button", "Dislike this video", ["not pressed"]),
    _el("e3", "button", "like this video along with 1,234 other people", ["not pressed"]),
    _el("e4", "button", "Subscribe to Tame Impala."),
    _el("e5", "link", "Tame Impala - Loser (Official Video)", lead=True),
    _el("e6", "link", "Tame Impala", lead=False),
    _el("e7", "link", "Tame Impala - Loser (Live at Coachella)", lead=True),
    _el("e8", "button", "Like this comment", ["not pressed"], in_view=False),
]


def _a_description_finds_the_control():
    cases = {"like": "e3", "the like button": "e3", "Dislike": "e2", "subscribe": "e4",
             "e7": "e7", "the second result": "e7", "first video": "e5"}
    wrong = []
    for target, wanted in cases.items():
        element, _near, why = subject._resolve(_PAGE, target)
        if element is None or element["ref"] != wanted:
            wrong.append(f"{target!r} -> {element and element['ref']} ({why})")
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(cases)} descriptions found the right control, by name, ref and order"


def _a_miss_says_what_is_there():
    element, near, why = subject._resolve(_PAGE, "add to cart")
    if element is not None:
        return "fail", f"invented a match: {element['name']!r}"
    element, near, why = subject._resolve(_PAGE, "search", roles=subject._FIELD_ROLES)
    if element is None or element["ref"] != "e1":
        return "fail", "typing 'search' did not find the search box"
    return "pass", "nothing is clicked on a guess, and typing only goes into boxes"


# ================================================================
# READING A REAL PAGE -- headless, off screen, a throwaway profile
# ================================================================
_FIXTURE = """<!doctype html><html><head><title>Fixture video</title></head><body>
<header><input type="search" aria-label="Search"></header>
<main><h1>Loser</h1>
<button id="like" aria-label="like this video along with 1,234 other people" aria-pressed="false">1.2K</button>
<button id="share">Share</button>
<div id="more" style="cursor:pointer;display:inline-block">Load more</div>
<label><input type="checkbox" style="position:absolute;opacity:0;width:1px;height:1px"> Autoplay</label>
<input type="password" aria-label="Password"></main>
<script>
like.onclick = () => like.setAttribute('aria-pressed', like.getAttribute('aria-pressed') === 'true' ? 'false' : 'true');
share.onclick = () => { const d = document.createElement('div'); d.setAttribute('role', 'dialog');
  d.setAttribute('aria-modal', 'true'); d.setAttribute('aria-label', 'Share');
  d.innerHTML = '<button>Copy link</button>'; document.body.appendChild(d); };
more.addEventListener('click', () => { for (let i = 0; i < 3; i++) { const a = document.createElement('a');
  a.href = '#' + i; a.textContent = 'Extra ' + i; document.body.appendChild(a); } });
</script></body></html>"""


# Where likes and comments hide from a page reader: an icon button with no
# name, comments built only when scrolled to, a placeholder that becomes the
# editor when clicked, a button shown only on hover, a widget in an iframe.
_SOCIAL = r"""<!doctype html><html><head><title>A post</title><style>
.c .more{visibility:hidden} .c:hover .more{visibility:visible} #ph{cursor:text}</style></head><body>
<button id="heart" data-testid="like"><svg width="16" height="16"></svg></button>
<div style="height:2200px"></div><div id="end">Comments</div><div id="comments"></div>
<script>
heart.onclick = () => heart.setAttribute('aria-pressed', 'true');
new IntersectionObserver((seen, io) => { if (!seen[0].isIntersecting) return; io.disconnect();
  comments.innerHTML = '<div id="box"><div id="ph" tabindex="0">Add a comment...</div></div>'
    + '<div class="c">Nice <button class="more">More actions</button></div>'
    + '<iframe style="width:500px;height:120px" srcdoc="<textarea placeholder=&quot;Join the discussion&quot;></textarea>'
    + '<button onclick=&quot;this.after(document.querySelector(`textarea`).value)&quot;>Post</button>"></iframe>';
  ph.onclick = () => { box.innerHTML = '<div contenteditable="true" role="textbox" aria-label="Add a comment..."></div>'
    + '<button id="send">Comment</button>';
    send.onclick = () => box.insertAdjacentHTML('afterend', '<p>' + box.firstChild.innerText + '</p>'); };
}).observe(end);
</script></body></html>"""


def _headless(check, html=None):
    """Runs check(w) against a fixture in a headless Chromium, in a thread of its own."""
    import types
    box = {}

    def run():
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                try:
                    browser = pw.chromium.launch(headless=True)
                except Exception as e:
                    box["skip"] = f"no headless Chromium to read a page with ({str(e)[:60]})"
                    return
                try:
                    page = browser.new_page()
                    page.set_content(html or _FIXTURE)
                    w = types.SimpleNamespace(pw=pw, browser=browser, context=page.context,
                                              page=page, attached=False, owns_page=True,
                                              owns_window=True, last_clickable=[],
                                              last_elements={}, last_dialog=None, poisoned=False)
                    box["result"] = check(w)
                finally:
                    browser.close()
        except Exception as e:
            box["error"] = e

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(60)
    if "skip" in box:
        return "skip", box["skip"]
    if "error" in box:
        return "fail", f"{type(box['error']).__name__}: {str(box['error'])[:120]}"
    return box.get("result") or ("fail", "the headless check did not finish in 60s")


class _FakeConfig(dict):
    def set(self, key, value):
        self[key] = value


def _with_plugin_config(check):
    """Runs check with a throwaway data.json, so the real remembered tab is left alone."""
    import types

    def wrapped(w):
        saved = subject._app
        subject._app = types.SimpleNamespace(config=_FakeConfig())
        try:
            return check(w)
        finally:
            subject._app = saved
    return wrapped


def _one_tab_is_kept_and_reused():
    def check(w):
        start = len(w.context.pages)
        if subject._claim_tab(w) is not None:
            return "fail", "no tab could be claimed"
        first, remembered = w.page, subject._remembered_tab_id()
        if not remembered:
            return "fail", "the tab's id was not remembered"
        w.page = None                                   # as a fresh session would start
        subject._claim_tab(w)
        if w.page is not first or not w.tab_reused:
            return "fail", "a second session opened another tab instead of reusing the first"
        if len(w.context.pages) != start + 1:
            return "fail", f"{len(w.context.pages) - start} tabs were opened for one"
        first.close()
        w.page = None
        subject._claim_tab(w)
        if w.page is first or w.tab_reused or subject._remembered_tab_id() == remembered:
            return "fail", "after the tab was closed, no new one was made and remembered"
        return "pass", "one tab opened, found again by the next session, replaced only once closed"
    return _headless(_with_plugin_config(check))


def _new_tab_links_stay_in_das_tab():
    pages = {
        "start": ("<title>start</title><a id=out href='https://das.test/landed' target=_blank>out</a>"
                  "<button id=pop onclick=\"window.open('https://das.test/popped')\">pop</button>"),
        "landed": "<title>landed</title>",
        "popped": "<title>popped</title>",
    }

    def check(w):
        w.context.route("https://das.test/**", lambda route: route.fulfill(
            content_type="text/html", body=pages.get(route.request.url.rsplit("/", 1)[-1], "")))
        subject._claim_tab(w, "https://das.test/start")
        w.page.wait_for_selector("#out")
        start = len(w.context.pages)
        before = subject._page_state(w)
        w.page.click("#out")
        result = subject._settle(w, before)
        if len(w.context.pages) != start or w.page.title() != "landed":
            return "fail", f"a target=_blank link left {len(w.context.pages) - start} extra tab(s)"
        w.page.go_back()
        w.page.wait_for_selector("#pop")
        before = subject._page_state(w)
        w.page.click("#pop")
        w.page.wait_for_timeout(500)          # not time.sleep: that would stop Playwright's events
        result = subject._settle(w, before)
        if result != "folded" or len(w.context.pages) != start or w.page.title() != "popped":
            return "fail", (f"window.open was not folded into Das's tab "
                            f"(settle={result!r}, tabs +{len(w.context.pages) - start})")
        return "pass", "a new-tab link and a window.open both stayed in the one tab"
    return _headless(_with_plugin_config(check))


def _a_page_is_read_like_a_screen_reader():
    def check(w):
        snap = subject._snapshot_impl(w, focus="like", limit=40)
        named = {e["name"]: e for e in snap.get("elements") or []}
        like = named.get("like this video along with 1,234 other people")
        if like is None:
            return "fail", f"the like button was not named by its label: {sorted(named)}"
        if "not pressed" not in like["state"]:
            return "fail", f"its state was not read: {like['state']}"
        for wanted in ("Load more", "Autoplay", "Search"):
            if wanted not in named:
                return "fail", f"'{wanted}' was not found on the page"
        return "pass", f"{len(named)} controls, named and with their state"
    if not subject.PLAYWRIGHT_AVAILABLE:
        return "skip", "Playwright is not installed"
    return _headless(check)


def _acting_reports_what_changed():
    def check(w):
        said = subject._act_impl(w, {"do": "click", "target": "like"})["message"]
        if "now pressed" not in said:
            return "fail", f"the like did not report its new state: {said}"
        said = subject._act_impl(w, {"do": "click", "target": "Load more"})["message"]
        if "Extra" not in said:
            return "fail", f"what appeared was not reported: {said}"
        said = subject._act_impl(w, {"do": "click", "target": "Share"})["message"]
        if "dialog opened" not in said:
            return "fail", f"the dialog was not reported: {said}"
        snap = subject._snapshot_impl(w, limit=40)
        if any(e["region"] != "dialog" for e in snap.get("elements") or []):
            return "fail", "with a modal dialog open, things behind it were still offered"
        refused = subject._act_impl(w, {"do": "type", "target": "Password", "text": "x"})
        if refused.get("ok"):
            return "fail", "a password was typed"
        return "pass", "pressed, what appeared, a dialog opening -- each reported; no passwords"
    if not subject.PLAYWRIGHT_AVAILABLE:
        return "skip", "Playwright is not installed"
    return _headless(check)


def _likes_and_comments_are_reachable():
    def check(w):
        said = subject._act_impl(w, {"do": "click", "target": "like"})["message"]
        if "now pressed" not in said:
            return "fail", f"an icon-only like button was not found or not reported: {said}"
        said = subject._act_impl(w, {"do": "type", "target": "Add a comment", "text": "Nice one"})
        if not said.get("ok"):
            return "fail", f"the comment box, below the fold and opened by a click, was not reached: {said['message']}"
        said = subject._act_impl(w, {"do": "click", "target": "Comment"})["message"]
        if "Nice one" not in said:
            return "fail", f"the posted comment was not reported, inviting a second post: {said}"
        snap = subject._snapshot_impl(w, focus="more actions", limit=60)
        if not any(e["name"] == "More actions" for e in snap.get("elements") or []):
            return "fail", "a button shown only on hover was not listed"
        said = subject._act_impl(w, {"do": "type", "target": "Join the discussion", "text": "hi"})
        if not said.get("ok"):
            return "fail", f"a box inside an iframe was not reached: {said['message']}"
        said = subject._act_impl(w, {"do": "click", "target": "Post"})["message"]
        if "hi" not in said:
            return "fail", f"a click inside an iframe was not reported: {said}"
        return "pass", "icon button, lazy comments, click-to-open editor, hover button and iframe all reached"
    if not subject.PLAYWRIGHT_AVAILABLE:
        return "skip", "Playwright is not installed"
    return _headless(check, _SOCIAL)


# ================================================================
# LIVE - opt in with PROJECTOS_TEST_BROWSER=1
# ================================================================
def _live_open_read_and_close():
    if not LIVE:
        return "skip", "set PROJECTOS_TEST_BROWSER=1 to drive a real browser"

    opened = subject.browser_open("https://example.com")
    if "error" in opened.lower() or "could not" in opened.lower():
        return "fail", f"could not open: {opened}"
    try:
        text = subject.browser_get_page_text(500)
        if "example domain" not in text.lower():
            return "fail", f"the page did not load as expected: {text[:80]!r}"
        items = subject.browser_list_clickable_items(10)
        if "1." not in items:
            return "fail", f"nothing clickable was listed: {items[:80]!r}"
    finally:
        subject.browser_close()
    return "pass", "opened a real window, read it, listed links, closed it"


def _live_status_is_honest_when_closed():
    if not LIVE:
        return "skip", "set PROJECTOS_TEST_BROWSER=1 to drive a real browser"
    subject.browser_close()
    status = subject.browser_status()
    if not isinstance(status, str) or not status.strip():
        return "fail", "status returned nothing"
    return "pass", f"reports its own state: {status[:60]}"


CHECKS = [
    ("browser: urls resolve", _urls_resolve),
    ("browser: site aliases are real urls", _every_site_alias_is_a_real_url),
    ("browser: key names map to playwright", _key_names_map_to_playwright),
    ("browser: selectors are well formed", _the_selectors_are_valid),
    ("browser: settings come from the right place", _settings_come_from_the_most_specific_place),
    ("browser: brave found or honestly absent", _brave_is_found_or_honestly_absent),
    ("browser: debug port is loopback only", _the_debug_endpoint_is_loopback_only),
    ("browser: wedged job times out", _a_wedged_job_times_out_rather_than_hanging),
    ("browser: poisoned worker refuses", _a_poisoned_worker_refuses_rather_than_reusing),
    ("browser: normal job returns its result", _a_normal_job_returns_its_result),
    ("browser: tools never raise", _a_browser_tool_never_raises),
    ("browser: missing playwright explained", _a_missing_playwright_is_explained),
    ("browser: all tools use the funnel", _every_public_function_goes_through_the_funnel),
    ("browser: a description finds the control", _a_description_finds_the_control),
    ("browser: a miss is not a guess", _a_miss_says_what_is_there),
    ("browser: one tab, kept and reused", _one_tab_is_kept_and_reused),
    ("browser: new-tab links stay in its tab", _new_tab_links_stay_in_das_tab),
    ("browser: pages read like a screen reader", _a_page_is_read_like_a_screen_reader),
    ("browser: actions say what changed", _acting_reports_what_changed),
    ("browser: likes and comments are reachable", _likes_and_comments_are_reachable),
    ("browser: LIVE open, read, close", _live_open_read_and_close),
    ("browser: LIVE status when closed", _live_status_is_honest_when_closed),
]
