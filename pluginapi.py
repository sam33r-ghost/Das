"""
================================================================
PLUGIN API - the contract between the core and everything else
================================================================
This is the most important file to get right, and the reason is simple: it is
the only one that other people's code depends on. Every other module here can
be rewritten on a Tuesday afternoon. This one cannot, because the moment a
community plugin is written against it, changing it breaks somebody else's
work on a machine you will never see.

So the rule for this file is the opposite of the rule for the rest of the
project: add freely, change nothing. A method that turns out to be badly named
stays badly named, or gets a better sibling and a deprecation note.

WHAT A PLUGIN LOOKS LIKE

    plugins/files/
        manifest.json     who it is, what version, what it needs
        plugin.py         def register(app): ...
        test_plugin.py    proof that it works
        README.md

and plugin.py is:

    def list_directory(path: str = "") -> str:
        \"\"\"Lists the files in a folder. Defaults to the Desktop.\"\"\"
        ...

    def register(app):
        app.add_function(list_directory)

WHY register(app) AND NOT BARE IMPORTS

The old capability modules imported each other directly: actions imported
browser and desktop, music imported actions and windows, surface imported
both. That is exactly the coupling that makes a plugin system impossible --
a plugin cannot `import desktop` because there may be no desktop plugin
installed, or there may be a better one called something else.

So a plugin never imports another plugin. It asks for a capability BY NAME:

    app.call("desktop_map_active_window")

If a better desktop plugin replaces the old one, every caller keeps working
as long as the name survives. That is the whole of what "swappable" means,
and it is worth the small indirection.

WHAT A PLUGIN IS DELIBERATELY NOT GIVEN

No access to the registry, the conversation history, the model, or the Qt
window. Not because plugins are assumed hostile -- they are gated by the same
approval step generated tools already pass through -- but because anything
handed out here is a promise, and a promise about the internals is one that
cannot be kept while the internals are still being rebuilt.
"""
import io
import os
import json
import re

import controls

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGINS_DIR = os.path.join(PROJECT_DIR, "plugins")
os.makedirs(PLUGINS_DIR, exist_ok=True)

# The version plugins declare compatibility against, via minAppVersion. Bump
# the minor when something is ADDED to PluginAPI, the major only if something
# is ever taken away -- which, per the note at the top, it should not be.
#
# 0.2.0 added: Outcome (app.ok / app.fail), add_playbook, add_setting,
# add_brain_provider, add_speech_engine, add_voice_engine, and the read_only /
# verify_with / changes_screen hints on add_function.
API_VERSION = "0.2.0"


# ================================================================
# OUTCOMES - a result that says whether it worked
# ================================================================
class Outcome(str):
    """
    A tool result that is still a string, and also knows whether it succeeded.

    Every tool returns a sentence, and that stays true -- an Outcome IS a str,
    so the model, the chat window and every older caller see exactly what they
    saw before. What it adds is .ok, read by the task engine's auditor. Without
    it the auditor has to judge success from the wording, which works most of
    the time and is a guess every time. With it, the plugin that knows says so.

        return app.ok("Opened Notepad.")
        return app.fail("There is no app called 'notpad'.")

    .data carries anything structured worth keeping (a path, an id, a count).
    """

    def __new__(cls, text="", ok=True, data=None):
        instance = super().__new__(cls, str(text))
        instance.ok = bool(ok)
        instance.data = data
        return instance

    def __reduce__(self):
        return (Outcome, (str(self), self.ok, self.data))


def outcome_ok(result):
    """True / False when a result said whether it worked, None when it did not."""
    return getattr(result, "ok", None) if isinstance(result, Outcome) else None


# ================================================================
# MANIFESTS
# ================================================================
_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,38}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")

REQUIRED_FIELDS = ("id", "name", "version", "description")


def _parse_version(text):
    try:
        return tuple(int(part) for part in str(text).split("."))
    except (TypeError, ValueError):
        return (0, 0, 0)


