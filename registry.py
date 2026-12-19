"""
================================================================
REGISTRY - the one place that knows what the assistant can do
================================================================
The tool list is STATE, not source code. Every capability used to be a line in
a hand-written dictionary, which works right up until the assistant needs to
gain one while it is running -- the whole point of recording a macro, asking
the builder to write a skill, or installing a plugin from the community tab.

Four origins, one table:

  BUILT-IN    reading the screen, planning tasks, recording, the self test,
              and the machinery for gaining new abilities. Always present.

  PLUGIN      plugins/<id>/ -- manifest.json + plugin.py. Everything else the
              assistant can do, including skills the builder wrote for you.

  GENERATED   tools/*.py, the older single-file format, still loaded.

  RECORDED    recordings/*.json, macros you demonstrated, replayed by macros.py.

FUNCTIONS is what every model is handed. It is a plain dict that is only ever
mutated, never reassigned, so anything that bound a name to it at import keeps
seeing changes: approve a plugin and its functions are in the next request.

NOTHING UNAPPROVED RUNS -- NOT EVEN ON IMPORT

A plugin is code, and importing code runs it. So a plugin that is new, or has
changed since you approved it, is not imported at all. Its manifest is read and
its source is parsed (not executed) to list the functions it would add, so the
review screen can show you exactly what you are approving. Approval is a
fingerprint of the files (see trust.py), stored in config/ where no tool can
write; change one byte of the plugin and it is back in review.
"""
import os
import re
import ast
import sys
import json
import importlib.util
import inspect
import threading
import traceback

import controls
import guard
import trust as trustlib


# ================================================================
# WHERE THINGS LIVE
# ================================================================
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = getattr(controls, "TOOLS_DIR", None) or os.path.join(PROJECT_DIR, "tools")
RECORDINGS_DIR = getattr(controls, "RECORDINGS_DIR", None) or os.path.join(PROJECT_DIR, "recordings")
PLUGINS_DIR = os.path.join(PROJECT_DIR, "plugins")
STATE_FILE = trustlib.STORE_FILE

for _directory in (TOOLS_DIR, RECORDINGS_DIR, PLUGINS_DIR):
    os.makedirs(_directory, exist_ok=True)


# ================================================================
# THE LIVE TOOL TABLE
# ================================================================
FUNCTIONS = {}          # name -> callable, exactly what the models are offered
_TOOLS = {}             # name -> Tool, everything loaded, enabled or not
PLUGINS = {}            # id -> PluginAPI, for plugins that are loaded and running
_INDEX = {}             # id -> PluginInfo, every plugin folder, whatever its state

_lock = threading.RLock()
_store = None


def store() -> trustlib.Store:
    global _store
    if _store is None:
        _store = trustlib.Store()
    return _store


class Tool:
    """One capability: where it came from, whether it may run, and how to call it."""

    def __init__(self, name, func, origin, category="Other", source_path=None):
        self.name = name
        self.func = func
        self.origin = origin              # builtin | plugin | generated | recorded
        self.category = category
        self.source_path = source_path
        self.enabled = True
        self.plugin_id = None
        self.shadowed = False
        self.trusted = (origin in ("builtin", "plugin"))
        self.error = None
        self.hints = {"read_only": False, "verify_with": None, "changes_screen": None}

    @property
    def doc(self) -> str:
        return (inspect.getdoc(self.func) or "").strip()

    @property
    def summary(self) -> str:
        first = self.doc.split("\n")[0].strip()
        return first[:160] or "(no description)"

    @property
    def signature(self) -> str:
        try:
            return f"{self.name}{inspect.signature(self.func)}"
        except (TypeError, ValueError):
            return f"{self.name}(...)"

    @property
    def runnable(self) -> bool:
        return self.enabled and self.trusted and self.error is None

    def source(self) -> str:
        if self.source_path and os.path.isfile(self.source_path):
            try:
                with open(self.source_path, "r", encoding="utf-8") as handle:
                    return handle.read()
            except Exception as e:
                return f"(could not read {self.source_path}: {e})"
        try:
            return inspect.getsource(self.func)
        except (OSError, TypeError):
            return "(source not available)"

    def as_dict(self) -> dict:
        return {"name": self.name, "origin": self.origin, "category": self.category,
                "enabled": self.enabled, "trusted": self.trusted,
                "summary": self.summary, "signature": self.signature,
                "source_path": self.source_path, "error": self.error,
                "plugin_id": self.plugin_id, "hints": dict(self.hints)}


class PluginInfo:
    """A plugin folder and what is known about it, loaded or not."""

    def __init__(self, plugin_id, folder):
        self.id = plugin_id
        self.folder = folder
        self.manifest = None
        self.entry_path = None
        self.fingerprint = ""
        self.state = "broken"          # active | disabled | new | changed | broken
        self.error = None
        self.functions = []            # [{"name", "signature", "summary"}] from the source
        self.api = None

    @property
    def name(self):
        return self.manifest.name if self.manifest else self.id

    def as_dict(self):
        manifest = self.manifest.as_dict() if self.manifest else {"id": self.id, "name": self.id}
        return {"id": self.id, "name": self.name, "folder": self.folder,
                "state": self.state, "error": self.error, "fingerprint": self.fingerprint,
                "manifest": manifest, "functions": list(self.functions),
                "settings": list(self.api._settings) if self.api else [],
                "loaded": self.api is not None}


# ================================================================
# APPROVAL GATE (macros and the older generated tools)
# ================================================================
def _guard(tool):
    """
    Stands in for an unapproved recording.

    A recording is data, not code, so it is still loaded and still offered to
    the model -- hiding it would just make the model claim the job is
    impossible. Calling it explains that it is waiting for approval.
    """
    def pending(*_args, **_kwargs):
        return (f"'{tool.name}' was {tool.origin} but has not been approved yet, so it did "
                f"not run. Open Skills, check what it does, and approve it once.")
    pending.__name__ = tool.name
    pending.__doc__ = tool.doc or f"({tool.origin} tool, awaiting approval)"
    return pending


