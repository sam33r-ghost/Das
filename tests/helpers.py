"""
Shared pieces for the unit tests.

The real registry imports every plugin when it loads, which is slow and touches
the machine (it reads installed apps, attaches to the media session). These
tests are about the logic around it, so they run against a small stand-in
registry with a handful of fake skills, installed in sys.modules BEFORE anything
imports the real one. selftest.py is where the real registry and plugins are
exercised.
"""
import os
import sys
import types
import tempfile
import contextlib

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

import runtime  # noqa: E402,F401  (the same first import as the app)

WORK_DIR = tempfile.mkdtemp(prefix="das-tests-")
# Turns the tests run are recorded here, never in the real config/turns.jsonl.
os.environ["DAS_TURN_LOG"] = os.path.join(WORK_DIR, "turns.jsonl")

import controls  # noqa: E402

# A fake cloud provider that fails must not fall through to the real Ollama:
# a unit test never calls a real model. The tests of that fallback switch it on
# with a fake local model of their own.
controls.CLOUD_FALLS_BACK_TO_LOCAL = False


def scratch(name) -> str:
    """A folder of its own under this run's temporary directory."""
    folder = os.path.join(WORK_DIR, name)
    os.makedirs(folder, exist_ok=True)
    return folder


def _isolate():
    """Points every file the code under test would write at the scratch folder."""
    import prefs
    from brains import usage
    if not prefs.SETTINGS_FILE.startswith(WORK_DIR):
        prefs.SETTINGS_FILE = os.path.join(scratch("config"), "settings.json")
        prefs._data = {}
    if not usage.USAGE_FILE.startswith(WORK_DIR):
        usage.USAGE_FILE = os.path.join(scratch("config"), "usage.json")
        usage._data = {}
    import memory
    if not memory.MEMORY_FILE.startswith(WORK_DIR):
        memory.MEMORY_FILE = os.path.join(scratch("config"), "memory.json")
        memory._facts = None


def install_fake_registry():
    """A registry with no plugins, whose FUNCTIONS the tests fill themselves."""
    existing = sys.modules.get("registry")
    if existing is not None and getattr(existing, "_is_fake", False):
        existing.FUNCTIONS.clear()
        existing.READ_ONLY.clear()
        return existing
    fake = types.ModuleType("registry")
    fake._is_fake = True
    fake.FUNCTIONS = {}
    fake.READ_ONLY = set()
    fake.PROJECT_DIR = PROJECT_DIR
    fake.TOOLS_DIR = scratch("tools")
    fake.PLUGINS_DIR = scratch("plugins")
    fake.RECORDINGS_DIR = scratch("recordings")

    def working_set(prompt="", keep=(), budget_tokens=None, exclude=(), core=True):
        return [f for name, f in fake.FUNCTIONS.items() if name not in set(exclude or ())]

    class _Tool:
        def __init__(self, name, func):
            self.name, self.func = name, func
            self.trusted = self.enabled = True
            self.runnable = True
            self.shadowed = False
            self.error = None
            self.summary = (func.__doc__ or "").strip().split("\n")[0]

    fake.working_set = working_set
    fake.runnable = lambda name: name in fake.FUNCTIONS
    fake.have = lambda name: name in fake.FUNCTIONS
    fake.is_read_only = lambda name: name in fake.READ_ONLY
    fake.verifier_for = lambda name: None
    fake.changes_screen = lambda name: False
    fake.playbooks = lambda: []
    fake.engines = lambda kind: []
    fake.shared = lambda plugin_id, key, default=None: default
    fake.plugin_info = lambda plugin_id: None
    fake.plugins_index = lambda: []
    fake.pending_plugins = lambda: []
    fake.pending_approval = lambda: []
    fake.find = lambda text: []
    fake.find_in_review = lambda text: []
    fake.catalogue = lambda enabled_only=True: ""
    fake.status = lambda: "fake registry"
    fake.get = lambda name: _Tool(name, fake.FUNCTIONS[name]) if name in fake.FUNCTIONS else None
    fake.call = lambda name, /, **kwargs: fake.FUNCTIONS[name](**kwargs)
    fake.reload_macros = lambda: None
    fake.trust_macro = lambda name, fingerprint=None: f"'{name}' is approved."
    fake.on_change = lambda callback: None
    sys.modules["registry"] = fake
    _isolate()
    return fake


@contextlib.contextmanager
def temp_prefs(values=None):
    """Settings read and written in a throwaway file, never config/settings.json."""
    import prefs
    saved = (prefs.SETTINGS_FILE, prefs._data)
    folder = tempfile.mkdtemp(prefix="das-prefs-")
    prefs.SETTINGS_FILE = os.path.join(folder, "settings.json")
    prefs._data = {}
    try:
        for path, value in (values or {}).items():
            prefs.set(path, value, save_now=False)
        yield prefs
    finally:
        prefs.SETTINGS_FILE, prefs._data = saved


def call(tool, /, **arguments):
    """A reply from a stub model that calls one tool. (tool is positional-only, so
    a tool argument called 'name' or 'tool' still works.)"""
    return {"name": tool, "arguments": arguments}


class StubBrain:
    """
    A provider whose answers the test writes, one function per role.

    Each role is pointed at this provider with the role's own name as the
    model, so one stub can be the brain, the planner and the auditor at once
    and still tell them apart. A handler gets (system, messages, tools, options)
    and returns text, a call(...), or a list of call(...)s.
    """

    def __init__(self, guardrails=False, **handlers):
        from brains.base import Provider

        stub = self

        class _Provider(Provider):
            id = "stub"
            label = "Stub"
            kind = "local"
            needs_guardrails = guardrails

            def chat(self, model, system, messages, tools=None, options=None):
                return stub._answer(model, system, messages, tools, options)

        self.provider = _Provider()
        self.handlers = handlers
        self.asked = []           # (role, last message text, tool names offered)
        self._prefs = None

    def _answer(self, role, system, messages, tools, options):
        from brains.base import ChatResult, new_call_id
        self.asked.append((role, str(messages[-1].get("content") or ""),
                           [spec["name"] for spec in tools or []]))
        handler = self.handlers.get(role)
        if handler is None:
            raise AssertionError(f"the {role} was asked something the test did not expect")
        reply = handler(system, messages, tools, options)
        if isinstance(reply, ChatResult):
            return reply
        calls = reply if isinstance(reply, list) else [reply] if isinstance(reply, dict) else []
        if calls:
            return ChatResult(tool_calls=[{"id": new_call_id(), **c} for c in calls],
                              model=role, provider="stub", stop="tool",
                              usage={"input": 10, "output": 5})
        return ChatResult(text=str(reply or ""), model=role, provider="stub",
                          usage={"input": 10, "output": 5})

    def asked_of(self, role):
        return [entry for entry in self.asked if entry[0] == role]

    def __enter__(self):
        import brains
        brains.register_provider(self.provider)
        roles = {f"roles.{role}": {"provider": "stub", "model": role}
                 for role in ("brain", "planner", "auditor", "builder", "vision")}
        self._prefs = temp_prefs(roles)
        self._prefs.__enter__()
        return self

    def __exit__(self, *exc):
        import brains
        self._prefs.__exit__(*exc)
        brains.unregister_provider("stub")
        return False


class FakeResponse:
    """Enough of requests.Response for the providers' parsing code."""

    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = str(payload)
        self.headers = {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")