class Manifest:
    """What a plugin says about itself, before any of its code is run."""

    __slots__ = ("id", "name", "version", "min_app_version", "description",
                 "author", "author_url", "permissions", "entry", "path", "raw")

    def __init__(self, data, path):
        self.raw = dict(data)
        self.path = path
        self.id = str(data.get("id", "")).strip()
        self.name = str(data.get("name", "")).strip() or self.id
        self.version = str(data.get("version", "")).strip()
        self.min_app_version = str(data.get("minAppVersion", "0.0.0")).strip()
        self.description = str(data.get("description", "")).strip()
        self.author = str(data.get("author", "")).strip()
        self.author_url = str(data.get("authorUrl", "")).strip()
        self.permissions = list(data.get("permissions", []))
        self.entry = str(data.get("entry", "plugin.py")).strip() or "plugin.py"

    def problem(self):
        """None if this manifest is usable, or a sentence saying what is wrong."""
        missing = [f for f in REQUIRED_FIELDS if not getattr(self, f, "")]
        if missing:
            return f"manifest is missing {', '.join(missing)}"
        if not _ID_RE.match(self.id):
            return (f"'{self.id}' is not a usable id -- use lowercase letters, "
                    f"digits, hyphen and underscore, starting with a letter")
        if not _VERSION_RE.match(self.version):
            return f"version '{self.version}' is not in major.minor.patch form"
        if _parse_version(self.min_app_version) > _parse_version(API_VERSION):
            return (f"it needs app version {self.min_app_version} or newer, and "
                    f"this is {API_VERSION}")
        folder = os.path.dirname(os.path.abspath(self.path))
        entry_path = os.path.abspath(os.path.join(folder, self.entry))
        # Approval covers the files in the plugin's folder. An entry anywhere
        # else would load code the approval never saw, and that could change
        # afterwards without anything noticing.
        try:
            inside = os.path.commonpath([folder, entry_path]) == folder
        except ValueError:                  # a different drive
            inside = False
        if not inside or not entry_path.lower().endswith(".py"):
            return f"its entry file '{self.entry}' must be a .py file inside the plugin's folder"
        if not os.path.isfile(entry_path):
            return f"its entry file '{self.entry}' does not exist"
        return None

    def as_dict(self):
        return {"id": self.id, "name": self.name, "version": self.version,
                "description": self.description, "author": self.author,
                "authorUrl": self.author_url, "minAppVersion": self.min_app_version,
                "permissions": list(self.permissions), "entry": self.entry}

    def __repr__(self):
        return f"<Manifest {self.id} v{self.version}>"


def read_manifest(folder):
    """Loads one plugin folder's manifest, or returns (None, why not)."""
    path = os.path.join(folder, "manifest.json")
    if not os.path.isfile(path):
        return None, "there is no manifest.json in the folder"
    try:
        with io.open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except ValueError as e:
        return None, f"manifest.json is not valid JSON ({e})"
    except Exception as e:
        return None, f"manifest.json could not be read ({e})"
    if not isinstance(data, dict):
        return None, "manifest.json must contain a JSON object"

    manifest = Manifest(data, path)
    problem = manifest.problem()
    return (None, problem) if problem else (manifest, None)


