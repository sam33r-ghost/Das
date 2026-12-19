"""
================================================================
MUSIC - playing a song without looking at a screen
================================================================
This is the third attempt at "play a song", and the first one that is not
automation of a user interface. The first drove the Apple Music web player by
clicking; the second read the page with OCR. Both worked in a demo and neither
worked twice, because a web player is somebody else's private implementation
and it changes.

What replaces them is three contracts, none of which involve a pixel:

  FINDING     A search that returns an identifier for the exact track. Apple's
              iTunes Search API is public and needs no key at all. Spotify's
              needs credentials, which is a two-minute one-off and buys the
              better result -- see SETTING UP SPOTIFY below.

  STARTING    A protocol handler. spotify:track:<id> and musics://<url> are
              published, documented addresses. Handing one to the shell is not
              automation; it is the same mechanism as clicking a link.

  CONFIRMING  SMTC -- the system media session. After asking for a song, this
              reads back what is *actually* playing, from the operating system
              rather than from hope.

THE CONFIRMING STEP IS THE POINT

Every previous version could report success while nothing played. This one
asks Windows what is coming out of the speakers and compares it to what was
asked for. If they do not match it says so. A tool that admits it failed is
worth more than one that is right most of the time and silent about the rest.

SPOTIFY NEEDS PREMIUM, WHICH IS WHY IT IS NOT THE MAIN ROUTE

The Spotify path is written and works, but it is gated in a way that is not
obvious from the documentation: as of 2026 the search endpoint answers

    403  Active premium subscription required for the owner of the app

for credentials belonging to a free account. The credentials are valid and the
token is issued; only the search is refused. So creating a developer app is not
enough, and this cannot be the default for anything other people will use.

If the account behind the credentials does have Premium, put them in keys.txt
and this module prefers that route automatically, because it is much simpler:
one address handed to the shell, nothing to load and nothing to click.

YOUTUBE IS THE ROUTE THAT ALWAYS EXISTS

A service that is not installed is skipped, not tried: on a PC without Spotify,
"play loser" used to try Spotify, fail, and report the failure as the answer.
After Spotify and Apple Music comes YouTube, which needs nothing but a
browser -- its results page carries the exact video as JSON, so the video is
chosen before anything opens, and the media session confirms it the same way.
Whichever service last played something goes first next time.

    spotify_client_id = ...
    spotify_client_secret = ...

keys.txt must be UTF-8. Appending to it from PowerShell with >> writes UTF-16,
which puts a null byte between every character and makes every key unreadable.
"""
import os
import re
import time
import json
import base64
import threading
from urllib.parse import quote


_app = None


def _setting(name, default=None):
    """Plugin settings first, then the user's global configuration, then the default."""
    if _app is not None:
        value = _app.config.get(name)
        if value is not None:
            return value
        return getattr(_app.settings, name, default)
    return default


# ================================================================
# WHAT THIS PLUGIN NEEDS FROM OTHERS
# ================================================================
# Reading the media session and driving transport belong to the windows
# plugin, and they are asked for BY NAME rather than imported -- a different
# plugin could provide the same two readers and everything here keeps working.
#
# Readers rather than a shared snapshot, because what is playing changes while
# we are looking at it. _confirm() polls in a loop, and a cached list would
# answer the same thing forever.
def _sessions():
    """Every media session Windows knows about, or [] if nothing provides it."""
    import registry
    reader = registry.shared("windows", "read_sessions")
    if reader is None:
        return []
    try:
        return list(reader() or [])
    except Exception:
        return []


def _transport(action) -> bool:
    """Play, pause or skip on the session that is really playing."""
    import registry
    control = registry.shared("windows", "transport")
    if control is None:
        return False
    try:
        return bool(control(action))
    except Exception:
        return False


def _media_available() -> bool:
    import registry
    return registry.shared("windows", "read_sessions") is not None


def _browser(name, /, **kwargs):
    """One browser tool, by name. Returns its sentence, or says nothing does it."""
    import registry
    return str(registry.call(name, **kwargs))



