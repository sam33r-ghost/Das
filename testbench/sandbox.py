"""
Isolation for a testbench run: everything Das would write goes to temporary
files, and everything it would DO can be swapped for a recording stand-in.

Import this before anything else from the project.
"""
import contextlib
import functools
import http.server
import importlib.util
import io
import os
import socketserver
import sys
import tempfile
import threading
import types

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites")
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)
os.chdir(PROJECT)
os.environ["DAS_NO_PRELOAD"] = "1"
os.environ["DAS_NO_HOTKEY"] = "1"
WORK = tempfile.mkdtemp(prefix="das-testbench-")
os.environ["DAS_TURN_LOG"] = os.path.join(WORK, "turns.jsonl")

import runtime  # noqa: E402,F401  (the app's own first import)
import trust  # noqa: E402

# Approvals: a throwaway store, so the code as it is now is trusted for the run
# and config/trust.json is never read or written.
_TRUST = os.path.join(WORK, "trust.json")
trust.STORE_FILE = _TRUST
trust.Store.__init__.__defaults__ = (_TRUST,)

import memory  # noqa: E402

memory.MEMORY_FILE = os.path.join(WORK, "memory.json")
memory._facts = None

import prefs  # noqa: E402

_registry = None


def registry():
    """The real registry, every plugin loaded (quietly)."""
    global _registry
    if _registry is None:
        with contextlib.redirect_stdout(io.StringIO()):
            import registry as loaded
        _registry = loaded
    return _registry


def private_user_folders(reg):
    """
    Desktop, Downloads and Documents for the file and code skills, moved into
    the run's scratch folder. A new skill that writes a bare file name puts it
    on "the Desktop"; in a test that must never be the user's real one.
    Returns the scratch Desktop.
    """
    import inspect
    base = os.path.join(WORK, "user")
    folders = {name: os.path.join(base, name.title()) for name in ("desktop", "downloads", "documents")}
    for path in folders.values():
        os.makedirs(path, exist_ok=True)
    if "create_file" in reg.FUNCTIONS:
        files = inspect.unwrap(reg.FUNCTIONS["create_file"]).__globals__
        files["_BASES"] = [folders["desktop"], folders["downloads"], folders["documents"]]
        files["_NAMED"] = dict(folders, home=base)
    if "run_python_script" in reg.FUNCTIONS:
        code = inspect.unwrap(reg.FUNCTIONS["run_python_script"]).__globals__
        code["_folders"] = lambda: dict(folders, home=base)
    return folders["desktop"]


def use_model(model):
    """
    Every role on one model, in a throwaway copy of the settings.

    "qwen3.5:4b" is an Ollama model; "gemini:gemini-flash-latest" names the
    provider first (any provider id the Models page lists).
    """
    import brains
    prefs.get("ui.theme")                                   # the real settings, read first
    prefs.SETTINGS_FILE = os.path.join(WORK, "settings.json")
    source, _, name = model.partition(":")
    try:
        brains.provider(source)
    except Exception:
        source, name = "ollama", model                      # an Ollama tag has a colon too
    prefs.set("roles.brain", {"provider": source, "model": name, "effort": "low"}, save_now=False)
    # The others follow the brain. Setting only the brain left the planner and
    # auditor on whatever the real settings chose, so a run "on the 4B" still
    # planned on the 9B -- and swapped the two in and out of VRAM between calls.
    for role in ("planner", "auditor", "builder"):
        prefs.set(f"roles.{role}", {"provider": "same:brain"}, save_now=False)


def brain_label():
    try:
        import brains
        role = brains.resolve("brain")
        return f"{role.get('provider')} · {role.get('model')}"
    except Exception:
        return "?"


# ================================================================
# LOCAL WEBSITES
# ================================================================
class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Sites:
    """testbench/sites served on 127.0.0.1 for the length of a run."""

    def __init__(self):
        handler = functools.partial(_Quiet, directory=SITES)
        socketserver.TCPServer.allow_reuse_address = True
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, page):
        return f"{self.base}/{page.lstrip('/')}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# ================================================================
# AN ISOLATED BROWSER, WITH DAS'S BROWSER SKILLS BOUND TO IT
# ================================================================
_plugin = None


