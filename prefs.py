"""
================================================================
PREFS - the settings you change in the app, layered over controls.py
================================================================
controls.py is where the defaults live, and it stays that way: it is readable,
it is commented, and it is the right place for someone who wants to know what a
knob does and why. What it cannot be is the place the app writes to. A Python
file the program edits while it is running is a file the program can corrupt,
and guard.py exists precisely to stop that.

So the choices you make in the app live in config/settings.json, beside the
source but not in it, and are laid over the defaults at startup:

    controls.py            the defaults, with the reasoning
    config/settings.json   what you changed, written by the app

Two kinds of thing go in the file. Structured settings that the newer parts of
the system own outright -- which model does which job, which voice engine
speaks -- and overrides of individual controls.py constants. The second kind
is written back onto the controls module itself, so every place that already
reads getattr(controls, "SOMETHING") sees the change without being rewritten.

config/ is inside the project and is not one of guard.py's writable folders,
so the assistant's own tools cannot edit it. The app writes it directly; a
model that decides it would be helpful to switch its own provider cannot.
"""
import os
import json
import copy
import threading

import controls

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(PROJECT_DIR, "config")
SETTINGS_FILE = os.path.join(CONFIG_DIR, "settings.json")

FORMAT_VERSION = 1

_lock = threading.RLock()
_data = None              # what is in the file: only what differs from defaults
_listeners = []


# ================================================================
# DEFAULTS
# ================================================================
# Built from controls.py every time rather than copied into this file, so the
# comments over there stay the single explanation of each value.
def _c(name, default=None):
    return getattr(controls, name, default)


