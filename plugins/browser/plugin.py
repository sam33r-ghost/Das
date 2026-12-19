"""
================================================================
BROWSER - driving the user's own Brave, not a blank one
================================================================
Ported from the module of the same name rather than rewritten. The two hard
problems here were solved once, painfully, and neither solution is obvious
enough to want to rediscover: the threading model, and getting a window inside
the user's real profile. Both are preserved below.

THREADING, WHICH IS THE ONE THAT BITES FIRST

Playwright's sync API is NOT thread-safe. Every object it returns -- Page,
ElementHandle -- is tied to the OS thread that created it, and touching one
from another thread raises `greenlet.error: cannot switch to a different
thread`. The assistant spins up a brand-new QThread for every user command, so
browser_open() and browser_click_item_by_index() land on different threads as a
matter of course.

So every Playwright call is funnelled through one dedicated, long-lived worker
thread that owns the browser for the life of the app. Public functions enqueue
work and block for the result. Every job is time-boxed: if a page wedges the
caller gets a sentence instead of a hang, and the worker is marked poisoned so
the next call builds a clean one.

THE USER'S OWN PROFILE, IN ONE TAB OF ITS OWN

An isolated profile is logged out of everything, which makes most real requests
impossible. But attaching over CDP and calling new_page() drops the automation
tab in front of whatever the user is working in, and a window of its own was
raised over their work on every job.

The answer is ONE TAB inside their real profile -- same cookies, same logins,
same extensions -- opened in the background and never brought to the front.
Its id is remembered in data.json, so Das goes back to the same tab every
time, across restarts, and only opens another once the user has closed it.
Focus emulation lets it be driven while hidden. See SESSION ESTABLISHMENT.

WHAT CHANGED IN THE PORT

Only what the plugin contract requires. Configuration is read through
_setting(), which checks this plugin's own data.json before falling back to the
user's controls.py -- so installing this from a community list does not mean
editing a core file to set a browser path. The public functions are registered
through register(app) rather than imported. Nothing else moved.
"""
import os
import re
import sys
import time
import queue
import subprocess
import threading
import urllib.parse

try:
    import winreg
except ImportError:  # non-Windows dev environments
    winreg = None

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

_app = None


def _setting(name, default=None):
    """
    One configuration value, from the most specific place that has it.

    This plugin's own data.json first, then the user's global controls.py,
    then the default. The plugin file matters for the community case: someone
    installing this should be able to point it at their browser without
    editing a core file they did not write.
    """
    if _app is not None:
        value = _app.config.get(name)
        if value is not None:
            return value
        return getattr(_app.settings, name, default)
    return default


SITE_ALIASES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "amazon": "https://www.amazon.com",
    "netflix": "https://www.netflix.com",
    "reddit": "https://www.reddit.com",
    "github": "https://www.github.com",
    "spotify": "https://open.spotify.com",
    "chatgpt": "https://chatgpt.com",
    "maps": "https://maps.google.com",
}

# CSS-only selectors (Playwright doesn't use Selenium's `By` enum).
SEARCH_BOX_SELECTORS = [
    "textarea[name='search_query']",
    "input[name='search_query']",
    "textarea[name='q']",
    "input[name='q']",
    "input[type='search']",
    "input[aria-label*='Search' i]",
    "input[placeholder*='Search' i]",
]

CLICKABLE_SELECTOR = (
    "a[href], button, input:not([type='hidden']), select, textarea, "
    "[role='button'], [role='link'], [role='tab'], [role='menuitem'], "
    "[role='checkbox'], [role='radio'], [role='switch'], [role='option'], "
    "[contenteditable='true'], summary"
)

# Semantic/ARIA landmarks used to LABEL (not remove) chrome so real content
# is listed first but nav/header/footer links are still clickable when
# that's genuinely what's wanted. Works across any site that uses standard
# HTML5 landmark tags or ARIA roles - no site-specific selectors needed.
LANDMARK_SELECTOR_MAP = [
    ("nav", "nav, [role='navigation']"),
    ("header", "header, [role='banner']"),
    ("footer", "footer, [role='contentinfo']"),
    ("sidebar", "aside, [role='complementary']"),
    ("dialog", "dialog, [role='dialog'], [role='alertdialog']"),
]

# Many modern apps (YouTube, etc.) don't use real <header>/<nav> tags at all -
# they're custom elements with no ARIA landmark role. LANDMARK_SELECTOR_MAP
# alone misses those entirely, which is why chrome like the filter bar was
# still winning index #1 by sheer visual position. This regex catches
# conventional id/class naming for chrome even on non-semantic markup.
CHROME_KEYWORD_RE = (
    r"\b(nav|menu|header|footer|sidebar|side-nav|toolbar|topbar|appbar|"
    r"masthead|drawer|breadcrumb|pagination|cookie|consent|chip-?bar|"
    r"filter-?bar|filter-?menu|filter-?renderer|tab-?bar|tablist|skip-?link|"
    r"site-?nav|global-?nav|guide-?renderer)\b"
)

# Selenium's Keys.XYZ names -> Playwright's keyboard key names.
KEY_NAME_MAP = {
    "ENTER": "Enter", "RETURN": "Enter", "TAB": "Tab",
    "ESCAPE": "Escape", "ESC": "Escape",
    "BACKSPACE": "Backspace", "DELETE": "Delete", "SPACE": " ",
    "ARROW_UP": "ArrowUp", "ARROW_DOWN": "ArrowDown",
    "ARROW_LEFT": "ArrowLeft", "ARROW_RIGHT": "ArrowRight",
    "UP": "ArrowUp", "DOWN": "ArrowDown", "LEFT": "ArrowLeft", "RIGHT": "ArrowRight",
    "PAGE_UP": "PageUp", "PAGE_DOWN": "PageDown", "HOME": "Home", "END": "End",
}


# ================================================================
# WORKER THREAD - owns the single Playwright event loop
# ================================================================
class _WorkerBusy(Exception):
    """Raised when the worker thread did not finish a job in time."""


class _PlaywrightWorker:
    """Runs every Playwright call on one dedicated background thread so the
    sync API's thread-affinity requirement is never violated, no matter
    which QThread in the app triggered the call.

    Every job is time-boxed. If Playwright wedges -- a page that never fires
    load, a native dialog swallowing input, a browser killed mid-call -- the
    caller gets an error string instead of blocking forever, and the worker is
    marked poisoned so the next call builds a clean one. The old version did a
    bare done.wait() with no timeout, which is how a single stuck page could
    freeze the entire assistant permanently."""

    def __init__(self):
        self.pw = None
        self.browser = None       # set when attached to the user's real Brave over CDP
        self.context = None
        self.page = None          # the automation window's page
        self.attached = False     # True = driving the user's own profile
        self.owns_page = False    # True = we opened it, so we may close it
        self.owns_window = False  # True = the page lives in a window we created
        self.page_session = None  # CDP session keeping the driven tab awake in the background
        self.tab_reused = False   # True = this session found Das's tab from before
        self.last_clickable = []
        self.last_elements = {}   # ref -> element, for the numbered listing
        self.last_dialog = None
        self.poisoned = False
        self._start_error = None
        self._q = queue.Queue()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="PlaywrightWorker")
        self._thread.start()
        if not self._ready.wait(60):
            self.poisoned = True
            self._start_error = "Playwright did not start within 60 seconds."

    def _loop(self):
        try:
            self.pw = sync_playwright().start()
        except Exception as e:
            self._start_error = f"Playwright failed to start: {e}"
            self._ready.set()
            return
        self._ready.set()
        while True:
            job = self._q.get()
            if job is None:
                break
            func, args, kwargs, box, done = job
            try:
                box["result"] = func(self, *args, **kwargs)
            except Exception as e:
                box["error"] = e
            finally:
                done.set()

    def run(self, func, *args, _timeout=None, **kwargs):
        if self._start_error:
            raise RuntimeError(self._start_error)
        if self.poisoned:
            raise _WorkerBusy("The browser worker is being rebuilt. Try the command again.")

        if _timeout is None:
            _timeout = float(_setting("BROWSER_CALL_TIMEOUT", 45))

        box, done = {}, threading.Event()
        self._q.put((func, args, kwargs, box, done))
        if not done.wait(_timeout):
            # The job is still running on the worker thread and we cannot kill
            # it, so we abandon the whole worker. It is a daemon thread and
            # will die with the process; the next call gets a fresh one.
            self.poisoned = True
            raise _WorkerBusy(
                f"The browser stopped responding after {int(_timeout)}s, so I gave up on that "
                "step and reset the browser connection. Try again."
            )
        if "error" in box:
            raise box["error"]
        return box["result"]

    def shutdown(self):
        try:
            self._q.put(None)
        except Exception:
            pass


_worker = None
_worker_lock = threading.Lock()


def _get_worker() -> "_PlaywrightWorker":
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.poisoned:
            _worker.shutdown()
            _worker = None
        if _worker is None:
            _worker = _PlaywrightWorker()
    return _worker


def _reset_worker():
    """Drops the current worker so the next call starts from scratch."""
    global _worker
    with _worker_lock:
        if _worker is not None:
            _worker.shutdown()
        _worker = None


def _tool(func, *args, _timeout=None, **kwargs) -> str:
    """
    Single funnel for every public browser_* function.

    Guarantees the model always gets a readable string back: never an
    exception, never a hang, never a None. Anything unexpected is turned into
    a sentence that tells the model what to do next, because a tool that
    raises inside the agent loop is what turns one bad page into a dead
    conversation.
    """
    if not PLAYWRIGHT_AVAILABLE:
        return _unavailable()
    try:
        result = _get_worker().run(func, *args, _timeout=_timeout, **kwargs)
        return result if isinstance(result, str) else str(result)
    except _WorkerBusy as e:
        return str(e)
    except Exception as e:
        message = str(e).strip().splitlines()[0] if str(e).strip() else e.__class__.__name__
        if "Timeout" in e.__class__.__name__ or "timeout" in message.lower():
            return (f"That browser step timed out ({message}). The page may still be loading -- "
                    "try browser_get_page_text or browser_list_clickable_items to see where things got to.")
        if "closed" in message.lower() or "disconnect" in message.lower():
            _reset_worker()
            return ("The browser connection was lost (the tab or browser was probably closed). "
                    "Call browser_open to start a fresh one.")
        return f"Browser error: {message}"


def _require_page(w) -> str:
    """
    Returns an error string if the page isn't ready, else None.

    If no window is open it opens one rather than dead-ending. Every other
    browser tool depends on this, and making the model recover from
    "call browser_open first" mid-chain is exactly the kind of trap that
    burns tool hops and ends in a confused answer.
    """
    if _session_is_alive(w):
        return None
    if not _setting("BROWSER_AUTO_OPEN", True):
        return "No browser is open yet. Call browser_open first."
    result = _open_impl(w, "")
    if _session_is_alive(w):
        return None
    return result or "No browser tab could be opened."


