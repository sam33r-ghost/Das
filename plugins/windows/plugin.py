"""
================================================================
WINDOWS - asking the operating system instead of looking at it
================================================================
Everything here replaces something that used to be done by driving a user
interface, and it is worth being explicit about why, because the UI route
always looks easier at the start.

Opening an app used to mean: press Start, type a name, wait for a search index
to guess, press Enter, hope. Four fragile steps, roughly two seconds, and a
different answer depending on what Windows Search felt like ranking first that
day. Windows already knows every installed application and keeps a launch
identifier for each one -- 387 of them on the machine this was written on.
Launching by that identifier is exact, cannot pick the wrong app, and costs
about twenty milliseconds.

Controlling playback used to mean pressing the media keys and hoping the right
window had focus. Windows publishes SMTC -- the same contract behind the
volume-key overlay -- which every player implements: Spotify, Apple Music,
browsers, VLC. It reports what is actually playing and acts on that exact
session, in about forty milliseconds, whatever has focus.

Changing a setting used to mean navigating the Settings app by clicking. Every
page has an address.

THE PATTERN, FOR WHOEVER ADDS THE NEXT ONE

Ask whether Windows publishes an interface for this. It usually does, and it
is usually a protocol handler, a shell namespace, a WinRT class or a PowerShell
cmdlet. Reach for the accessibility tree only when the answer is genuinely no,
and for OCR only when the answer is no twice.

WHAT IS NOT HERE

Locking, sleeping, shutting down and restarting are deliberately left out.
They belong in their own plugin, so that a capability containing
shutdown_system can be switched off on its own without also losing the ability
to open Settings.
"""
import asyncio
import json
import os
import subprocess
import threading
import time

_app = None
_lock = threading.RLock()
_apps = None
_refreshing = False

CACHE_HOURS = 12


def _cache_path():
    return os.path.join(_app.folder, "apps-cache.json")


# ================================================================
# THE APP CATALOGUE
# ================================================================
def _enumerate_apps():
    """Every launchable application, as (name, launch id), straight from the shell."""
    import pythoncom
    import win32com.client

    # COM must be initialised on the calling thread. The catalogue is often
    # rebuilt on a background thread, and without this the Dispatch below fails
    # in a way that looks like "no apps installed".
    pythoncom.CoInitialize()
    try:
        shell = win32com.client.Dispatch("Shell.Application")
        folder = shell.NameSpace("shell:AppsFolder")
        found = []
        for item in folder.Items():
            try:
                name = (item.Name or "").strip()
                identifier = (item.Path or "").strip()
            except Exception:
                continue
            if name and identifier:
                found.append({"name": name, "id": identifier})
        return found
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _read_cache():
    try:
        with open(_cache_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        if time.time() - data.get("built_at", 0) > CACHE_HOURS * 3600:
            return None
        return data.get("apps") or None
    except (FileNotFoundError, ValueError, OSError):
        return None


def _write_cache(found):
    path = _cache_path()
    # The cache lives inside the plugin's own folder, so it goes when the
    # plugin is uninstalled. The guard is still consulted: a plugin that
    # writes without asking is one the self test fails, and the rule holds
    # even when the path is obviously fine.
    if _app.guard.check(path):
        return
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"built_at": time.time(), "apps": found}, handle)
    except OSError as e:
        _app.log(f"could not cache the app list: {e}")


def refresh_apps(background: bool = False):
    """Rebuilds the catalogue. Safe to call often; only one rebuild runs at a time."""
    global _apps, _refreshing

    def work():
        global _apps, _refreshing
        try:
            found = _enumerate_apps()
            with _lock:
                _apps = found
            _write_cache(found)
        except Exception as e:
            _app.log(f"could not list installed apps: {e}")
        finally:
            with _lock:
                _refreshing = False

    with _lock:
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
    with _lock:
        if _apps is not None:
            return _apps

    cached = _read_cache()
    if cached:
        with _lock:
            _apps = cached
        refresh_apps(background=True)     # something may have been installed since
        return cached

    refresh_apps(background=False)
    with _lock:
        return _apps or []