def defaults() -> dict:
    whisper_device = str(_c("WHISPER_DEVICE", "cuda")).lower()
    return {
        "version": FORMAT_VERSION,
        "roles": {
            # The model you talk to. It is called on every message, so it is
            # worth more to be fast than to be brilliant.
            "brain": {
                "provider": _c("BRAIN_PROVIDER", "ollama"),
                "model": _c("BRAIN_MODEL", None) or _c("OLLAMA_MODEL_NAME", "qwen3.5:4b"),
                "effort": "low",
            },
            # Breaks a multi-step job into steps. "same:brain" means use
            # whatever the brain uses, which is the right default: one model
            # resident instead of two.
            "planner": {"provider": "same:brain"},
            # Judges whether a step really did what it was meant to.
            "auditor": {"provider": "same:planner"},
            # Writes and polishes skills. Called rarely, so this is where a
            # strong cloud model earns its cost -- what it writes is plain
            # Python and runs forever afterwards on whichever brain you use.
            "builder": {
                "provider": _c("BUILDER_PROVIDER", "gemini"),
                "model": _c("BUILDER_MODEL", None)
                or (list(_c("GEMINI_MODELS_STRONG", None) or ["gemini-pro-latest"])[0]),
                "fallbacks": list(_c("GEMINI_MODELS_STRONG", None) or [])[1:],
                "effort": "high",
            },
            # Describes the screen. "auto" sends the screenshot straight to the
            # brain when the brain can see, and otherwise asks this model for a
            # caption to go alongside the OCR text.
            "vision": {
                "mode": "auto",
                "provider": "ollama",
                "model": _c("OLLAMA_VISION_MODEL_NAME", "qwen3.5:4b"),
            },
        },
        "providers": {
            "ollama": {"host": os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"},
            "lmstudio": {"base_url": "http://localhost:1234/v1"},
            "custom": {"base_url": "http://localhost:8000/v1", "label": "Custom server"},
        },
        "speech": {
            "stt": {
                "engine": _c("STT_ENGINE", "whisper"),
                "whisper_model": _c("WHISPER_MODEL_SIZE", "base.en"),
                "device": "auto" if whisper_device in ("cuda", "auto") else whisper_device,
                "cloud_provider": "openai",
                "cloud_model": "",
            },
            "tts": {
                "engine": _c("TTS_ENGINE", "auto"),
                "enabled": True,
                "speed": float(_c("KOKORO_SPEED", 1.0)),
                "voices": {
                    "kokoro": _c("KOKORO_VOICE", "af_heart"),
                    "windows": "",
                    "edge": "en-US-AriaNeural",
                    "openai": "alloy",
                    "piper": "",
                },
            },
        },
        "tasks": {
            # Multi-step requests go straight to the planner instead of waiting
            # for the brain to decide they are multi-step.
            "auto_plan": True,
            # fast: judge steps by their result only. balanced: ask the auditor
            # when a result is unclear or a step failed. strict: audit every
            # step, and the whole task at the end.
            "audit": "balanced",
            "max_attempts": int(_c("TASK_MAX_ATTEMPTS", 3)),
            "max_steps": int(_c("TASK_MAX_STEPS", 8)),
            "max_replans": int(_c("TASK_MAX_REVISIONS", 2)),
            "step_timeout": int(_c("TASK_STEP_TIMEOUT", 120)),
        },
        "ui": {
            "theme": "system",
            "user_name": str(_c("USER_NAME", "") or "").capitalize(),
            "assistant_name": str(_c("WAKE_WORD", "das")).capitalize(),
            "show_tool_steps": True,
        },
        "community": {
            "index_url": _c("COMMUNITY_INDEX_URL", ""),
        },
        # What the assistant remembers about you between sessions (memory.py).
        "memory": {"enabled": True},
        "controls": {},
    }


# ================================================================
# LOADING AND SAVING
# ================================================================
def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _load_file() -> dict:
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        # A settings file that will not parse must not stop the app starting.
        # Keep the broken one beside the new one rather than overwriting what
        # might be an afternoon of choices.
        print(f"[Prefs] settings.json could not be read ({e}); using defaults")
        try:
            os.replace(SETTINGS_FILE, SETTINGS_FILE + ".broken")
        except Exception:
            pass
        return {}


def _ensure_loaded():
    global _data
    if _data is None:
        with _lock:
            if _data is None:
                _data = _load_file()


def save():
    """Writes the file atomically: a crash mid-write never leaves half a file."""
    _ensure_loaded()
    with _lock:
        os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
        payload = dict(_data)
        payload["version"] = FORMAT_VERSION
        temporary = SETTINGS_FILE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        os.replace(temporary, SETTINGS_FILE)


def reload():
    global _data
    with _lock:
        _data = _load_file()
    apply_controls()


# ================================================================
# READING AND WRITING
# ================================================================
def _split(path):
    return [part for part in str(path).split(".") if part]


def everything() -> dict:
    """The merged view: defaults with your changes on top."""
    _ensure_loaded()
    with _lock:
        return _deep_merge(defaults(), _data)


def get(path, default=None):
    """Reads one setting by dotted path, e.g. get("roles.brain.model")."""
    node = everything()
    for part in _split(path):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return copy.deepcopy(node)


def set(path, value, save_now: bool = True):  # noqa: A001 - the obvious name
    """Writes one setting by dotted path and tells anyone listening."""
    _ensure_loaded()
    parts = _split(path)
    if not parts:
        raise ValueError("a setting needs a name")
    with _lock:
        node = _data
        for part in parts[:-1]:
            if not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        node[parts[-1]] = copy.deepcopy(value)
    if save_now:
        save()
    _notify(path, value)


def update(path, values: dict, save_now: bool = True):
    """Sets several keys under one path in a single write."""
    for key, value in (values or {}).items():
        set(f"{path}.{key}", value, save_now=False)
    if save_now:
        save()


def reset(path, save_now: bool = True):
    """Forgets a change, so the default from controls.py applies again."""
    _ensure_loaded()
    parts = _split(path)
    with _lock:
        node = _data
        for part in parts[:-1]:
            node = node.get(part)
            if not isinstance(node, dict):
                return
        node.pop(parts[-1], None)
    if save_now:
        save()
    _notify(path, get(path))


def on_change(callback):
    """callback(path, value) after every change. Called on the writer's thread."""
    _listeners.append(callback)


def _notify(path, value):
    for callback in list(_listeners):
        try:
            callback(path, value)
        except Exception as e:
            print(f"[Prefs] a listener failed on {path}: {e}")


# ================================================================
# OVERRIDES OF controls.py
# ================================================================
def set_control(name, value, save_now: bool = True):
    """Changes a controls.py constant for this and every later run."""
    if not hasattr(controls, name):
        raise KeyError(f"controls.py has no setting called {name}")
    set(f"controls.{name}", value, save_now=save_now)
    setattr(controls, name, value)


def apply_controls():
    """Writes every saved override onto the controls module."""
    _ensure_loaded()
    with _lock:
        overrides = dict(_data.get("controls") or {})
    for name, value in overrides.items():
        if hasattr(controls, name):
            setattr(controls, name, value)


def status() -> str:
    _ensure_loaded()
    changed = sum(1 for key in _data if key not in ("version",))
    return (f"Settings: {SETTINGS_FILE} ({'present' if os.path.isfile(SETTINGS_FILE) else 'not written yet'}"
            f", {changed} section(s) changed)")


# Whichever of controls and prefs is imported first, the overrides are applied
# once both exist: controls applies them if prefs is already complete, and
# this line does it if prefs was the one still loading.
try:
    apply_controls()
except Exception as _error:
    print(f"[Prefs] your saved settings could not be applied: {_error}")