# ================================================================
# BINARY DISCOVERY
# ================================================================
def _find_brave_binary():
    """Detect Brave (or another Chromium browser) across registry and
    standard install locations. Playwright will drive whatever .exe this
    returns via executable_path."""
    if winreg is not None:
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, r"Software\Microsoft\Windows\CurrentVersion\App Paths\brave.exe") as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    if val and os.path.exists(val):
                        return val
            except OSError:
                pass

    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        os.path.expandvars(r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        os.path.expandvars(r"%PROGRAMFILES(X86)%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path

    import shutil as _shutil
    which = _shutil.which("brave") or _shutil.which("chrome")
    if which:
        return which

    return None


# ================================================================
# SESSION ESTABLISHMENT - one tab of its own, in the user's own Brave
# ================================================================
# Three things were wrong before:
#
#   * launch_persistent_context() against a scratch directory meant a browser
#     with none of the user's logins.
#   * context.new_page() puts the automation tab in front, in whatever window
#     the user is working in, so the two fight over the foreground.
#   * a separate window fixed that, but every job raised it over what the user
#     was doing, and every new session opened another one.
#
# So the assistant has ONE TAB, in the user's real profile, that it never
# brings to the front. It is created in the background (Target.createTarget
# with background set), its id is kept in this plugin's data.json, and every
# session -- after a restart of Das too -- finds that tab again instead of
# opening another. Only when the user has closed it is a new one made.
#
# A background tab is hidden, and Chromium stops drawing hidden tabs. Most of
# Playwright still works there, but a click waits for the element to be stable
# across animation frames that never come: measured, an ordinary click timed
# out after 8s. Focus emulation on that one tab makes it behave as if it were
# on screen -- the same click took 0.02s -- while the tab the user is looking
# at stays the one they see.


def _user_data_dir() -> str:
    """The real Brave profile root, i.e. the parent of 'Default'."""
    configured = _setting("BRAVE_USER_DATA_DIR", None)
    if configured:
        return os.path.expandvars(os.path.expanduser(configured))

    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data"),
        os.path.expanduser("~/Library/Application Support/BraveSoftware/Brave-Browser"),
        os.path.expanduser("~/.config/BraveSoftware/Brave-Browser"),
    ]
    for path in candidates:
        if path and os.path.isdir(path):
            return path
    return candidates[0]


def _debug_port() -> int:
    return int(_setting("BROWSER_DEBUG_PORT", 9222))


def _cdp_endpoint() -> str:
    return f"http://127.0.0.1:{_debug_port()}"


def _cdp_is_listening(timeout: float = 1.0) -> bool:
    """True when something is already serving the DevTools endpoint."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"{_cdp_endpoint()}/json/version", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _wait_for_cdp(timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _cdp_is_listening(timeout=0.8):
            return True
        time.sleep(0.4)
    return False


def _brave_is_running() -> bool:
    try:
        import psutil
        for proc in psutil.process_iter(["name"]):
            if (proc.info.get("name") or "").lower() == "brave.exe":
                return True
        return False
    except ImportError:
        pass

    if os.name != "nt":
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq brave.exe"],
                             capture_output=True, text=True, timeout=10)
        return "brave.exe" in (out.stdout or "").lower()
    except Exception:
        return False


def _close_brave_gracefully(timeout: float = 12.0) -> bool:
    """
    Asks Brave to quit the polite way. taskkill WITHOUT /F posts WM_CLOSE, so
    Brave shuts down normally and writes its session file -- which is what
    lets --restore-last-session bring every tab back afterwards.
    """
    if os.name != "nt":
        return False
    try:
        subprocess.run(["taskkill", "/IM", "brave.exe"],
                       capture_output=True, text=True, timeout=15)
    except Exception:
        return False

    deadline = time.time() + timeout
    while time.time() < deadline:
        if not _brave_is_running():
            return True
        time.sleep(0.5)

    if _setting("BROWSER_FORCE_KILL_IF_STUCK", True):
        try:
            subprocess.run(["taskkill", "/F", "/T", "/IM", "brave.exe"],
                           capture_output=True, text=True, timeout=15)
        except Exception:
            return False
        deadline = time.time() + 6
        while time.time() < deadline:
            if not _brave_is_running():
                return True
            time.sleep(0.4)
    return not _brave_is_running()


def _launch_real_brave(restore_session: bool = False, start_url: str = "") -> str:
    """
    Starts the user's own Brave against their real profile with remote
    debugging enabled. Returns an error string, or None on success.
    """
    binary = _setting("BRAVE_PATH", None) or _find_brave_binary()
    if not binary or not os.path.exists(binary):
        return ("Could not locate brave.exe. Set BRAVE_PATH in controls.py to "
                "the full path of your Brave executable.")

    args = [
        binary,
        f"--remote-debugging-port={_debug_port()}",
        # Without this, newer Chromium builds reject the DevTools websocket
        # handshake because of the Origin header.
        "--remote-allow-origins=*",
        f"--user-data-dir={_user_data_dir()}",
        f"--profile-directory={_setting('BRAVE_PROFILE_DIRECTORY', 'Default') or 'Default'}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if restore_session:
        args.append("--restore-last-session")
    if start_url:
        args.append(start_url)

    try:
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0)
                                       | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen(args, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kwargs)
    except Exception as e:
        return f"Failed to start Brave: {e}"

    if not _wait_for_cdp(float(_setting("BROWSER_LAUNCH_TIMEOUT", 25))):
        return ("Brave started but never opened its automation port. Close every "
                "Brave window and try again.")
    return None


def _prepare_page(w, page):
    """Applies the timeouts and safety handlers every automation page needs."""
    try:
        page.set_default_timeout(float(_setting("BROWSER_ACTION_TIMEOUT", 15)) * 1000)
        page.set_default_navigation_timeout(
            float(_setting("BROWSER_NAVIGATION_TIMEOUT", 30)) * 1000)
    except Exception:
        pass
    try:
        # A native alert/confirm/beforeunload blocks the renderer until it is
        # answered. Playwright auto-dismisses only when nothing is listening,
        # so we answer explicitly and keep a note for the model to read.
        def _on_dialog(dialog):
            try:
                w.last_dialog = f"{dialog.type}: {dialog.message}"
                dialog.dismiss()
            except Exception:
                pass
        page.on("dialog", _on_dialog)
    except Exception:
        pass
    try:
        page.on("close", lambda *_: None)
    except Exception:
        pass
    return page


_TAB_KEY = "automation_tab"     # data.json: the browser's id for the tab Das works in


def _target_id(w, page):
    """The browser's own id for a tab. It stays the same for as long as the tab is open."""
    known = getattr(page, "_das_target_id", None)
    if known:
        return known
    session = w.context.new_cdp_session(page)
    try:
        target = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    finally:
        try:
            session.detach()
        except Exception:
            pass
    try:
        page._das_target_id = target
    except Exception:
        pass
    return target


def _remembered_tab_id():
    return _app.config.get(_TAB_KEY) if _app is not None else None


def _remember_tab(target_id):
    if _app is not None and _app.config.get(_TAB_KEY) != target_id:
        _app.config.set(_TAB_KEY, target_id)


def _find_remembered_tab(w):
    """Das's tab, if it is still open -- after a restart of Das as well."""
    wanted = _remembered_tab_id()
    if not wanted:
        return None
    for page in w.context.pages:
        if page.is_closed():
            continue
        try:
            if _target_id(w, page) == wanted:
                return page
        except Exception:
            continue
    return None


def _new_background_tab(w, start_url):
    """
    A new tab that does not come to the front: it opens behind the tab the
    user is on, in the window they last used. Returns None if the browser
    refuses, so the caller can fall back.
    """
    seed = next((p for p in w.context.pages if not p.is_closed()), None)
    if seed is None:
        return None
    session = w.context.new_cdp_session(seed)
    try:
        # In the same profile as the tab it is made from -- without this it
        # lands in the browser's default one, which need not be ours.
        request = {"url": start_url, "background": True}
        context_id = session.send("Target.getTargetInfo")["targetInfo"].get("browserContextId")
        if context_id:
            request["browserContextId"] = context_id
        with w.context.expect_page(timeout=20000) as info:
            created = session.send("Target.createTarget", request)
        page = info.value
        try:
            page._das_target_id = created["targetId"]
        except Exception:
            pass
        return page
    finally:
        try:
            session.detach()
        except Exception:
            pass


# Links that would open a new tab open in this one instead. A new tab would
# come to the front over what the user is doing, and the job would carry on
# somewhere other than the tab Das keeps.
_SAME_TAB_JS = r"""
if (!window.__dasSameTab) { window.__dasSameTab = true;
document.addEventListener('click', e => {
  const a = e.target instanceof Element ? e.target.closest('a[target]') : null;
  if (a && a.href && !/^javascript:/i.test(a.href) && a.target.toLowerCase() !== '_self')
    a.target = '_self';
}, true); }
"""


def _keep_awake(w, page):
    """
    Focus emulation for the tab being driven, so it behaves as if it were on
    screen while it stays behind the user's tab. It lasts as long as the CDP
    session that set it, so moving to another tab ends it on the old one.
    """
    old = getattr(w, "page_session", None)
    if old is not None:
        try:
            old.detach()
        except Exception:
            pass
    w.page_session = None
    if page is None or not getattr(w, "attached", False):
        return                    # nothing to drive, or a browser of Das's own that nobody shares
    try:
        session = w.context.new_cdp_session(page)
        session.send("Emulation.setFocusEmulationEnabled", {"enabled": True})
        w.page_session = session
    except Exception:
        pass


def _claim_tab(w, url: str = "") -> str:
    """
    Points w.page at Das's own tab: the remembered one if it is still open,
    otherwise a new one in the background, which is then remembered. Never
    brings it to the front.
    """
    page = _find_remembered_tab(w)
    w.tab_reused = page is not None
    if page is None:
        # Made blank and pointed at the address afterwards, so the same-tab
        # rule below is in place before the first page loads.
        try:
            page = _new_background_tab(w, "about:blank")
        except Exception:
            page = None
        if page is None:
            # Last resort, when the browser has no tab to create one from or
            # refuses background tabs: an ordinary new tab. It may come to the
            # front, but it is still the one tab Das keeps.
            try:
                page = w.context.new_page()
            except Exception as e:
                return f"Could not open a browser tab: {e}"
        try:
            _remember_tab(_target_id(w, page))
        except Exception:
            pass
    # Registered per connection, so a tab found again needs it again; and the
    # page already showing gets it now rather than at its next navigation.
    for install in (page.add_init_script, page.evaluate):
        try:
            install(_SAME_TAB_JS)
        except Exception:
            pass
    if url and url != "about:blank" and not w.tab_reused:
        try:
            page.goto(url, wait_until="domcontentloaded")
        except Exception:
            pass                  # the caller navigates again and reports what went wrong
    w.page = _prepare_page(w, page)
    w.owns_page = True
    w.owns_window = False
    _keep_awake(w, page)
    return None


def _opened_by(w, page, opener) -> bool:
    """Whether `opener` opened `page` -- also through a link with rel=noopener."""
    try:
        if page.opener() is opener:
            return True
        session = w.context.new_cdp_session(page)
        try:
            info = session.send("Target.getTargetInfo")["targetInfo"]
        finally:
            session.detach()
        return bool(info.get("openerId")) and info.get("openerId") == _target_id(w, opener)
    except Exception:
        return False


def _fold_into_our_tab(w, page) -> bool:
    """
    A tab that Das's own tab opened (window.open, or a link that escaped the
    same-tab rule): its address is opened in Das's tab and it is closed.
    Tabs the user opened meanwhile are not Das's and are left alone.
    """
    if not _opened_by(w, page, w.page):
        return False
    # A popup starts blank and is then sent somewhere. Waited for with
    # Playwright's own timer: time.sleep would stop its events, and the
    # address would never arrive.
    deadline = time.time() + 3
    while time.time() < deadline and (page.url or "about:blank") == "about:blank":
        page.wait_for_timeout(100)
    url = page.url
    try:
        page.close()
    except Exception:
        pass
    if url and url != "about:blank":
        try:
            w.page.goto(url, wait_until="domcontentloaded")
        except Exception:
            pass
    return True


def _attach_over_cdp(w, url: str = "") -> str:
    """Connects to the running Brave and claims a window of our own."""
    try:
        # no_defaults: this is the user's own browser, so leave it as they set
        # it. Without it Playwright applies its defaults to EVERY tab it
        # attaches to, not just ours -- above all prefers-color-scheme: light,
        # which turned every dark-mode site light for as long as Das stayed
        # connected, plus reduced-motion, forced-colors and contrast, focus
        # emulation, and taking over where downloads are saved.
        browser = w.pw.chromium.connect_over_cdp(_cdp_endpoint(), timeout=20000,
                                                 no_defaults=True)
    except TypeError:
        # A Playwright too old for no_defaults: attach anyway, overrides and all.
        try:
            browser = w.pw.chromium.connect_over_cdp(_cdp_endpoint(), timeout=20000)
        except Exception as e:
            return f"Could not attach to Brave: {e}"
    except Exception as e:
        return f"Could not attach to Brave: {e}"

    w.browser = browser
    w.attached = True
    try:
        w.context = browser.contexts[0] if browser.contexts else browser.new_context()
    except Exception as e:
        w.browser = None
        w.attached = False
        return f"Attached to Brave but found no usable profile context: {e}"

    return _claim_tab(w, url)


def _launch_isolated(w, url: str = "") -> str:
    """
    The old behaviour: a throwaway profile with no logins. Only used as a
    fallback, or when BROWSER_MODE is explicitly set to 'isolated'.
    """
    binary = _setting("BRAVE_PATH", None) or _find_brave_binary()
    if not binary or not os.path.exists(binary):
        return "Error: Could not locate brave.exe (or chrome.exe). Verify BRAVE_PATH in controls.py."

    automation_profile = os.path.join(
        os.path.expanduser("~"), "AppData", "Local", "NovaAutomationProfilePW"
    )
    os.makedirs(automation_profile, exist_ok=True)

    try:
        w.context = w.pw.chromium.launch_persistent_context(
            automation_profile,
            executable_path=binary,
            headless=False,
            viewport=None,
            args=["--no-first-run", "--no-default-browser-check",
                  "--disable-notifications", "--start-maximized"],
            # "null" means do not override: pages follow Windows' dark or light
            # setting, as in the user's own browser, instead of Playwright's
            # default of forcing light.
            color_scheme="null", reduced_motion="null", forced_colors="null",
            contrast="null",
        )
        w.browser = None
        w.attached = False
        page = w.context.pages[0] if w.context.pages else w.context.new_page()
        w.page = _prepare_page(w, page)
        w.owns_page = True
        w.owns_window = True
        return None
    except Exception as e:
        w.context = None
        w.page = None
        return f"Failed to open browser: {str(e)}"


def _establish_session(w, url: str = "") -> str:
    """Gets w.page pointing at a live page. Returns an error string or None."""
    mode = str(_setting("BROWSER_MODE", "attach")).lower()

    if mode == "isolated":
        return _launch_isolated(w, url)

    # 1. Already-running Brave with debugging on -- the ideal case.
    if _cdp_is_listening():
        err = _attach_over_cdp(w, url)
        if err is None:
            return None

    # 2. Brave is running, but not automatable.
    if _brave_is_running():
        on_conflict = str(_setting("BROWSER_ON_RUNNING_BRAVE", "restart")).lower()

        if on_conflict == "ask":
            return ("Your Brave is already open, but it was not started in automation "
                    "mode, so I cannot drive it. Say the word and I will restart it "
                    "for you -- your tabs will come back.")
        if on_conflict == "isolated":
            return _launch_isolated(w, url)

        if not _close_brave_gracefully():
            return ("Brave is running but would not close, so I cannot attach to it. "
                    "Close Brave manually and try again.")
        err = _launch_real_brave(restore_session=True)
        if err:
            return err
        return _attach_over_cdp(w, url)

    # 3. Brave is not running at all -- start the user's real profile.
    err = _launch_real_brave(restore_session=False)
    if err:
        if _setting("BROWSER_FALLBACK_TO_ISOLATED", True):
            fallback = _launch_isolated(w, url)
            if fallback is None:
                return None
            return f"{err} (fallback also failed: {fallback})"
        return err
    return _attach_over_cdp(w, url)


def _session_is_alive(w) -> bool:
    """
    True only if OUR window is still usable. If the user closed it we do not
    silently adopt one of their tabs -- we report dead so a fresh automation
    window gets created and their browsing is left alone.
    """
    if w.context is None or w.page is None:
        return False
    try:
        if w.page.is_closed():
            return False
        w.page.title()  # throws if the browser went away
        return True
    except Exception:
        w.browser = None
        w.context = None
        w.page = None
        w.attached = False
        w.owns_page = False
        w.owns_window = False
        return False


# ================================================================
# INTERNAL IMPLEMENTATIONS (always run inside the worker thread)
# ================================================================
def _resolve_url(url: str) -> str:
    target = SITE_ALIASES.get((url or "").lower().strip(), (url or "").strip())
    if target and not target.startswith(("http://", "https://", "about:", "file://")):
        target = "https://" + target
    return target


def _open_impl(w, url):
    target = _resolve_url(url)

    if _session_is_alive(w):
        if target:
            return _go_to_impl(w, url)
        return "My browser tab is already open and ready, in the background."

    # Reset any half-built state before trying again.
    w.browser = None
    w.context = None
    w.page = None
    w.attached = False

    error = _establish_session(w, target)
    if error:
        return error
    if w.page is None:
        return "Could not get a usable browser tab. Try browser_open again."

    where = "your own Brave profile" if w.attached else "an isolated profile (you will be logged out)"
    if w.owns_window:
        window = "a separate window"
    elif getattr(w, "tab_reused", False):
        window = "my tab again (it stays in the background)"
    else:
        window = "a tab of my own in the background"

    if target and target != "about:blank":
        current = ""
        try:
            current = w.page.url or ""
        except Exception:
            pass
        if not current.startswith(target[:40]):
            try:
                w.page.goto(target, wait_until="domcontentloaded")
            except Exception as e:
                return (f"Opened {window} using {where}, but navigation failed: {e}")
        return f"Opened {window} using {where} and navigated to {target}."

    return f"Opened {window} using {where}."


def _restart_with_debugging_impl(w):
    """Closes the user's Brave and brings it back with automation enabled."""
    try:
        if w.context is not None:
            _close_impl(w)
    except Exception:
        pass

    was_running = _brave_is_running()
    if was_running and not _close_brave_gracefully():
        return "Brave would not close. Close it manually, then try again."

    err = _launch_real_brave(restore_session=was_running)
    if err:
        return err
    err = _attach_over_cdp(w)
    if err:
        return err
    return ("Brave restarted with automation enabled on your own profile, and I have a tab "
            "of my own in the background." + (" Your previous tabs were restored." if was_running else ""))


def _list_tabs_impl(w):
    if w.context is None:
        return "No browser is open yet. Call browser_open first."
    lines = []
    for i, page in enumerate(w.context.pages):
        if page.is_closed():
            continue
        try:
            marker = "  <- the tab I control" if page is w.page else ""
            lines.append(f"{i + 1}. {page.title()} - {page.url}{marker}")
        except Exception:
            continue
    if not lines:
        return "No open tabs."
    return "Tabs open in the browser:\n" + "\n".join(lines)


def _switch_tab_impl(w, index):
    if w.context is None:
        return "No browser is open yet. Call browser_open first."
    pages = [p for p in w.context.pages if not p.is_closed()]
    if index < 1 or index > len(pages):
        return f"Tab {index} is out of range (1-{len(pages)})."
    w.page = _prepare_page(w, pages[index - 1])
    # We did not open this one, so we must never close it. It is worked in
    # where it is, without being brought to the front.
    w.owns_page = False
    w.last_clickable = []
    _keep_awake(w, w.page)
    return f"Now working in tab {index}, without switching to it: {w.page.title()}"


def _close_impl(w):
    if w.context is None:
        return "No browser is currently open."

    _keep_awake(w, None)          # ends the focus emulation on the tab being driven
    if w.attached:
        try:
            if w.owns_page and w.page is not None and not w.page.is_closed():
                w.page.close()
                _remember_tab(None)
        except Exception:
            pass
        try:
            if w.browser is not None:
                w.browser.close()  # disconnects from CDP; Brave keeps running
        except Exception:
            pass
        message = "Closed my browser tab. Your own tabs are untouched."
    else:
        try:
            w.context.close()
        except Exception:
            pass
        message = "Browser closed."

    w.browser = None
    w.context = None
    w.page = None
    w.attached = False
    w.owns_page = False
    w.owns_window = False
    w.last_clickable = []
    return message


def _status_impl(w):
    """What the browser layer currently thinks is true. Useful when stuck."""
    if not _session_is_alive(w):
        return ("My browser tab is not open. Brave is "
                + ("running" if _brave_is_running() else "not running")
                + ", automation port is "
                + ("open" if _cdp_is_listening() else "closed") + ".")
    try:
        where = ("a separate window" if w.owns_window else
                 "my own tab, in the background" if w.owns_page else
                 "one of your tabs, without switching to it")
        return (f"Driving {'your own profile' if w.attached else 'an isolated profile'} in "
                f"{where}. "
                f"Current page: {w.page.title()} - {w.page.url}")
    except Exception as e:
        return f"Browser session looks unhealthy: {e}"


def _go_to_impl(w, url):
    err = _require_page(w)
    if err:
        return err
    try:
        target = _resolve_url(url)
        w.page.goto(target, wait_until="domcontentloaded")
        return f"Navigated to {target}"
    except Exception as e:
        return f"Navigation failed: {str(e)}"


def _history_step(w, method, verb):
    """
    Back or forward. A page restored from the back-forward cache comes back
    whole and fires no DOMContentLoaded, so waiting for that hung for the full
    30s; the navigation itself is waited for, then the load only briefly.
    """
    err = _require_page(w)
    if err:
        return err
    try:
        response = getattr(w.page, method)(wait_until="commit")
        try:
            # A cached page is already whole: waiting for its load would only
            # run out the timer. A page fetched again is waited for.
            if w.page.evaluate("document.readyState") == "loading":
                w.page.wait_for_load_state("domcontentloaded", timeout=5000)
        except Exception:
            pass
        if response is None and w.page.url in ("", "about:blank"):
            return f"There was no page to go {verb} to."
        return f"Went {verb} a page, to \"{w.page.title()}\" ({w.page.url})."
    except Exception as e:
        return f"Failed to go {verb}: {str(e)}"


def _go_back_impl(w):
    return _history_step(w, "go_back", "back")


def _go_forward_impl(w):
    return _history_step(w, "go_forward", "forward")


def _refresh_impl(w):
    err = _require_page(w)
    if err:
        return err
    try:
        w.page.reload(wait_until="domcontentloaded")
        return "Page refreshed."
    except Exception as e:
        return f"Failed to refresh: {str(e)}"


# Declining, never agreeing. Choosing on the user's behalf what they share with
# a site is not the assistant's call, so the wall is cleared the private way;
# a banner that offers only "Accept" is left for them to answer.
_CONSENT_SELECTORS = [
    "button:has-text('Reject all')",
    "[aria-label='Reject all']",
    "[aria-label*='Reject the use of cookies' i]",
    "button:has-text('Decline all')",
    "button:has-text('Only necessary')",
    "button:has-text('Necessary only')",
    "button:has-text('Use necessary cookies only')",
]
_CONSENT_HINT_JS = r"""
() => /cookie|consent|privacy|before you continue/i.test(
  (document.querySelector('dialog[open], [role=dialog], [aria-modal=true], form[action*=consent],'
   + ' #onetrust-banner-sdk, #CybotCookiebotDialog, [id*=cookie i], [class*=consent i]') || {}).innerText || '')
"""


def _dismiss_consent_if_present(w):
    """Google/YouTube sometimes show a cookie-consent wall on a fresh
    automation profile. Left alone, its buttons crowd out the page itself,
    so "click the first video" answers the consent dialog instead. Cleared
    first -- but only when something on the page looks like one, because
    probing seven selectors on every look costs a noticeable fraction of a
    second each time."""
    try:
        if not w.page.evaluate(_CONSENT_HINT_JS):
            return False
    except Exception:
        return False
    for sel in _CONSENT_SELECTORS:
        try:
            btn = w.page.locator(sel).first
            if btn.is_visible():
                btn.click(timeout=1500)
                w.page.wait_for_timeout(400)
                return True
        except Exception:
            continue
    return False


def _search_youtube_impl(w, query):
    if w.page is None:
        res = _open_impl(w, "")
        if "Failed" in res or "Error" in res:
            return res
    try:
        encoded = urllib.parse.quote(query)
        w.page.goto(f"https://www.youtube.com/results?search_query={encoded}", wait_until="domcontentloaded")
        _dismiss_consent_if_present(w)
        # Wait for real video results to actually render instead of a blind
        # sleep - YouTube's custom elements hydrate asynchronously, and
        # indexing too early was the main reason "item #1" turned out to be
        # a header/logo link rather than the first video.
        try:
            w.page.wait_for_selector("ytd-video-renderer a#video-title", timeout=8000, state="visible")
        except Exception:
            pass
        _list_clickable_impl(w, limit=15)
        return f"Loaded YouTube results for '{query}' and indexed videos."
    except Exception as e:
        return f"YouTube search failed: {str(e)}"


def _search_google_impl(w, query):
    if w.page is None:
        res = _open_impl(w, "")
        if "Failed" in res or "Error" in res:
            return res
    try:
        encoded = urllib.parse.quote(query)
        w.page.goto(f"https://www.google.com/search?q={encoded}", wait_until="domcontentloaded")
        _dismiss_consent_if_present(w)
        return f"Loaded Google search results for '{query}'."
    except Exception as e:
        return f"Google search failed: {str(e)}"


def _type_in_search_box_impl(w, text):
    err = _require_page(w)
    if err:
        return err
    try:
        box = None
        for sel in SEARCH_BOX_SELECTORS:
            loc = w.page.locator(sel).first
            try:
                loc.wait_for(state="visible", timeout=1500)
                box = loc
                break
            except Exception:
                continue
        if box is None:
            return "Could not find a search box on this page."
        box.click()
        box.fill(text)
        box.press("Enter")
        return f"Searched for '{text}' on current page."
    except Exception as e:
        return f"Search failed: {str(e)}"


def _get_page_text_impl(w, max_chars):
    err = _require_page(w)
    if err:
        return err
    try:
        body_text = w.page.inner_text("body")
        return body_text[:max_chars] if body_text else "(Page has no visible text)"
    except Exception as e:
        return f"Failed to read page: {str(e)}"


def _list_clickable_impl(w, limit=40):
    """
    The old numbered listing, now read through the same snapshot as everything
    else -- so the names are accessible names ("like this video", not "1.2K")
    and the numbers map to refs. The line format is unchanged ("N. [role]
    name"), because surface.parse() and older skills read it.
    """
    snap = _snapshot_impl(w, limit=max(int(limit) * 3, 60))
    if snap.get("error"):
        return snap["error"]
    items = [e for e in snap.get("elements") or []
             if e["role"] not in _FIELD_ROLES and e["role"] != "heading"]
    # What is on screen first, as before; reading order within that.
    items = sorted(items, key=lambda e: not e.get("inView"))[:int(limit)]
    w.last_clickable = [e["ref"] for e in items]
    w.last_elements = {e["ref"]: e for e in items}
    if not items:
        return "No clickable items with visible text found on this page."
    lines = []
    for number, element in enumerate(items, start=1):
        where = element.get("region")
        suffix = f" ({where})" if where in ("nav", "header", "footer", "chrome", "side",
                                           "dialog") else ""
        lines.append(f"{number}. [{element['role']}] {element['name'][:90]}{suffix}")
    return "Clickable items:\n" + "\n".join(lines)


def _click_item_by_index_impl(w, index):
    err = _require_page(w)
    if err:
        return err

    if index == 0:  # tolerate 0-based indexing hallucinated by local models
        index = 1

    if not w.last_clickable:
        _list_clickable_impl(w, limit=20)
    if not w.last_clickable:
        return "No clickable items could be found on this page."

    if index < 1 or index > len(w.last_clickable):
        index = min(max(1, index), len(w.last_clickable))

    ref = w.last_clickable[index - 1]
    element = dict(w.last_elements.get(ref) or {"ref": ref, "role": "item", "name": f"#{index}"})
    worked, said = _click_ref(w, element)
    if not worked:
        return f"Could not click item #{index}: {said}"
    return f"Clicked item #{index} ({element['role']} \"{element['name'][:80]}\") -- " \
           f"{said.split(' -- ', 1)[-1]}"


def _click_id_impl(w, target_id):
    err = _require_page(w)
    if err:
        return err
    try:
        item = w.page.locator(f"[data-agent-id='{target_id}']")
        if item.count() == 0:
            return f"No element found with ID {target_id}. Call browser_map_dom again - IDs are reassigned every time the DOM is re-mapped."
        item.scroll_into_view_if_needed()
        url_before = w.page.url
        item.click(timeout=6000)
        try:
            w.page.wait_for_url(lambda u: u != url_before, timeout=2000)
            return f"Clicked element ID {target_id} - now at {w.page.url}"
        except Exception:
            return f"Clicked element ID {target_id}."
    except Exception as e:
        return f"Action failed: {str(e)}"


def _type_id_impl(w, target_id, text):
    err = _require_page(w)
    if err:
        return err
    try:
        item = w.page.locator(f"[data-agent-id='{target_id}']")
        if item.count() == 0:
            return f"No element found with ID {target_id}. Call browser_map_dom again - IDs are reassigned every time the DOM is re-mapped."
        item.scroll_into_view_if_needed()
        item.fill(text, timeout=6000)
        return f"Typed text into element ID {target_id}."
    except Exception as e:
        return f"Typing failed: {str(e)}"


def _type_active_impl(w, text):
    err = _require_page(w)
    if err:
        return err
    try:
        w.page.keyboard.type(text)
        return "Typed text into active element."
    except Exception as e:
        return f"Failed to type: {str(e)}"


def _press_key_impl(w, key_name):
    err = _require_page(w)
    if err:
        return err
    try:
        key = KEY_NAME_MAP.get(key_name.upper(), key_name)
        w.page.keyboard.press(key)
        return f"Pressed {key_name}."
    except Exception as e:
        return f"Key press failed: {str(e)}"


def _scroll_impl(w, direction, amount):
    err = _require_page(w)
    if err:
        return err
    try:
        pixels = amount * 400
        delta = pixels if direction.lower() == "down" else -pixels
        w.page.mouse.wheel(0, delta)
        return f"Scrolled {direction}."
    except Exception as e:
        return f"Scroll failed: {str(e)}"

_MAP_DOM_JS = """
([interactiveSel, landmarks, chromeKeywordSrc, limit]) => {
    const chromeKeywordRe = new RegExp(chromeKeywordSrc, 'i');

    function isVisible(el) {
        const rect = el.getBoundingClientRect();
        const style = window.getComputedStyle(el);
        return rect.width > 0 && rect.height > 0 &&
               style.visibility !== 'hidden' &&
               style.display !== 'none' &&
               style.opacity !== '0' &&
               rect.top < (window.innerHeight || document.documentElement.clientHeight) &&
               rect.bottom > 0 &&
               rect.left < (window.innerWidth || document.documentElement.clientWidth) &&
               rect.right > 0;
    }

    function isOnTop(el, rect) {
        const cx = Math.min(Math.max(rect.left + rect.width / 2, 0), window.innerWidth - 1);
        const cy = Math.min(Math.max(rect.top + rect.height / 2, 0), window.innerHeight - 1);
        const hit = document.elementFromPoint(cx, cy);
        if (!hit) return false;
        return el === hit || el.contains(hit) || hit.contains(el);
    }

    function landmarkOf(el) {
        for (const [name, sel] of landmarks) {
            try { if (el.closest(sel)) return name; } catch (e) {}
        }
        let node = el, depth = 0;
        while (node && depth < 6) {
            const idc = ((node.id || '') + ' ' + (node.className || '')).toString();
            if (chromeKeywordRe.test(idc)) return 'chrome';
            node = node.parentElement;
            depth++;
        }
        return null;
    }

    function isRealLink(el) {
        if (el.tagName.toLowerCase() !== 'a') return false;
        const href = el.getAttribute('href');
        if (!href) return false;
        const h = href.trim();
        if (!h || h === '#' || h.toLowerCase().startsWith('javascript:')) return false;
        try {
            const url = new URL(h, window.location.href);
            if (url.href === window.location.href) return false;
            if ((url.pathname === '/' || url.pathname === window.location.pathname)
                && !url.search && !url.hash) return false;
            return true;
        } catch (e) {
            return false;
        }
    }

    function describe(el) {
        const tag = el.tagName.toLowerCase();
        const role = el.getAttribute('role');
        let kind;
        if (role) kind = role;
        else if (tag === 'a') kind = 'link';
        else if (tag === 'button') kind = 'button';
        else if (tag === 'input') kind = (el.type ? el.type + ' input' : 'input');
        else if (tag === 'select') kind = 'dropdown';
        else if (tag === 'textarea') kind = 'text input';
        else if (tag === 'summary') kind = 'expandable';
        else kind = tag;

        let text = (el.innerText || el.value || el.getAttribute('aria-label') ||
                    el.getAttribute('placeholder') || el.getAttribute('title') || '').trim();
        if (!text) {
            const img = el.querySelector('img[alt]');
            if (img) text = (img.getAttribute('alt') || '').trim();
        }
        text = text.replace(/\\s+/g, ' ').trim().substring(0, 60);
        return { kind, text };
    }

    const items = [];
    document.querySelectorAll(interactiveSel).forEach(el => {
        const rect = el.getBoundingClientRect();
        if (!isVisible(el)) return;
        if (!isOnTop(el, rect)) return;
        const { kind, text } = describe(el);
        if (!text && el.tagName.toLowerCase() !== 'input') return;
        const landmark = landmarkOf(el);
        let score = 0;
        if (isRealLink(el)) score += 2;
        if (landmark) score -= 2;
        items.push({ el, kind, text, landmark, score, top: rect.top, left: rect.left });
    });

    // Real content links win over UI chrome regardless of raw visual
    // position; within a score tier, keep visual reading order.
    items.sort((a, b) => b.score - a.score || a.top - b.top || a.left - b.left);

    const elements = [];
    let idCounter = 1;
    for (const item of items) {
        if (elements.length >= limit) break;
        item.el.setAttribute('data-agent-id', idCounter);
        elements.push({
            id: idCounter,
            type: item.kind,
            text: item.landmark ? `${item.text} (${item.landmark})` : item.text,
        });
        idCounter++;
    }
    return JSON.stringify(elements);
}
"""


def _map_dom_impl(w):
    err = _require_page(w)
    if err:
        return err
    try:
        dom_json = w.page.evaluate(
            _MAP_DOM_JS, [CLICKABLE_SELECTOR, LANDMARK_SELECTOR_MAP, CHROME_KEYWORD_RE, 60]
        )
        return f"Distilled DOM State:\n{dom_json}"
    except Exception as e:
        return f"Failed to map DOM: {str(e)}"


# ================================================================
# SEEING A PAGE THE WAY A SCREEN READER DOES
# ================================================================
# The listings above were built for clicking links, and it shows: they name an
# element by its visible text first, keep only what is in the viewport, rank
# links above everything, and stop at twenty. On YouTube that turned the Like
# button into "[button] 1.2K" -- its counter -- somewhere below twenty
# recommended videos, so nothing could ever ask for "Like" and get it.
#
# This reads a page the way assistive technology does, because sites already
# describe themselves that way for screen readers and keep it accurate:
#
#   role     what kind of thing it is: button, link, textbox, checkbox, tab...
#   name     its accessible name -- aria-labelledby, aria-label, a <label>, alt,
#            placeholder, and only then its text. "like this video along with
#            1,234 other people", not "1.2K".
#   state    pressed, checked, expanded, selected, disabled, what a box holds
#   ref      e12, stamped on the element and kept for as long as it lives, so
#            "click e12" means the same element on the next call too
#
# The whole page is read, not just the viewport, including open shadow roots
# (web components), and an open dialog comes first because nothing behind it
# can be clicked. What is shown is chosen by relevance when there is a lot:
# what is on screen, what matches the job at hand, the fields you type into.
_SNAPSHOT_JS = r"""
(args) => {
  const limit = args.limit || 60;
  const focus = args.focus || [];
  const chromeRe = new RegExp(args.chrome, 'i');
  const vw = window.innerWidth || document.documentElement.clientWidth;
  const vh = window.innerHeight || document.documentElement.clientHeight;
  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  if (typeof window.__dasRef !== 'number') window.__dasRef = 0;
  const refOf = (el) => {
    let r = el.getAttribute('data-das-ref');
    if (!r) { window.__dasRef += 1; r = (args.prefix || '') + 'e' + window.__dasRef; el.setAttribute('data-das-ref', r); }
    return r;
  };

  // Roles that describe a region or a container, not something to act on.
  const CONTAINER = new Set(['presentation','none','generic','group','region','list','listitem',
    'img','image','article','document','main','navigation','banner','contentinfo',
    'complementary','dialog','alertdialog','toolbar','tablist','menu','menubar','tooltip',
    'status','grid','row','rowgroup','cell','columnheader','rowheader','separator','figure',
    'form','search','note','log','marquee','timer','feed','application','table','tabpanel',
    'term','definition','math','paragraph','strong','emphasis','code','time','alert',
    'progressbar','meter','scrollbar','directory','radiogroup','treegrid','tree','text']);
  const INPUT_ROLE = {checkbox:'checkbox', radio:'radio', range:'slider', search:'searchbox',
    number:'spinbutton', submit:'button', button:'button', reset:'button', image:'button',
    file:'button', color:'button'};
  const FIELD = /^(textbox|searchbox|combobox|spinbutton)$/;

  function nativeRole(el) {
    const tag = el.localName;
    if (tag === 'a') return el.hasAttribute('href') ? 'link' : null;
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'select') return el.multiple ? 'listbox' : 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'hidden') return null;
      return INPUT_ROLE[t] || 'textbox';
    }
    if (el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable)) return 'textbox';
    if (tag === 'h1' || tag === 'h2' || tag === 'h3') return 'heading';
    if (el.hasAttribute('onclick')) return 'button';
    return null;
  }
  function roleOf(el) {
    const explicit = (el.getAttribute('role') || '').trim().split(/\s+/)[0].toLowerCase();
    if (explicit === 'heading') return 'heading';
    if (explicit && !CONTAINER.has(explicit)) return explicit;
    return nativeRole(el);
  }
  function textOfIds(ids, root) {
    return ids.split(/\s+/).map(id => {
      let n = null;
      try { n = (root && root.getElementById) ? root.getElementById(id) : null; } catch (e) {}
      n = n || document.getElementById(id);
      return n ? (n.innerText || n.textContent || '') : '';
    }).join(' ');
  }
  function nameOf(el, role) {
    let n = '';
    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) n = clean(textOfIds(labelledBy, el.getRootNode()));
    if (!n) n = clean(el.getAttribute('aria-label'));
    if (!n && el.labels && el.labels.length) n = clean(Array.from(el.labels).map(l => l.innerText).join(' '));
    if (!n && el.localName === 'img') n = clean(el.getAttribute('alt'));
    const field = FIELD.test(role);
    if (!n && field) n = clean(el.getAttribute('placeholder')) || clean(el.getAttribute('aria-placeholder'))
                     || clean(el.getAttribute('title'));
    if (!n && !field) n = clean(el.innerText) || clean(el.textContent);
    if (!n) {
      const inner = el.querySelector('img[alt]:not([alt=""]), [aria-label]');
      if (inner) n = clean(inner.getAttribute('alt') || inner.getAttribute('aria-label'));
    }
    if (!n) n = clean(el.getAttribute('title'));
    if (!n && el.localName === 'input' && /^(submit|button|reset)$/.test(el.type)) n = clean(el.value);
    // A box drawn by a site rather than an <input> -- YouTube's "Add a
    // comment..." is a role=textbox whose only label is its own words.
    if (!n && field && !/^(input|textarea|select)$/.test(el.localName)) n = clean(el.innerText).slice(0, 60);
    if (!n && field) n = clean(el.getAttribute('name')) || clean(el.id);
    return n.slice(0, 100);
  }
  // An icon button with no name at all -- a bare heart or arrow -- is named by
  // what the site's own code calls it: an svg title, a test id, its id, or the
  // words in its class ("share-button" -> "share"). Hashed class names
  // ("css-1dbjc4n") have no vowels and say nothing, so they are left out.
  const GENERIC = /^(btn|button|buttons|icon|icons|svg|style|scope|css|ui|wrapper|container|inner|outer|root|item|items|action|actions|click|clickable|toggle|base|default|primary|secondary|small|large|text|label|control|component|flex|active|enabled|ripple|touch|feedback|shape|size|variant|tertiary|filled|outlined|elevated|tonal|composite|renderer)$/;
  function hintName(el) {
    let raw = '';
    const inner = el.querySelector('svg title, svg[aria-label], use');
    if (inner) raw = inner.localName === 'use' ? (inner.getAttribute('href') || inner.getAttribute('xlink:href') || '')
                                               : (inner.textContent || inner.getAttribute('aria-label') || '');
    for (const a of ['data-testid', 'data-test', 'data-test-id', 'data-qa', 'data-action', 'name', 'id']) {
      if (clean(raw)) break;
      raw = el.getAttribute(a) || '';
    }
    if (!clean(raw) && typeof el.className === 'string') raw = el.className;
    const words = raw.replace(/([a-z])([A-Z])/g, '$1 $2').split(/[^A-Za-z]+/).map(x => x.toLowerCase())
      .filter(x => x.length >= 3 && x.length <= 14 && /[aeiouy]/.test(x) && !GENERIC.test(x));
    const unique = [...new Set(words)].slice(0, 3);
    return unique.length ? unique.join(' ') + ' (icon)' : '';
  }
  function stateOf(el, role) {
    const s = [];
    const pressed = el.getAttribute('aria-pressed');
    if (pressed === 'true' || pressed === 'mixed') s.push('pressed');
    else if (pressed === 'false') s.push('not pressed');
    let checked = el.getAttribute('aria-checked');
    if (checked === null && /^(checkbox|radio|switch)$/.test(role) && 'checked' in el) checked = String(el.checked);
    if (checked === 'true') s.push('checked'); else if (checked === 'false') s.push('not checked');
    const expanded = el.getAttribute('aria-expanded');
    if (expanded === 'true') s.push('expanded'); else if (expanded === 'false') s.push('collapsed');
    const current = el.getAttribute('aria-current');
    if (el.getAttribute('aria-selected') === 'true' || (current && current !== 'false')) s.push('selected');
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') s.push('disabled');
    if (el.localName === 'input' && (el.type || '').toLowerCase() === 'password') s.push('password');
    else if (FIELD.test(role) || el.localName === 'select') {
      let v = el.isContentEditable ? el.innerText : el.value;
      if (el.localName === 'select') v = (el.selectedOptions && el.selectedOptions[0]) ? el.selectedOptions[0].text : '';
      v = clean(v);
      s.push(v ? 'value "' + v.slice(0, 50) + '"' : 'empty');
    }
    const root = el.getRootNode();
    if (root && root.activeElement === el) s.push('focused');
    return s;
  }
  function regionOf(el) {
    if (el.closest('dialog, [role=dialog], [role=alertdialog], [aria-modal=true]')) return 'dialog';
    if (el.closest('header, [role=banner]')) return 'header';
    if (el.closest('nav, [role=navigation]')) return 'nav';
    if (el.closest('footer, [role=contentinfo]')) return 'footer';
    if (el.closest('aside, [role=complementary]')) return 'side';
    if (el.closest('main, [role=main]')) return 'main';
    let node = el, depth = 0;
    while (node && depth < 8) {
      const cls = typeof node.className === 'string' ? node.className : '';
      if (chromeRe.test((node.id || '') + ' ' + cls)) return 'chrome';
      node = node.parentElement; depth++;
    }
    return '';
  }
  function shown(el, r) {
    if (r.width < 1 || r.height < 1) return false;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || st.visibility === 'collapse') return false;
    if (el.checkVisibility) {
      try { if (!el.checkVisibility({visibilityProperty: true, checkVisibilityCSS: true})) return false; }
      catch (e) {}
    }
    return true;
  }

  // ---- an open dialog: if it is modal, nothing behind it can be used ----
  let modal = null, notice = null;
  for (const d of document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]')) {
    const r = d.getBoundingClientRect();
    if (!shown(d, r)) continue;
    let isModal = d.getAttribute('aria-modal') === 'true';
    try { isModal = isModal || d.matches(':modal'); } catch (e) {}
    if (isModal) { modal = d; break; }
    if (!notice) notice = d;
  }
  const dialogEl = modal || notice;
  const dialogName = dialogEl ? (clean(dialogEl.getAttribute('aria-label'))
      || clean(((dialogEl.querySelector('h1,h2,h3,[role=heading]') || {}).innerText) || '').slice(0, 80)
      || 'a dialog') : '';

  // ---- every element with a role, in document order, through shadow roots ----
  const items = [];
  const collected = new Map();          // element -> lower-case name, to drop duplicates
  const stack = [document];
  let headings = 0;
  const outsideModal = (el) => modal && !modal.contains(el)
      && !(el.getRootNode().host && modal.contains(el.getRootNode().host));
  while (stack.length) {
    const root = stack.pop();
    let nodes;
    try { nodes = root.querySelectorAll('*'); } catch (e) { continue; }
    for (const el of nodes) {
      if (el.shadowRoot) stack.push(el.shadowRoot);
      let role = roleOf(el);
      if (role === 'video') continue;
      if (!role) {
        // Reachable by keyboard and holding a few words of its own: a
        // click-to-activate control, like "Add a comment..." that becomes the
        // real comment box once clicked.
        const tab = el.getAttribute('tabindex');
        if (tab !== null && parseInt(tab, 10) >= 0 && el.children.length <= 4
            && !el.querySelector('a[href], button, input, select, textarea, [role=button], [role=link], [role=textbox]')) {
          const words = clean(el.innerText);
          if (words && words.length <= 80) role = 'clickable';
        }
      }
      if (!role) {
        // Made clickable by script alone -- a React onClick on a <div>. The
        // only outward sign is the pointer cursor, so on screen, an element
        // with that cursor whose parent does not have it, holding no real
        // control, and with words of its own, counts as clickable.
        if (el === document.body || el === document.documentElement || el.children.length > 40) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.right < 0 || r.top > vh || r.left > vw) continue;
        let cursor = '';
        try { cursor = getComputedStyle(el).cursor; } catch (e) { continue; }
        // A pointer, or a text cursor over something that is not itself a
        // box -- the placeholder a site shows in place of its editor.
        if (cursor !== 'pointer' && cursor !== 'text') continue;
        const parent = el.parentElement;
        if (parent && getComputedStyle(parent).cursor === cursor) continue;
        if (el.querySelector('a[href], button, input, select, textarea, [role=button], [role=link], [role=checkbox], [role=tab]')) continue;
        role = 'clickable';
      }
      const r = el.getBoundingClientRect();
      let visible = shown(el, r);
      let rect = r;
      if (!visible && /^(checkbox|radio)$/.test(role) && el.labels && el.labels.length) {
        // A styled checkbox hides the real input and shows its label instead.
        const lr = el.labels[0].getBoundingClientRect();
        if (shown(el.labels[0], lr)) { visible = true; rect = lr; }
      }
      let hoverOnly = false;
      if (!visible && r.width >= 1 && r.height >= 1 && /^(button|link|menuitem|clickable)$/.test(role)) {
        // Shown only while the pointer is over its row: Reply, More actions.
        const st = getComputedStyle(el);
        if (st.visibility === 'hidden' && st.display !== 'none' && el.parentElement
            && getComputedStyle(el.parentElement).visibility !== 'hidden'
            && !el.closest('[aria-hidden=true], [role=menu], [role=listbox], [hidden]')) {
          visible = true; hoverOnly = true;
        }
      }
      if (!visible) continue;
      if (!hoverOnly && /^(button|link|menuitem)$/.test(role) && parseFloat(getComputedStyle(el).opacity) < 0.05) hoverOnly = true;
      if (outsideModal(el)) continue;
      let name = role === 'clickable'
          ? (clean(el.getAttribute('aria-label')) || clean(el.innerText).slice(0, 100))
          : nameOf(el, role);
      if (!name && /^(button|link|menuitem|tab|switch|checkbox|radio)$/.test(role)) name = hintName(el);
      if (!name && !FIELD.test(role)) continue;
      if (role === 'heading') {
        // A heading around a link says what the link says.
        if (el.querySelector('a[href], button')) continue;
        if (headings >= 14 || rect.top > vh * 2.5 || rect.bottom < -vh) continue;
        headings += 1;
      }
      // The same control twice (a link wrapping a button with the same name).
      let up = el.parentElement, depth = 0, duplicate = false;
      while (up && depth < 6) {
        if (collected.has(up) && collected.get(up) === name.toLowerCase()) { duplicate = true; break; }
        up = up.parentElement; depth++;
      }
      if (duplicate) continue;
      collected.set(el, name.toLowerCase());
      const inView = rect.bottom > 0 && rect.right > 0 && rect.top < vh && rect.left < vw
          && args.frameInView !== false;
      items.push({el, role, name, rect, inView, hoverOnly, top: rect.top + window.scrollY + (args.dy || 0), left: rect.left,
                  fresh: !el.hasAttribute('data-das-ref')});
    }
  }

  // ---- results come in repeated cards: title link, channel link, menu... ----
  // "The second result" means the second card, not the second link. A card is
  // the ancestor most repeated among its siblings -- the level of the page
  // that IS the list. Not merely the nearest repeated one: sites reuse one
  // class on many inner blocks, and on YouTube that stopped at a result's
  // three-alike metadata row instead of the eighteen-alike result itself.
  const cardIds = new Map();
  let cards = 0;
  const signature = (node) => node.localName + '.' + (typeof node.className === 'string' ? node.className : '');
  function cardOf(el) {
    let node = el, depth = 0, best = null, bestCount = 1;
    while (node && node.parentElement && depth < 12) {
      const sig = signature(node);
      let same = 0;
      for (const sibling of node.parentElement.children) {
        if (sibling !== node && signature(sibling) === sig) same++;
      }
      if (same > bestCount) { best = node; bestCount = same; }
      node = node.parentElement; depth++;
    }
    if (!best) return '';
    if (!cardIds.has(best)) { cardIds.set(best, 'c' + (++cards)); cardNodes.set('c' + cards, best); }
    return cardIds.get(best);
  }
  const cardNodes = new Map();
  const firstInCard = new Set();
  for (const it of items) {
    if (it.role !== 'link') continue;
    it.card = cardOf(it.el);
    if (it.card && !firstInCard.has(it.card)) { firstInCard.add(it.card); it.lead = true; }
  }
  // One result, one line: a thumbnail and a title are two links to one address.
  // The first keeps its place; the more telling name ("Loser (Official
  // Video)", not "4:28 Now playing") is the one shown.
  const TRACKING = /^(pp|si|feature|list|start_radio|index|t|ref|ref_|fbclid|gclid|spm|utm_.*)$/i;
  const target = (href) => {
    try {
      const u = new URL(href, location.href);
      const kept = [...u.searchParams.entries()].filter(([k]) => !TRACKING.test(k)).sort();
      return u.origin + u.pathname + '?' + kept.map(([k, v]) => k + '=' + v).join('&');
    } catch (e) { return href; }
  };
  const sameTarget = new Map();
  for (const it of items) {
    if (it.role !== 'link' || !it.el.href) continue;
    const key = (it.card || '') + '|' + target(it.el.href);
    const first = sameTarget.get(key);
    if (!first) { sameTarget.set(key, it); continue; }
    const vague = (name) => /^\d+:\d+/.test(name) || name.length < 4;
    if (vague(first.name) || (!vague(it.name) && it.name.length > first.name.length)) first.name = it.name;
    it.dropped = true;
  }
  for (let i = items.length - 1; i >= 0; i--) if (items[i].dropped) items.splice(i, 1);

  const floats = (el) => {
    let node = el, depth = 0;
    while (node && node !== document.body && depth < 10) {
      const st = getComputedStyle(node);
      if ((st.position === 'fixed' || st.position === 'absolute') && parseInt(st.zIndex || '0') > 0) return true;
      if (/^(dialog|alertdialog|menu|listbox|tooltip)$/.test(node.getAttribute('role') || '')) return true;
      node = node.parentElement; depth++;
    }
    return false;
  };
  // A page seen for the first time is all new; "new" means new since a look.
  const freshPage = items.filter(it => it.fresh).length > 0.6 * Math.max(1, items.length);

  // ---- which to show: the dialog, the screen, the job, the fields ----
  // A word of the job that half the page contains ("video" on a video site)
  // says little; one that a few things contain says a lot.
  const weight = {};
  for (const word of focus) {
    if (!word) continue;
    const matches = items.filter(it => it.name.toLowerCase().includes(word)).length;
    weight[word] = matches ? 30 * Math.min(1, 3 / matches) : 0;
  }
  for (const it of items) {
    it.region = regionOf(it.el);
    const low = it.name.toLowerCase();
    let score = it.inView ? 100 : 0;
    for (const word in weight) if (low.includes(word)) score += weight[word];
    if (FIELD.test(it.role)) score += 25;
    if (it.region === 'dialog' && dialogEl) score += 200;
    if (/^(header|nav|footer|chrome)$/.test(it.region)) score -= 15;
    if (it.region === 'side') score -= 5;
    if (!it.inView) {
      const below = (it.rect.top - vh) / vh;      // screens below the fold
      score += below < 1.5 && below > -1 ? 20 : 0;
    }
    if (it.role === 'heading') score -= 20;
    if (it.fresh && !freshPage) {                // appeared since the last look
      score += 60;
      if (floats(it.el)) score += 120;           // ...in a pop-up or menu: look here first
    }
    it.score = score;
  }
  const chosen = items.slice().sort((a, b) => b.score - a.score).slice(0, limit);
  // Everything read gets its ref now, shown or not, so that what appears
  // after the next action -- a menu, a pop-up, a sign-in prompt -- is the only
  // thing without one, and can be pointed out as new.
  for (const it of items) refOf(it.el);

  // ---- the same button many times over: say whose each one is ----
  // A feed has a heart under every post, all named "like". Told to like
  // chef_arjun's post, a reader that shows three identical lines can only
  // guess -- it pressed the first. Each one is labelled with the first words
  // of the card it sits in: the post's author, the result's title.
  const counts = {};
  for (const it of chosen) counts[it.name.toLowerCase()] = (counts[it.name.toLowerCase()] || 0) + 1;
  for (const it of chosen) {
    if (counts[it.name.toLowerCase()] < 2 || it.role === 'heading') continue;
    const card = cardNodes.get(it.card || cardOf(it.el));
    if (!card) continue;
    const own = it.name.toLowerCase();
    const line = (card.innerText || '').split('\n').map(clean)
      .find(x => x.length >= 2 && x.length <= 80 && x.toLowerCase() !== own && !/^[\d\s:.,]+$/.test(x));
    if (line) it.context = line.slice(0, 60);
  }
  chosen.sort((a, b) => (b.region === 'dialog') - (a.region === 'dialog') || a.top - b.top || a.left - b.left);

  const doc = document.scrollingElement || document.documentElement;
  return {
    url: location.href, title: document.title,
    dialog: dialogName, modal: !!modal,
    total: items.length,
    atTop: doc.scrollTop <= 2,
    atBottom: doc.scrollTop + vh >= doc.scrollHeight - 4,
    elements: chosen.map(it => ({ref: refOf(it.el), role: it.role, name: it.name,
                                 state: (it.role === 'clickable' ? [] : stateOf(it.el, it.role))
                                        .concat(it.hoverOnly ? ['shows on hover'] : []),
                                 score: it.score, top: Math.round(it.top),
                                 region: it.region, inView: it.inView,
                                 lead: !!it.lead, card: it.card || '', context: it.context || '',
                                 new: !!(it.fresh && !freshPage)})),
  };
}
"""

# The state of one element, read again after acting on it.
_ELEMENT_STATE_JS = r"""
(el) => {
  const checked = el.getAttribute('aria-checked') ?? (('checked' in el) ? String(el.checked) : null);
  return {pressed: el.getAttribute('aria-pressed'), checked: checked,
          expanded: el.getAttribute('aria-expanded'), selected: el.getAttribute('aria-selected'),
          value: ('value' in el && typeof el.value === 'string') ? el.value.slice(0, 60) : null,
          name: (el.getAttribute('aria-label') || el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 100)};
}
"""

# Whether a dialog is open, and a cheap fingerprint of the page, before and after an action.
_PAGE_STATE_JS = r"""
() => {
  let dialog = '';
  for (const d of document.querySelectorAll('dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]')) {
    const r = d.getBoundingClientRect();
    const st = getComputedStyle(d);
    if (r.width < 2 || r.height < 2 || st.display === 'none' || st.visibility === 'hidden') continue;
    dialog = (d.getAttribute('aria-label') || ((d.querySelector('h1,h2,h3,[role=heading]') || {}).innerText) || 'a dialog')
             .replace(/\s+/g, ' ').trim().slice(0, 80);
    break;
  }
  const body = document.body;
  return {dialog: dialog, size: body ? body.innerText.length : 0,
          nodes: document.getElementsByTagName('*').length};
}
"""

# Controls on screen that no look has stamped yet: what an action brought up.
# Nearest to what was clicked first, and anything floating above the page (a
# pop-up, a menu) before that: a click's own consequence beats whatever else
# happened to load lazily at the same moment.
_NEW_THINGS_JS = r"""
(at) => {
  const found = [];
  const vh = innerHeight, vw = innerWidth;
  const sel = 'a[href], button, input, select, textarea, [role=button], [role=link], '
            + '[role=menuitem], [role=option], [role=checkbox], [role=tab], [role=dialog], '
            + '[role=alertdialog], dialog[open], [role=textbox], [role=searchbox], [role=combobox], '
            + '[role=switch], [role=radio], [contenteditable=true]';
  const floating = (el) => {
    let node = el, depth = 0;
    while (node && node !== document.body && depth < 10) {
      const st = getComputedStyle(node);
      if ((st.position === 'fixed' || st.position === 'absolute') && parseInt(st.zIndex || '0') > 0) return true;
      if (/^(dialog|alertdialog|menu|listbox|tooltip)$/.test(node.getAttribute('role') || '')) return true;
      node = node.parentElement; depth++;
    }
    return false;
  };
  for (const el of document.querySelectorAll(sel)) {
    if (el.hasAttribute('data-das-ref')) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > vh * 1.5 || r.right < 0 || r.left > vw) continue;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none') continue;
    const name = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('placeholder') || '')
                 .replace(/\s+/g, ' ').trim().slice(0, 60);
    if (!name) continue;
    let distance = at ? Math.hypot(r.left + r.width / 2 - at.x, r.top + r.height / 2 - at.y) : r.top;
    if (floating(el)) distance *= 0.2;
    found.push({name, distance});
  }
  found.sort((a, b) => a.distance - b.distance);
  const out = [];
  for (const f of found) { if (!out.includes(f.name)) out.push(f.name); if (out.length >= 4) break; }
  return out;
}
"""

# Words that arrive on the page while an action runs. A posted comment, a
# "Saved" or "Added to cart" note: often no new control appears, only text, and
# without it the report reads "nothing visibly changed" -- an invitation to
# post the comment a second time.
_WATCH_TEXT_JS = r"""
() => {
  if (window.__dasWatch) window.__dasWatch.disconnect();
  window.__dasAdded = [];
  const keep = (text) => {
    text = (text || '').replace(/\s+/g, ' ').trim();
    if (text.length >= 2 && !/^[\d\s:.,%/+-]+$/.test(text)) window.__dasAdded.push(text.slice(0, 80));
  };
  window.__dasWatch = new MutationObserver(changes => {
    for (const c of changes) {
      if (c.type === 'characterData') { keep(c.target.textContent); continue; }
      for (const n of c.addedNodes) {
        if (n.nodeType === 3) keep(n.textContent);
        else if (n.nodeType === 1 && !/^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(n.nodeName)) keep(n.innerText || '');
      }
    }
  });
  window.__dasWatch.observe(document.body, {childList: true, subtree: true, characterData: true});
}
"""
_ADDED_TEXT_JS = r"""
() => {
  if (window.__dasWatch) { window.__dasWatch.disconnect(); window.__dasWatch = null; }
  const out = [];
  for (const t of window.__dasAdded || []) if (!out.includes(t)) out.push(t);
  window.__dasAdded = [];
  return out.slice(0, 3);
}
"""


def _watch_text(target):
    try:
        target.evaluate(_WATCH_TEXT_JS)
    except Exception:
        pass


def _added_text(target):
    try:
        return target.evaluate(_ADDED_TEXT_JS) or []
    except Exception:
        return []


# Resolves once the page has stopped changing for `quiet` ms, or after `max` ms.
_QUIET_JS = r"""
(args) => new Promise(resolve => {
  let timer = null;
  const finish = (value) => { try { observer.disconnect(); } catch (e) {} resolve(value); };
  const observer = new MutationObserver(() => {
    clearTimeout(timer);
    timer = setTimeout(() => finish(true), args.quiet);
  });
  observer.observe(document, {subtree: true, childList: true, characterData: true});
  timer = setTimeout(() => finish(true), args.quiet);
  setTimeout(() => finish(false), args.max);
})
"""

_STOP_WORDS = frozenset((
    "the", "a", "an", "on", "in", "at", "to", "of", "for", "and", "or", "this", "that", "it",
    "my", "me", "please", "page", "website", "site", "then", "with", "from", "by", "into",
    "i", "you", "can", "could", "would", "want", "need", "just", "now"))


def _focus_words(text):
    return [w for w in re.findall(r"[a-z0-9]{2,}", str(text or "").lower())
            if w not in _STOP_WORDS][:12]


def _snapshot_impl(w, focus="", limit=60):
    """The page as roles, names, states and refs. A dict, for code; see _render_snapshot."""
    err = _require_page(w)
    if err:
        return {"error": err}
    _dismiss_consent_if_present(w)
    last_error = None
    for _attempt in range(3):
        try:
            snap = w.page.evaluate(_SNAPSHOT_JS, {"limit": int(limit), "focus": _focus_words(focus),
                                                  "chrome": CHROME_KEYWORD_RE})
            snap["dialog_note"] = w.last_dialog or ""
            if not snap.get("modal"):
                _add_frames(w, snap, focus, int(limit))
            return snap
        except Exception as e:
            # "Execution context was destroyed" -- the page navigated while it
            # was being read. Wait for it to land and read it again.
            last_error = e
            try:
                w.page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
    return {"error": f"Could not read the page: {last_error}"}


# Frames not worth reading: ads, trackers, and anything too small to hold a control.
_SKIP_FRAME_RE = re.compile(r"doubleclick|googlesyndication|googleadservices|adservice|amazon-adsystem|"
                            r"adnxs|criteo|taboola|outbrain|facebook\.com/tr|recaptcha|hcaptcha|"
                            r"^about:blank$", re.I)


def _add_frames(w, snap, focus, limit):
    """
    Elements inside iframes, merged into the page's snapshot. Comment widgets,
    embedded players, checkout and booking forms often live in one, and a
    reader of the top document alone cannot see them at all.

    Their refs carry their frame ("f2e7"), so a ref still names one element.
    """
    try:
        frames = [f for f in w.page.frames if f is not w.page.main_frame]
    except Exception:
        return
    if not frames:
        return
    ids = getattr(w, "frame_ids", None)
    if ids is None:
        ids = {}
        try:
            setattr(w, "frame_ids", ids)
        except Exception:
            pass
    try:
        view = w.page.evaluate("() => [window.innerHeight, window.scrollY]")
    except Exception:
        return
    found = []
    for frame in frames[:12]:
        try:
            if frame.is_detached() or (frame.url and _SKIP_FRAME_RE.search(frame.url)):
                continue
            box = frame.frame_element().bounding_box()
            if not box or box["width"] < 80 or box["height"] < 40:
                continue
            prefix = ids.setdefault(frame, f"f{len(ids) + 1}")
            sub = frame.evaluate(_SNAPSHOT_JS, {
                "limit": limit, "focus": _focus_words(focus), "chrome": CHROME_KEYWORD_RE,
                "prefix": prefix, "dy": box["y"] + view[1],
                "frameInView": box["y"] < view[0] and box["y"] + box["height"] > 0})
        except Exception:
            continue
        for element in sub.get("elements") or []:
            element["region"] = element.get("region") or "frame"
            found.append(element)
        snap["total"] = int(snap.get("total") or 0) + int(sub.get("total") or 0)
    if not found:
        return
    merged = sorted((snap.get("elements") or []) + found, key=lambda e: -float(e.get("score") or 0))[:limit]
    merged.sort(key=lambda e: (e.get("region") != "dialog", e.get("top") or 0))
    snap["elements"] = merged


def _render_snapshot(snap, numbered=False):
    """The snapshot as a model reads it: one line per element."""
    if not snap or snap.get("error"):
        return (snap or {}).get("error") or "The page could not be read."
    lines = [f"Page: {snap.get('title') or '(untitled)'} | {snap.get('url')}"]
    if snap.get("dialog"):
        lines.append(f"A dialog is open: \"{snap['dialog']}\""
                     + (" -- nothing behind it can be used until it is dealt with."
                        if snap.get("modal") else "."))
    if snap.get("dialog_note"):
        lines.append(f"The page showed a message: {snap['dialog_note']}")
    fresh = [e for e in snap.get("elements") or [] if e.get("new")]
    if fresh:
        lines.append("New since the last look: " + ", ".join(
            f"{e['ref']} {e['role']} \"{e['name'][:50]}\"" for e in fresh[:5]))
    # Results numbered as a person counts them, so "the second result" is read
    # off the page rather than counted by a model -- which once opened the first.
    leads = [e for e in snap.get("elements") or [] if e.get("lead")]
    result_number = {id(e): n for n, e in enumerate(leads, start=1)} if len(leads) >= 2 else {}
    for number, element in enumerate(snap.get("elements") or [], start=1):
        state = f" [{', '.join(element['state'])}]" if element.get("state") else ""
        if id(element) in result_number:
            state += f" [result {result_number[id(element)]}]"
        where = f" ({element['region']})" if element.get("region") in (
            "header", "nav", "footer", "side", "dialog", "frame") else ""
        new = " (new)" if element.get("new") else ""
        tag = f"{number}." if numbered else element["ref"]
        context = f" (in \"{element['context']}\")" if element.get("context") else ""
        lines.append(f"{tag} {element['role']} \"{element['name']}\"{context}{state}{where}{new}")
    hidden = int(snap.get("total") or 0) - len(snap.get("elements") or [])
    if hidden > 0:
        lines.append(f"({hidden} more not shown -- name what you want, or scroll"
                     + (", already at the bottom" if snap.get("atBottom") else "") + ")")
    elif not snap.get("elements"):
        lines.append("(nothing on this page can be clicked or typed into yet)")
    return "\n".join(lines)


# ================================================================
# FINDING WHAT WAS ASKED FOR
# ================================================================
# "Like", "the Subscribe button", "first video", "e12", "search box": a
# description is matched against the accessible names arithmetically, with no
# model -- the same idea as surface.choose(), and for the same reason: it is
# instant, and it gives the same answer every time.
_ROLE_HINTS = {
    "button": ("button", "clickable"), "link": ("link",), "tab": ("tab",),
    "checkbox": ("checkbox", "switch"), "tickbox": ("checkbox",), "switch": ("switch", "checkbox"),
    "toggle": ("switch", "checkbox", "button"), "radio": ("radio",), "option": ("option", "radio"),
    "dropdown": ("combobox", "listbox"), "select": ("combobox", "listbox"),
    "menu": ("menuitem", "button"), "slider": ("slider",),
    "box": ("textbox", "searchbox", "combobox"), "field": ("textbox", "searchbox", "combobox",
                                                         "spinbutton"),
    "input": ("textbox", "searchbox", "combobox", "spinbutton"), "bar": ("searchbox", "textbox",
                                                                        "combobox"),
}
_ORDINALS = {"first": 1, "1st": 1, "top": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
             "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "last": -1}
_CONTENT_KINDS = {"video", "result", "link", "article", "post", "item", "product", "song",
                  "story", "repo", "repository", "one", "entry", "listing"}
_FIELD_ROLES = ("textbox", "searchbox", "combobox", "spinbutton")
_TARGET_FILLER = frozenset(("the", "a", "an", "this", "that", "on", "in", "at", "of", "to",
                            "please", "icon", "item", "element", "thing", "called", "named",
                            "labelled", "labeled", "with", "text", "says"))
# Where an ordinal's thing is: "the first video IN THE LIST", "second result ON
# THE PAGE". Context, not part of what to click.
_ORDINAL_CONTEXT = frozenset(("list", "page", "results", "search", "screen", "shown", "from",
                              "there", "here", "above", "below", "top", "grid", "row", "feed"))


def _norm_words(text):
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def _name_score(name, phrase):
    """How well an accessible name matches a described target, 0 to 1."""
    n_words = _norm_words(name)
    p_words = _norm_words(phrase)
    if not n_words or not p_words:
        return 0.0
    n, p = " ".join(n_words), " ".join(p_words)
    if n == p:
        return 1.0
    if n.startswith(p + " "):
        return 0.92
    if f" {p} " in f" {n} ":
        return 0.85
    have = set(n_words) | {w.rstrip("s") for w in n_words}
    hits = sum(1 for w in p_words if w in have or w.rstrip("s") in have)
    if hits == len(p_words):
        return 0.75
    return 0.6 * hits / len(p_words)


def _resolve(elements, target, roles=None):
    """
    (element, candidates, why) for a described target on the page.

    element is None when nothing matches well enough; candidates then lists
    the closest few, so the caller can say what IS there instead of guessing.
    """
    target = str(target or "").strip()
    elements = list(elements or [])
    if not elements:
        return None, [], "there is nothing on the page to choose from"
    if roles:
        elements = [e for e in elements if e.get("role") in roles] or []
        if not elements:
            return None, [], "there is no box to type into on this page"

    ref = re.fullmatch(r"\[?((?:f\d+)?e\d+)\]?", target.lower())
    if ref:
        found = next((e for e in elements if e["ref"] == ref.group(1)), None)
        if found is not None:
            return found, [], f"{found['ref']} as asked"
        return None, [], f"{ref.group(1)} is not on the page any more -- look again"

    words = _norm_words(target)
    hinted = set()
    for word in words:
        hinted.update(_ROLE_HINTS.get(word, ()))

    # "the first video", "second result", "last link"
    ordinal = next((_ORDINALS[w] for w in words if w in _ORDINALS), None)
    rest = [w for w in words if w not in _ORDINALS and w not in _TARGET_FILLER
            and w not in _ORDINAL_CONTEXT]
    if ordinal is not None and (not rest or all(w in _CONTENT_KINDS or w in _ROLE_HINTS
                                                for w in rest)):
        pool = [e for e in elements
                if e["role"] == "link" and e.get("region") not in ("header", "nav", "footer",
                                                                    "chrome", "side")
                and len(e.get("name") or "") >= 4]
        # In a list of results, each result is the first link of its card --
        # not the channel or author link beside it.
        leads = [e for e in pool if e.get("lead")]
        if len(leads) >= 2:
            pool = leads
        if any(w in _ROLE_HINTS and w != "link" for w in rest):
            wanted_roles = set()
            for w in rest:
                wanted_roles.update(_ROLE_HINTS.get(w, ()))
            pool = [e for e in elements if e["role"] in wanted_roles] or pool
        spoken = re.sub(r"^(?:the|a)\s+", "", target, flags=re.IGNORECASE)
        if pool:
            index = ordinal - 1 if ordinal > 0 else len(pool) - 1
            if 0 <= index < len(pool):
                return pool[index], [], f"the {spoken} on the page"
        return None, [], f"there is no {spoken} on this page"

    phrase_words = [w for w in words if w not in _TARGET_FILLER
                    and not (w in _ROLE_HINTS and len(words) > 1)]
    phrase = " ".join(phrase_words) or target
    ranked = []
    for order, element in enumerate(elements):
        score = _name_score(element.get("name"), phrase)
        if element.get("context"):
            # "like chef_arjun's post": the name and the card it is in, together.
            with_context = _name_score(f"{element.get('name')} {element['context']}", phrase)
            if with_context > score:
                score = with_context + 0.01
        if score <= 0:
            continue
        if hinted and element.get("role") in hinted:
            score += 0.08
        if element.get("inView"):
            score += 0.03
        if "disabled" in (element.get("state") or []):
            score -= 0.25
        if element.get("region") == "dialog":
            score += 0.05
        ranked.append((score, order, element))
    ranked.sort(key=lambda entry: (-entry[0], entry[1]))
    if not ranked or ranked[0][0] < 0.6:
        near = [e for _s, _o, e in ranked[:5]]
        return None, near, f"nothing on the page is called '{target}'"
    best = ranked[0]
    tied = [e for s, _o, e in ranked[1:4] if best[0] - s < 0.02
            and (e.get("name") or "").lower() != (best[2].get("name") or "").lower()]
    why = f"'{best[2]['name']}' matched '{target}'"
    if tied:
        why += f" (also close: {', '.join(repr(e['name']) for e in tied[:2])}; took the first)"
    return best[2], [e for _s, _o, e in ranked[1:5]], why


# ================================================================
# ACTING, AND SAYING WHAT CHANGED
# ================================================================
def _page_state(w, frame=None):
    """The page's address, tabs and dialog; its content size from `frame` when given."""
    state = {"url": "", "title": "", "pages": [], "dialog": "", "size": 0, "nodes": 0}
    try:
        state["url"] = w.page.url
        state["title"] = w.page.title()
        state["pages"] = [p for p in w.context.pages if not p.is_closed()]
        state.update((frame or w.page).evaluate(_PAGE_STATE_JS))
    except Exception:
        pass
    return state


def _settle(w, before, budget=3.0):
    """Waits until the page has caught up with an action -- not a fixed guess."""
    deadline = time.time() + budget
    # A link that opened a new tab. Only tabs the driven tab opened count: one
    # the user opened meanwhile is theirs. From Das's own tab, the address is
    # followed in that tab and the new one closed, so there stays one tab.
    # From one of the user's tabs, the job carries on in the new tab --
    # without bringing it to the front either way.
    try:
        fresh = [p for p in w.context.pages if not p.is_closed() and p not in before["pages"]
                 and _opened_by(w, p, w.page)]
    except Exception:
        fresh = []
    new_tab = ""
    if fresh and w.owns_page:
        for page in fresh:
            _fold_into_our_tab(w, page)
        new_tab = "folded"
    elif fresh:
        w.page = _prepare_page(w, fresh[-1])
        w.owns_page = False
        _keep_awake(w, w.page)
        new_tab = "new tab"
    try:
        w.page.wait_for_load_state("domcontentloaded",
                                   timeout=max(500, int((deadline - time.time()) * 1000)))
    except Exception:
        pass
    remaining = int((deadline - time.time()) * 1000)
    if remaining > 150:
        try:
            w.page.evaluate(_QUIET_JS, {"quiet": 300, "max": remaining})
        except Exception:
            # The page navigated while we watched it; give the new one a moment.
            try:
                w.page.wait_for_load_state("domcontentloaded", timeout=2000)
            except Exception:
                pass
    return new_tab


_STATE_WORDS = (("pressed", "pressed", "not pressed"), ("checked", "checked", "not checked"),
                ("expanded", "expanded", "collapsed"), ("selected", "selected", "not selected"))


def _describe_change(before, after, element_before, element_after, new_tab, appeared=(), added=()):
    """One clause saying what the action did, from what can be observed."""
    said = []
    for key, on, off in _STATE_WORDS:
        was = (element_before or {}).get(key)
        now = (element_after or {}).get(key)
        if now is not None and was != now and (was is not None or now == "true"):
            said.append(f"it is now {on if now == 'true' else off}")
    if new_tab:
        if new_tab == "folded":
            said.append(f"it opened \"{after.get('title')}\" -- a link meant for a new tab, "
                        f"followed in this one")
        else:
            said.append(f"it opened a new tab, \"{after.get('title')}\" -- working in it now")
    elif after.get("url") and after.get("url") != before.get("url"):
        said.append(f"now at \"{after.get('title')}\" ({after.get('url')})")
    if after.get("dialog") and after.get("dialog") != before.get("dialog"):
        said.append(f"a dialog opened: \"{after['dialog']}\"")
    elif before.get("dialog") and not after.get("dialog"):
        said.append("the dialog closed")
    if appeared and not new_tab and after.get("url") == before.get("url"):
        said.append("new on the page: " + ", ".join(f"\"{name}\"" for name in appeared))
    words = [t for t in added or () if not any(t in name or name in t for name in appeared or ())]
    if words and not new_tab and after.get("url") == before.get("url"):
        said.append("new text on the page: " + ", ".join(f"\"{t}\"" for t in words))
    if not said:
        grew = abs(int(after.get("size") or 0) - int(before.get("size") or 0))
        changed_nodes = abs(int(after.get("nodes") or 0) - int(before.get("nodes") or 0))
        said.append("the page content changed" if grew > 40 or changed_nodes > 5
                    else "nothing visibly changed")
    return "; ".join(said)


def _frame_of(locator):
    """The iframe an element lives in, or None for the page itself."""
    try:
        frame = locator.element_handle(timeout=1000).owner_frame()
        return None if frame is None or frame.parent_frame is None else frame
    except Exception:
        return None


def _locate(w, ref):
    """The element a ref names: on the page, or for "f2e7" in one of its frames."""
    selector = f'[data-das-ref="{ref}"]'
    frames = [w.page.main_frame]
    if re.match(r"f\d+e", ref):
        frames = [f for f in w.page.frames if f is not w.page.main_frame]
    for frame in frames:
        try:
            locator = frame.locator(selector).first
            if locator.count():
                return locator
        except Exception:
            continue
    return None


def _element_state(locator):
    # A short timeout, always: a locator waits for its element to appear, and
    # after a click that changed page it never will -- the default wait was
    # thirty seconds of nothing at the end of every link followed.
    try:
        return locator.evaluate(_ELEMENT_STATE_JS, timeout=600)
    except Exception:
        return None


def _find(w, target, roles=None):
    """
    (element, why) for a ref or a description, reading the page fresh.

    Not found is not the end: much of a page is only built when scrolled to --
    YouTube's comments, the rest of a feed, a product's reviews. So the page is
    scrolled a screen at a time, reading it again each time, until the thing
    turns up or the page ends, the way a person would look for it.
    """
    snap = _snapshot_impl(w, focus=target, limit=400)
    if snap.get("error"):
        return None, snap["error"]
    element, near, why = _resolve(snap.get("elements"), target, roles)
    screens = 0
    is_ref = re.fullmatch(r"\[?(?:f\d+)?e\d+\]?", target.strip().lower())
    while element is None and not is_ref and not snap.get("atBottom") and not snap.get("modal") \
            and screens < _SEARCH_SCREENS:
        try:
            w.page.evaluate("() => window.scrollBy(0, Math.round(window.innerHeight * 0.85))")
            w.page.wait_for_timeout(500)
        except Exception:
            break
        screens += 1
        snap = _snapshot_impl(w, focus=target, limit=400)
        if snap.get("error"):
            return None, snap["error"]
        element, near, why = _resolve(snap.get("elements"), target, roles)
    if element is not None and screens:
        why += f" (found {screens} screen{'s' if screens != 1 else ''} further down)"
    elif element is None and screens:
        why += (f" -- looked {screens} screen{'s' if screens != 1 else ''} further down"
                + (", to the end of the page" if snap.get("atBottom") else ""))
    if element is None and near:
        why += ". Closest: " + "; ".join(f"{e['ref']} {e['role']} \"{e['name']}\""
                                         for e in near[:4])
    return element, why


# How far down a page to look for something not yet built, in screens.
_SEARCH_SCREENS = 8


def _default_field(w):
    """The box meant when none was named: the focused one, else the search box, else the only one."""
    snap = _snapshot_impl(w, limit=400)
    if snap.get("error"):
        return None, snap["error"]
    fields = [e for e in snap.get("elements") or [] if e["role"] in _FIELD_ROLES
              and "disabled" not in (e.get("state") or [])]
    if not fields:
        return None, "there is no box to type into on this page"
    for test in (lambda e: "focused" in (e.get("state") or []),
                 lambda e: e["role"] in ("searchbox", "combobox") or "search" in e["name"].lower(),
                 lambda e: e.get("inView")):
        picked = [e for e in fields if test(e)]
        if picked:
            return picked[0], f"{picked[0]['name']} (no box was named)"
    return fields[0], f"{fields[0]['name']} (no box was named)"


def _click_ref(w, element):
    """Clicks one element from a snapshot. Returns (worked, sentence)."""
    label = f"{element['role']} \"{element['name']}\""
    locator = _locate(w, element["ref"])
    if locator is None:
        return False, f"{element['ref']} ({label}) is no longer on the page -- look again."
    frame = _frame_of(locator)
    before = _page_state(w, frame)
    state_before = _element_state(locator)
    try:
        # The middle of the screen, not its edge: a comment box or menu opens
        # beneath what was clicked, and has to be in sight to be noticed.
        locator.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})", timeout=1500)
    except Exception:
        try:
            locator.scroll_into_view_if_needed(timeout=2500)
        except Exception:
            pass
    if "shows on hover" in (element.get("state") or []):
        # It appears only while the pointer is over its row, as it would for a person.
        for up in ("xpath=..", "xpath=../.."):
            try:
                locator.locator(up).hover(timeout=1500)
                if locator.is_visible():
                    break
            except Exception:
                continue
    try:
        box = locator.bounding_box(timeout=1000)
        at = {"x": box["x"] + box["width"] / 2, "y": box["y"] + box["height"] / 2} if box else None
    except Exception:
        at = None
    _watch_text(frame or w.page)
    try:
        opens_tab = locator.evaluate(
            "el => { const a = el.closest('a'); return !!(a && a.target === '_blank'); }",
            timeout=1000)
    except Exception:
        opens_tab = False
    try:
        if opens_tab:
            # The new tab arrives a moment after the click; wait for it rather
            # than looking too early and reporting that nothing happened.
            try:
                with w.context.expect_page(timeout=6000):
                    locator.click(timeout=5000)
            except Exception:
                pass
        else:
            locator.click(timeout=5000)
    except Exception as first:
        # A styled checkbox hides its input behind its label; something else
        # may sit on top of the element. Try the label, then a forced click.
        clicked = False
        try:
            clicked = bool(locator.evaluate(
                "el => (el.labels && el.labels.length) ? (el.labels[0].click(), true) : false",
                timeout=1000))
        except Exception:
            pass
        if not clicked:
            try:
                locator.click(timeout=3000, force=True)
                clicked = True
            except Exception:
                pass
        if not clicked:
            message = str(first).strip().splitlines()[0] if str(first).strip() else "it did not respond"
            return False, f"Could not click {label}: {message[:160]}"
    new_tab = _settle(w, before)
    after = _page_state(w, frame)
    same_page = not new_tab and after.get("url") == before.get("url")
    state_after = _element_state(locator) if same_page else None
    appeared = []
    if same_page:
        try:
            # Inside a frame the click point is in the page's coordinates, not the frame's.
            appeared = (frame or w.page).evaluate(_NEW_THINGS_JS, None if frame else at)
        except Exception:
            appeared = []
    added = _added_text(frame or w.page) if same_page else []
    change = _describe_change(before, after, state_before, state_after, new_tab, appeared, added)
    return True, f"Clicked {label} -- {change}."


