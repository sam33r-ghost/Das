"""
================================================================
COMMUNITY - plugins other people made, and sharing your own
================================================================
The catalogue is a JSON file in a GitHub repository, in the shape Obsidian made
familiar: one entry per plugin, pointing at the repository (and folder) where
its code lives. Publishing a plugin is a pull request that adds an entry.
Installing one is downloading that folder as a zip, checking it, and copying it
into plugins/ -- where, like everything else, it does not run until you have
read it and approved it.

    COMMUNITY_INDEX_URL   the live catalogue, fetched and cached for an hour
    community/index.json  the catalogue that ships with the app, used when the
                          live one cannot be reached, so the page is never empty

WHAT AN ENTRY LOOKS LIKE

    {"id": "pomodoro", "name": "Pomodoro", "author": "someone",
     "description": "Focus timers you can start by voice.",
     "repo": "someone/das-pomodoro", "path": "", "branch": "main",
     "version": "1.2.0", "minAppVersion": "0.2.0",
     "tags": ["productivity"], "permissions": ["notifications"],
     "homepage": "https://github.com/someone/das-pomodoro",
     "sha256": "<optional: hash of the zip, checked when present>"}

A zip is untrusted input, so extraction refuses anything that would land
outside the folder it is extracted into (absolute paths, "..", drive letters),
and anything implausibly large.
"""
import os
import io
import re
import json
import time
import shutil
import zipfile
import hashlib
import tempfile

import requests

import controls
import prefs

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLED_INDEX = os.path.join(PROJECT_DIR, "community", "index.json")
CACHE_DIR = os.path.join(PROJECT_DIR, "cache", "community")
CACHE_INDEX = os.path.join(CACHE_DIR, "index.json")
EXPORT_DIR = os.path.join(PROJECT_DIR, "cache", "exports")
CACHE_SECONDS = 3600

MAX_ZIP_BYTES = 25 * 1024 * 1024
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_FILES = 2000


def index_url() -> str:
    return (prefs.get("community.index_url") or
            getattr(controls, "COMMUNITY_INDEX_URL", "") or "").strip()


def _version(text):
    parts = re.findall(r"\d+", str(text or "0"))
    return tuple(int(p) for p in (parts + ["0", "0", "0"])[:3])


# ================================================================
# THE CATALOGUE
# ================================================================
def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return None


def _entries(data):
    if isinstance(data, dict):
        data = data.get("plugins", [])
    return [e for e in (data or []) if isinstance(e, dict) and e.get("id") and e.get("name")]


def catalog(refresh=False):
    """(entries, where they came from) -- live when possible, bundled when not."""
    url = index_url()
    if url and not refresh:
        try:
            if time.time() - os.path.getmtime(CACHE_INDEX) < CACHE_SECONDS:
                cached = _entries(_read_json(CACHE_INDEX))
                if cached:
                    return _merge(cached), "the community catalogue (updated within the hour)"
        except OSError:
            pass
    if url:
        try:
            import brains  # noqa: F401  (installs the Windows certificate store for requests)
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            live = _entries(response.json())
            if live:
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(CACHE_INDEX, "w", encoding="utf-8") as handle:
                    json.dump({"plugins": live}, handle, indent=1)
                return _merge(live), "the community catalogue on GitHub"
        except Exception as e:
            print(f"[Community] the live catalogue could not be read: {e}")
        cached = _entries(_read_json(CACHE_INDEX))
        if cached:
            return _merge(cached), "the last saved copy of the catalogue (you are offline)"
    return _merge([]), "the catalogue that came with Das (the online one could not be reached)"


def _merge(live):
    """Live entries win; the bundled ones fill in anything the live list lacks."""
    by_id = {e["id"]: dict(e) for e in _entries(_read_json(BUNDLED_INDEX))}
    for entry in live:
        by_id[entry["id"]] = dict(entry)
    return sorted(by_id.values(), key=lambda e: (not e.get("official"), e["name"].lower()))


def status_of(entry) -> str:
    """installed | update | available | incompatible"""
    import pluginapi
    import registry
    if _version(entry.get("minAppVersion")) > _version(pluginapi.API_VERSION):
        return "incompatible"
    info = registry.plugin_info(entry["id"])
    if info is None or info.manifest is None:
        return "available"
    if _version(entry.get("version")) > _version(info.manifest.version):
        return "update"
    return "installed"