# ================================================================
# THE OBJECT A PLUGIN IS HANDED
# ================================================================
class PluginAPI:
    """
    Everything a plugin may reach, and nothing else.

    One of these is built per plugin, so `app.config` is that plugin's own
    settings and `app.log` says which plugin is talking without the plugin
    having to remember to.
    """

    def __init__(self, manifest, folder):
        self.manifest = manifest
        self.id = manifest.id
        self.folder = folder
        self.api_version = API_VERSION
        self.module = None        # set by the registry once the entry file loads
        self._functions = []
        self._fastpath_rules = []
        self._shared = {}
        self._config = None
        self._hints = {}          # function name -> {read_only, verify_with, ...}
        self._playbooks = []
        self._settings = []
        self._providers = []
        self._speech_engines = []
        self._voice_engines = []
        self._flows = []
        self._when_ready = []

    # ---- registering what the plugin provides --------------------------
    def add_function(self, func, name=None, *, read_only=False, verify_with=None,
                     changes_screen=None, hidden=False):
        """
        Offers one function to the assistant as a callable tool.

        The docstring is not decoration: it is the entire basis on which the
        model decides whether to call this, so write the first line as what it
        does and follow it with when to use it.

        The hints are optional and only make multi-step tasks better:

          read_only=True       it only looks (lists, reads, reports). The task
                               engine may call it freely to check a step.
          verify_with="name"   a read-only function that shows whether this one
                               worked -- play_music is checked with now_playing.
          changes_screen=True  replays pause briefly after it, so the next
                               step does not look before the app has caught up.
          hidden=True          still callable by name -- recordings, plans and
                               other plugins keep working -- but not offered to
                               the model, which chooses better from fewer. For
                               a function a better one has replaced.
        """
        if not callable(func):
            raise TypeError(f"[{self.id}] add_function needs a callable, "
                            f"got {type(func).__name__}")
        if not (func.__doc__ or "").strip():
            raise ValueError(f"[{self.id}] '{name or func.__name__}' has no "
                             f"docstring, so the model would never know when "
                             f"to call it")
        name = name or func.__name__
        self._functions.append((name, func))
        self._hints[name] = {"read_only": bool(read_only), "verify_with": verify_with,
                             "changes_screen": changes_screen, "hidden": bool(hidden)}
        return func

    def ok(self, text, data=None):
        """A result that worked. See Outcome."""
        return Outcome(text, ok=True, data=data)

    def fail(self, text, data=None):
        """A result that did not work, with the reason as the sentence."""
        return Outcome(text, ok=False, data=data)

    def add_playbook(self, name, triggers, guidance):
        """
        Teaches the planner how a job involving your functions is done.

        triggers are words that mean the goal is this kind of job; guidance is
        a short numbered procedure written to a competent assistant, naming your
        functions. The planner is shown it only when the goal matches, so a
        playbook costs nothing on requests it has nothing to do with.
        """
        self._playbooks.append({"name": str(name), "triggers": [str(t).lower() for t in triggers],
                                "guidance": str(guidance), "plugin": self.id})

    def add_setting(self, key, label, default=None, kind="text", choices=None, help=""):
        """
        Declares a setting the user can change on the Skills page.

        kind is "text", "number", "bool", "choice" (with choices) or "secret".
        Values land in app.config, except secrets, which are kept in Windows
        Credential Manager (or keys.txt) and read with app.secret(key).
        """
        self._settings.append({"key": str(key), "label": str(label), "default": default,
                               "kind": kind, "choices": list(choices or []),
                               "help": str(help)})

    def secret(self, key):
        """Reads a secret declared with add_setting(kind="secret")."""
        import keystore
        return keystore.get(f"plugin.{self.id}.{key}")

    def add_flow(self, filename):
        """
        Offers a skill made of steps, saved as JSON beside the plugin.

        This is how a skill you built in the app is shared: the same step list
        the step editor shows, in a plugin folder with a manifest. It runs
        through the same step runner as a recording, and every step can be read
        before it is approved.
        """
        self._flows.append(os.path.join(self.folder, filename))

    def when_ready(self, callback):
        """
        Runs callback() once every plugin has loaded.

        register() runs while the others are still loading -- in folder order,
        so 'music' registers before 'windows' -- and anything it asks of another
        plugin (app.has, registry.shared) may not be there YET. Checks like that
        belong in here. A plugin approved or switched on later, with the rest
        already loaded, has its callbacks run straight after it loads.
        """
        self._when_ready.append(callback)

    def add_brain_provider(self, provider):
        """Adds a language model provider (a brains.base.Provider subclass)."""
        self._providers.append(provider)

    def add_speech_engine(self, engine):
        """Adds a speech-to-text engine (see speech/stt.py for the shape)."""
        self._speech_engines.append(engine)

    def add_voice_engine(self, engine):
        """Adds a text-to-speech engine (see speech/tts.py for the shape)."""
        self._voice_engines.append(engine)

    def add_fastpath_rule(self, pattern, function_name, argmap=None):
        """
        Routes a sentence straight to one of this plugin's functions, with no
        model call at all. See fastpath.py for why the patterns are narrow:
        a rule that fires when it should not is far worse than one that never
        fires, because the miss costs a second and the false hit does the
        wrong thing.
        """
        self._fastpath_rules.append((pattern, function_name, dict(argmap or {})))

    # ---- publishing structured state ------------------------------------
    def share(self, key, value):
        """
        Publishes something for the core or another plugin to reach.

        Needed because a tool returns a STRING -- right for the model, useless
        for anything that needs the actual structure behind it. Two kinds of
        thing go in here, and the difference matters:

        A SNAPSHOT is plain data describing a moment: the numbered listing a
        window map just produced. A recorded macro replaying "click item 3"
        has to know WHICH CONTROL that was, or it means nothing tomorrow when
        the list has renumbered. Snapshots must be plain and JSON-shaped --
        a live COM pointer or an open handle belongs to the thread that made
        it and blows up when touched from the next command's thread.

        A READER is a function another plugin calls to get structured data
        FRESH. Use one whenever a snapshot would be stale by the time it was
        read: what is playing right now is the example, since polling it in a
        loop against a cached list would answer the same thing forever. A
        reader must be safe to call from any thread and must not raise -- it
        is reached across a plugin boundary, where the caller can do nothing
        useful with an exception.

        Neither is a substitute for app.call(). That stays the way to ask
        another plugin to DO something and get a sentence back; this is for
        the cases where a sentence is not enough.
        """
        self._shared[key] = value

    def shared(self, key, default=None):
        """Reads back something this plugin shared."""
        return self._shared.get(key, default)

    # ---- reaching other plugins ----------------------------------------
    def call(self, name, /, **kwargs):
        """
        Calls another function by name, whoever provides it.

        This is how a plugin uses a capability it does not itself implement,
        without importing anything. Returns the tool's string result, or an
        explanatory sentence if nothing provides that name -- never raises,
        because a missing optional capability is a normal condition, not an
        error.
        """
        import registry
        func = registry.FUNCTIONS.get(name)
        if func is None:
            return Outcome(f"Nothing provides '{name}'. It may be switched off, or the "
                           f"plugin that supplies it may not be installed.", ok=False)
        # Through call_tool, like every other call: the arguments get the same
        # tolerance, and the call appears as a step inside whatever skill made
        # it, so a skill's work can be read step by step afterwards.
        try:
            from agent import call_tool
            return call_tool(name, func, kwargs)
        except Exception as e:
            return Outcome(f"'{name}' failed: {e}", ok=False)

    def has(self, name) -> bool:
        """True when some enabled plugin provides that function right now."""
        import registry
        return name in registry.FUNCTIONS

    # ---- core services --------------------------------------------------
    @property
    def vision(self):
        """Screen capture, OCR and the vision model. See vision.py."""
        import vision
        return vision

    @property
    def surface(self):
        """
        Reading and choosing from whatever is in front of you, whether that is
        a web page or a native window. See surface.py -- read(), click(n) and
        choose(want), which is the one that lets a recording say "the row that
        is the song I asked for" rather than "the third row".
        """
        import surface
        return surface

    @property
    def guard(self):
        """
        The self-modification guard.

        A plugin that writes files MUST route the path through
        app.guard.check(path) first. It is not optional politeness: a plugin
        that writes wherever it is told is one bad argument away from
        overwriting the assistant's own source.
        """
        import guard
        return guard

    @property
    def settings(self):
        """The user's global configuration (controls.py). Read-only by convention."""
        return controls

    # ---- this plugin's own persisted settings ---------------------------
    @property
    def config(self):
        """
        This plugin's settings, saved beside it in data.json.

        Per-plugin rather than global because a community plugin must not need
        an entry added to controls.py to be installable -- that would make
        every install a code change.
        """
        if self._config is None:
            self._config = _PluginConfig(os.path.join(self.folder, "data.json"))
        return self._config

    # ---- talking ---------------------------------------------------------
    def log(self, message):
        print(f"[{self.id}] {message}")

    def __repr__(self):
        return f"<PluginAPI {self.id} v{self.manifest.version}>"


class _PluginConfig:
    """A small JSON-backed dict. Saves on write; never raises on a bad file."""

    def __init__(self, path):
        self.path = path
        try:
            with io.open(path, encoding="utf-8") as handle:
                self._data = json.load(handle)
            if not isinstance(self._data, dict):
                self._data = {}
        except Exception:
            self._data = {}

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value
        self.save()

    def all(self):
        return dict(self._data)

    def save(self):
        try:
            with io.open(self.path, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, indent=2)
        except Exception as e:
            print(f"[PluginAPI] could not save {self.path}: {e}")