def _type_ref(w, element, text, submit=False):
    label = f"{element['role']} \"{element['name']}\""
    if "password" in (element.get("state") or []):
        return False, (f"{label} is a password box. Passwords are never typed for you -- "
                       f"sign in yourself, then ask again.")
    locator = _locate(w, element["ref"])
    if locator is None:
        return False, f"{element['ref']} ({label}) is no longer on the page -- look again."
    before = _page_state(w)
    try:
        locator.scroll_into_view_if_needed(timeout=2500)
    except Exception:
        pass
    try:
        locator.click(timeout=4000)
    except Exception:
        pass
    try:
        locator.fill(str(text), timeout=5000)
    except Exception:
        # Not a real input (some editors): type it, the way a person would.
        try:
            w.page.keyboard.press("Control+A")
            w.page.keyboard.type(str(text), delay=10)
        except Exception as e:
            return False, f"Could not type into {label}: {str(e).splitlines()[0][:160]}"
    if not submit:
        return True, f"Typed \"{text}\" into {label}."
    frame = _frame_of(locator)
    _watch_text(frame or w.page)
    try:
        locator.press("Enter", timeout=4000)
    except Exception:
        w.page.keyboard.press("Enter")
    new_tab = _settle(w, before)
    after = _page_state(w)
    added = _added_text(frame or w.page) if not new_tab and after.get("url") == before.get("url") else []
    return True, (f"Typed \"{text}\" into {label} and pressed Enter -- "
                  f"{_describe_change(before, after, None, None, new_tab, (), added)}.")