# This machine's HTTPS goes through a TLS-inspecting proxy whose root is in the
# Windows certificate store and not in certifi, so plain requests fails to
# verify. cloud.py does the same thing; it is repeated here rather than
# imported because relying on another module having been loaded first is how
# you get a module that works in the app and hangs in a test.
try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass


PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))


def _keys_file():
    """
    Where Spotify credentials are looked for.

    The project's keys.txt, not one inside the plugin folder. That distinction
    bit during the port: __file__ moved when this became a plugin, so the
    obvious os.path.dirname(__file__) started pointing at a keys.txt that has
    never existed and Spotify silently looked unconfigured.

    A community plugin should not need the project's key file at all, which is
    why app.config is checked first in _spotify_credentials -- this is the
    fallback for the install that already had one.
    """
    return os.path.join(_app.guard.PROJECT_DIR, "keys.txt") if _app else "keys.txt"

# How long to wait for a player to report that it started. Apps take a moment
# to register a session, and answering before then would mean reporting failure
# for something that was about to work.
# Resolved when it is used, not at import. At import time _app is still None,
# so anything read here would freeze at its default and never see a setting.

_token = {"value": None, "expires": 0.0}
_token_lock = threading.RLock()


# ================================================================
# CREDENTIALS
# ================================================================
def _spotify_credentials():
    """(client_id, client_secret) from keys.txt or the environment, or None."""
    # This plugin's own settings first: a community install should be able to
    # hold its credentials without touching a file in the project root.
    pair = {}
    if _app is not None:
        for key in ("client_id", "client_secret"):
            value = str(_app.config.get(f"spotify_{key}") or "").strip()
            if value:
                pair[key] = value

    for variable in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"):
        value = os.environ.get(variable, "").strip()
        if value:
            pair[variable.lower().replace("spotify_", "")] = value

    try:
        with open(_keys_file(), "r", encoding="utf-8") as handle:
            for line in handle:
                if "=" not in line:
                    continue
                name, _, value = line.partition("=")
                name = name.strip().lower()
                value = value.strip()
                if name in ("spotify_client_id", "spotify_client_secret") and value:
                    pair[name.replace("spotify_", "")] = value
    except (FileNotFoundError, OSError):
        pass

    if pair.get("client_id") and pair.get("client_secret"):
        return pair["client_id"], pair["client_secret"]
    return None


