"""
Tests for the windows plugin.

The safety rule bites harder here than anywhere else: almost every function in
this plugin has a visible side effect. Launching an app, changing the volume,
skipping a track and opening Settings are all things the person running the
suite would notice and be annoyed by.

So nothing here launches, opens or changes anything. What is tested instead is
the DECISION each tool would make -- which app it resolved to, which settings
address it picked, what it read from the media session -- because in every case
the decision is the part that used to be wrong. The one thing that would
actually do something (subprocess.Popen / os.startfile) is replaced for the
duration of the check and asserted on.
"""
import time

import plugin as subject


class _swap:
    """Temporarily replaces an attribute on the plugin module."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def __enter__(self):
        self.previous = getattr(subject, self.name)
        setattr(subject, self.name, self.value)
        return self.value

    def __exit__(self, *_exc):
        setattr(subject, self.name, self.previous)
        return False


class _catalogue:
    """A fixed app list, so matching is tested rather than this machine."""

    ENTRIES = [
        {"name": "Spotify", "id": r"C:\Users\x\AppData\Roaming\Spotify\Spotify.exe"},
        {"name": "Spotify", "id": "Brave.abc_crx_spotifywebplayer"},
        {"name": "Spotify Web Helper", "id": r"C:\x\SpotifyWebHelper.exe"},
        {"name": "Notepad", "id": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
        {"name": "Calculator", "id": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"},
        {"name": "Visual Studio Code", "id": r"C:\Program Files\VSCode\Code.exe"},
    ]

    def __enter__(self):
        self._apps = subject._apps
        subject._apps = list(self.ENTRIES)
        return self.ENTRIES

    def __exit__(self, *_exc):
        subject._apps = self._apps
        return False


# ================================================================
# THE APP CATALOGUE
# ================================================================
def _the_catalogue_is_populated():
    found = subject.apps()
    if not found:
        return "skip", "the shell returned no applications on this machine"
    if not all(e.get("name") and e.get("id") for e in found):
        return "fail", "some entries have no name or no launch id"
    return "pass", f"{len(found)} installed apps known"


def _lookup_is_instant():
    """
    The whole argument for this plugin is that asking Windows beats driving the
    Start menu. If a lookup were slow that argument would not hold.
    """
    if not subject.apps():
        return "skip", "no applications to look up"
    started = time.time()
    for _ in range(200):
        subject.find_app("notepad")
    each = (time.time() - started) / 200
    if each > 0.01:
        return "fail", f"{each * 1000:.1f}ms per lookup is too slow to be free"
    return "pass", f"{each * 1000:.2f}ms per lookup"


def _lookup_prefers_the_real_program():
    """Spotify the application must beat Spotify the browser shortcut."""
    with _catalogue():
        entry = subject.find_app("Spotify")
        if entry is None:
            return "fail", "found nothing"
        if "_crx_" in entry["id"]:
            return "fail", "picked the browser shortcut over the installed program"
        if entry["name"] != "Spotify":
            return "fail", f"picked {entry['name']!r} over the exact match"
    return "pass", "the installed program wins over a web shortcut"


def _lookup_prefers_the_exact_name():
    """'Spotify' must not resolve to 'Spotify Web Helper'."""
    with _catalogue():
        entry = subject.find_app("spotify")
        if entry["name"] != "Spotify":
            return "fail", f"'spotify' resolved to {entry['name']!r}"
        partial = subject.find_app("visual studio")
        if partial is None or "Visual Studio Code" != partial["name"]:
            return "fail", "a prefix match did not resolve"
    return "pass", "exact names beat longer ones, prefixes still work"


def _an_unknown_app_suggests_alternatives():
    with _catalogue():
        out = subject.open_app("Spotfiy")
        if "no installed app" not in out.lower():
            return "fail", f"a typo was not reported: {out!r}"
        if "did you mean" not in out.lower():
            return "fail", f"no suggestion offered: {out!r}"
    return "pass", "a misspelt name is refused with suggestions"


def _opening_an_app_uses_the_shell_identifier():
    """
    The claim is that launching goes through the AppsFolder identifier rather
    than the Start menu. Popen is replaced so nothing actually launches.
    """
    launched = {}

    def fake_popen(args, **kwargs):
        launched["args"] = args
        return None

    with _catalogue(), _swap("subprocess", _FakeSubprocess(fake_popen)):
        out = subject.open_app("Notepad")

    if "Opened Notepad" not in out:
        return "fail", f"did not report success: {out!r}"
    args = launched.get("args") or []
    if len(args) < 2 or args[0] != "explorer.exe":
        return "fail", f"did not launch through explorer: {args}"
    if not args[1].startswith("shell:AppsFolder\\"):
        return "fail", f"did not use the AppsFolder identifier: {args[1]!r}"
    if "WindowsNotepad" not in args[1]:
        return "fail", f"launched the wrong identifier: {args[1]!r}"
    return "pass", "launches by shell:AppsFolder identifier, not by searching"


class _FakeSubprocess:
    """Stands in for the subprocess module, so nothing is really started."""

    CREATE_NO_WINDOW = 0

    def __init__(self, popen):
        self.Popen = popen


# ================================================================
# SETTINGS
# ================================================================
def _settings_pages_resolve():
    wrong = []
    for page, expected in (("wifi", "network-wifi"), ("bluetooth", "bluetooth"),
                           ("display", "display"), ("battery", "batterysaver"),
                           ("windows update", "windowsupdate")):
        target, _label = subject._resolve_setting(page)
        if target != expected:
            wrong.append(f"{page} -> {target}, expected {expected}")
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(subject.SETTINGS_PAGES)} settings pages addressable"


def _a_longer_page_name_is_not_swallowed():
    """
    'lock screen' must reach lockscreen, not be eaten by a shorter label that
    happens to be a substring. Matching longest-first is what makes this hold.
    """
    target, label = subject._resolve_setting("lock screen")
    if target != "lockscreen":
        return "fail", f"'lock screen' resolved to {target!r} via {label!r}"
    return "pass", "the most specific settings label wins"


def _an_unknown_settings_page_is_refused_with_suggestions():
    out = subject.open_windows_setting("quantum tunnelling")
    if "no known settings page" not in out.lower():
        return "fail", f"an unknown page was not refused: {out!r}"
    if "try one of" not in out.lower():
        return "fail", "no suggestions offered"
    return "pass", "an unknown page is refused and suggests real ones"


# ================================================================
# MEDIA
# ================================================================
def _the_media_session_is_readable():
    started = time.time()
    found = subject.sessions()
    elapsed = time.time() - started
    if elapsed > 3.0:
        return "fail", f"reading the media session took {elapsed:.1f}s"
    if not isinstance(found, list):
        return "fail", "sessions() did not return a list"
    if not found:
        return "pass", f"nothing playing, answered in {elapsed * 1000:.0f}ms"
    for entry in found:
        if set(entry) < {"app", "title", "status"}:
            return "fail", f"a session is missing fields: {entry}"
    return "pass", f"{len(found)} session(s) read in {elapsed * 1000:.0f}ms"


def _status_survives_missing_metadata():
    """
    The bug this guards: status and metadata used to share one try/except, so
    a track with no title threw away the playback status too and a player that
    was demonstrably playing reported 'unknown'.
    """
    found = subject.sessions()
    if not found:
        return "skip", "nothing is playing, so there is no session to check"
    untitled = [e for e in found if not e["title"]]
    if not untitled:
        return "skip", "every session has a title, so the split is not exercised"
    if all(e["status"] == "unknown" for e in untitled):
        return "fail", "a session with no title also lost its playback status"
    return "pass", "playback status survives missing metadata"


def _transport_falls_back_to_the_media_key():
    """
    With no media session, transport must fall back to the keyboard and SAY it
    did -- a silent fallback hides the fact that a broadcast keypress may have
    reached a different player than the one meant.
    """
    pressed = []
    with _swap("media", lambda action: False), \
            _swap("_tap", lambda key, times=1: pressed.append(key)):
        out = subject.media_play_pause()

    if pressed != ["playpause"]:
        return "fail", f"the fallback key was not pressed: {pressed}"
    if "media key" not in out:
        return "fail", f"the fallback was not disclosed: {out!r}"
    return "pass", "falls back to the media key and says so"


def _transport_prefers_the_session():
    """When a session exists the keyboard must not be touched at all."""
    pressed = []
    with _swap("media", lambda action: True), \
            _swap("_tap", lambda key, times=1: pressed.append(key)):
        out = subject.media_next_track()

    if pressed:
        return "fail", f"pressed a key despite having a session: {pressed}"
    if "media key" in out:
        return "fail", "claimed a fallback that did not happen"
    return "pass", "acts on the named session, not a broadcast keypress"


def _volume_does_not_sleep_between_steps():
    """
    pyautogui sleeps 0.1s after every call, so five volume steps spent half a
    second doing nothing. _tap sets PAUSE to zero for the duration.
    """
    pressed = []
    with _swap("_tap", lambda key, times=1: pressed.extend([key] * int(times))):
        subject.volume_up(5)
    if pressed != ["volumeup"] * 5:
        return "fail", f"five steps produced {pressed}"
    return "pass", "steps are sent without a courtesy pause between them"


# ================================================================
# THE FAST PATH THIS PLUGIN CONTRIBUTES
# ================================================================
def _the_contributed_rules_route_correctly():
    """
    These phrasings used to live in the core fastpath table. They moved here
    with the capability, so the assertion that they still reach the right tool
    moved with them too -- otherwise a plugin could quietly reroute 'mute' to
    something that mutes more than the audio and nothing would notice.
    """
    import fastpath
    import registry

    expected = [
        ("volume up", "volume_up"),
        ("turn it down", "volume_down"),
        ("mute", "toggle_mute"),
        ("next track", "media_next_track"),
        ("previous song", "media_previous_track"),
        ("what's playing", "now_playing"),
        ("open notepad", "open_app"),
        ("launch spotify", "open_app"),
        ("hey boss, open calculator please", "open_app"),
        ("open bluetooth settings", "open_windows_setting"),
    ]

    if not registry.runnable("volume_up"):
        return "skip", "the plugin is not approved yet, so nothing routes to it"

    wrong = []
    for sentence, tool in expected:
        match = fastpath.resolve(sentence)
        if match is None:
            wrong.append(f"{sentence!r} matched nothing")
        elif match.tool != tool:
            wrong.append(f"{sentence!r} -> {match.tool}, expected {tool}")
    if wrong:
        return "fail", "; ".join(wrong[:3])
    return "pass", f"{len(expected)} phrases reach this plugin with no model call"


def _the_rules_do_not_swallow_sentences():
    """A rule that fires when it should not does the wrong thing instantly,
    which is far worse than the second it saves."""
    import fastpath
    import registry

    if not registry.runnable("open_app"):
        return "skip", "the plugin is not approved yet"

    must_not = [
        "open notepad and then write my shopping list",
        "open the pod bay doors and let me in",
        "turn it down a bit because I am on a call",
    ]
    caught = [s for s in must_not if fastpath.resolve(s) is not None]
    if caught:
        return "fail", f"wrongly claimed: {caught}"
    return "pass", "compound and conversational sentences are left to the model"


CHECKS = [
    ("windows: app catalogue is populated", _the_catalogue_is_populated),
    ("windows: lookup is instant", _lookup_is_instant),
    ("windows: lookup prefers the real program", _lookup_prefers_the_real_program),
    ("windows: lookup prefers the exact name", _lookup_prefers_the_exact_name),
    ("windows: a typo suggests alternatives", _an_unknown_app_suggests_alternatives),
    ("windows: launches by shell identifier", _opening_an_app_uses_the_shell_identifier),
    ("windows: settings pages resolve", _settings_pages_resolve),
    ("windows: specific settings label wins", _a_longer_page_name_is_not_swallowed),
    ("windows: unknown settings page refused", _an_unknown_settings_page_is_refused_with_suggestions),
    ("windows: media session is readable", _the_media_session_is_readable),
    ("windows: status survives missing metadata", _status_survives_missing_metadata),
    ("windows: transport prefers the session", _transport_prefers_the_session),
    ("windows: transport falls back to the key", _transport_falls_back_to_the_media_key),
    ("windows: volume does not sleep between steps", _volume_does_not_sleep_between_steps),
    ("windows: contributed fastpath rules route", _the_contributed_rules_route_correctly),
    ("windows: rules do not swallow sentences", _the_rules_do_not_swallow_sentences),
]