def _select_ref(w, element, option):
    label = f"{element['role']} \"{element['name']}\""
    locator = _locate(w, element["ref"])
    if locator is None:
        return False, f"{element['ref']} ({label}) is no longer on the page -- look again."
    try:
        if locator.evaluate("el => el.localName", timeout=1000) == "select":
            try:
                locator.select_option(label=str(option), timeout=4000)
            except Exception:
                locator.select_option(value=str(option), timeout=4000)
            return True, f"Chose \"{option}\" in {label}."
    except Exception as e:
        return False, f"Could not choose \"{option}\" in {label}: {str(e).splitlines()[0][:160]}"
    # A custom dropdown: open it, then click the option by its name.
    worked, said = _click_ref(w, element)
    if not worked:
        return False, said
    choice, why = _find(w, option, roles=("option", "menuitem", "menuitemradio", "radio",
                                          "listitem", "button", "link", "clickable"))
    if choice is None:
        return False, f"Opened {label}, but {why}."
    worked, said = _click_ref(w, choice)
    return worked, said


def _act_impl(w, action):
    """
    One action on the page, as a dict -> {"ok", "message", "url", "title"}.

    The shape the navigator speaks: {"do": "click", "ref": "e12"}, {"do":
    "type", "ref": "e7", "text": "...", "enter": true}, {"do": "go", "url":
    "..."}, scroll, back, forward, key, select, wait.
    """
    err = _require_page(w)
    if err:
        return {"ok": False, "message": err}
    action = dict(action or {})
    do = str(action.get("do") or action.get("action") or "").strip().lower()
    target = str(action.get("ref") or action.get("target") or "").strip()

    def finish(ok, message):
        result = {"ok": bool(ok), "message": message}
        try:
            result.update(url=w.page.url, title=w.page.title())
        except Exception:
            pass
        return result

    try:
        if do in ("go", "go_to", "goto", "open", "navigate", "visit"):
            url = _resolve_url(str(action.get("url") or target))
            if not url:
                return finish(False, "No address was given.")
            before = _page_state(w)
            w.page.goto(url, wait_until="domcontentloaded")
            _settle(w, before, budget=2.5)
            return finish(True, f"Went to \"{w.page.title()}\" ({w.page.url}).")
        if do == "back":
            w.page.go_back(wait_until="domcontentloaded", timeout=10000)
            return finish(True, f"Went back to \"{w.page.title()}\".")
        if do == "forward":
            w.page.go_forward(wait_until="domcontentloaded", timeout=10000)
            return finish(True, f"Went forward to \"{w.page.title()}\".")
        if do == "scroll":
            direction = str(action.get("dir") or action.get("direction") or "down").lower()
            amount = max(1, min(int(action.get("amount") or 1), 10))
            before = w.page.evaluate("() => window.scrollY")
            w.page.evaluate("(dy) => window.scrollBy(0, dy)",
                            (-1 if direction == "up" else 1) * amount * 700)
            w.page.wait_for_timeout(350)
            moved = w.page.evaluate("() => window.scrollY") != before
            return finish(True, f"Scrolled {direction}." if moved
                          else f"Scrolled {direction} -- the page did not move (already at the end).")
        if do in ("key", "press"):
            key = str(action.get("key") or action.get("text") or "Enter")
            before = _page_state(w)
            w.page.keyboard.press(KEY_NAME_MAP.get(key.upper(), key))
            new_tab = _settle(w, before, budget=1.5)
            return finish(True, f"Pressed {key} -- "
                                f"{_describe_change(before, _page_state(w), None, None, new_tab)}.")
        if do == "wait":
            seconds = max(0.5, min(float(action.get("seconds") or 2), 8))
            w.page.wait_for_timeout(int(seconds * 1000))
            return finish(True, f"Waited {seconds:g} seconds.")
        if do in ("click", "type", "fill", "select", "choose"):
            roles = _FIELD_ROLES if do in ("type", "fill") else None
            if do in ("type", "fill") and not target:
                element, why = _default_field(w)
            else:
                element, why = _find(w, target, roles)
            if element is None and do in ("type", "fill") and target:
                # "Add a comment..." is often not a box until it is clicked:
                # the placeholder is swapped for the real editor. Click what
                # carries that name, then type into the box that took focus.
                opener, _why = _find(w, target)
                if opener is not None and opener["role"] not in _FIELD_ROLES:
                    worked, _said_click = _click_ref(w, opener)
                    if worked:
                        element, why = _find(w, target, roles)
                        if element is None:
                            element, why = _default_field(w)
            if element is None:
                return finish(False, f"Could not find '{target}': {why}.")
            if do == "click":
                return finish(*_click_ref(w, element))
            if do in ("type", "fill"):
                return finish(*_type_ref(w, element, action.get("text") or "",
                                         bool(action.get("enter") or action.get("submit"))))
            return finish(*_select_ref(w, element, action.get("option") or action.get("text") or ""))
    except Exception as e:
        return finish(False, f"That did not work: {str(e).strip().splitlines()[0][:200]}")
    return finish(False, f"'{do}' is not something I can do on a page.")