def _quality(entry) -> int:
    """
    How real an entry is.

    Two entries can carry the same name: Spotify is both an installed program
    and a browser shortcut to its web player. People mean the application, so
    a launch id that is a file path outranks a browser extension.
    """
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
    higher quality entry wins, then the shorter name -- 'Spotify' should beat
    'Spotify Web Helper' when you asked for Spotify.
    """
    wanted = str(name or "").strip().lower()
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


# ================================================================
# MEDIA - the session that is really playing
# ================================================================
def _run(coroutine):
    """
    Runs one WinRT coroutine from ordinary synchronous code.

    Not on a thread that already has an event loop running (Playwright's sync
    API leaves one): there, neither asyncio.run nor a second loop can run it,
    and the old fallback failed quietly, so "what is playing?" answered
    "nothing" while music played. Such a call gets a thread of its own.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    box = {}

    def worker():
        try:
            box["value"] = asyncio.run(coroutine)
        except BaseException as e:      # handed back to the caller below
            box["error"] = e

    thread = threading.Thread(target=worker, daemon=True, name="winrt-call")
    thread.start()
    thread.join(15)
    if "error" in box:
        raise box["error"]
    return box.get("value")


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
        # and asking for their metadata raises. Sharing one try/except meant a
        # missing title threw away the playback status too, so a player that
        # was demonstrably playing reported 'unknown'.
        try:
            entry["status"] = _STATUS.get(
                int(session.get_playback_info().playback_status), "unknown")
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
    return bool(await call()) if call else False


def media(action: str) -> bool:
    """
    Sends a transport command to whatever is actually playing.

    Returns False when there is no media session at all, which is the caller's
    signal to fall back to the media key -- a few players never register with
    the system and answer only the keyboard.
    """
    try:
        return bool(_run(_command(action)))
    except Exception as e:
        _app.log(f"media '{action}' failed: {e}")
        return False


def sessions():
    """Every media session Windows knows about."""
    try:
        return _run(_describe_sessions())
    except Exception as e:
        _app.log(f"could not read media sessions: {e}")
        return []


# ================================================================
# KEYBOARD FALLBACK
# ================================================================
_MEDIA_KEYS = {"play_pause": "playpause", "next": "nexttrack",
               "previous": "prevtrack", "stop": "stop"}


def _tap(key, times=1):
    """
    Presses a media key, without pyautogui's courtesy pause.

    pyautogui sleeps PAUSE (0.1s) after every call, so five volume steps spent
    half a second asleep. That pause exists to let ordinary applications keep
    up with synthetic input; system volume is handled by the shell and needs no
    such help.
    """
    import pyautogui
    previous = getattr(pyautogui, "PAUSE", 0.1)
    try:
        pyautogui.PAUSE = 0
        for _ in range(max(1, int(times))):
            pyautogui.press(key)
    finally:
        pyautogui.PAUSE = previous


def _transport(action, said):
    """
    Session first, keyboard second.

    The media keys are a broadcast: they reach whichever player Windows last
    decided was in charge, which is not always the one you meant and is
    affected by focus. The session API names the player and acts on that exact
    session. The keypress stays as the fallback because some players never
    register a session.
    """
    if media(action):
        return said
    key = _MEDIA_KEYS.get(action)
    if key is None:
        return f"There is nothing playing, and no way to {action}."
    try:
        _tap(key)
        return f"{said} (by media key -- no app reported a media session)"
    except Exception as e:
        return f"Could not {action}: {e}"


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
    "display": "display", "night light": "nightlight",
    "graphics": "display-advancedgraphics",
    "sound": "sound", "volume": "apps-volume", "audio devices": "sound-devices",
    "notifications": "notifications", "focus": "quiethours",
    "power": "powersleep", "battery": "batterysaver", "sleep": "powersleep",
    "storage": "storagesense", "apps": "appsfeatures",
    "default apps": "defaultapps", "startup apps": "startupapps",
    "personalisation": "personalization", "personalization": "personalization",
    "background": "personalization-background", "themes": "themes",
    "lock screen": "lockscreen", "taskbar": "taskbar",
    "start": "personalization-start",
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


def _resolve_setting(page):
    """The ms-settings address for a page name, or (None, suggestions)."""
    wanted = str(page or "").strip().lower()
    if not wanted:
        return None, sorted(set(SETTINGS_PAGES))[:16]

    if wanted in SETTINGS_PAGES:
        return SETTINGS_PAGES[wanted], wanted

    # Longest label first, so "lock screen" is not swallowed by "screen"
    # matching something shorter and less specific.
    for label in sorted(SETTINGS_PAGES, key=len, reverse=True):
        if wanted in label or label in wanted:
            return SETTINGS_PAGES[label], label
    return None, sorted(set(SETTINGS_PAGES))[:16]