def _spotify_token():
    """A client-credentials token, cached until shortly before it expires."""
    with _token_lock:
        if _token["value"] and time.time() < _token["expires"]:
            return _token["value"]

    credentials = _spotify_credentials()
    if credentials is None:
        return None

    import requests
    encoded = base64.b64encode(":".join(credentials).encode()).decode()
    try:
        response = requests.post(
            "https://accounts.spotify.com/api/token",
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {encoded}"}, timeout=20)
    except Exception as e:
        print(f"[Music] could not reach Spotify for a token: {e}")
        return None

    if response.status_code != 200:
        print(f"[Music] Spotify rejected the credentials (HTTP {response.status_code})")
        return None

    payload = response.json()
    with _token_lock:
        _token["value"] = payload.get("access_token")
        _token["expires"] = time.time() + int(payload.get("expires_in", 3600)) - 60
        return _token["value"]


# ================================================================
# FINDING A TRACK
# ================================================================
def search_spotify(query: str):
    """The best matching Spotify track, or None when there are no credentials."""
    return _spotify_lookup(query)[0]


def _spotify_lookup(query):
    """(track, None), or (None, why not) -- each reason needs a different fix."""
    if _spotify_credentials() is None:
        return None, ("Spotify has no API credentials here, so the exact track could not "
                      "be looked up")
    token = _spotify_token()
    if token is None:
        return None, "Spotify would not issue a token for the credentials in keys.txt"

    import requests
    try:
        response = requests.get(
            "https://api.spotify.com/v1/search",
            params={"q": query, "type": "track", "limit": 15},
            headers={"Authorization": f"Bearer {token}"}, timeout=20)
    except Exception as e:
        print(f"[Music] Spotify search failed: {e}")
        return None, "Spotify could not be reached"

    if response.status_code == 403:
        return None, ("Spotify refused the search -- its API needs the account behind the "
                      "credentials to have Premium")
    if response.status_code != 200:
        return None, f"Spotify's search answered HTTP {response.status_code}"

    items = response.json().get("tracks", {}).get("items") or []
    if not items:
        return None, f"Spotify had no match for '{query}'"

    best = _closest(query, items,
                    lambda t: f"{t['name']} {' '.join(a['name'] for a in t['artists'])}")
    return {
        "service": "spotify",
        "title": best["name"],
        "artist": ", ".join(a["name"] for a in best["artists"]),
        "uri": best["uri"],                      # spotify:track:<id>
    }, None


def search_apple(query: str, country: str = "IN"):
    """
    The best matching Apple Music track. No credentials needed.

    The iTunes Search API is public and returns a canonical music.apple.com
    address for every result, which the musics: handler opens in the desktop
    app.
    """
    import requests
    try:
        response = requests.get(
            "https://itunes.apple.com/search",
            # 15, not 5. At 5 the catalogue's own ordering can bury the
            # canonical recording under covers and alternate takes: searching
            # 'creep radiohead' returned the acoustic version, a Thom Yorke
            # remix and two covers, with the original nowhere in the list. The
            # scorer below can only choose from what it is given.
            params={"term": query, "entity": "song", "limit": 15, "country": country},
            timeout=10)
    except Exception as e:
        print(f"[Music] iTunes search failed: {e}")
        return None

    if response.status_code != 200:
        return None

    items = response.json().get("results") or []
    if not items:
        return None

    best = _closest(query, items, lambda t: f"{t['trackName']} {t['artistName']}")
    url = best.get("trackViewUrl", "")
    if not url:
        return None
    return {
        "service": "apple",
        "title": best.get("trackName", ""),
        "artist": best.get("artistName", ""),
        # musics: is the same address with the scheme swapped; that is what
        # hands it to the desktop app instead of a browser.
        "uri": "musics://" + url.split("://", 1)[1],
    }


_YOUTUBE_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9",
}


def search_youtube(query: str):
    """
    The best matching YouTube video for a song. No key and no account needed.

    YouTube's own results page carries its results as JSON (ytInitialData) for
    its scripts to render, so the exact video -- id, title, channel -- is known
    before any browser opens. The last route, because it is the one that works
    on any PC with a browser: nothing to install, nothing to subscribe to.
    """
    import requests
    try:
        response = requests.get("https://www.youtube.com/results",
                                params={"search_query": query},
                                headers=_YOUTUBE_HEADERS, timeout=10)
    except Exception as e:
        print(f"[Music] YouTube search failed: {e}")
        return None
    if response.status_code != 200:
        return None
    videos = _youtube_videos(response.text)
    if not videos:
        return None
    best = _pick_video(query, videos)
    return {
        "service": "youtube",
        "title": best["title"],
        "artist": best["channel"],
        "uri": f"https://www.youtube.com/watch?v={best['id']}",
    }


# Versions of a song nobody means unless they say so.
_VARIANT = re.compile(
    r"\b(?:slowed|reverb|lo-?fi|sped\s+up|speed\s+up|nightcore|8d|remix|cover|karaoke|"
    r"instrumental|reaction|mashup|bass\s+boosted|dance\s+mix|live|tutorial|"
    r"\d+\s+hours?)\b", re.IGNORECASE)


def _pick_video(query, videos):
    """
    YouTube's own first choice, unless it is a version nobody asked for.

    Not re-scored by how closely the title matches the words. YouTube already
    ranks by relevance and popularity, and the official video's title is often
    the worst textual match: long, full of credits, or in Devanagari for a
    query typed in English. Scoring picked 'Tum Hi Ho (Slowed + Reverb)' over
    T-Series' own upload that way.
    """
    asked = {word.lower() for word in _VARIANT.findall(query)}
    for video in videos[:8]:
        unwanted = {word.lower() for word in _VARIANT.findall(video["title"])} - asked
        if not unwanted:
            return video
    return videos[0]