def _look_impl(w, focus="", limit=60):
    return _render_snapshot(_snapshot_impl(w, focus, limit))


def _click_impl(w, target):
    result = _act_impl(w, {"do": "click", "target": target})
    return _said(result)


def _type_impl(w, target, text, submit):
    result = _act_impl(w, {"do": "type", "target": target, "text": text, "enter": submit})
    return _said(result)


def _select_impl(w, target, option):
    result = _act_impl(w, {"do": "select", "target": target, "option": option})
    return _said(result)


class _Said(str):
    """A result that is still a string, and says whether it worked (see pluginapi.Outcome)."""
    ok = None


def _said(result):
    """An action's outcome, saying outright whether it worked -- so a task step
    built on it needs no model to decide."""
    message, worked = result.get("message") or "", bool(result.get("ok"))
    if _app is not None:
        return _app.ok(message) if worked else _app.fail(message)
    said = _Said(message)
    said.ok = worked
    return said


def _failed(message):
    return _said({"message": message, "ok": False})


# ================================================================
# PUBLIC API (same names/signatures as the old Selenium version,
# so actions.py / assistant.py don't need to change their imports)
# ================================================================
def _unavailable() -> str:
    return ("Playwright is not installed. Run: pip install playwright "
            "&& python -m playwright install chromium")