# ================================================================
# THE TOOLS
# ================================================================
def open_app(name: str) -> str:
    """Opens an installed application by name, exactly, without searching for it.
    Works for normal programs and Microsoft Store apps alike, because it uses the
    launch identifier Windows itself keeps for every installed app. Prefer this
    over any other way of opening something -- it cannot open the wrong app and
    does not depend on the Start menu or a search index."""
    entry = find_app(name)
    if entry is None:
        stem = str(name or "").strip().lower()[:4]
        close = [a["name"] for a in apps() if stem and stem in a["name"].lower()][:5]
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        # "Open purple rain" is a song, not an app. Said here, where the brain
        # reads it, the next move is the right skill rather than the browser.
        where = ("" if close else
                 f" If '{name}' is a song, album or artist, play_music plays it; a video, "
                 f"website or page about it, open_search_result opens it.")
        return _app.fail(f"There is no installed app called '{name}'.{hint}{where}")

    try:
        # explorer is what resolves an AppsFolder identifier, and it returns
        # immediately rather than waiting for the app to finish starting.
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + entry["id"]],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"Opened {entry['name']}."
    except Exception as e:
        return f"Could not open {entry['name']}: {e}"


def list_installed_apps(contains: str = "") -> str:
    """Lists installed applications, optionally only those whose name contains
    something. Use this to find out what is actually available before trying to
    open it, or to answer questions about what is installed."""
    needle = str(contains or "").strip().lower()
    found = sorted({a["name"] for a in apps()
                    if not needle or needle in a["name"].lower()})
    if not found:
        return (f"No installed app matches '{contains}'." if needle
                else "The list of installed applications is empty, which usually "
                     "means the catalogue could not be read.")

    header = (f"{len(found)} installed app(s) matching '{contains}'" if needle
              else f"{len(found)} installed apps")
    shown = found[:60]
    tail = "" if len(found) <= 60 else f"\n... and {len(found) - 60} more"
    return header + ":\n- " + "\n- ".join(shown) + tail


def refresh_app_list() -> str:
    """Rebuilds the list of installed applications. Use this after installing
    something new if the assistant says it cannot find it."""
    refresh_apps(background=False)
    return f"Found {len(apps())} installed applications."


def now_playing() -> str:
    """Reports what is playing right now, from Windows itself rather than by
    looking at any window. Works for any player -- Spotify, Apple Music, a
    browser tab, VLC -- and says which app it is coming from and whether it is
    playing or paused."""
    found = sessions()
    if not found:
        return "Nothing is playing."

    lines = []
    for session in found:
        who = session["app"].split("!")[0].split(".")[-1] or session["app"]
        if session["title"]:
            track = session["title"]
            if session["artist"]:
                track += f" by {session['artist']}"
        else:
            track = "(nothing loaded)"
        lines.append(f"{track} -- {session['status']}, in {who}")
    return "\n".join(lines)


def media_play_pause() -> str:
    """Plays or pauses whatever is currently playing, whichever app it is in."""
    return _transport("play_pause", "Toggled play/pause.")


def media_next_track() -> str:
    """Skips to the next track."""
    return _transport("next", "Skipped to the next track.")


def media_previous_track() -> str:
    """Goes back to the previous track."""
    return _transport("previous", "Went back to the previous track.")


def volume_up(steps: int = 5) -> str:
    """Raises the system volume."""
    try:
        _tap("volumeup", steps)
        return "Volume increased."
    except Exception as e:
        return f"Could not change the volume: {e}"


def volume_down(steps: int = 5) -> str:
    """Lowers the system volume."""
    try:
        _tap("volumedown", steps)
        return "Volume decreased."
    except Exception as e:
        return f"Could not change the volume: {e}"


def toggle_mute() -> str:
    """Mutes or unmutes the system audio."""
    try:
        _tap("volumemute")
        return "Toggled mute."
    except Exception as e:
        return f"Could not toggle mute: {e}"


def open_windows_setting(page: str) -> str:
    """Opens a specific page of Windows Settings straight away -- wifi, bluetooth,
    display, sound, battery, notifications, windows update, privacy and so on.
    Use this instead of opening Settings and clicking through it."""
    target, label = _resolve_setting(page)
    if target is None:
        return (f"There is no known Settings page called '{page}'. "
                f"Try one of: {', '.join(label)}...")
    try:
        os.startfile(f"ms-settings:{target}")
        return f"Opened Windows Settings at {label}."
    except Exception as e:
        return f"Could not open the {label} settings: {e}"


