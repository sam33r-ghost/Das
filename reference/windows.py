"""
================================================================
WINDOWS - asking the operating system instead of looking at it
================================================================
Everything in here replaces something that used to be done by driving a user
interface. That is the whole point, and it is worth being explicit about why,
because the UI route always looks easier at the start.

Opening an app used to mean: press Start, type a name, wait for a search index
to guess, press enter, hope. Four fragile steps, roughly two seconds, and a
different result depending on what Windows Search felt like ranking first that
day. Windows already knows every installed application and has a launch
identifier for each one. There are 387 of them on this machine. Launching by
that identifier is exact, it cannot pick the wrong app, and it costs 20
milliseconds.

Controlling playback used to mean pressing the media keys and hoping the right
window had focus. Windows has SMTC -- the same contract behind the volume-key
overlay -- which every player implements: Spotify, Apple Music, browsers, VLC.
It reports what is actually playing and controls the session that is actually
playing it, in 40 milliseconds, whatever has focus.

Changing a setting used to mean navigating the Settings app by clicking. Every
page has a URI.

THE PATTERN, FOR WHEN YOU ADD THE NEXT ONE

Ask whether Windows publishes an interface for this. It usually does, and it
is usually a protocol handler, a shell namespace, a WinRT class or a
PowerShell cmdlet. Reach for the accessibility tree only when the answer is
genuinely no, and for OCR only when the answer is no twice.
"""
import os
import json
import time
import asyncio
import subprocess
import threading

import controls

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(PROJECT_DIR, "cache")
APPS_CACHE = os.path.join(CACHE_DIR, "apps.json")
os.makedirs(CACHE_DIR, exist_ok=True)

# Enumerating the apps folder costs about 1.3 seconds through COM, which is far
# too slow to do on demand. It changes only when software is installed, so it
# is cached on disk and refreshed in the background.
APPS_CACHE_HOURS = float(getattr(controls, "APPS_CACHE_HOURS", 24))

_apps_lock = threading.RLock()
_apps = None
_refreshing = False