def browser_open(url: str = "") -> str:
    """
    Opens the assistant's own tab in the user's OWN Brave profile, so every
    site is already signed in. The tab stays in the background and is driven
    without being switched to; it is the same tab every time while it is
    open. Optionally navigates to a URL or a site name like 'youtube'.
    """
    return _tool(_open_impl, url, _timeout=90)


def browser_close() -> str:
    """
    Closes the assistant's browser tab. Never closes the user's own
    windows or tabs.
    """
    return _tool(_close_impl)


def browser_status() -> str:
    """
    Reports whether the assistant's browser tab is open, whether it is the user's real
    profile, and what page it is on. Call this when a browser step behaved
    unexpectedly, before retrying.
    """
    return _tool(_status_impl, _timeout=20)


def browser_restart_with_debugging() -> str:
    """
    Restarts the user's Brave with automation enabled, restoring their tabs.
    Only use after browser_open reports Brave cannot be controlled AND the
    user has agreed to a restart.
    """
    return _tool(_restart_with_debugging_impl, _timeout=120)


def browser_list_tabs() -> str:
    """Lists every tab open in the browser, numbered, marking the one being driven."""
    return _tool(_list_tabs_impl)


def browser_switch_tab(index: int) -> str:
    """Works in one of the numbered tabs from browser_list_tabs, without bringing it to the front."""
    return _tool(_switch_tab_impl, index)


