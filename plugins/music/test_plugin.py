"""
Tests for the music plugin.

Nothing here plays anything. Starting a track is loud, interrupts whatever the
person running the suite is listening to, and on a laptop in an office is the
single most antisocial thing a test could do.

What is checked instead is the chain of decisions that ends in a track being
handed to a protocol handler:

  * that a search returns the track that was asked for, not a cover
  * that the choice between two close results is the same every run
  * that the confirmation step -- the point of this whole module -- actually
    compares what is playing against what was requested, and is loose enough
    for 'Blackbird - Remastered 2009' and strict enough to reject a different
    song entirely
  * that everything degrades to a sentence when the media session, the
    browser, or the network is not there

The searches do hit the real iTunes API, because a music lookup that is only
tested against a fixture proves nothing about whether it finds the right song.
They are read-only, they take about a second, and they skip rather than fail
when the network is unavailable.

    set PROJECTOS_TEST_MUSIC=1 && python selftest.py   -- adds the playing checks
"""
import os
import time

import plugin as subject

LIVE = os.environ.get("PROJECTOS_TEST_MUSIC") == "1"


class _swap:
    def __init__(self, name, value):
        self.name, self.value = name, value

    def __enter__(self):
        self.previous = getattr(subject, self.name)
        setattr(subject, self.name, self.value)
        return self.value

    def __exit__(self, *_exc):
        setattr(subject, self.name, self.previous)
        return False


def _session(title="", artist="", status="playing", app="Spotify"):
    return {"app": app, "title": title, "artist": artist,
            "album": "", "status": status}


# ================================================================
# FINDING THE RIGHT TRACK
# ================================================================
# iTunes-shaped results, for testing the scorer without the network. The
# awkward case is real: asking for 'creep radiohead' returns a live version
# and a cover above the original often enough to matter.
_ITUNES_RESULTS = [
    {"trackName": "Creep (Live)", "artistName": "Radiohead",
     "trackViewUrl": "https://music.apple.com/x/live"},
    {"trackName": "Creep", "artistName": "Radiohead",
     "trackViewUrl": "https://music.apple.com/x/original"},
    {"trackName": "Creep", "artistName": "Vintage Jazz Covers",
     "trackViewUrl": "https://music.apple.com/x/cover"},
]


def _apple_search_finds_a_known_track():
    """One real lookup. A music search only tested against a fixture proves
    nothing about whether it finds the right song."""
    try:
        track = subject.search_apple("blackbird beatles")
    except Exception as e:
        return "skip", f"could not reach the iTunes catalogue ({e})"
    if track is None:
        return "skip", "the iTunes catalogue returned nothing (offline?)"

    if "blackbird" not in track["title"].lower():
        return "fail", f"picked {track['title']!r} for 'blackbird beatles'"
    if "beatles" not in track["artist"].lower():
        return "fail", f"picked a version by {track['artist']!r}"
    if not track.get("uri", "").startswith("musics://"):
        return "fail", f"no desktop-app address: {track.get('uri')!r}"
    return "pass", f"found {track['title']} by {track['artist']}"


def _the_choice_is_the_same_every_time():
    """
    Determinism is the whole argument for scoring rather than asking a model.
    A search that returns a different track on the second run is worse than
    one that returns the wrong track consistently -- the second can at least
    be debugged.

    Run against a fixture rather than the network, so this measures the scorer
    and not what the catalogue happened to return twice.
    """
    label = lambda t: f"{t['trackName']} {t['artistName']}"
    picks = {subject._closest("creep radiohead", _ITUNES_RESULTS, label)["trackViewUrl"]
             for _ in range(5)}
    if len(picks) != 1:
        return "fail", f"five runs produced {len(picks)} different tracks"
    chosen = picks.pop()
    if chosen.endswith("/cover"):
        return "fail", "picked the cover over the original"
    return "pass", f"the same track five times, and not the cover"


def _a_search_with_no_match_does_not_invent_one():
    try:
        track = subject.search_apple("zzqx nonexistent track 998877")
    except Exception as e:
        return "skip", f"could not reach the iTunes catalogue ({e})"
    if track is not None and not track.get("uri"):
        return "fail", "returned a track with nothing to play"
    return "pass", ("nothing found, as expected" if track is None
                    else "returned a playable result rather than a broken one")


def _spotify_is_configured_or_honestly_not():
    credentials = subject._spotify_credentials()
    if credentials is None:
        return "skip", "no Spotify credentials, so that route is unavailable"
    if len(credentials) != 2 or not all(credentials):
        return "fail", f"credentials are malformed: {type(credentials)}"
    return "pass", "Spotify credentials are present and well formed"


