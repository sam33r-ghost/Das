"""
PARKED - the self-test checks for capabilities that are now plugins.

These verified the windows and music layers: that the installed-app
catalogue is populated, that a lookup is instant, that the media session
is readable, that the settings pages resolve, and that a music search
finds the right track. All of them are still the right checks -- they just
belong beside the plugin they test, as plugins/<id>/test_plugin.py, rather
than in the core suite.

Move each one across as its plugin is rebuilt.
This file is NOT imported by anything.
"""
import time

import controls




# ================================================================
# WINDOWS INTEGRATION
# ================================================================
def _app_catalogue_is_populated():
    import windows

    found = windows.apps()
    if len(found) < 20:
        return "fail", f"only {len(found)} apps found -- the shell enumeration failed"
    return "pass", f"{len(found)} installed apps known"




def _app_lookup_is_instant():
    """The catalogue costs 1.3s to build and must never be built on demand."""
    import windows

    windows.apps()                                  # ensure it is loaded
    started = time.time()
    for _ in range(50):
        windows.find_app("notepad")
    each = (time.time() - started) / 50
    if each > 0.01:
        return "fail", f"{each * 1000:.1f}ms per lookup -- the cache is not being used"
    return "pass", f"{each * 1000:.2f}ms per lookup"




def _app_lookup_prefers_the_real_program():
    """
    A browser shortcut to a web app carries the same name as the program.

    Spotify is installed twice on a machine with the Brave PWA: once as a real
    executable and once as an extension shortcut. Opening the wrong one looks
    like the assistant ignoring you.
    """
    import windows

    entry = windows.find_app("spotify")
    if entry is None:
        return "skip", "Spotify is not installed"
    if "_crx_" in entry["id"]:
        return "fail", f"resolved to the browser shortcut: {entry['id']}"
    return "pass", f"spotify -> {entry['id'][:48]}"




def _media_session_is_readable():
    """Reading what is playing must be fast, and must never raise."""
    import windows

    started = time.time()
    sessions = windows.playing()
    spent = time.time() - started
    if spent > 0.5:
        return "fail", f"reading media sessions took {spent * 1000:.0f}ms"
    if not isinstance(sessions, list):
        return "fail", f"expected a list, got {type(sessions).__name__}"
    if not sessions:
        return "pass", f"nothing playing, answered in {spent * 1000:.0f}ms"
    return "pass", f"{len(sessions)} session(s) in {spent * 1000:.0f}ms"




def _settings_pages_resolve():
    """Every page in the table must be a real ms-settings address, not a guess."""
    import windows

    missing = [name for name, uri in windows.SETTINGS_PAGES.items() if not uri]
    if missing:
        return "fail", f"no address for: {missing[:5]}"
    return "pass", f"{len(windows.SETTINGS_PAGES)} settings pages addressable"




# ================================================================
# MUSIC
# ================================================================
def _music_lookup_finds_the_right_track():
    """
    The search step, without playing anything.

    This is the part that used to be done by reading a page, and it is the part
    that has to be exactly right: the wrong identifier plays the wrong song
    just as confidently as the right one plays the right one.
    """
    import music

    cases = [("blackbird beatles", "blackbird", "beatles"),
             ("creep radiohead", "creep", "radiohead")]
    wrong = []
    for query, want_title, want_artist in cases:
        found = music.search_apple(query)
        if found is None:
            return "skip", f"could not reach the music search for {query!r}"
        # Exact title, not a substring. 'Creep (Acoustic)' contains 'creep'
        # and is the wrong recording; a loose check passed it for a while.
        if found["title"].strip().lower() != want_title:
            wrong.append(f"{query!r} -> {found['title']!r}")
        elif want_artist not in found["artist"].lower():
            wrong.append(f"{query!r} -> artist {found['artist']!r}")
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(cases)} lookups returned the right track"




def _music_stops_before_starting():
    """
    Playing a new track must pause the current one first.

    This is a source check rather than a playback one, because the suite must
    not start blasting music. It is here because the invariant is not obvious
    and is easy to delete: over a five-song run WITHOUT it, only the two
    attempts that happened to start from silence worked, and the other three
    silently left the previous song playing while reporting failure. With it,
    ten out of ten.
    """
    import music

    source = inspect.getsource(music.play_via_web)

    # Anchor on the navigation ITSELF, not on the name -- the first mention of
    # browser_go_to is the import at the top of the function, so splitting on
    # the name looks at the docstring and concludes the pause is missing.
    navigation = source.find("browser_go_to(url)")
    pausing = source.find('media("pause")')

    if pausing == -1 or navigation == -1:
        return "fail", "play_via_web no longer pauses before navigating"
    if pausing > navigation:
        return "fail", ("play_via_web navigates before pausing what is already "
                        "playing; new tracks will not start")
    return "pass", "the current track is stopped before a new one is requested"




def _music_reports_what_it_can_do():
    """The status tool must name real handlers, not assume they exist."""
    import music

    state = music.music_status()
    if "Can be opened directly:" not in state:
        return "fail", "music_status does not report which players are installed"
    return "pass", state.splitlines()[-2] if len(state.splitlines()) > 1 else state