def browser_go_to(url: str) -> str:
    """Navigates the assistant's browser tab to a URL or a site name like 'gmail'."""
    return _tool(_go_to_impl, url, _timeout=60)


def browser_go_back() -> str:
    """Goes back one page in the assistant's browser tab."""
    return _tool(_go_back_impl, _timeout=60)


def browser_go_forward() -> str:
    """Goes forward one page in the assistant's browser tab."""
    return _tool(_go_forward_impl, _timeout=60)


def browser_refresh() -> str:
    """Reloads the current page."""
    return _tool(_refresh_impl, _timeout=60)


def browser_search_youtube(query: str) -> str:
    """Searches YouTube and lists the resulting videos, numbered and ready to click."""
    return _tool(_search_youtube_impl, query, _timeout=60)


def browser_search_google(query: str) -> str:
    """Searches Google and loads the results page."""
    return _tool(_search_google_impl, query, _timeout=60)


def browser_type_in_search_box(text: str) -> str:
    """Types into the search box of the current page and submits it."""
    return _tool(_type_in_search_box_impl, text, _timeout=45)


def browser_get_page_text(max_chars: int = 3000) -> str:
    """Returns the readable text of the current page. Use this to actually read a page."""
    return _tool(_get_page_text_impl, max_chars, _timeout=45)