def _runs_text(node):
    if not isinstance(node, dict):
        return ""
    if node.get("simpleText"):
        return str(node["simpleText"])
    return "".join(str(run.get("text") or "") for run in node.get("runs") or []
                   if isinstance(run, dict))


def _youtube_videos(page):
    """The videos on a results page, in YouTube's order: [{id, title, channel}]."""
    found, seen = [], set()
    marker = page.find("ytInitialData")
    data = None
    if marker >= 0:
        try:
            data, _end = json.JSONDecoder().raw_decode(page, page.index("{", marker))
        except Exception:
            data = None

    def renderers(node):
        if isinstance(node, dict):
            video = node.get("videoRenderer")
            if isinstance(video, dict) and video.get("videoId"):
                yield video
            for value in node.values():
                yield from renderers(value)
        elif isinstance(node, list):
            for value in node:
                yield from renderers(value)

    for video in renderers(data):
        if video["videoId"] in seen:
            continue
        seen.add(video["videoId"])
        found.append({"id": video["videoId"], "title": _runs_text(video.get("title")),
                      "channel": _runs_text(video.get("ownerText")
                                            or video.get("longBylineText")),
                      # Live streams have no length; a song is not one.
                      "live": not video.get("lengthText")})
    if not found:
        # The page changed shape: the ids alone, in order, still beat nothing.
        for video_id in re.findall(r'"videoId":"([\w-]{11})"', page):
            if video_id not in seen:
                seen.add(video_id)
                found.append({"id": video_id, "title": "", "channel": "", "live": False})
    return [v for v in found if not v["live"]] or found


def _closest(query, items, label_of):
    """
    The best of a handful of results, by the same scoring the rest of the app uses.

    A search API already sorts by relevance, so this mostly confirms the first
    result. It earns its place on queries that name the artist -- 'creep
    radiohead' -- where the literal top hit is sometimes a cover.
    """
    try:
        scored = [(_app.surface.score(label_of(item), query), index, item)
                  for index, item in enumerate(items)]
        scored.sort(key=lambda entry: (-entry[0], entry[1]))
        return scored[0][2]
    except Exception:
        return items[0]