def browser_plugin():
    """The browser plugin's module, loaded on its own so its worker never starts."""
    global _plugin
    if _plugin is None:
        spec = importlib.util.spec_from_file_location(
            "testbench_browser_plugin", os.path.join(PROJECT, "plugins", "browser", "plugin.py"))
        _plugin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_plugin)
    return _plugin


class Browser:
    """A headless Chromium with a throwaway profile. Never your Brave, never your logins."""

    def __init__(self, headed=False):
        from playwright.sync_api import sync_playwright
        self._pw_manager = sync_playwright()
        self.pw = self._pw_manager.start()
        self.browser = self.pw.chromium.launch(headless=not headed)
        self.bp = browser_plugin()
        self.w = None

    def fresh(self):
        """A new, empty profile and page: no cookies or storage from the case before."""
        if self.w is not None:
            try:
                self.w.context.close()
            except Exception:
                pass
        context = self.browser.new_context(viewport={"width": 1366, "height": 850}, locale="en-US")
        self.w = types.SimpleNamespace(pw=self.pw, browser=self.browser, context=context,
                                       page=context.new_page(), attached=False, owns_page=True,
                                       owns_window=True, last_clickable=[], last_elements={},
                                       last_dialog=None, poisoned=False)
        return self.w

    @property
    def page(self):
        return self.w.page

    def surface(self):
        bp, w = self.bp, self.w
        return {"snapshot": lambda focus="", limit=60: bp._snapshot_impl(self.w, focus, limit),
                "act": lambda action: bp._act_impl(self.w, action),
                "render": bp._render_snapshot}

    def bind_skills(self, reg):
        """Points browser_do and the browser skills at this browser for the run."""
        import navigator
        bp = self.bp
        navigator._surface = lambda: self.surface()
        bound = {
            "browser_go_to": lambda url: bp._go_to_impl(self.w, url),
            "browser_open": lambda url="": bp._go_to_impl(self.w, url or "about:blank"),
            "browser_click": lambda target: bp._click_impl(self.w, target),
            "browser_type": lambda target, text, submit=False: bp._type_impl(self.w, target, text, submit),
            "browser_select": lambda target, option: bp._select_impl(self.w, target, option),
            "browser_look": lambda focus="": bp._look_impl(self.w, focus, 60),
            "browser_get_page_text": lambda max_chars=3000: bp._get_page_text_impl(self.w, max_chars),
        }
        for name, fn in bound.items():
            if name in reg.FUNCTIONS:
                reg.FUNCTIONS[name] = functools.wraps(reg.FUNCTIONS[name])(
                    lambda *a, _fn=fn, **k: _fn(*a, **k))

    def close(self):
        try:
            self.browser.close()
        finally:
            self.pw.stop()


# ================================================================
# A SIMULATED PC: skills that would act are recorded, not run
# ================================================================
# Read-only skills that are safe to run for real: they only look things up.
REAL = {"web_search", "read_webpage", "list_installed_apps", "list_tools", "recall",
        "get_system_status"}


