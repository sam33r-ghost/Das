"""
================================================================
TRUST - what you approved, and the exact code you approved
================================================================
The community tab makes this the most important rule in the program: other
people's code runs on your machine only after you have looked at it and said
yes. Two weaknesses in the first version of that rule are fixed here.

  APPROVAL WAS BY NAME.  Approving 'play_music' approved anything that was ever
  called play_music. Edit the file, or drop a different one in under the same
  name, and it ran unreviewed. Approval is now a fingerprint of the code: a
  SHA-256 over every file that can execute. Change one byte of it and the
  plugin is back to "changed since you approved it" until you look again.

  APPROVAL LIVED WHERE THE ASSISTANT COULD WRITE.  It was tools/registry.json,
  and tools/ has to be writable -- that is where generated tools go. So a model
  with a file tool could approve its own work. The record now lives in config/,
  which guard.py does not let any tool touch.

Untrusted code is also no longer imported at all. The registry reads a pending
plugin's manifest and parses its source for the functions it would add, so the
review screen can show them, but nothing in it executes until you approve.

THE FIRST RUN

A fresh install has no record, and making someone approve the plugins that
shipped with the app before it can do anything is friction with no safety in
it. So the first run trusts what is already there (and carries over what the
old registry.json had approved), records the fingerprints, and from then on
anything new or changed waits for you.
"""
import os
import json
import time
import hashlib
import threading

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.path.join(PROJECT_DIR, "config")
STORE_FILE = os.path.join(CONFIG_DIR, "trust.json")

# Every kind of file that can run, or decide what runs. Data a plugin writes
# for itself at runtime -- its data.json, a cache of installed apps -- is left
# out, or every settings change would revoke the approval.
_CODE_EXTENSIONS = (".py", ".pyw", ".pyd", ".dll", ".so", ".exe", ".bat", ".cmd",
                    ".ps1", ".vbs", ".js", ".mjs", ".cjs")
_ALWAYS_HASHED = ("manifest.json",)
_SKIP_DIRS = ("__pycache__", ".git", "node_modules")

_lock = threading.RLock()


# ================================================================
# FINGERPRINTS
# ================================================================
def fingerprint_file(path) -> str:
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _is_guideline(root, filename) -> bool:
    """
    A plugin's guidelines (guidelines.md, or guidelines/*.md) steer what the
    brain does with every skill it has, so they are approved like code: a
    changed line in one sends the plugin back for review.
    """
    lowered = filename.lower()
    return lowered == "guidelines.md" or (
        lowered.endswith(".md") and os.path.basename(root).lower() == "guidelines")


def fingerprint_folder(folder) -> str:
    """One hash for everything in a plugin folder that can execute, or steer what does."""
    digest = hashlib.sha256()
    folder = os.path.abspath(folder)
    entries = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for filename in files:
            lowered = filename.lower()
            if lowered.endswith(_CODE_EXTENSIONS) or lowered in _ALWAYS_HASHED \
                    or lowered.endswith(".flow.json") or _is_guideline(root, filename):
                full = os.path.join(root, filename)
                entries.append(os.path.relpath(full, folder).replace("\\", "/"))
    for relative in sorted(entries):
        digest.update(relative.encode("utf-8") + b"\0")
        digest.update(fingerprint_file(os.path.join(folder, relative)).encode("ascii") + b"\n")
    return digest.hexdigest()


def code_files(folder):
    """The files a reviewer should read, in the order they should read them."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.startswith("."))
        for filename in sorted(files):
            lowered = filename.lower()
            if lowered.endswith(_CODE_EXTENSIONS) or lowered in _ALWAYS_HASHED \
                    or lowered.endswith((".md", ".txt", ".json")):
                found.append(os.path.relpath(os.path.join(root, filename), folder))
    order = {"manifest.json": 0, "plugin.py": 1, "readme.md": 2}
    return sorted(found, key=lambda p: (order.get(os.path.basename(p).lower(), 5), p))


# ================================================================
# THE STORE
# ================================================================
class Store:
    """Approvals and switches, saved atomically in config/trust.json."""

    def __init__(self, path=STORE_FILE):
        self.path = path
        self.data = {"version": 2, "plugins": {}, "tools": {}, "macros": {},
                     "disabled": [], "disabled_plugins": [], "seeded": False}
        self.load()

    # ---- persistence ----------------------------------------------------
    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                for key, value in loaded.items():
                    self.data[key] = value
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[Trust] {self.path} could not be read ({e}) -- starting empty")
        return self

    def save(self):
        with _lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            temporary = self.path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, indent=2, sort_keys=True)
            os.replace(temporary, self.path)

    @property
    def exists(self) -> bool:
        return os.path.isfile(self.path)

    @property
    def seeded(self) -> bool:
        return bool(self.data.get("seeded"))

    def mark_seeded(self):
        self.data["seeded"] = True

    # ---- generic approval by fingerprint ---------------------------------
    def _bucket(self, kind):
        return self.data.setdefault(kind, {})

    def state(self, kind, key, fingerprint) -> str:
        """'trusted', 'changed' (approved once, different now) or 'new'."""
        record = self._bucket(kind).get(key)
        if not record:
            return "new"
        return "trusted" if record.get("hash") == fingerprint else "changed"

    def approve(self, kind, key, fingerprint, note=""):
        self._bucket(kind)[key] = {"hash": fingerprint,
                                   "approved": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                   "note": note}

    def revoke(self, kind, key):
        self._bucket(kind).pop(key, None)

    def approved_hash(self, kind, key):
        record = self._bucket(kind).get(key)
        return record.get("hash") if record else None

    # ---- switches --------------------------------------------------------
    def is_disabled(self, name) -> bool:
        return name in self.data.setdefault("disabled", [])

    def set_disabled(self, name, disabled: bool):
        names = [n for n in self.data.setdefault("disabled", []) if n != name]
        if disabled:
            names.append(name)
        self.data["disabled"] = sorted(names)

    def plugin_disabled(self, plugin_id) -> bool:
        return plugin_id in self.data.setdefault("disabled_plugins", [])

    def set_plugin_disabled(self, plugin_id, disabled: bool):
        ids = [p for p in self.data.setdefault("disabled_plugins", []) if p != plugin_id]
        if disabled:
            ids.append(plugin_id)
        self.data["disabled_plugins"] = sorted(ids)


def legacy_state(tools_dir):
    """What the old tools/registry.json approved and switched off, if it exists."""
    path = os.path.join(tools_dir, "registry.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return {"trusted": set(data.get("trusted", [])),
                "disabled": set(data.get("disabled", []))}
    except Exception:
        return {"trusted": set(), "disabled": set()}