def _the_keys_file_is_the_projects_one():
    """
    The port moved __file__, so the obvious dirname(__file__) started pointing
    at a keys.txt inside the plugin folder that has never existed -- and
    Spotify silently looked unconfigured rather than erroring.
    """
    path = subject._keys_file()
    if os.path.basename(path) != "keys.txt":
        return "fail", f"looking for credentials in {path}"
    if os.path.dirname(os.path.abspath(path)) == subject.PLUGIN_DIR:
        return "fail", "looking inside the plugin folder rather than the project"
    return "pass", "credentials are read from the project's keys.txt"


# ================================================================
# CONFIRMATION - the point of the module
# ================================================================
def _confirmation_accepts_a_remastered_title():
    """A player reports 'Blackbird - Remastered 2009' for a request of
    'blackbird', and that is the right track."""
    with _swap("_sessions", lambda: [_session("Blackbird - Remastered 2009",
                                              "The Beatles")]):
        session, matched = subject._confirm("blackbird", seconds=1)
    if not matched:
        return "fail", "a remastered title was rejected as the wrong track"
    if session is None:
        return "fail", "matched but reported no session"
    return "pass", "loose enough for a remaster or a live version"


def _confirmation_rejects_a_different_song():
    """The failure this whole step exists to catch: reporting success while
    something else entirely is playing."""
    with _swap("_sessions", lambda: [_session("Yesterday", "The Beatles")]):
        session, matched = subject._confirm("blackbird", seconds=1)
    if matched:
        return "fail", "claimed success while a different song was playing"
    if session is None or session.get("title") != "Yesterday":
        return "fail", "did not report what was actually playing instead"
    return "pass", "reports the wrong song rather than claiming success"


def _confirmation_gives_up_on_silence():
    started = time.time()
    with _swap("_sessions", lambda: []):
        session, matched = subject._confirm("blackbird", seconds=1)
    elapsed = time.time() - started
    if matched:
        return "fail", "claimed a match with nothing playing at all"
    if session is not None:
        return "fail", "invented a session out of silence"
    if elapsed > 3:
        return "fail", f"waited {elapsed:.1f}s against a 1s budget"
    return "pass", f"gives up honestly after {elapsed:.1f}s of silence"


def _a_paused_session_is_not_playing():
    with _swap("_sessions", lambda: [_session("Blackbird", "The Beatles",
                                              status="paused")]):
        session, matched = subject._confirm("blackbird", seconds=1)
    if matched:
        return "fail", "treated a paused track as playing"
    return "pass", "paused is not playing"


# ================================================================
# DEGRADING WHEN SOMETHING IS ABSENT
# ================================================================
def _no_media_session_is_reported_not_hidden():
    """
    With nothing providing the session reader, this plugin cannot confirm that
    anything started. It has to say so -- silently claiming success is the
    exact failure the confirmation step was built to prevent.
    """
    # The windows plugin is made to look absent for the length of the check.
    # Swapping only this plugin's helpers left _transport reaching the REAL
    # media control -- so on a PC with a paused song, the self test pressed
    # play on it. With nothing shared, there is nothing it can press.
    import registry
    real_shared = registry.shared
    registry.shared = lambda plugin_id, key, default=None: (
        default if plugin_id == "windows" else real_shared(plugin_id, key, default))
    try:
        if subject._media_available():
            return "fail", "reported a media session that is not there"
        if subject._sessions():
            return "fail", "listed media sessions with nothing providing them"
        if subject._transport("play") is not False:
            return "fail", "transport claimed success with no session provider"
    finally:
        registry.shared = real_shared
    return "pass", "an absent media session is reported, not hidden"


def _an_absent_browser_degrades_to_a_sentence():
    import registry
    out = str(subject._browser("browser_that_does_not_exist"))
    if not isinstance(out, str) or not out.strip():
        return "fail", "calling a missing browser tool did not return a sentence"
    if "nothing provides" not in out.lower():
        return "fail", f"did not explain what was missing: {out[:60]!r}"
    return "pass", "a missing browser capability comes back as a sentence"


def _status_answers_without_playing_anything():
    out = subject.music_status()
    if not isinstance(out, str) or not out.strip():
        return "fail", "music_status returned nothing"
    return "pass", f"{out.splitlines()[0][:60]}"