# ================================================================
# PLAYING, AND CHECKING THAT IT PLAYED
# ================================================================
def play_via_web(track, seconds: float = 25.0):
    """
    Plays a track in the browser you are already signed into. No key, no account
    setup, no OCR, and no guessing which row to click.

    This is not the old "drive the web player" approach wearing a hat, and the
    difference is worth being precise about. That version searched, read a page
    of results and tried to work out which one you meant -- three chances to be
    wrong. This one already knows the exact track from the search API, opens its
    own address, and clicks a button whose accessible name is literally
    "Play <title> by <artist>". An exact string, published by the site as an
    accessibility label, matched against a title that came from Apple's own
    catalogue. There is nothing to choose between.

    aria-labels are also why this is not fragile in the way pixels are: they are
    a standard the site maintains for screen readers, so they are stable, and
    when one does change the click simply fails to match instead of hitting
    whatever happens to be in that position.
    """


    # Stop whatever is playing before asking for something else.
    #
    # This is the difference between working once and working every time. Over
    # a five-song run, the two that succeeded were the two that started from
    # silence -- song one, and the song after the session happened to empty
    # itself. Every attempt made while audio was playing left the previous
    # track playing and reported failure. Whatever the player is doing with a
    # navigation mid-playback, it does not honour it.
    #
    # Pausing costs about a second and makes the request idempotent: the state
    # before every attempt is the same one the successful attempts started in.
    for _ in range(6):
        sessions = _sessions()
        if not any(s.get("status") == "playing" for s in sessions):
            break
        _transport("pause")
        time.sleep(0.5)

    url = "https://" + track["uri"].split("://", 1)[1]

    # Blank the page first, so the track URL is loaded as a NEW document.
    #
    # Navigating from one Apple Music page to another hands the request to the
    # app's own router, which increasingly declines to act on it: the first two
    # songs of a session worked and everything after them silently kept playing
    # the previous track. Going via about:blank tears the app down, so each
    # track is a fresh load with no router left to intercept it.
    try:
        _browser("browser_go_to", url="about:blank")
        time.sleep(0.4)
    except Exception:
        pass

    opened = str(_browser("browser_go_to", url=url))

    # A navigation error is NOT treated as fatal, and that is deliberate.
    #
    # Apple Music is a single-page app: when it is already playing something,
    # its own router intercepts the top-level navigation and Playwright reports
    # net::ERR_ABORTED -- while the page goes on to load the track anyway. That
    # error was why the second song of a session always failed and the first
    # always worked.
    #
    # So the real test of success is the only one that matters: is the play
    # button for this track on the page? Poll for it regardless of what the
    # navigation claimed, and report the navigation message only if it never
    # turns up.
    navigation_failed = "navigat" not in opened.lower()

    wanted = f"play {track['title']} by {track['artist']}".lower()
    deadline = time.time() + seconds
    button = None
    retried = False

    # Poll for the control rather than sleeping a fixed guess: the page is a
    # single-page app and fills its track list in after it reports loaded.
    #
    # Be patient here. Measured on this machine, two seconds after the
    # navigation reported success the page had 16 elements and no play buttons
    # at all; two seconds later it had 108 and all fourteen. Giving up in
    # between is what made the second song of a session fail while the first
    # one worked -- the page is slower to fill once something is already
    # playing, and an impatient poll turns that into "could not find it".
    while time.time() < deadline and button is None:
        items = _app.surface.parse(str(_browser("browser_list_clickable_items", limit=200)))
        for number, _kind, label in items:
            if label.strip().lower() == wanted:
                button = (number, label)
                break
        if button is None:
            for number, _kind, label in items:
                low = label.lower()
                if low.startswith("play ") and track["title"].lower() in low:
                    button = (number, label)
                    break
        if button is None:
            # One re-navigation part way through. If the router really did
            # swallow the first attempt, asking again once it has settled
            # usually lands -- and costs nothing when the page was fine.
            if not retried and time.time() > deadline - seconds * 0.5:
                retried = True
                _browser("browser_go_to", url=url)
            time.sleep(0.8)

    if button is None:
        if navigation_failed:
            return None, (f"the browser could not open the track page "
                          f"({opened[:80]})")
        return None, "the track page never showed a play control for that song"

    clicked = str(_browser("browser_click_item_by_index", index=button[0]))
    if "failed" in clicked.lower() or "could not" in clicked.lower():
        return None, f"clicking '{button[1]}' did not work ({clicked[:80]})"
    return button[1], None


def _confirm(expected_title: str, seconds: float = None):
    """
    Waits for the system to report something playing, and says what it is.

    Returns (session or None, matched). The match is deliberately loose: a
    player may report 'Blackbird - Remastered 2009' for a request of
    'blackbird', and that is the right track.
    """

    seconds = float(_setting("MUSIC_CONFIRM_SECONDS", 6)) if seconds is None else seconds
    # \w rather than a-z: a Hindi or Japanese title is not an empty one.
    wanted = re.sub(r"[^\w ]", "", (expected_title or "").lower()).strip()
    deadline = time.time() + seconds
    latest = None

    while time.time() < deadline:
        for session in _sessions():
            if session.get("status") != "playing":
                latest = latest or session
                continue
            latest = session
            heard = re.sub(r"[^\w ]", "", (session.get("title") or "").lower())
            if wanted and heard and (wanted in heard or heard in wanted):
                return session, True
            if heard:
                return session, False
        time.sleep(0.6)

    return latest, False


# ================================================================
# WHICH SERVICES THIS PC CAN PLAY FROM
# ================================================================
# Asked of Windows rather than assumed. Trying Spotify first on a PC that has
# never had Spotify installed, failing, and reporting that failure as the
# answer is exactly how "play loser" used to end.
SERVICES = ("spotify", "apple", "youtube")
_SERVICE_NAMES = {"auto": "auto", "": "auto", "any": "auto", "spotify": "spotify",
                  "apple": "apple", "apple music": "apple", "applemusic": "apple",
                  "itunes": "apple", "youtube": "youtube", "youtube music": "youtube",
                  "yt": "youtube"}