def search(entries, text="", tag=""):
    words = [w for w in re.findall(r"[a-z0-9]+", (text or "").lower())]
    out = []
    for entry in entries:
        if tag and tag != "all":
            if tag == "official" and not entry.get("official"):
                continue
            if tag not in ("official",) and tag not in [t.lower() for t in entry.get("tags", [])]:
                continue
        haystack = " ".join([entry.get("name", ""), entry.get("description", ""),
                             entry.get("author", ""), " ".join(entry.get("tags", []))]).lower()
        if all(w in haystack for w in words):
            out.append(entry)
    return out


def tags(entries):
    found = {}
    for entry in entries:
        for tag in entry.get("tags", []):
            if tag.lower() != "official":
                found[tag.lower()] = found.get(tag.lower(), 0) + 1
    return [t for t, _n in sorted(found.items(), key=lambda pair: (-pair[1], pair[0]))]


def suggest_for(goal, entries=None, limit=3):
    """Catalogue entries that sound like they do this, for the 'I can't do that' card."""
    entries = entries if entries is not None else catalog()[0]
    words = [w for w in re.findall(r"[a-z]{4,}", (goal or "").lower())]
    scored = []
    for entry in entries:
        if status_of(entry) != "available":
            continue
        haystack = " ".join([entry.get("name", ""), entry.get("description", ""),
                             " ".join(entry.get("tags", []))]).lower()
        score = sum(1 for w in words if w in haystack)
        if score:
            scored.append((score, entry))
    scored.sort(key=lambda pair: -pair[0])
    return [entry for _score, entry in scored[:limit]]


# ================================================================
# DOWNLOADING AND UNPACKING, SAFELY
# ================================================================
def _download(url, progress=None) -> bytes:
    if not url.lower().startswith("https://"):
        raise ValueError("plugins are only downloaded over https")
    with requests.get(url, stream=True, timeout=(10, 120)) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        if total > MAX_ZIP_BYTES:
            raise ValueError(f"the download is {total // 2**20} MB, over the "
                             f"{MAX_ZIP_BYTES // 2**20} MB limit")
        data = bytearray()
        for chunk in response.iter_content(1 << 16):
            data.extend(chunk)
            if len(data) > MAX_ZIP_BYTES:
                raise ValueError("the download is larger than a plugin should be")
            if progress and total:
                progress(len(data) / total)
        return bytes(data)


def _safe_extract(blob: bytes, destination):
    """Unpacks a zip, refusing anything that would land outside destination."""
    root = os.path.abspath(destination)
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise ValueError(f"the archive has {len(members)} files, more than a plugin needs")
        if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
            raise ValueError("the archive unpacks to more than 100 MB")
        for member in members:
            name = member.filename.replace("\\", "/")
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or \
                    any(part == ".." for part in name.split("/")):
                raise ValueError(f"the archive contains an unsafe path: {member.filename}")
            target = os.path.abspath(os.path.join(root, name))
            if os.path.commonpath([root, target]) != root:
                raise ValueError(f"the archive tries to write outside its folder: {member.filename}")
        archive.extractall(root)


def _find_plugin_folder(root, plugin_id=None, subpath=""):
    """The folder in an unpacked archive that holds the plugin's manifest."""
    import pluginapi
    candidates = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git", "node_modules")]
        if "manifest.json" in files:
            depth = os.path.relpath(folder, root).count(os.sep)
            candidates.append((depth, folder))
    if subpath:
        wanted = subpath.strip("/").replace("/", os.sep)
        candidates = [c for c in candidates if c[1].endswith(wanted)] or candidates
    for _depth, folder in sorted(candidates):
        manifest, _problem = pluginapi.read_manifest(folder)
        if manifest is not None and (plugin_id is None or manifest.id == plugin_id):
            return folder, manifest
    return None, None


def download_url(entry) -> str:
    if entry.get("download"):
        return entry["download"]
    repo = str(entry.get("repo") or "").strip().strip("/")
    if not re.match(r"^[\w.-]+/[\w.-]+$", repo):
        raise ValueError(f"'{entry.get('name')}' has no usable repository in the catalogue")
    branch = entry.get("branch") or "main"
    return f"https://codeload.github.com/{repo}/zip/refs/heads/{branch}"