class SimulatedPC:
    """
    Stands in for every skill that would change something on this PC.

    It answers the way this PC would -- no Spotify; Apple Music and a browser
    present -- so the model's next move is tested against a believable reply.
    What each skill was asked to do is kept in `calls`.
    """

    def __init__(self, reg, keep=()):
        self.reg = reg
        self.calls = []
        self.state = {"playing": None, "volume": 50, "open": set()}
        self.originals = {}
        for name in list(reg.FUNCTIONS):
            if name in ("run_task",):
                continue
            original = reg.FUNCTIONS[name]
            self.originals[name] = original
            if name in REAL or name in keep:
                # Run for real -- but recorded too: a case judging "did it look this
                # up" saw no call at all when the lookup was a real one.
                reg.FUNCTIONS[name] = functools.wraps(original)(self._recorded(name, original))
            else:
                reg.FUNCTIONS[name] = functools.wraps(original)(self._stand_in(name))

    def _recorded(self, name, original):
        def recorded(*args, **kwargs):
            self.calls.append((name, dict(kwargs)))
            return original(*args, **kwargs)
        return recorded

    def _stand_in(self, name):
        def stand_in(*args, **kwargs):
            self.calls.append((name, dict(kwargs)))
            return self.answer(name, kwargs)
        return stand_in

    def reset(self):
        self.calls.clear()
        self.state = {"playing": None, "volume": 50, "open": set()}

    def restore(self):
        for name, original in self.originals.items():
            self.reg.FUNCTIONS[name] = original

    def answer(self, name, kwargs):
        from pluginapi import Outcome
        ok = lambda text: Outcome(text, ok=True)          # noqa: E731
        fail = lambda text: Outcome(text, ok=False)       # noqa: E731
        if name == "list_directory":
            # A desktop as untidy as most are, so "organise my desktop" has something to do.
            return ok("Desktop (C:\\Users\\you\\Desktop): 18 items\n"
                      "  [folder] Old stuff\n  Brave.lnk\n  Spotify.lnk\n  Screenshot 2026-10-02 214455.png\n"
                      "  IMG_4471.jpg\n  holiday-goa.jpg\n  Resume_2026.pdf\n  invoice_0932.pdf\n  notes.txt\n"
                      "  budget.xlsx\n  Assignment 4.docx\n  slides-final (2).pptx\n  trip-video.mp4\n"
                      "  screen-recording.mov\n  voice memo.m4a\n  beat-idea.mp3\n  project-backup.zip\n"
                      "  drivers.rar")
        if self.reg.is_read_only(name) and name not in ("now_playing", "music_status"):
            return ok(f"(simulated) {name}: nothing to report.")
        if name == "play_music":
            query = str(kwargs.get("query") or "")
            service = str(kwargs.get("service") or "auto").lower()
            if "spotify" in service:
                return fail(f"Spotify isn't installed on this PC, so '{query}' could not be played there.")
            where = "YouTube" if "youtube" in service else "Apple Music"
            self.state["playing"] = f"{query} ({where})"
            return ok(f"Playing {query} on {where}.")
        if name in ("now_playing", "music_status"):
            playing = self.state["playing"]
            return ok(f"Now playing: {playing}." if playing else "Nothing is playing right now.")
        if name in ("media_play_pause", "media_next_track", "media_previous_track"):
            if not self.state["playing"]:
                return fail("There is no media session to control -- nothing is playing.")
            return ok("Done.")
        if name in ("volume_up", "volume_down"):
            step = int(kwargs.get("steps") or 5) * 2
            self.state["volume"] = max(0, min(100, self.state["volume"] + (step if name == "volume_up" else -step)))
            return ok(f"Volume {'increased' if name == 'volume_up' else 'decreased'}.")
        if name in ("open_app", "desktop_open_app", "smart_open"):
            target = str(kwargs.get("name") or kwargs.get("app_name") or kwargs.get("target") or "")
            try:
                entry = self.reg.PLUGINS["windows"].module.find_app(target)
            except Exception:
                entry = None
            if entry is None and name != "smart_open":
                return self.originals["open_app"](target) if "open_app" in self.originals \
                    and name == "open_app" else fail(f"There is no installed app called '{target}'.")
            label = entry["name"] if entry else target
            self.state["open"].add(label.lower())
            return ok(f"Opened {label}.")
        if name == "close_app":
            target = str(kwargs.get("app_name") or kwargs.get("name") or "")
            if any(target.lower() in o for o in self.state["open"]):
                return ok(f"Closed {target}.")
            return fail(f"Nothing called '{target}' is running.")
        if name == "browser_do":
            return ok(f"(simulated) the browser did: {kwargs.get('goal')}")
        if name == "organise_folder":
            return ok(f"Organised {kwargs.get('path') or 'Desktop'}: moved 12 file(s).")
        return ok(f"(simulated) {name} done.")


class Recorder:
    """Agent events, kept: the route taken and every skill started."""

    def __init__(self):
        import agent
        recorder = self

        class Events(agent.Events):
            def status(self, text):
                recorder.statuses.append(str(text))

            def tool_started(self, call_id, name, args):
                recorder.started.append((name, dict(args or {})))

        self.events = Events()
        self.statuses = []
        self.started = []