_LABELS = {"spotify": "Spotify", "apple": "Apple Music", "youtube": "YouTube"}
_BROWSERS = ("brave", "chrome", "msedge", "edge", "firefox", "opera", "vivaldi")


def _handler_installed(scheme) -> bool:
    """True when Windows knows a program for spotify: or musics: addresses."""
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            winreg.CloseKey(winreg.OpenKey(hive, rf"SOFTWARE\Classes\{scheme}"))
            return True
        except OSError:
            continue
    return False


def _have_browser() -> bool:
    import registry
    return registry.runnable("browser_go_to")


def _open_in_browser(url):
    """(opened, what happened): the assistant's browser if there is one, else the default."""
    if _have_browser():
        said = _browser("browser_go_to", url=url)
        if "navigat" in said.lower() or said.lower().startswith(("opened", "loaded")):
            return True, said
    try:
        os.startfile(url)
        return True, f"Opened {url} in the default browser."
    except Exception as e:
        return False, f"the browser would not open ({e})"


def _service_order(wanted):
    """
    The services to try, best first.

    What was asked for comes first; then the one chosen in the plugin's
    settings; then whichever last played something on this PC, because a
    service that worked yesterday is the best guess today.
    """
    order = list(SERVICES)
    preferred = _SERVICE_NAMES.get(str(_setting("preferred_service", "auto") or "").lower())
    last = str(_app.config.get("last_service") or "") if _app is not None else ""
    for name in (last, preferred, wanted):
        if name in order:
            order.remove(name)
            order.insert(0, name)
    return order


def _pause_everything():
    """Stops what is playing first, so a new track starts from silence."""
    for _ in range(6):
        if not any(s.get("status") == "playing" for s in _sessions()):
            return
        _transport("pause")
        time.sleep(0.5)


# ================================================================
# PLAYING, ONE SERVICE AT A TIME
# ================================================================
# Each returns (what is playing, None) or (None, why not). The reasons are
# kept and reported, because "Spotify is not installed" and "Spotify needs
# Premium" have different fixes.
def _play_spotify(query):
    if not _handler_installed("spotify"):
        return None, "Spotify isn't installed on this PC"
    track, problem = _spotify_lookup(query)
    if track is None:
        return None, problem
    try:
        os.startfile(track["uri"])
    except Exception as e:
        return None, f"Spotify would not open ({e})"
    return _started(track, "Spotify")


def _play_apple(query):
    track = search_apple(query)
    if track is None:
        return None, f"Apple Music had no match for '{query}'"
    problems = []
    if _have_browser():
        _played, problem = play_via_web(track)
        if problem is None:
            session, matched = _confirm(track["title"])
            if session and session.get("status") == "playing" and matched:
                return f"{track['title']} by {track['artist']} on Apple Music", None
            problems.append("the Apple Music web player did not start it" if session is None
                            else f"the web player is playing '{session.get('title')}' instead")
        else:
            problems.append(problem)
    # The desktop app needs no browser at all when it is installed and signed in.
    if _handler_installed("musics"):
        try:
            os.startfile(track["uri"])
            playing, problem = _started(track, "Apple Music")
            if playing:
                return playing, None
            problems.append(problem)
        except Exception as e:
            problems.append(f"the Apple Music app would not open ({e})")
    elif not problems:
        problems.append("Apple Music isn't installed and there is no browser to use its "
                        "web player")
    return None, "Apple Music: " + "; ".join(problems)