# ================================================================
# THE REGISTRY ORDERING BUG THIS PLUGIN FOUND
# ================================================================
def _the_registry_is_fully_built_before_plugins_register():
    """
    Regression check for a bug this plugin hit on its first load.

    registry.reload() -- which imports every plugin and calls its register() --
    used to sit in the middle of registry.py, above call(), have(), runnable()
    and shared(). A plugin is entitled to use any of those while registering,
    and this one asked for registry.shared() to find the media session reader.
    It got "module has no attribute 'shared'", which reads like a typo rather
    than an ordering problem, and the plugin went to the failed-to-load list.

    Asserting on the source rather than the behaviour, because by the time a
    test runs the module is fully imported and the bug is invisible.
    """
    import inspect
    import registry

    source = inspect.getsource(registry).splitlines()
    try:
        reload_at = max(i for i, l in enumerate(source) if l.rstrip() == "reload()")
    except ValueError:
        return "fail", "registry no longer builds its table at import"

    public = {"def call(", "def have(", "def runnable(", "def shared(",
              "def first_available("}
    late = [name for name in public
            if any(l.startswith(name) and i > reload_at
                   for i, l in enumerate(source))]
    if late:
        return ("fail", f"defined after reload(), so a plugin cannot use them "
                        f"while registering: {', '.join(sorted(late))}")
    return "pass", "every public helper exists before any plugin registers"


# ================================================================
# CHOOSING A SERVICE THAT WORKS ON THIS PC
# ================================================================
class _Config(dict):
    def set(self, key, value):
        self[key] = value


class _FakeApp:
    """Enough of the plugin API for play_music, with settings that live in memory --
    so a test never writes the plugin's real data.json."""

    def __init__(self, real, **config):
        self.config = _Config(config)
        self.settings = type("settings", (), {})()
        self.surface = getattr(real, "surface", None)

    @staticmethod
    def ok(text, data=None):
        from pluginapi import Outcome
        return Outcome(text, ok=True, data=data)

    @staticmethod
    def fail(text, data=None):
        from pluginapi import Outcome
        return Outcome(text, ok=False, data=data)


def _players(**results):
    """Stand-in players: each returns its scripted (playing, why) and records the call."""
    calls = []

    def make(name):
        def player(query):
            calls.append(name)
            return results.get(name, (None, f"{name} is not available"))
        return player
    return {name: make(name) for name in subject.SERVICES}, calls


def _a_missing_app_is_skipped_for_the_next_service():
    """The bug that started this: Spotify not installed, so nothing played at all."""
    players, calls = _players(spotify=(None, "Spotify isn't installed on this PC"),
                              apple=(None, "Apple Music had no match"),
                              youtube=("Loser on YouTube", None))
    with _swap("_PLAYERS", players), _swap("_app", _FakeApp(subject._app)) as app:
        out = subject.play_music("loser tame impala")
    if getattr(out, "ok", None) is not True:
        return "fail", f"reported failure although YouTube played: {out!r}"
    if calls != ["spotify", "apple", "youtube"]:
        return "fail", f"tried {calls}"
    if not out.startswith("Playing") or "isn't installed" not in out:
        return "fail", f"did not say why it used YouTube: {out!r}"
    if app.config.get("last_service") != "youtube":
        return "fail", "did not remember which service worked"
    return "pass", out


def _what_worked_last_time_goes_first():
    with _swap("_app", _FakeApp(subject._app, last_service="youtube")):
        order = subject._service_order("auto")
        asked = subject._service_order("apple")
    if order[0] != "youtube":
        return "fail", f"the service that worked last is not first: {order}"
    if asked[0] != "apple":
        return "fail", f"what the user asked for is not first: {asked}"
    return "pass", f"auto {order}, asked for apple {asked}"


def _every_route_failing_is_a_failure_with_reasons():
    players, _calls = _players()
    with _swap("_PLAYERS", players), _swap("_app", _FakeApp(subject._app)):
        out = subject.play_music("zzqx nothing at all")
    if getattr(out, "ok", None) is not False:
        return "fail", f"claimed success with nothing playing: {out!r}"
    if not all(name in out for name in ("spotify", "apple", "youtube")):
        return "fail", f"did not say why each service failed: {out!r}"
    return "pass", "a failure that says why every service could not play it"


def _spotify_is_not_tried_when_it_is_not_installed():
    with _swap("_handler_installed", lambda scheme: False):
        playing, why = subject._play_spotify("loser")
    if playing is not None or "isn't installed" not in (why or ""):
        return "fail", f"expected a not-installed reason, got {why!r}"
    return "pass", why