# ================================================================
# ================================================================
# OPENING ANYTHING, CLOSING APPS, AND THE STATE OF THE MACHINE
# ================================================================
# Recordings of "click Start, type a name, press Enter" are rewritten into one
# smart_open step (macros.condense), so that name has to exist.
_PROTECTED_PROCESSES = {"system", "system idle process", "csrss.exe", "wininit.exe",
                        "winlogon.exe", "services.exe", "lsass.exe", "smss.exe",
                        "explorer.exe", "dwm.exe", "svchost.exe", "registry",
                        "python.exe", "pythonw.exe"}


def smart_open(target: str) -> str:
    """Opens whatever it is given: a web address in the browser, a file or folder in
    its usual program, or an installed app by name. Use this when it is not clear
    whether the user means an app, a file or a website."""
    import webbrowser
    target = str(target or "").strip().strip('"')
    if not target:
        return _app.fail("There was nothing to open.")
    if target.lower().startswith(("http://", "https://", "www.")):
        webbrowser.open(target if "://" in target else "https://" + target)
        return _app.ok(f"Opened {target} in the browser.")
    expanded = os.path.expandvars(os.path.expanduser(target))
    if os.path.exists(expanded):
        refusal = _app.guard.check_read(expanded)
        if refusal:
            return _app.fail(refusal)
        try:
            os.startfile(expanded)
            return _app.ok(f"Opened {expanded}.")
        except Exception as e:
            return _app.fail(f"Could not open {expanded}: {e}")
    opened = open_app(target)
    if str(opened).startswith("Opened"):
        return _app.ok(opened)
    if target.lower().startswith("ms-settings:"):
        os.startfile(target)
        return _app.ok(f"Opened {target}.")
    return _app.fail(str(opened))


def close_app(app_name: str) -> str:
    """Closes an application by name, politely first -- it can still ask to save your
    work -- and reports whether it actually closed."""
    try:
        import psutil
    except ImportError:
        return _app.fail("psutil is not installed, so running apps cannot be listed.")
    wanted = str(app_name or "").strip().lower()
    if not wanted:
        return _app.fail("Which app should I close?")
    variants = {wanted, wanted.replace(" ", ""), wanted + ".exe",
                wanted.replace(" ", "") + ".exe"}
    entry = find_app(app_name)
    if entry and entry.get("name"):
        variants.add(entry["name"].lower().replace(" ", "") + ".exe")
    matches = []
    for process in psutil.process_iter(["name", "pid"]):
        name = (process.info.get("name") or "").lower()
        if not name or name in _PROTECTED_PROCESSES:
            continue
        if name in variants or any(v and v in name for v in variants if len(v) > 3):
            matches.append(process)
    if not matches:
        return _app.fail(f"Nothing called '{app_name}' is running.")
    names = sorted({p.info["name"] for p in matches})
    for name in names:
        # taskkill without /F asks the app's windows to close, which is what
        # pressing the X does -- unsaved work gets its chance to be saved.
        subprocess.run(["taskkill", "/IM", name], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(2.0)
    still = [p for p in matches if p.is_running()]
    if still:
        return _app.fail(f"Asked {', '.join(names)} to close, but it is still open -- it may "
                         f"be asking whether to save something.")
    return _app.ok(f"Closed {', '.join(names)}.")


def get_system_status() -> str:
    """Reports how the PC is doing right now: processor and memory use, battery, and
    free disk space."""
    try:
        import psutil
    except ImportError:
        return _app.fail("psutil is not installed.")
    # interval=None compares against the previous call instead of sleeping, so
    # this answers in milliseconds; register() primes the first reading.
    lines = [f"Processor: {psutil.cpu_percent(interval=None):.0f}% busy",
             f"Memory: {psutil.virtual_memory().percent:.0f}% used of "
             f"{psutil.virtual_memory().total / 2 ** 30:.1f} GB"]
    battery = getattr(psutil, "sensors_battery", lambda: None)()
    if battery is not None:
        lines.append(f"Battery: {battery.percent:.0f}%"
                     + (" and charging" if battery.power_plugged else ""))
    try:
        usage = psutil.disk_usage(os.path.expanduser("~"))
        lines.append(f"Disk: {usage.free / 2 ** 30:.0f} GB free of {usage.total / 2 ** 30:.0f} GB")
    except Exception:
        pass
    return _app.ok("\n".join(lines))


def send_notification(title: str, message: str) -> str:
    """Shows a Windows notification in the corner of the screen, for reminders and
    for telling the user something finished while they were elsewhere."""
    title, message = str(title or "Das")[:64], str(message or "")[:256]
    try:
        from plyer import notification
        notification.notify(title=title, message=message, app_name="Das Assistant",
                            timeout=8)
        return _app.ok(f"Showed a notification: {title}.")
    except Exception:
        pass
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
        "ContentType = WindowsRuntime] > $null; "
        "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
        "$x = $t.GetElementsByTagName('text'); "
        f"$x.Item(0).AppendChild($t.CreateTextNode({json.dumps(title)})) > $null; "
        f"$x.Item(1).AppendChild($t.CreateTextNode({json.dumps(message)})) > $null; "
        "$n = [Windows.UI.Notifications.ToastNotification]::new($t); "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'"
        ").Show($n)")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True,
                       timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return _app.ok(f"Showed a notification: {title}.")
    except Exception as e:
        return _app.fail(f"Could not show a notification: {e}")