def install(entry, progress=None):
    """
    Downloads a catalogue entry and installs it, unapproved. Returns (id, message).

    An update replaces the installed folder (which goes to the recycle bin) and,
    because its fingerprint is new, goes back into review like a new install.
    """
    import registry
    work = tempfile.mkdtemp(prefix="das-community-")
    try:
        blob = _download(download_url(entry), progress)
        expected = (entry.get("sha256") or "").lower().strip()
        if expected and hashlib.sha256(blob).hexdigest() != expected:
            return None, ("The download does not match the fingerprint in the catalogue, so "
                          "it was not installed. Someone may have changed it since it was "
                          "listed.")
        _safe_extract(blob, work)
        folder, manifest = _find_plugin_folder(work, entry["id"], entry.get("path", ""))
        if folder is None:
            return None, (f"The download does not contain a plugin with the id "
                          f"'{entry['id']}', so nothing was installed.")
        return _place(folder, manifest, source={"from": "community",
                                                 "repo": entry.get("repo", ""),
                                                 "version": manifest.version})
    except Exception as e:
        return None, f"Could not install {entry.get('name')}: {e}"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def install_from_path(path):
    """Installs a plugin folder or a .zip someone sent you. Returns (id, message)."""
    import pluginapi
    path = os.path.abspath(os.path.expanduser(str(path or "")))
    if os.path.isdir(path):
        manifest, problem = pluginapi.read_manifest(path)
        if manifest is None:
            folder, manifest = _find_plugin_folder(path)
            if folder is None:
                return None, f"That folder is not a plugin: {problem}."
            path = folder
        return _place(path, manifest, source={"from": "folder", "path": path})
    if path.lower().endswith(".zip") and os.path.isfile(path):
        work = tempfile.mkdtemp(prefix="das-zip-")
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
            if len(blob) > MAX_ZIP_BYTES:
                return None, "That zip is larger than a plugin should be."
            _safe_extract(blob, work)
            folder, manifest = _find_plugin_folder(work)
            if folder is None:
                return None, "That zip does not contain a plugin (no manifest.json)."
            return _place(folder, manifest, source={"from": "zip", "path": path})
        except Exception as e:
            return None, f"Could not install from {os.path.basename(path)}: {e}"
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return None, "Choose a plugin folder or a .zip file."


def _place(folder, manifest, source):
    import registry
    destination = os.path.join(registry.PLUGINS_DIR, manifest.id)
    if os.path.exists(destination):
        registry.remove_plugin(manifest.id)
        if os.path.exists(destination):
            return None, (f"'{manifest.name}' is already installed and could not be "
                          f"replaced. Remove it first.")
    shutil.copytree(folder, destination,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".git", "data.json"))
    with open(os.path.join(destination, ".installed.json"), "w", encoding="utf-8") as handle:
        json.dump(dict(source, installed=time.strftime("%Y-%m-%d %H:%M")), handle, indent=1)
    registry.add_plugin_folder(destination)
    return manifest.id, (f"Installed {manifest.name} {manifest.version}. Review it in Skills "
                         f"-- it will not run until you approve it.")


# ================================================================
# SHARING YOUR OWN
# ================================================================
def index_entry(plugin_id):
    """The catalogue entry to submit for one of your plugins."""
    import registry
    info = registry.plugin_info(plugin_id)
    if info is None or info.manifest is None:
        return None
    manifest = info.manifest.as_dict()
    return {"id": manifest["id"], "name": manifest["name"],
            "author": manifest.get("author", ""), "description": manifest["description"],
            "repo": "<your-github-name>/<repository>", "path": "", "branch": "main",
            "version": manifest["version"], "minAppVersion": manifest.get("minAppVersion"),
            "tags": [t for t in info.manifest.raw.get("tags", []) if t != "official"],
            "permissions": manifest.get("permissions", [])}


def _zip_folder(folder, target):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        base = os.path.basename(folder.rstrip("\\/"))
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
            for filename in files:
                if filename.endswith(".pyc") or filename in ("data.json", ".installed.json"):
                    continue
                full = os.path.join(root, filename)
                archive.write(full, os.path.join(base, os.path.relpath(full, folder)))
    return target


def export_plugin(plugin_id, destination=None):
    """Zips a plugin for sharing. Returns (zip path, catalogue entry) or (None, reason)."""
    import registry
    folder = registry.plugin_folder(plugin_id)
    if not folder or not os.path.isdir(folder):
        return None, f"There is no plugin called '{plugin_id}'."
    os.makedirs(destination or EXPORT_DIR, exist_ok=True)
    target = os.path.join(destination or EXPORT_DIR, f"{plugin_id}.zip")
    _zip_folder(folder, target)
    return target, index_entry(plugin_id)


_FLOW_LOADER = '''"""
{name} -- a skill made of steps, shared from Das.

The steps are in {flow_file}, beside this file. Open them in Das's step
editor to read every one before you approve this plugin.
"""


def register(app):
    app.add_flow("{flow_file}")
'''