def _publish(tool):
    """Puts a tool into (or takes it out of) the table the model sees."""
    needs = _CORE_NEEDS.get(tool.name) if tool.origin == "builtin" else None
    if not tool.enabled or tool.error or (needs and shared(*needs) is None):
        FUNCTIONS.pop(tool.name, None)
    elif tool.trusted:
        FUNCTIONS[tool.name] = tool.func
    else:
        FUNCTIONS[tool.name] = _guard(tool)


def _republish_all():
    for tool in _TOOLS.values():
        if not tool.shadowed:
            _publish(tool)


def _save_state():
    try:
        store().save()
    except Exception as e:
        print(f"[Registry] could not save approvals: {e}")


# ================================================================
# BUILT-IN TOOLS
# ================================================================
CORE_CATEGORIES = {
    "Screen & vision": ["get_screen_analysis", "read_screen_text"],
    "Multi-step": ["run_task"],
    "Recording": ["start_recording", "stop_recording", "cancel_recording",
                  "recording_status", "list_macros", "repair_macro"],
    "Health": ["run_self_test"],
    "Memory": ["remember", "forget", "recall"],
    "Web": ["browser_do"],
    "Gaining new abilities": ["list_tools", "save_script_as_tool", "create_tool",
                              "polish_recording", "consult_expert"],
}
BUILTIN_CATEGORIES = CORE_CATEGORIES

_CORE_SOURCES = ("vision", "tasks", "macros", "toolsmith", "selftest", "cloud", "memory",
                 "navigator")
_CORE_READ_ONLY = {"get_screen_analysis", "read_screen_text", "recording_status",
                   "list_macros", "list_tools", "recall"}

# Core skills that only work when a plugin provides what they drive, as
# (plugin, shared key). Until it does, the skill is not offered at all -- a
# skill that can only answer "nothing provides that" teaches the model nothing.
_CORE_NEEDS = {"browser_do": ("browser", "surface")}


def _load_builtins():
    modules = []
    for module_name in _CORE_SOURCES:
        try:
            modules.append(importlib.import_module(module_name))
        except Exception as e:
            print(f"[Registry] {module_name} is unavailable ({e}) -- its tools are skipped")

    for category, names in CORE_CATEGORIES.items():
        for name in names:
            func = next((getattr(m, name) for m in modules
                         if callable(getattr(m, name, None))), None)
            if func is None:
                print(f"[Registry] core tool '{name}' is listed but does not exist -- skipped")
                continue
            tool = Tool(name, func, origin="builtin", category=category)
            tool.hints["read_only"] = name in _CORE_READ_ONLY
            _TOOLS[name] = tool


# ================================================================
# NAME COLLISIONS
# ================================================================
# Load order is core, then plugins, then tools/, then macros. First claim wins,
# and the loser is kept as a SHADOWED entry so the Skills page can explain it.
def _claim(name, tool):
    existing = _TOOLS.get(name)
    if existing is None or existing.error:
        _TOOLS[name] = tool
        return True

    winner = ("the %s plugin" % existing.plugin_id if existing.plugin_id
              else "the built-in" if existing.origin == "builtin"
              else "an earlier %s tool" % existing.origin)
    tool.error = (f"Shadowed: '{name}' is already provided by {winner}, which was "
                  f"loaded first, so this copy is not running. Remove whichever "
                  f"one you do not want.")
    tool.enabled = False
    tool.shadowed = True
    _TOOLS[f"{name} ({tool.origin}{':' + tool.plugin_id if tool.plugin_id else ''})"] = tool
    print(f"[Registry] '{name}' from {tool.origin} is shadowed by {winner}")
    return False