def register(app):
    global _app
    _app = app

    for func in (list_installed_apps, now_playing, get_system_status):
        app.add_function(func, read_only=True)
    app.add_function(refresh_app_list)
    for func in (open_app, smart_open, close_app, open_windows_setting):
        app.add_function(func, changes_screen=True)
    for func in (media_play_pause, media_next_track, media_previous_track):
        app.add_function(func, verify_with="now_playing")
    for func in (volume_up, volume_down, toggle_mute, send_notification):
        app.add_function(func)
    try:
        import psutil
        psutil.cpu_percent(interval=None)
    except Exception:
        pass

    # Readers rather than snapshots: what is playing changes constantly, so a
    # cached list would answer the same thing forever. The music plugin polls
    # these while it waits for a track to actually start.
    app.share("read_sessions", sessions)
    app.share("transport", media)

    # These are the most-said sentences in the whole assistant, and the ones
    # where waiting a second for a model to rediscover that "volume up" means
    # volume up is most obviously silly. Settings before apps, or "open
    # bluetooth settings" is read as launching an app called that.
    rules = [
        (r"^(?:volume|sound)\s*(?:up|louder|higher)$", "volume_up", {}),
        (r"^(?:turn\s+it\s+up|louder)$", "volume_up", {}),
        (r"^(?:volume|sound)\s*(?:down|lower|quieter)$", "volume_down", {}),
        (r"^(?:turn\s+it\s+down|quieter)$", "volume_down", {}),
        (r"^(?:mute|unmute|toggle\s+mute)$", "toggle_mute", {}),
        (r"^(?:pause|resume|play)$", "media_play_pause", {}),
        (r"^(?:pause|resume)\s+(?:the\s+)?(?:music|song|track|video)$",
         "media_play_pause", {}),
        (r"^(?:next|skip)(?:\s+(?:song|track))?$", "media_next_track", {}),
        (r"^(?:previous|back|last)\s+(?:song|track)$", "media_previous_track", {}),
        (r"^(?:what(?:'s| is)\s+(?:playing|this\s+song)|now\s+playing)\??$",
         "now_playing", {}),
        (r"^(?:open|show|go\s+to)\s+(?:the\s+)?(?P<page>[\w \-]+?)\s+settings$",
         "open_windows_setting", {"page": "page"}),
        (r"^(?:open|show)\s+settings\s+(?:for\s+)?(?P<page>[\w \-]+?)$",
         "open_windows_setting", {"page": "page"}),
        # Not a name that ends like a file or an address -- "open notes.txt",
        # "open github.com" -- which no installed app is called.
        (r"^(?:open|launch|start|run)\s+(?![\w \-\.]*\.[a-z0-9]{2,4}$)(?P<name>[\w \-\.]+?)$", "open_app",
         {"name": "name"}),
    ]
    for pattern, name, argmap in rules:
        app.add_fastpath_rule(pattern, name, argmap)

    # Built in the background at startup. Enumerating the shell folder takes a
    # second or two on a machine with a few hundred apps, and there is no
    # reason for the first "open notepad" to be the thing that pays for it.
    threading.Thread(target=lambda: apps(), daemon=True,
                     name="windows-catalogue-warm").start()

    app.log("ready -- apps, settings and the system media session")