def _play_youtube(query):
    video = search_youtube(query)
    if video is None:
        return None, f"YouTube had no match for '{query}' (or could not be reached)"
    _pause_everything()
    opened, said = _open_in_browser(video["uri"])
    if not opened:
        return None, f"YouTube: {said}"

    # A page takes longer than an app to start, and a browser may hold a video
    # until it is told to play. Wait for it, then ask once through the media
    # session rather than reporting failure for something one step from working.
    title = video["title"]
    session, matched = _confirm(title, seconds=10)
    if not (session and session.get("status") == "playing"):
        _transport("play")
        session, matched = _confirm(title, seconds=5)
    if session and session.get("status") == "playing":
        app = str(session.get("app") or "").lower()
        if matched or not title:
            return f"{title or 'it'} on YouTube", None
        if any(name in app for name in _BROWSERS):
            # Everything was paused first, so the browser playing now is this
            # page -- most likely an advert before the video itself.
            return (f"{title} on YouTube (the browser is playing; it may be an advert "
                    f"before the video)"), None
        return None, f"YouTube opened, but '{session.get('title')}' is what is playing"
    return None, "YouTube opened the video, but the browser never reported it playing"


def _started(track, label):
    """Confirms a track handed to an app really started, and nudges it if not."""
    session, matched = _confirm(track["title"])
    if session and session.get("status") == "playing" and matched:
        return f"{track['title']} by {track['artist']} on {label}", None
    # Some players deep-link to the track and wait to be told to play, which
    # the session API can do -- one step from working is not failure yet.
    if session is not None:
        _transport("play")
        session, matched = _confirm(track["title"], seconds=4)
        if session and session.get("status") == "playing" and matched:
            return f"{track['title']} by {track['artist']} on {label}", None
    if session and session.get("title"):
        return None, f"{label} is playing '{session['title']}' rather than '{track['title']}'"
    return None, (f"{label} opened {track['title']} but never reported it playing -- it may "
                  f"not be signed in or subscribed")


_PLAYERS = {"spotify": _play_spotify, "apple": _play_apple, "youtube": _play_youtube}


def play_music(query: str, service: str = "auto") -> str:
    """Finds a song and plays it, on whichever service works on this PC: Spotify or Apple
    Music when they are installed, otherwise YouTube in the browser. Give the song in plain
    words, with the artist if it matters -- 'blackbird', 'creep radiohead'. service can be
    'spotify', 'apple' or 'youtube' when the user named one. It looks the exact track up,
    starts it, then asks Windows what is actually playing and reports honestly whether it
    matched. Use this for any request to play music."""
    query = (query or "").strip()
    if not query:
        return _app.fail("Nothing was given to play.")
    wanted = _SERVICE_NAMES.get((service or "auto").strip().lower(), "auto")

    notes = []
    for name in _service_order(wanted):
        playing, why = _PLAYERS[name](query)
        if playing:
            if _app is not None and wanted == "auto":
                _app.config.set("last_service", name)
            text = f"Playing {playing}."
            if notes:
                text += f" ({notes[0][0].upper() + notes[0][1:]}, so I used {_LABELS[name]}.)"
            return _app.ok(text, data={"service": name})
        notes.append(why)

    return _app.fail(f"Could not play '{query}'. " + "; ".join(notes) + ".")


def setup_hint() -> str:
    """What, if anything, would make playback more reliable on this machine."""
    if not _handler_installed("spotify"):
        return "Spotify isn't installed, so songs play on Apple Music or YouTube."
    if _spotify_credentials() is None:
        return ("Spotify could be used for exact tracks too, with API credentials from an "
                "account that has Premium -- its search API refuses free accounts.")
    if _spotify_token() is None:
        return ("Spotify credentials are present but Spotify would not issue a token "
                "for them.")
    return ("Spotify credentials are configured. If its searches come back empty, the "
            "account needs Premium -- the API refuses free accounts with a 403.")