def export_skill(skill_name, destination=None, author=""):
    """
    Packages one of your step skills as a plugin anyone can install.

    The steps travel as they are -- the same JSON the step editor shows -- with
    a three-line loader and a manifest, so the person installing it reviews
    exactly the steps you wrote.
    """
    import macros
    import pluginapi
    path = macros.path_for(skill_name)
    if not os.path.isfile(path):
        return None, f"There is no skill called '{skill_name}'."
    flow = macros.load(path)
    slug = macros.slug(flow.get("name") or skill_name)
    plugin_id = f"skill-{slug.replace('_', '-')}"[:38].rstrip("-")
    work = tempfile.mkdtemp(prefix="das-export-")
    folder = os.path.join(work, plugin_id)
    os.makedirs(folder)
    flow_file = f"{slug}.flow.json"
    clean = {k: v for k, v in flow.items() if k not in ("made_by",)}
    for step in clean.get("steps", []):
        step.pop("picture", None)           # your screenshots stay on your PC
    with open(os.path.join(folder, flow_file), "w", encoding="utf-8") as handle:
        json.dump(clean, handle, indent=2)
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as handle:
        handle.write(_FLOW_LOADER.format(name=flow.get("name", slug), flow_file=flow_file))
    import toolsmith
    manifest = {"id": plugin_id, "name": slug.replace("_", " ").capitalize(),
                "version": "1.0.0", "minAppVersion": pluginapi.API_VERSION,
                "description": str(flow.get("description") or "")[:300] or f"The {slug} skill.",
                "author": author or prefs.get("ui.user_name") or "",
                "permissions": toolsmith.permissions_for(clean), "entry": "plugin.py",
                "tags": ["skill"]}
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    with open(os.path.join(folder, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(f"# {manifest['name']}\n\n{manifest['description']}\n\n"
                     f"A skill made of {len(clean.get('steps', []))} steps, shared from Das.\n")
    os.makedirs(destination or EXPORT_DIR, exist_ok=True)
    target = os.path.join(destination or EXPORT_DIR, f"{plugin_id}.zip")
    _zip_folder(folder, target)
    shutil.rmtree(work, ignore_errors=True)
    entry = dict(manifest, repo="<your-github-name>/<repository>", path="", branch="main")
    entry.pop("entry", None)
    return target, entry


_SCAFFOLD = '''"""
{name}

{description}

Start here: write ordinary functions with a docstring, and register them below.
Read docs/PLUGIN_GUIDELINES.md for what makes a plugin good to use.
"""
_app = None


def hello(name: str = "there") -> str:
    """Says hello. Replace this with what your plugin does -- the first line of the
    docstring is how the assistant decides when to call it."""
    return _app.ok(f"Hello, {{name}}!")


def register(app):
    global _app
    _app = app
    app.add_function(hello)
'''


def scaffold(name, description="", author=""):
    """Creates a new plugin folder to start from. Returns (plugin id, folder, message)."""
    import pluginapi
    import registry
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:30] or "my-plugin"
    if not slug[0].isalpha():
        slug = "p-" + slug
    plugin_id, counter = slug, 2
    while os.path.exists(os.path.join(registry.PLUGINS_DIR, plugin_id)):
        plugin_id = f"{slug[:28]}-{counter}"
        counter += 1
    folder = os.path.join(registry.PLUGINS_DIR, plugin_id)
    os.makedirs(folder)
    title = (name or plugin_id).strip() or plugin_id
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump({"id": plugin_id, "name": title, "version": "0.1.0",
                   "minAppVersion": pluginapi.API_VERSION,
                   "description": description or f"{title}, a Das plugin.",
                   "author": author or prefs.get("ui.user_name") or "",
                   "permissions": [], "entry": "plugin.py", "tags": []}, handle, indent=2)
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as handle:
        handle.write(_SCAFFOLD.format(name=title, description=description or "What it does."))
    with open(os.path.join(folder, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(f"# {title}\n\n{description or 'Describe what your plugin does.'}\n")
    # You are writing this one, so your own edits should not need re-approving.
    registry.set_developing(plugin_id, True)
    info = registry.add_plugin_folder(folder)
    registry.approve_plugin(plugin_id, info.fingerprint)
    return plugin_id, folder, (f"Created {title} in plugins/{plugin_id}. It is marked as yours, "
                               f"so changes you make to it load without re-approval.")