# ================================================================
# THE APP CATALOGUE
# ================================================================
def _enumerate_apps():
    """Every launchable application, as (name, launch id), straight from the shell."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        shell = win32com.client.Dispatch("Shell.Application")
        folder = shell.NameSpace("shell:AppsFolder")
        found = []
        for item in folder.Items():
            try:
                name = (item.Name or "").strip()
                path = (item.Path or "").strip()
            except Exception:
                continue
            if name and path:
                found.append({"name": name, "id": path})
        return found
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _read_cache():
    try:
        with open(APPS_CACHE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if time.time() - data.get("built_at", 0) > APPS_CACHE_HOURS * 3600:
            return None
        return data.get("apps") or None
    except (FileNotFoundError, ValueError, OSError):
        return None


def _write_cache(apps):
    try:
        with open(APPS_CACHE, "w", encoding="utf-8") as handle:
            json.dump({"built_at": time.time(), "apps": apps}, handle)
    except OSError as e:
        print(f"[Windows] could not cache the app list: {e}")


def refresh_apps(background: bool = False):
    """Rebuilds the catalogue. Safe to call often; only one rebuild runs at a time."""
    global _apps, _refreshing

    def work():
        global _apps, _refreshing
        try:
            found = _enumerate_apps()
            with _apps_lock:
                _apps = found
            _write_cache(found)
        except Exception as e:
            print(f"[Windows] could not list installed apps: {e}")
        finally:
            with _apps_lock:
                _refreshing = False

    with _apps_lock:
        if _refreshing:
            return
        _refreshing = True

    if background:
        threading.Thread(target=work, daemon=True, name="app-catalogue").start()
    else:
        work()


def apps():
    """The catalogue, from memory, then disk, then the shell."""
    global _apps
    with _apps_lock:
        if _apps is not None:
            return _apps

    cached = _read_cache()
    if cached:
        with _apps_lock:
            _apps = cached
        # Rebuild quietly in case something was installed since.
        refresh_apps(background=True)
        return cached

    refresh_apps(background=False)
    with _apps_lock:
        return _apps or []


# Two entries can carry the same name -- Spotify is both an installed program
# and a browser shortcut to its web player. The real application is the one
# people mean, so a launch id that is a file path outranks a browser extension.
def _quality(entry) -> int:
    identifier = entry["id"]
    if "_crx_" in identifier or identifier.startswith(("Brave.", "Chrome.", "MSEdge")):
        return 0                      # a web app pretending to be an app
    if identifier.lower().endswith(".exe") or "\\" in identifier:
        return 2                      # a real installed program
    return 1                          # a Store app, which is also real


def find_app(name: str):
    """
    The best matching application, or None.

    Exact name first, then 'starts with', then 'contains'. Within a tier the
    higher quality entry wins, and then the shorter name -- 'Spotify' should
    beat 'Spotify Web Helper' when you asked for Spotify.
    """
    wanted = (name or "").strip().lower()
    if not wanted:
        return None

    tiers = ([], [], [])
    for entry in apps():
        label = entry["name"].strip().lower()
        if label == wanted:
            tiers[0].append(entry)
        elif label.startswith(wanted):
            tiers[1].append(entry)
        elif wanted in label:
            tiers[2].append(entry)

    for tier in tiers:
        if tier:
            tier.sort(key=lambda e: (-_quality(e), len(e["name"])))
            return tier[0]
    return None


def launch(entry) -> str:
    """Starts an application by its shell identifier."""
    identifier = entry["id"]
    try:
        # explorer is what resolves an AppsFolder identifier, and it returns
        # immediately rather than waiting for the app to finish starting.
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + identifier])
        return f"Opened {entry['name']}."
    except Exception as e:
        return f"Could not open {entry['name']}: {e}"


# ================================================================
# MEDIA - the session that is really playing
# ================================================================
def _run(coroutine):
    """Runs one WinRT coroutine from ordinary synchronous code."""
    try:
        return asyncio.run(coroutine)
    except RuntimeError:
        # Already inside a loop (rare here): give the coroutine its own.
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coroutine)
        finally:
            loop.close()


_STATUS = {0: "closed", 1: "opened", 2: "changing", 3: "stopped",
           4: "playing", 5: "paused"}


async def _current_session():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager)
    manager = await Manager.request_async()
    return manager.get_current_session()


async def _describe_sessions():
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager)

    manager = await Manager.request_async()
    described = []
    for session in manager.get_sessions():
        entry = {"app": session.source_app_user_model_id,
                 "title": "", "artist": "", "album": "", "status": "unknown"}

        # Status and metadata are fetched separately on purpose. Plenty of
        # things that play have no title -- a bare .wav, a video call, a game --
        # and asking for their metadata raises. Sharing one try/except meant
        # that a missing title threw away the playback status too, so a player
        # that was demonstrably playing reported 'unknown'.
        try:
            status = session.get_playback_info().playback_status
            entry["status"] = _STATUS.get(int(status), str(status))
        except Exception:
            pass

        try:
            properties = await session.try_get_media_properties_async()
            entry["title"] = properties.title or ""
            entry["artist"] = properties.artist or ""
            entry["album"] = properties.album_title or ""
        except Exception:
            pass

        described.append(entry)
    return described


async def _command(action):
    session = await _current_session()
    if session is None:
        return False
    actions = {
        "play_pause": session.try_toggle_play_pause_async,
        "play": session.try_play_async,
        "pause": session.try_pause_async,
        "next": session.try_skip_next_async,
        "previous": session.try_skip_previous_async,
        "stop": session.try_stop_async,
    }
    call = actions.get(action)
    if call is None:
        return False
    return bool(await call())


def media(action: str) -> bool:
    """
    Sends a transport command to whatever is actually playing.

    Returns False when there is no media session at all, which is the caller's
    signal to fall back to pressing the media key -- some players never
    register with the system and only respond to the keyboard.
    """
    try:
        return bool(_run(_command(action)))
    except Exception as e:
        print(f"[Windows] media '{action}' failed: {e}")
        return False


def playing():
    """Every media session Windows knows about, most relevant first."""
    try:
        return _run(_describe_sessions())
    except Exception as e:
        print(f"[Windows] could not read media sessions: {e}")
        return []


# ================================================================
# SETTINGS - every page has an address
# ================================================================
SETTINGS_PAGES = {
    "wifi": "network-wifi", "wi-fi": "network-wifi", "network": "network-status",
    "ethernet": "network-ethernet", "vpn": "network-vpn", "proxy": "network-proxy",
    "hotspot": "network-mobilehotspot", "airplane mode": "network-airplanemode",
    "bluetooth": "bluetooth", "devices": "connecteddevices",
    "printers": "printers", "mouse": "mousetouchpad", "touchpad": "devices-touchpad",
    "keyboard": "keyboard", "pen": "pen",
    "display": "display", "night light": "nightlight", "graphics": "display-advancedgraphics",
    "sound": "sound", "volume": "apps-volume", "audio devices": "sound-devices",
    "notifications": "notifications", "focus": "quiethours",
    "power": "powersleep", "battery": "batterysaver", "sleep": "powersleep",
    "storage": "storagesense", "apps": "appsfeatures",
    "default apps": "defaultapps", "startup apps": "startupapps",
    "personalisation": "personalization", "personalization": "personalization",
    "background": "personalization-background", "themes": "themes",
    "lock screen": "lockscreen", "taskbar": "taskbar", "start": "personalization-start",
    "accounts": "yourinfo", "sign in": "signinoptions",
    "windows update": "windowsupdate", "update": "windowsupdate",
    "privacy": "privacy", "microphone": "privacy-microphone",
    "camera": "privacy-webcam", "location": "privacy-location",
    "security": "windowsdefender", "defender": "windowsdefender",
    "date and time": "dateandtime", "time": "dateandtime",
    "language": "regionlanguage", "region": "regionformatting",
    "accessibility": "easeofaccess", "about": "about",
    "developer": "developers", "recovery": "recovery",
}


def open_setting(page: str) -> str:
    """Opens a Settings page directly by its ms-settings address."""
    wanted = (page or "").strip().lower()
    target = SETTINGS_PAGES.get(wanted)

    if target is None:
        for label, uri in SETTINGS_PAGES.items():
            if wanted and wanted in label:
                target, wanted = uri, label
                break

    if target is None:
        known = ", ".join(sorted(set(SETTINGS_PAGES))[:16])
        return (f"There is no known Settings page called '{page}'. "
                f"Try one of: {known}...")

    try:
        os.startfile(f"ms-settings:{target}")
        return f"Opened Windows Settings at {wanted}."
    except Exception as e:
        return f"Could not open the {wanted} settings: {e}"


# ================================================================
# TOOLS
# ================================================================
def open_app(name: str) -> str:
    """Opens an installed application by name, exactly, without searching for it.
    Works for normal programs and Microsoft Store apps alike, because it uses the
    launch identifier Windows itself keeps for every installed app. Prefer this over
    any other way of opening something -- it cannot open the wrong app, and it does
    not depend on the Start menu or a search index."""
    entry = find_app(name)
    if entry is None:
        close = [a["name"] for a in apps()
                 if (name or "").strip().lower()[:4] in a["name"].lower()][:5]
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        return f"No installed app called '{name}'.{hint}"
    return launch(entry)


def list_installed_apps(contains: str = "") -> str:
    """Lists installed applications, optionally only those whose name contains
    something. Use this to find out what is actually available before trying to open
    it, or to answer questions about what is installed."""
    needle = (contains or "").strip().lower()
    found = [a["name"] for a in apps() if not needle or needle in a["name"].lower()]
    found = sorted(set(found))
    if not found:
        return f"No installed app matches '{contains}'."
    shown = found[:60]
    header = (f"{len(found)} installed app(s) matching '{contains}'"
              if needle else f"{len(found)} installed apps")
    tail = "" if len(found) <= 60 else f"\n... and {len(found) - 60} more"
    return header + ":\n- " + "\n- ".join(shown) + tail


def now_playing() -> str:
    """Reports what is playing right now, from Windows itself rather than by looking
    at any window. Works for any player -- Spotify, Apple Music, a browser tab, VLC --
    and says which app it is coming from and whether it is playing or paused."""
    sessions = playing()
    if not sessions:
        return "Nothing is playing."

    lines = []
    for session in sessions:
        who = session["app"].split("!")[0].split(".")[-1] or session["app"]
        if session["title"]:
            track = session["title"]
            if session["artist"]:
                track += f" by {session['artist']}"
        else:
            track = "(nothing loaded)"
        lines.append(f"{track} -- {session['status']}, in {who}")
    return "\n".join(lines)


def open_windows_setting(page: str) -> str:
    """Opens a specific page of Windows Settings straight away -- wifi, bluetooth,
    display, sound, battery, notifications, windows update, privacy and so on. Use
    this instead of opening Settings and clicking through it."""
    return open_setting(page)


def refresh_app_list() -> str:
    """Rebuilds the list of installed applications. Use after installing something new
    if the assistant says it cannot find it."""
    refresh_apps(background=False)
    return f"Found {len(apps())} installed applications."