def browser_list_clickable_items(limit: int = 20) -> str:
    """
    Lists the clickable things on the current page, numbered, with real page
    content ranked above navigation chrome. Call before browser_click_item_by_index.
    """
    return _tool(_list_clickable_impl, limit, _timeout=45)


def browser_click_item_by_index(index: int) -> str:
    """Clicks one of the numbered items from browser_list_clickable_items."""
    return _tool(_click_item_by_index_impl, index, _timeout=45)


def browser_click_id(target_id: int) -> str:
    """Clicks an element by the id shown in browser_map_dom."""
    return _tool(_click_id_impl, target_id, _timeout=45)


def browser_type_id(target_id: int, text: str) -> str:
    """Types text into the element with the given id from browser_map_dom."""
    return _tool(_type_id_impl, target_id, text, _timeout=45)


def browser_type_active(text: str) -> str:
    """Types text into whatever element currently has focus."""
    return _tool(_type_active_impl, text, _timeout=45)


def browser_press_key(key_name: str) -> str:
    """Presses a key in the browser, e.g. ENTER, ESCAPE, TAB, ARROW_DOWN."""
    return _tool(_press_key_impl, key_name, _timeout=30)


def browser_scroll(direction: str = "down", amount: int = 3) -> str:
    """Scrolls the current page up or down."""
    return _tool(_scroll_impl, direction, amount, _timeout=30)


def browser_map_dom() -> str:
    """Lists the interactive elements of the page with ids, for click_id / type_id."""
    return _tool(_map_dom_impl, _timeout=45)


def browser_look(focus: str = "") -> str:
    """Shows what is on the current web page: its title, and every button, link, box and
    option with a reference like e12, its name and its state (pressed, checked, what a box
    holds). Give focus -- a few words -- to list the matching things first. Use it to see a
    page before acting on it."""
    return _tool(_look_impl, focus, 60, _timeout=45)


def browser_click(target: str) -> str:
    """Clicks something on the current web page, found by what it is called -- 'Like',
    'Subscribe', 'Sign in', 'the first video', 'second result' -- or by its reference from
    browser_look, like 'e12'. Says what happened: now pressed, a new page, a dialog."""
    return _tool(_click_impl, target, _timeout=45)


def browser_type(target: str, text: str, submit: bool = False) -> str:
    """Types into a box on the current web page, found by its label or placeholder --
    'Search', 'Email', 'Add a comment' -- or its reference like 'e7'. Set submit to True to
    press Enter afterwards. Never types passwords."""
    return _tool(_type_impl, target, text, bool(submit), _timeout=45)


def browser_select(target: str, option: str) -> str:
    """Chooses an option in a dropdown on the current web page, found by the dropdown's
    name -- 'Sort by', 'Quantity' -- or its reference like 'e9'."""
    return _tool(_select_impl, target, option, _timeout=45)


# ---- for the navigator (navigator.py): the same layer, as data -----------------
def _surface_snapshot(focus="", limit=60):
    if not PLAYWRIGHT_AVAILABLE:
        return {"error": _unavailable()}
    try:
        return _get_worker().run(_snapshot_impl, focus, limit, _timeout=40)
    except Exception as e:
        return {"error": f"The browser could not be read: {str(e).splitlines()[0][:200]}"}


def _surface_act(action):
    if not PLAYWRIGHT_AVAILABLE:
        return {"ok": False, "message": _unavailable()}
    try:
        return _get_worker().run(_act_impl, dict(action or {}), _timeout=60)
    except Exception as e:
        return {"ok": False, "message": f"Browser error: {str(e).splitlines()[0][:200]}"}


# ================================================================
def register(app):
    global _app
    _app = app

    looks = (browser_status, browser_list_tabs, browser_get_page_text, browser_map_dom,
             browser_list_clickable_items, browser_look)
    # Replaced by browser_look / browser_click / browser_type, which find things
    # by name and say what changed. Still callable by name -- recordings and
    # plans that use them keep working -- but no longer offered to the model.
    replaced = (browser_map_dom, browser_click_id, browser_type_id, browser_type_active,
                browser_type_in_search_box, browser_list_clickable_items,
                browser_click_item_by_index)
    for func in (browser_open, browser_close, browser_status,
                 browser_restart_with_debugging, browser_list_tabs,
                 browser_switch_tab, browser_go_to, browser_go_back,
                 browser_go_forward, browser_refresh,
                 browser_search_youtube, browser_search_google,
                 browser_look, browser_click, browser_type, browser_select,
                 browser_type_in_search_box, browser_get_page_text,
                 browser_map_dom, browser_click_id, browser_type_id,
                 browser_type_active, browser_press_key, browser_scroll,
                 browser_list_clickable_items, browser_click_item_by_index):
        app.add_function(func, read_only=func in looks, changes_screen=func not in looks,
                         hidden=func in replaced)

    # The same reading and acting layer, as data, for navigator.py's browser_do:
    # it looks and acts in a loop of its own instead of through tool calls.
    if PLAYWRIGHT_AVAILABLE:
        app.share("surface", {"snapshot": _surface_snapshot, "act": _surface_act,
                              "render": _render_snapshot})

    # Only navigation to an explicit address. Everything else here either
    # needs a page already open or depends on what is on it, and a regex
    # cannot know either -- the whole point of a browser session is that it
    # has state, and the fast path is stateless by design.
    # An address with a scheme or www., or a bare domain with a known ending --
    # "go to github.com" -- but not "open notes.txt".
    app.add_fastpath_rule(
        r"^(?:go\s+to|visit|open)\s+(?P<url>(?:https?://|www\.)\S+|"
        r"[a-z0-9][\w-]*(?:\.[\w-]+)*\.(?:com|org|net|io|in|dev|ai|co|app|edu|gov|me|tv|uk|us|info|xyz)"
        r"(?:/\S*)?)$",
        "browser_go_to", {"url": "url"})

    app.log("ready -- works in a tab of its own in your Brave, in the background")