# ================================================================
# PLUGINS
# ================================================================
def _source_functions(entry_path):
    """
    The functions a plugin would register, read from its source WITHOUT running it.

    Understands the two shapes plugins actually use: app.add_function(name)
    and a for-loop over a tuple of functions that calls add_function on each.
    Falls back to every public function with a docstring.
    """
    try:
        with open(entry_path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
    except Exception:
        return []

    definitions = {node.name: node for node in tree.body
                   if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    registered = []

    register = definitions.get("register")
    if register is not None:
        loops = {}
        for node in ast.walk(register):
            if isinstance(node, ast.For) and isinstance(node.target, ast.Name) \
                    and isinstance(node.iter, (ast.Tuple, ast.List)):
                loops[node.target.id] = [e.id for e in node.iter.elts if isinstance(e, ast.Name)]
        for node in ast.walk(register):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr == "add_function" and node.args:
                argument = node.args[0]
                if isinstance(argument, ast.Name):
                    registered.extend(loops.get(argument.id, [argument.id]))
    else:
        registered = [name for name, node in definitions.items()
                      if not name.startswith("_") and ast.get_docstring(node)]

    out, seen = [], set()
    for name in registered:
        node = definitions.get(name)
        if node is None or name in seen:
            continue
        seen.add(name)
        try:
            arguments = ast.unparse(node.args)
        except Exception:
            arguments = "..."
        doc = (ast.get_docstring(node) or "").strip().split("\n")[0]
        out.append({"name": name, "signature": f"{name}({arguments})", "summary": doc[:200]})
    return out


def _developing(plugin_id) -> bool:
    try:
        import prefs
        return plugin_id in (prefs.get("developer.plugins", []) or [])
    except Exception:
        return False


def set_developing(plugin_id, on=True):
    """Marks a plugin as one you are writing, so your own edits need no re-review."""
    import prefs
    current = [p for p in (prefs.get("developer.plugins", []) or []) if p != plugin_id]
    if on:
        current.append(plugin_id)
    prefs.set("developer.plugins", sorted(current))


def _flow_functions(folder):
    """The skills made of steps a plugin ships, read without running anything."""
    found = []
    for filename in sorted(os.listdir(folder)):
        if filename.lower().endswith(".flow.json"):
            try:
                with open(os.path.join(folder, filename), "r", encoding="utf-8") as handle:
                    flow = json.load(handle)
                found.append({"name": str(flow.get("name") or filename),
                              "signature": f"{flow.get('name')}(" + ", ".join(
                                  s.get("name", "") for s in flow.get("slots", [])) + ")",
                              "summary": str(flow.get("description", ""))[:200],
                              "steps": len(flow.get("steps", []))})
            except Exception:
                continue
    return found


def _broken_plugin(info, reason):
    info.state = "broken"
    info.error = reason
    placeholder = Tool(info.id, lambda: None, origin="plugin", category="Plugins",
                       source_path=info.entry_path or info.folder)
    placeholder.error = reason
    placeholder.enabled = False
    placeholder.plugin_id = info.id
    _TOOLS[f"{info.id} (plugin)"] = placeholder
    print(f"[Registry] plugin '{info.id}' did not load: {_one_line(reason)}")


def _one_line(text):
    lines = [l for l in str(text or "").strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def _inspect_folder(folder):
    """A PluginInfo for one folder: manifest, fingerprint and state. Runs nothing."""
    import pluginapi

    entry = os.path.basename(folder)
    info = PluginInfo(entry, folder)
    manifest, problem = pluginapi.read_manifest(folder)
    if manifest is None:
        info.error = problem
        return info
    info.id = manifest.id
    info.manifest = manifest
    info.entry_path = os.path.join(folder, manifest.entry)
    info.fingerprint = trustlib.fingerprint_folder(folder)
    info.functions = _source_functions(info.entry_path) + _flow_functions(folder)
    approval = store().state("plugins", manifest.id, info.fingerprint)
    if approval == "changed" and _developing(manifest.id):
        # You marked this as a plugin you are writing yourself, so a change to
        # it is your own edit, not something to review. Off for everything else.
        store().approve("plugins", manifest.id, info.fingerprint, note="developer edit")
        _save_state()
        approval = "trusted"
    if approval != "trusted":
        info.state = approval                  # "new" or "changed"
    elif store().plugin_disabled(manifest.id):
        info.state = "disabled"
    else:
        info.state = "active"
    return info


def _run_when_ready(apps):
    """Each plugin's app.when_ready callbacks, once the others it may ask about are loaded."""
    for app in apps:
        for callback in getattr(app, "_when_ready", []):
            try:
                callback()
            except Exception as e:
                print(f"[Registry] {app.id}: its when_ready step failed: {e}")


def _load_plugin(info, defer_ready=False):
    """
    Imports a trusted plugin and registers what it provides.

    defer_ready is for the startup scan, which runs every plugin's when_ready
    callbacks itself once all of them have loaded.
    """
    import pluginapi

    module_name = f"plugins.{info.id}"
    try:
        spec = importlib.util.spec_from_file_location(module_name, info.entry_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception:
        _broken_plugin(info, traceback.format_exc(limit=3))
        return False

    app = pluginapi.PluginAPI(info.manifest, info.folder)
    app.module = module
    try:
        if callable(getattr(module, "register", None)):
            module.register(app)
        else:
            for name, func in vars(module).items():
                if name.startswith("_") or not callable(func):
                    continue
                if getattr(func, "__module__", None) != module_name:
                    continue
                if (func.__doc__ or "").strip():
                    app.add_function(func, name)
    except Exception:
        _broken_plugin(info, traceback.format_exc(limit=3))
        return False

    info.api = app
    info.state = "active"
    info.functions = [{"name": name, "signature": f"{name}{_safe_signature(func)}",
                       "summary": ((func.__doc__ or "").strip().split("\n")[0])[:200]}
                      for name, func in app._functions]
    PLUGINS[info.id] = app
    for name, func in app._functions:
        tool = Tool(name, func, origin="plugin", category=info.manifest.name,
                    source_path=info.entry_path)
        tool.plugin_id = info.id
        tool.hints.update({k: v for k, v in app._hints.get(name, {}).items() if v is not None})
        tool.enabled = not store().is_disabled(name)
        _claim(name, tool)

    for path in getattr(app, "_flows", []):
        try:
            import macros
            flow = macros.load(path)
            name = macros.slug(flow.get("name") or os.path.basename(path))
            tool = Tool(name, macros._make_callable(flow, path), origin="plugin",
                        category=info.manifest.name, source_path=path)
            tool.plugin_id = info.id
            tool.hints["changes_screen"] = True
            tool.enabled = not store().is_disabled(name)
            if _claim(name, tool):
                info.functions.append({"name": name, "signature": f"{name}(...)",
                                       "summary": tool.summary})
        except Exception as e:
            print(f"[Registry] {info.id}: the skill in {os.path.basename(path)} did not load: {e}")

    for provider in app._providers:
        try:
            import brains
            brains.register_provider(provider)
        except Exception as e:
            print(f"[Registry] {info.id}: its brain provider was refused: {e}")
    if not app._functions and not app._providers and not app._speech_engines \
            and not app._voice_engines and not getattr(app, "_flows", []):
        print(f"[Registry] plugin '{info.id}' registered nothing")
    if not defer_ready:
        _run_when_ready([app])
    return True


def _safe_signature(func):
    try:
        return str(inspect.signature(func))
    except (TypeError, ValueError):
        return "(...)"


def _unload_plugin(plugin_id):
    """Takes a plugin's tools out of the table. Its module stays imported."""
    for name, tool in list(_TOOLS.items()):
        if tool.plugin_id == plugin_id:
            _TOOLS.pop(name, None)
            if FUNCTIONS.get(tool.name) is tool.func:
                FUNCTIONS.pop(tool.name, None)
    app = PLUGINS.pop(plugin_id, None)
    if app is not None:
        for provider in app._providers:
            try:
                import brains
                brains.unregister_provider(provider.id)
            except Exception:
                pass
    sys.modules.pop(f"plugins.{plugin_id}", None)


def _plugin_folders():
    if not os.path.isdir(PLUGINS_DIR):
        return []
    return [os.path.join(PLUGINS_DIR, entry) for entry in sorted(os.listdir(PLUGINS_DIR))
            if os.path.isdir(os.path.join(PLUGINS_DIR, entry))
            and not entry.startswith((".", "_"))]


def _load_plugins():
    for folder in _plugin_folders():
        info = _inspect_folder(folder)
        if info.manifest is None:
            _INDEX[info.id] = info
            _broken_plugin(info, info.error)
            continue
        if info.id in _INDEX and _INDEX[info.id].folder != folder:
            info.state = "broken"
            info.error = (f"Another folder already uses the id '{info.id}'. Plugin ids "
                          f"must be unique.")
            _INDEX[f"{info.id}@{os.path.basename(folder)}"] = info
            continue
        _INDEX[info.id] = info
        if info.state == "active":
            _load_plugin(info, defer_ready=True)
        elif info.state in ("new", "changed"):
            print(f"[Registry] plugin '{info.id}' is {info.state} and waits for review")
    _run_when_ready(list(PLUGINS.values()))


# ================================================================
# GENERATED TOOLS  (tools/*.py, the older single-file format)
# ================================================================
def _load_generated():
    for filename in sorted(os.listdir(TOOLS_DIR)):
        if not filename.endswith(".py") or filename.startswith("_"):
            continue
        path = os.path.join(TOOLS_DIR, filename)
        key = filename[:-3]
        fingerprint = trustlib.fingerprint_file(path)
        if store().state("tools", key, fingerprint) != "trusted":
            # Not imported: listed from its source so it can still be reviewed.
            for entry in _source_functions(path) or [{"name": key, "signature": key,
                                                      "summary": ""}]:
                placeholder = Tool(entry["name"], lambda: None, origin="generated",
                                   category="Generated", source_path=path)
                placeholder.trusted = False
                placeholder.enabled = False
                placeholder.error = None
                placeholder.pending_summary = entry["summary"]
                _TOOLS.setdefault(entry["name"], placeholder)
            continue

        module_name = f"tools.{key}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        except Exception:
            placeholder = Tool(key, lambda: None, origin="generated",
                               category="Generated", source_path=path)
            placeholder.error = traceback.format_exc(limit=3)
            placeholder.enabled = False
            _TOOLS[key] = placeholder
            print(f"[Registry] {filename} failed to import -- disabled")
            continue

        for name, func in vars(module).items():
            if name.startswith("_") or not callable(func):
                continue
            if getattr(func, "__module__", None) != module_name:
                continue
            tool = Tool(name, func, origin="generated", category="Generated",
                        source_path=path)
            tool.trusted = True
            tool.enabled = not store().is_disabled(name)
            _claim(name, tool)


# ================================================================
# RECORDED MACROS  (recordings/*.json)
# ================================================================
def _load_macros():
    try:
        import macros
    except ImportError:
        return
    try:
        for name, func, path in macros.load_all():
            tool = Tool(name, func, origin="recorded", category="Recorded",
                        source_path=path)
            tool.trusted = store().state("macros", name, trustlib.fingerprint_file(path)) == "trusted"
            tool.enabled = not store().is_disabled(name)
            tool.hints["changes_screen"] = True
            _claim(name, tool)
    except Exception as e:
        print(f"[Registry] could not load macros: {e}")


# ================================================================
# THE FIRST RUN
# ================================================================
def _seed():
    """
    Trust what is already installed, once.

    A fresh install would otherwise open with every plugin it shipped with
    waiting for review. The old approvals in tools/registry.json are carried
    over for generated tools and recordings; plugins present on the first run
    are the ones that came with the app (or that you already had approved).
    """
    state = store()
    if state.seeded:
        return
    legacy = trustlib.legacy_state(TOOLS_DIR)
    for folder in _plugin_folders():
        info = _inspect_folder(folder)
        if info.manifest is not None:
            state.approve("plugins", info.id, info.fingerprint, note="installed before approvals")
    for filename in sorted(os.listdir(TOOLS_DIR)):
        if filename.endswith(".py") and not filename.startswith("_"):
            path = os.path.join(TOOLS_DIR, filename)
            names = {entry["name"] for entry in _source_functions(path)} | {filename[:-3]}
            if names & legacy["trusted"]:
                state.approve("tools", filename[:-3], trustlib.fingerprint_file(path),
                              note="approved in the old registry")
    try:
        import macros
        for macro, path in macros.all_macros():
            name = macros.slug(macro.get("name", ""))
            if name in legacy["trusted"]:
                state.approve("macros", name, trustlib.fingerprint_file(path),
                              note="approved in the old registry")
    except Exception:
        pass
    for name in legacy["disabled"]:
        state.set_disabled(name, True)
    state.mark_seeded()
    _save_state()


# ================================================================
# PUBLIC API
# ================================================================
def reload():
    """Rescans everything and rebuilds the table the models are given."""
    with _lock:
        _seed()
        _TOOLS.clear()
        FUNCTIONS.clear()
        _cost_cache.clear()
        for plugin_id in list(PLUGINS):
            _unload_plugin(plugin_id)
        PLUGINS.clear()
        _INDEX.clear()
        try:
            from brains import schema
            schema.clear_cache()
        except Exception:
            pass
        _load_builtins()
        _load_plugins()
        _load_generated()
        _load_macros()
        _republish_all()
    _notify()
    return len(FUNCTIONS)


def reload_macros():
    """Re-reads recordings/ only -- what saving a recording needs."""
    with _lock:
        for name, tool in list(_TOOLS.items()):
            if tool.origin == "recorded":
                _TOOLS.pop(name, None)
                FUNCTIONS.pop(tool.name, None)
        _load_macros()
        _republish_all()
    _notify()


_listeners = []


def on_change(callback):
    """callback() whenever the set of tools changes. Called on the changer's thread."""
    _listeners.append(callback)


def _notify():
    for callback in list(_listeners):
        try:
            callback()
        except Exception as e:
            print(f"[Registry] a listener failed: {e}")


def register(func, name=None, origin="generated", category="Generated",
             source_path=None, trusted=False):
    """Adds a single tool without touching disk."""
    with _lock:
        name = name or func.__name__
        tool = Tool(name, func, origin=origin, category=category, source_path=source_path)
        tool.trusted = trusted or origin == "builtin"
        _TOOLS[name] = tool
        _publish(tool)
    _notify()
    return tool


def get(name):
    return _TOOLS.get(name)


def all_tools(origin=None, category=None):
    tools = list(_TOOLS.values())
    if origin:
        tools = [t for t in tools if t.origin == origin]
    if category:
        tools = [t for t in tools if t.category == category]
    return sorted(tools, key=lambda t: (t.category, t.name))


def categories():
    plugin_names = sorted({t.category for t in _TOOLS.values() if t.origin == "plugin"})
    order = list(CORE_CATEGORIES) + plugin_names + ["Plugins", "Generated", "Recorded", "Other"]
    grouped = {}
    for tool in _TOOLS.values():
        grouped.setdefault(tool.category, []).append(tool)
    for tools in grouped.values():
        tools.sort(key=lambda t: t.name)
    return {name: grouped[name] for name in order if name in grouped}


def enable(name) -> str:
    with _lock:
        tool = _TOOLS.get(name)
        if tool is None:
            return f"There is no tool called '{name}'."
        if tool.error:
            return f"'{name}' cannot be enabled -- it failed to load."
        tool.enabled = True
        store().set_disabled(tool.name, False)
        _publish(tool)
        _save_state()
    _notify()
    return f"'{name}' is on."


def disable(name) -> str:
    with _lock:
        tool = _TOOLS.get(name)
        if tool is None:
            return f"There is no tool called '{name}'."
        tool.enabled = False
        store().set_disabled(tool.name, True)
        _publish(tool)
        _save_state()
    _notify()
    return f"'{name}' is off -- the assistant will no longer be offered it."


def trust_macro(name, fingerprint=None) -> str:
    """Approves a recording, at the exact contents it has now."""
    with _lock:
        tool = _TOOLS.get(name)
        if tool is None or tool.origin != "recorded":
            return f"There is no recording called '{name}'."
        store().approve("macros", name, fingerprint or trustlib.fingerprint_file(tool.source_path))
        tool.trusted = True
        tool.enabled = True
        store().set_disabled(name, False)
        _publish(tool)
        _save_state()
    _notify()
    return f"'{name}' is approved and ready to use."


def trust(name) -> str:
    """Approves a recording, a generated tool, or every tool of a plugin."""
    tool = _TOOLS.get(name)
    if tool is None:
        return f"There is no tool called '{name}'."
    if tool.origin == "recorded":
        return trust_macro(name)
    if tool.plugin_id:
        return approve_plugin(tool.plugin_id)
    if tool.origin == "generated" and tool.source_path:
        key = os.path.splitext(os.path.basename(tool.source_path))[0]
        store().approve("tools", key, trustlib.fingerprint_file(tool.source_path))
        _save_state()
        reload()
        return f"'{name}' is approved and ready to use."
    return f"'{name}' is built in and needs no approval."


def untrust(name) -> str:
    tool = _TOOLS.get(name)
    if tool is None:
        return f"There is no tool called '{name}'."
    if tool.origin == "builtin":
        return "Built-in tools cannot be un-approved -- switch them off instead."
    if tool.origin == "recorded":
        store().revoke("macros", name)
        tool.trusted = False
        _publish(tool)
        _save_state()
        _notify()
        return f"'{name}' now needs approving again before it can run."
    if tool.plugin_id:
        return revoke_plugin(tool.plugin_id)
    if tool.origin == "generated" and tool.source_path:
        store().revoke("tools", os.path.splitext(os.path.basename(tool.source_path))[0])
        _save_state()
        reload()
    return f"'{name}' now needs approving again before it can run."


def macro_saved(name, previous=None):
    """
    Called after the step editor saves a recording.

    You just edited it yourself in the app, so an approval it already had
    follows the new contents instead of being revoked by your own change --
    including when the edit was a rename (previous is the old name).
    """
    with _lock:
        tool = _TOOLS.get(previous or name) or _TOOLS.get(name)
        was_trusted = bool(tool and tool.trusted)
        if previous and previous != name:
            store().revoke("macros", previous)
    reload_macros()
    if was_trusted:
        trust_macro(name)


def remove(name) -> str:
    """Deletes a generated or recorded tool for good (to the recycle bin)."""
    with _lock:
        tool = _TOOLS.get(name)
        if tool is None:
            return f"There is no tool called '{name}'."
        if tool.origin == "builtin":
            disable(name)
            return (f"'{name}' is built in and cannot be removed, so it has been "
                    f"switched off instead.")
        if tool.plugin_id:
            return remove_plugin(tool.plugin_id)

        path = tool.source_path
        _TOOLS.pop(name, None)
        FUNCTIONS.pop(name, None)
        if tool.origin == "recorded":
            store().revoke("macros", name)
        still_used = any(t.source_path == path for t in _TOOLS.values())
        if path and guard.is_protected(path):
            _save_state()
            return (f"'{name}' was unregistered, but its file is part of the "
                    f"assistant's own source and was left on disk.")
        if path and os.path.isfile(path) and not still_used:
            _send_to_trash(path)
        _save_state()
    _notify()
    return f"'{name}' has been removed."


def _send_to_trash(path):
    try:
        from send2trash import send2trash
        send2trash(path)
    except Exception:
        try:
            if os.path.isdir(path):
                import shutil
                shutil.rmtree(path)
            else:
                os.remove(path)
        except Exception as e:
            print(f"[Registry] could not delete {path}: {e}")


def pending_approval():
    """Recordings and generated tools that exist but have not been approved."""
    return [t for t in _TOOLS.values()
            if not t.trusted and not t.error and t.origin in ("recorded", "generated")]


def needs_approval(name) -> bool:
    tool = _TOOLS.get(name)
    return tool is not None and not tool.trusted and tool.error is None


def find(text):
    """Loose search over names and descriptions, for 'is there a tool for X?'."""
    words = [w for w in (text or "").lower().split() if len(w) > 2]
    scored = []
    for tool in _TOOLS.values():
        haystack = f"{tool.name} {tool.summary}".lower()
        score = sum(1 for w in words if w in haystack)
        if score:
            scored.append((score, tool))
    scored.sort(key=lambda pair: (-pair[0], pair[1].name))
    return [tool for _score, tool in scored]


def find_in_review(text):
    """Plugins waiting for review whose functions sound like this request."""
    words = [w for w in (text or "").lower().split() if len(w) > 2]
    found = []
    for info in _INDEX.values():
        if info.state not in ("new", "changed"):
            continue
        haystack = " ".join([info.name, info.manifest.description if info.manifest else ""]
                            + [f"{f['name']} {f['summary']}" for f in info.functions]).lower()
        if any(w in haystack for w in words):
            found.append(info)
    return found


def catalogue(enabled_only=True) -> str:
    lines = []
    for category, tools in categories().items():
        shown = [t for t in tools if (t.enabled or not enabled_only) and not t.shadowed]
        if not shown:
            continue
        lines.append(f"{category}:")
        for tool in shown:
            mark = "" if tool.runnable else ("  [needs approval]" if not tool.trusted
                                             else "  [off]")
            lines.append(f"  - {tool.name}: {tool.summary}{mark}")
    waiting = [info for info in _INDEX.values() if info.state in ("new", "changed")]
    if waiting:
        lines.append("Waiting for review (not running until approved in Skills):")
        for info in waiting:
            lines.append(f"  - {info.name}: " + ", ".join(f["name"] for f in info.functions))
    return "\n".join(lines)


# ================================================================
# HINTS FROM PLUGINS
# ================================================================
def is_read_only(name) -> bool:
    tool = _TOOLS.get(name)
    if tool is None:
        return False
    if tool.hints.get("read_only"):
        return True
    try:
        import macros
        return name in macros._OBSERVER_TOOLS
    except Exception:
        return False


def verifier_for(name):
    tool = _TOOLS.get(name)
    if tool is None:
        return None
    candidate = tool.hints.get("verify_with")
    return candidate if candidate and runnable(candidate) and is_read_only(candidate) else None


def changes_screen(name) -> bool:
    tool = _TOOLS.get(name)
    if tool is not None and tool.hints.get("changes_screen") is not None:
        return bool(tool.hints["changes_screen"])
    try:
        import macros
        return name in macros._CHANGES_SCREEN
    except Exception:
        return False


def playbooks():
    """Every playbook contributed by a running plugin."""
    found = []
    for app in PLUGINS.values():
        for book in getattr(app, "_playbooks", []):
            names = re.findall(r"\b[a-z][a-z0-9_]{3,}\b", book["guidance"])
            if any(n in FUNCTIONS for n in names) or not names:
                found.append(book)
    return found


def engines(kind):
    """Speech ('stt') or voice ('tts') engines contributed by running plugins."""
    attribute = "_speech_engines" if kind == "stt" else "_voice_engines"
    found = []
    for app in PLUGINS.values():
        found.extend(getattr(app, attribute, []))
    return found


# ================================================================
# THE WORKING SET - which tools to actually send this turn
# ================================================================
# Handing a model everything was quietly fatal on a small context: 89 tools cost
# about 8,400 tokens, and Ollama trims the FRONT of an over-long prompt, which
# is where the tool definitions live. So a budget in tokens, and selection by
# relevance -- small models also choose badly from long lists well before they
# run out of room. Cloud brains get a much larger budget (agent._tool_budget).
# Always offered, in this order, ahead of everything chosen for the request.
# Kept short and kept STABLE: a local model reuses the prompt it has already
# read when the next one starts the same way, and on a GPU that holds only part
# of the model that is the difference between ~7s and ~0.3s of reading. The
# skills a request needs beyond these come from its guidelines.
CORE_TOOLS = [
    "run_task", "list_tools", "browser_do", "open_app", "smart_open", "web_search",
    "open_search_result", "get_screen_analysis", "run_python_script", "list_directory",
    "browser_click", "desktop_find_and_click",
]

_cost_cache = {}


def _cost(tool) -> int:
    """Roughly what this tool costs the prompt, in tokens."""
    if tool.name in _cost_cache:
        return _cost_cache[tool.name]
    try:
        from brains import schema
        blob = json.dumps(schema.openai_tool(schema.spec_for(tool.func, tool.name)))
        cost = int(len(blob) / 3.5)
    except Exception:
        cost = int((len(tool.name) + len(tool.doc) + len(tool.signature)) / 3.5) + 80
    _cost_cache[tool.name] = cost
    return cost


_phrase_cache = (None, {})


def _phrase_words(tool_name) -> str:
    """
    The words of the instant-command phrases a plugin taught for this skill.

    A plugin that maps "louder" and "turn it up" to volume_up has said what
    people call that skill; its own description ("Raises the system volume")
    never says "louder". Without these, "actually make it louder" matched no
    word of volume_up, so the skill was never offered and the brain wrote a
    Python script to change the volume instead.
    """
    global _phrase_cache
    key = tuple(sorted(PLUGINS))
    if _phrase_cache[0] != key:
        vocab = {}
        for app in PLUGINS.values():
            for pattern, name, _args in getattr(app, "_fastpath_rules", []) or []:
                # Escapes (\s, \d, \b ...) are regex, not words.
                literal = re.sub(r"\\[a-zA-Z]", " ", str(pattern).lower())
                found = re.findall(r"[a-z]{3,}", literal)
                vocab[name] = (vocab.get(name, "") + " " + " ".join(found)).strip()
        _phrase_cache = (key, vocab)
    return _phrase_cache[1].get(tool_name, "")


def _relevance(tool, words) -> int:
    if not words:
        return 0
    name = tool.name.lower().replace("_", " ")
    body = tool.doc.lower()[:400]
    phrases = _phrase_words(tool.name)
    # A phrase the plugin taught counts like the skill's name: both say
    # outright what the skill is for, where its description only explains it.
    return (2 * sum(1 for w in words if w in name or (phrases and w in phrases))
            + sum(1 for w in words if w in body))


def working_set(prompt: str = "", keep=(), budget_tokens: int = None, exclude=(),
                core: bool = True):
    """
    The tools to send with a request: `keep`, then the core set, then whatever
    best matches `prompt`, until the token budget runs out.

    exclude drops names entirely (the task engine uses it to stop a failed skill
    being chosen again); core=False ranks purely by relevance, topping up with
    the core set only when too little matches.
    """
    if budget_tokens is None:
        budget_tokens = int(getattr(controls, "TOOL_TOKEN_BUDGET", 3500))
    excluded = set(exclude or ())

    words = [w for w in re.findall(r"[a-z]{3,}", (prompt or "").lower())
             if w not in _STOPWORDS]

    pinned = []
    try:
        import macros
        if macros.is_recording():
            pinned = ["stop_recording", "cancel_recording", "recording_status"]
    except Exception:
        pass

    with _lock:
        asked = set(pinned) | set(keep or ())
        # A hidden tool is one a better one replaced: still callable, never
        # offered unless something explicitly brings it in.
        live = {name: tool for name, tool in _TOOLS.items()
                if name in FUNCTIONS and not tool.error and not tool.shadowed
                and name not in excluded
                and (not tool.hints.get("hidden") or name in asked)}

        ordered = []
        for name in pinned + list(keep) + (CORE_TOOLS if core else []):
            if name in live and name not in ordered:
                ordered.append(name)

        remainder = [t for name, t in live.items() if name not in ordered]
        remainder.sort(key=lambda t: (-_relevance(t, words), t.name))
        ordered += [t.name for t in remainder if _relevance(t, words) > 0]
        if not core and len(ordered) < 5:
            ordered += [n for n in CORE_TOOLS if n in live and n not in ordered]

        chosen, spent = [], 0
        for name in ordered:
            price = _cost(live[name])
            if spent + price > budget_tokens and chosen:
                continue
            chosen.append(name)
            spent += price

        # Chosen by importance, but SENT core-first in a fixed order: a prompt
        # that begins the way the last one did is read from the model's cache.
        if core:
            first = [n for n in CORE_TOOLS if n in chosen]
            chosen = first + [n for n in chosen if n not in first]
        return [FUNCTIONS[name] for name in chosen]


_STOPWORDS = {
    "the", "and", "for", "you", "can", "please", "with", "that", "this", "what",
    "how", "why", "get", "got", "put", "are", "was", "were", "have", "has", "had",
    "would", "could", "should", "will", "just", "now", "then", "some", "any",
    "one", "two", "all", "out", "off", "into", "from", "your", "mine", "about",
}


def window_report(prompt: str = "", keep=()) -> str:
    functions = working_set(prompt, keep=keep)
    names = [f.__name__ for f in functions]
    spent = sum(_cost(_TOOLS[n]) for n in names if n in _TOOLS)
    everything = sum(_cost(t) for t in _TOOLS.values() if t.name in FUNCTIONS)
    return (f"{len(names)} of {len(FUNCTIONS)} tools sent, ~{spent} tokens "
            f"(all of them would be ~{everything})\n  " + ", ".join(names))


def status() -> str:
    total = len([t for t in _TOOLS.values() if not t.shadowed])
    live = len(FUNCTIONS)
    waiting = len(pending_approval()) + len([i for i in _INDEX.values()
                                             if i.state in ("new", "changed")])
    broken = sum(1 for t in _TOOLS.values() if t.error and not t.shadowed)
    parts = [f"{live} of {total} tools available"]
    if waiting:
        parts.append(f"{waiting} awaiting review")
    if broken:
        parts.append(f"{broken} failed to load")
    return ", ".join(parts)


# ================================================================
# CALLING A FUNCTION BY NAME
# ================================================================
def have(name) -> bool:
    return name in FUNCTIONS


def call(name, /, **kwargs):
    """Calls a function by name, or explains why it could not. Never raises."""
    func = FUNCTIONS.get(name)
    if func is None:
        return (f"Nothing provides '{name}' -- it may be switched off, or its "
                f"plugin may not be installed.")
    try:
        return func(**kwargs)
    except Exception as e:
        return f"'{name}' failed: {e}"


def first_available(*names):
    return next((n for n in names if n in FUNCTIONS), None)


def runnable(name) -> bool:
    """True when a function would actually EXECUTE if called right now."""
    tool = _TOOLS.get(name)
    return tool is not None and tool.runnable and name in FUNCTIONS


def shared(plugin_id, key, default=None):
    app = PLUGINS.get(plugin_id)
    return app.shared(key, default) if app is not None else default


# ================================================================
# WHOLE PLUGINS - approving, switching, installing, removing
# ================================================================
def plugin_tools(plugin_id):
    return [t for t in _TOOLS.values() if getattr(t, "plugin_id", None) == plugin_id]


def plugin_info(plugin_id):
    return _INDEX.get(plugin_id)


def plugins_index():
    """Every plugin folder with its state, for the Skills page."""
    return [info for _id, info in sorted(_INDEX.items(), key=lambda pair: pair[1].name.lower())]


def pending_plugins():
    return [info for info in plugins_index() if info.state in ("new", "changed")]


def approve_plugin(plugin_id, expected_fingerprint=None) -> str:
    """
    Approves a plugin at its exact current contents, then loads it.

    expected_fingerprint is what the review screen hashed when it showed you
    the code. If the files changed while you were reading them, the approval
    is refused -- you would otherwise be approving something you never saw.
    """
    with _lock:
        info = _INDEX.get(plugin_id)
        if info is None or info.manifest is None:
            return f"There is no plugin called '{plugin_id}'."
        current = trustlib.fingerprint_folder(info.folder)
        if expected_fingerprint and current != expected_fingerprint:
            return (f"'{info.name}' changed while it was being reviewed, so it was not "
                    f"approved. Open it again and check the new version.")
        store().approve("plugins", plugin_id, current)
        store().set_plugin_disabled(plugin_id, False)
        _save_state()
        _unload_plugin(plugin_id)
        fresh = _inspect_folder(info.folder)
        _INDEX[plugin_id] = fresh
        loaded = _load_plugin(fresh) if fresh.state == "active" else False
        _republish_all()
    _notify()
    if not loaded:
        return f"'{info.name}' was approved but failed to load: {_one_line(fresh.error)}"
    count = len(PLUGINS[plugin_id]._functions)
    return f"'{info.name}' is approved -- {count} function(s) are now available."


trust_plugin = approve_plugin


def revoke_plugin(plugin_id) -> str:
    with _lock:
        info = _INDEX.get(plugin_id)
        if info is None:
            return f"There is no plugin called '{plugin_id}'."
        store().revoke("plugins", plugin_id)
        _save_state()
        _unload_plugin(plugin_id)
        info.api = None
        info.state = "new"
    _notify()
    return f"'{info.name}' needs approving again before it can run."


def enable_plugin(plugin_id, on=True) -> str:
    """Switches a whole plugin on or off without changing whether it is approved."""
    with _lock:
        info = _INDEX.get(plugin_id)
        if info is None:
            return f"There is no plugin called '{plugin_id}'."
        if info.state in ("new", "changed"):
            return f"'{info.name}' has to be reviewed and approved before it can run."
        store().set_plugin_disabled(plugin_id, not on)
        _save_state()
        if on and info.api is None:
            info.state = "active"
            _load_plugin(info)
        elif not on:
            _unload_plugin(plugin_id)
            info.api = None
            info.state = "disabled"
        _republish_all()
    _notify()
    return f"'{info.name}' is {'on' if on else 'off'}."


def installed_plugins():
    out = []
    for info in plugins_index():
        tools = plugin_tools(info.id)
        out.append({
            "id": info.id,
            "manifest": info.manifest.as_dict() if info.manifest else {"id": info.id},
            "functions": sorted(f["name"] for f in info.functions),
            "trusted": info.state in ("active", "disabled"),
            "enabled": info.state == "active" and any(t.enabled for t in tools),
            "state": info.state,
        })
    return out


def plugin_folder(plugin_id):
    """
    Where a plugin's folder is, derived from its id and nothing else.

    The first version of remove_plugin worked it out from a tool's source path,
    and for a plugin with a broken manifest that path was the folder itself --
    so its parent, the whole plugins directory, was deleted. The folder is now
    computed from the id and checked to be a direct child of PLUGINS_DIR.
    """
    if not plugin_id or os.sep in str(plugin_id) or "/" in str(plugin_id):
        return None
    info = _INDEX.get(plugin_id)
    folder = os.path.abspath(info.folder if info else os.path.join(PLUGINS_DIR, str(plugin_id)))
    if os.path.dirname(folder) != os.path.abspath(PLUGINS_DIR):
        return None
    if folder == os.path.abspath(PLUGINS_DIR):
        return None
    return folder


def remove_plugin(plugin_id) -> str:
    """Uninstalls a plugin: its folder goes to the recycle bin."""
    folder = plugin_folder(plugin_id)
    if folder is None:
        return (f"'{plugin_id}' does not resolve to a plugin folder, so nothing "
                f"was deleted.")
    if not os.path.isdir(folder):
        return f"There is no plugin folder for '{plugin_id}'."

    with _lock:
        _unload_plugin(plugin_id)
        _INDEX.pop(plugin_id, None)
        for name in [n for n, t in _TOOLS.items() if t.plugin_id == plugin_id]:
            _TOOLS.pop(name, None)
        store().revoke("plugins", plugin_id)
        store().set_plugin_disabled(plugin_id, False)
        _save_state()

    _send_to_trash(folder)
    _notify()
    return f"'{plugin_id}' has been uninstalled."


def install_plugin(source_folder) -> str:
    """
    Copies a plugin folder into plugins/. It is NOT approved or run.

    The manifest is read before anything is copied, so a folder that is not a
    plugin is refused while the message still makes sense.
    """
    import shutil
    import pluginapi

    source_folder = os.path.abspath(os.path.expanduser(str(source_folder or "")))
    if not os.path.isdir(source_folder):
        return f"'{source_folder}' is not a folder."

    manifest, problem = pluginapi.read_manifest(source_folder)
    if manifest is None:
        return f"That folder is not a plugin: {problem}."

    destination = os.path.join(PLUGINS_DIR, manifest.id)
    if os.path.exists(destination):
        return (f"A plugin called '{manifest.id}' is already installed. Remove it "
                f"first if you mean to replace it.")
    try:
        shutil.copytree(source_folder, destination,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git"))
    except Exception as e:
        return f"Could not copy the plugin in: {e}"

    add_plugin_folder(destination)
    return (f"Installed '{manifest.name}' v{manifest.version}. It will not run until "
            f"you have reviewed and approved it in Skills.")


def add_plugin_folder(folder):
    """Indexes a newly arrived plugin folder without restarting or running it."""
    with _lock:
        info = _inspect_folder(folder)
        if info.manifest is None:
            _broken_plugin(info, info.error)
        _INDEX[info.id] = info
        if info.state == "active":
            _load_plugin(info)
            _republish_all()
    _notify()
    return info


def plugin_settings(plugin_id):
    """The settings a running plugin declared, with their current values."""
    app = PLUGINS.get(plugin_id)
    if app is None:
        return []
    out = []
    for setting in app._settings:
        entry = dict(setting)
        if setting["kind"] == "secret":
            entry["value"] = bool(app.secret(setting["key"]))
        else:
            entry["value"] = app.config.get(setting["key"], setting.get("default"))
        out.append(entry)
    return out


def set_plugin_setting(plugin_id, key, value):
    app = PLUGINS.get(plugin_id)
    if app is None:
        return f"'{plugin_id}' is not running."
    declared = next((s for s in app._settings if s["key"] == key), None)
    if declared is None:
        return f"'{plugin_id}' has no setting called '{key}'."
    if declared["kind"] == "secret":
        import keystore
        keystore.set(f"plugin.{plugin_id}.{key}", str(value or ""))
    else:
        app.config.set(key, value)
    return "Saved."


# ================================================================
# BUILD THE TABLE
# ================================================================
# Last line in the file, and it has to be: a plugin is entitled to use anything
# this module publishes while registering -- registry.shared() to pick up a
# reader another plugin published, for instance.
reload()