def open_music_search(query: str, service: str = "auto") -> str:
    """Opens the search results for a song, artist or album without playing anything,
    so the user can pick. Use when several tracks could be meant, or when playing
    directly did not work. service can be 'spotify', 'apple' or 'youtube'; by default
    it uses an app that is installed, or YouTube in the browser."""
    query = (query or "").strip()
    if not query:
        return _app.fail("Nothing was given to search for.")
    wanted = _SERVICE_NAMES.get((service or "auto").strip().lower(), "auto")
    if wanted == "auto":
        wanted = next((name for name, scheme in (("spotify", "spotify"), ("apple", "musics"))
                       if _handler_installed(scheme)), "youtube")
    term = quote(query, safe="")
    if wanted == "spotify" and _handler_installed("spotify"):
        target = f"spotify:search:{term}"
    elif wanted == "apple" and _handler_installed("musics"):
        target = f"musics://music.apple.com/search?term={term}"
    else:
        # Not installed: the same search on the service's website.
        target = {"spotify": f"https://open.spotify.com/search/{term}",
                  "apple": f"https://music.apple.com/search?term={term}"}.get(
            wanted, f"https://www.youtube.com/results?search_query={term}")
        opened, said = _open_in_browser(target)
        if not opened:
            return _app.fail(f"Could not open the {_LABELS.get(wanted, wanted)} results: {said}")
        return _app.ok(f"Opened {_LABELS.get(wanted, wanted)}'s results for '{query}' in the "
                       f"browser.")
    try:
        os.startfile(target)
        return _app.ok(f"Opened {_LABELS[wanted]} at the results for '{query}'.")
    except Exception as e:
        return _app.fail(f"Could not open {_LABELS[wanted]}: {e}")


def music_status() -> str:
    """Says which music services this machine can actually play from, and why not
    where it cannot. Use when playing music fails and the reason is unclear."""

    lines = [setup_hint()]
    present = [label for scheme, label in (("spotify", "Spotify"), ("musics", "Apple Music"))
               if _handler_installed(scheme)]
    missing = [label for scheme, label in (("spotify", "Spotify"), ("musics", "Apple Music"))
               if not _handler_installed(scheme)]
    lines.append("Apps that can be opened directly: " + (", ".join(present) or "none"))
    if missing:
        lines.append("Not installed: " + ", ".join(missing))
    lines.append("YouTube in the browser: " + ("available" if _have_browser()
                                              else "through the default browser"))
    last = _app.config.get("last_service") if _app is not None else None
    if last in _LABELS:
        lines.append(f"Last played on: {_LABELS[last]}")

    sessions = _sessions()
    if sessions:
        lines.append("Right now: " + "; ".join(
            f"{s['title'] or '(nothing loaded)'} [{s['status']}]" for s in sessions))
    else:
        lines.append("Right now: nothing is playing.")
    return "\n".join(lines)


# ================================================================
def register(app):
    global _app
    _app = app

    app.add_function(play_music, verify_with="now_playing", changes_screen=True)
    app.add_function(open_music_search, changes_screen=True)
    app.add_function(music_status, read_only=True)
    app.add_setting("spotify_client_id", "Spotify client ID", kind="text",
                    help="Optional. With a Spotify developer app, songs are found by exact "
                         "catalogue match instead of by search.")
    app.add_setting("spotify_client_secret", "Spotify client secret", kind="text")
    app.add_setting("preferred_service", "Play music on", default="auto", kind="choice",
                    choices=["auto", "spotify", "apple", "youtube"],
                    help="auto tries what is installed, then YouTube in the browser, and "
                         "starts with whichever played last time.")

    # "play <something>" is the request this whole plugin exists for, and it
    # is one of the most-said sentences there is. The transport controls -- a
    # bare "play" meaning resume -- belong to the windows plugin, so the
    # pattern here requires something to play.
    app.add_fastpath_rule(
        r"^(?:play|put\s+on)\s+(?P<query>[\w \-\'\.&]+?)"
        r"(?:\s+on\s+(?P<service>spotify|apple\s*music|itunes|youtube(?:\s+music)?))?$",
        "play_music", {"query": "query", "service": "service"})

    # The media session comes from the windows plugin, which loads after this
    # one, so whether it is there can only be asked once every plugin has loaded.
    def _report_ready():
        if not _media_available():
            app.log("ready, but nothing provides the media session -- I will not be "
                    "able to confirm that a track actually started")
        else:
            found = [label for scheme, label in (("spotify", "Spotify"), ("musics", "Apple Music"))
                     if _handler_installed(scheme)]
            app.log(f"ready -- {', '.join(found + ['YouTube'])}, confirmed against the "
                    f"system session")
    app.when_ready(_report_ready)