# A results page reduced to what the parser reads.
_YOUTUBE_PAGE = ('<script>var ytInitialData = {"contents": {"list": ['
                 '{"videoRenderer": {"videoId": "AAAAAAAAAAA", "title": {"runs": [{"text": '
                 '"Loser (Slowed + Reverb)"}]}, "ownerText": {"runs": [{"text": "Lofi Hub"}]}, '
                 '"lengthText": {"simpleText": "3:58"}}},'
                 '{"videoRenderer": {"videoId": "BBBBBBBBBBB", "title": {"runs": [{"text": '
                 '"Tame Impala - Loser (Official Video)"}]}, "ownerText": {"runs": [{"text": '
                 '"Tame Impala"}]}, "lengthText": {"simpleText": "3:57"}}},'
                 '{"videoRenderer": {"videoId": "CCCCCCCCCCC", "title": {"runs": [{"text": '
                 '"Lofi radio 24/7"}]}, "ownerText": {"runs": [{"text": "Radio"}]}}}'
                 ']}};</script>')


def _youtube_results_are_read_and_versions_skipped():
    videos = subject._youtube_videos(_YOUTUBE_PAGE)
    if [v["id"] for v in videos] != ["AAAAAAAAAAA", "BBBBBBBBBBB"]:
        return "fail", f"read {[v['id'] for v in videos]} (the live stream should be left out)"
    chosen = subject._pick_video("loser tame impala", videos)
    if chosen["id"] != "BBBBBBBBBBB":
        return "fail", f"picked {chosen['title']!r}, a version nobody asked for"
    asked = subject._pick_video("loser slowed reverb", videos)
    if asked["id"] != "AAAAAAAAAAA":
        return "fail", "skipped the slowed version even though it was asked for"
    return "pass", "YouTube's own order, without versions nobody asked for"


def _youtube_search_finds_a_known_video():
    """One real lookup, read-only: a search proves nothing against a fixture alone."""
    try:
        video = subject.search_youtube("loser tame impala")
    except Exception as e:
        return "skip", f"could not reach YouTube ({e})"
    if video is None:
        return "skip", "YouTube returned nothing (offline?)"
    if "loser" not in video["title"].lower():
        return "fail", f"picked {video['title']!r}"
    if not video["uri"].startswith("https://www.youtube.com/watch?v="):
        return "fail", f"not a video address: {video['uri']!r}"
    return "pass", f"found {video['title']}"


# ================================================================
# LIVE - opt in with PROJECTOS_TEST_MUSIC=1
# ================================================================
def _live_play_and_stop():
    if not LIVE:
        return "skip", "set PROJECTOS_TEST_MUSIC=1 to actually play a track"

    out = subject.play_music("blackbird beatles")
    try:
        if not isinstance(out, str) or not out.strip():
            return "fail", "play_music returned nothing"
        playing = [s for s in subject._sessions() if s.get("status") == "playing"]
        if out.startswith("Playing") and not playing:
            return "fail", f"claimed success but nothing is playing: {out!r}"
        if not out.startswith("Playing") and playing:
            return "fail", "something started but it was reported as a failure"
    finally:
        subject._transport("pause")
    return "pass", out.splitlines()[0][:70]


CHECKS = [
    ("music: finds a known track", _apple_search_finds_a_known_track),
    ("music: the same choice every run", _the_choice_is_the_same_every_time),
    ("music: no match is not a guess", _a_search_with_no_match_does_not_invent_one),
    ("music: spotify configured or not", _spotify_is_configured_or_honestly_not),
    ("music: reads the project's keys.txt", _the_keys_file_is_the_projects_one),
    ("music: accepts a remastered title", _confirmation_accepts_a_remastered_title),
    ("music: rejects a different song", _confirmation_rejects_a_different_song),
    ("music: gives up on silence", _confirmation_gives_up_on_silence),
    ("music: paused is not playing", _a_paused_session_is_not_playing),
    ("music: absent media session reported", _no_media_session_is_reported_not_hidden),
    ("music: absent browser degrades", _an_absent_browser_degrades_to_a_sentence),
    ("music: status answers safely", _status_answers_without_playing_anything),
    ("music: registry is built before register()", _the_registry_is_fully_built_before_plugins_register),
    ("music: a missing app falls through", _a_missing_app_is_skipped_for_the_next_service),
    ("music: last service that worked first", _what_worked_last_time_goes_first),
    ("music: every route failing says why", _every_route_failing_is_a_failure_with_reasons),
    ("music: spotify skipped when not installed", _spotify_is_not_tried_when_it_is_not_installed),
    ("music: youtube results read in order", _youtube_results_are_read_and_versions_skipped),
    ("music: youtube finds a known video", _youtube_search_finds_a_known_video),
    ("music: LIVE play and stop", _live_play_and_stop),
]
