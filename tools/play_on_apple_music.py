"""
Plays something on Apple Music, using whichever Apple Music is actually available.

This started life as a recording, and outgrew being one. A recording is a list
of steps in order; this needs to ask a question first -- is the desktop app
open, is Brave open, is neither -- and take a different route depending on the
answer. That is a program, so it is one.

THE THREE ROUTES, IN PREFERENCE ORDER

  1. The Apple Music desktop app, if a window of it is already open. It is
     already signed in, it is already the right app, and searching in it is one
     call.

  2. Brave, driven through its DOM. Going through the address bar straight to a
     search URL avoids the whole question of where the search box is and what
     the tab order happens to be that day -- which is what broke the recorded
     version of this repeatedly.

  3. Brave, not currently open, in which case it is opened first and route 2
     continues as normal.

WHY THE DOM AND NOT THE SCREEN

A browser window's accessibility tree is the browser: the address bar, the
extension buttons, 'Open Gemini in Brave'. The page inside it is not in there
at all. OCR can read the pixels, but it reads them as pixels -- it runs
neighbouring text together and cannot tell a link from a caption, which is how
'Blackbird' arrives as 'Blackbird The Beatles (The White Album) The Beatles'.
The DOM gives real link text and exact positions, so choosing between two songs
of the same name is decided on the actual titles. If the DOM is unreachable
this says so rather than falling back to guessing.

WHAT THE ASSISTANT DECIDES

Only `query`. It is whatever was asked for in plain words -- "blackbird",
"that Radiohead song", "bohemian rhapsody by queen" -- and it is used twice:
once as the search term, and once as the description the chooser matches
results against. Everything else is mechanical.
"""
from urllib.parse import quote


# Window titles that mean the desktop app is already up. Apple's app is called
# different things depending on how it was installed, and iTunes still carries
# the same library on older setups.
_APP_TITLES = ("apple music", "itunes")

# ...but a browser tab showing Apple Music is titled 'Apple Music - Web Player -
# Brave', which matches every one of those words while being nothing of the
# kind. Taking it for the desktop app would mean running app_search against a
# browser window, so anything carrying a browser's name is not the app.
_BROWSER_MARKERS = ("brave", "chrome", "chromium", "firefox", "edge", "opera",
                    "web player")

# Rows a music search returns that are never the thing you asked for. They
# score well on name matching precisely because they contain the search term.
_NOT_A_RESULT = ("search", "home", "browse", "radio", "library", "sign in",
                 "log in", "settings", "see all", "show all", "more")

# Element kinds that can never be a search result, however well they match.
#
# The search box is the trap, and it is a trap that gets *more* convincing the
# better everything else is working: it contains exactly the text that was
# typed into it, so it scores a perfect match against the query and beats the
# song that was actually being looked for. Clicking the thing you typed into is
# never the answer, so it does not get to compete.
_NOT_CLICKABLE_KINDS = ("input", "textbox", "textarea", "combobox", "searchbox")


def _setting(name, default):
    """Reads a tunable from controls.py without depending on it being there."""
    try:
        import controls
        return getattr(controls, name, default)
    except Exception:
        return default


def _skill(name, /, **arguments):
    """Calls another skill by name, as plugins do, so each call shows as a step."""
    import registry
    func = registry.FUNCTIONS.get(name)
    if func is None:
        return (f"Nothing provides '{name}' -- it may be switched off, or its plugin "
                f"may not be installed.")
    from agent import call_tool
    return call_tool(name, func, arguments)


def _open_windows():
    """The open window titles, cleaned up enough to be used as arguments.

    Titles arrive from the listing as '- <title>', and web pages fill theirs
    with characters that look exactly like ordinary ones and are not: a
    left-to-right mark at the front, and non-breaking spaces between words.
    Apple Music's tab is really 'Apple\\xa0Music', so a plain search for
    'apple music' in it finds nothing while looking like it should.
    """
    titles = []
    for line in str(_skill("desktop_list_windows") or "").splitlines():
        title = line.strip()
        if not title.startswith("-"):
            continue
        title = title.lstrip("-").strip()
        for invisible in ("‎", "‏", "​"):
            title = title.replace(invisible, "")
        title = title.replace(" ", " ").strip()
        if title:
            titles.append(title)
    return titles


def _window_open(keywords, excluding=()) -> str:
    """The first open window matching any keyword and none of the exclusions."""
    for title in _open_windows():
        lowered = title.lower()
        if any(word in lowered for word in excluding):
            continue
        if any(word in lowered for word in keywords):
            return title
    return ""


def _worth_clicking(items):
    """Drops everything that cannot be a result, so the chooser sees only results."""
    kept = []
    for number, kind, label in items:
        cleaned = (label or "").strip()
        lowered = cleaned.lower()
        kind_lower = (kind or "").lower()

        if not cleaned or len(cleaned) < 2:
            continue
        if any(bad in kind_lower for bad in _NOT_CLICKABLE_KINDS):
            continue
        # The DOM listing marks the sidebar and menus for us; a result is never
        # one of them, whatever its text says.
        if cleaned.endswith("(nav)"):
            continue
        if lowered in _NOT_A_RESULT:
            continue
        kept.append((number, kind, cleaned))
    return kept


def _prefer_songs(items):
    """
    Narrows to actual songs when the results contain any.

    Apple Music labels its results '<title> · Song · <artist>', and the same
    search returns albums, artists, playlists and music videos alongside. A
    request to play something means the song: searching 'bohemian rhapsody'
    otherwise lands on 'Bohemian Rhapsody (The Original Soundtrack)', which is
    a real result, is ranked first, and is not what was asked for.

    Only a narrowing, never an emptying -- if nothing is marked as a song the
    full list is returned and the chooser decides as before.
    """
    songs = [item for item in items if "· song ·" in item[2].lower()]
    return songs or items


def _pick_and_click(query, kind, transcript):
    """Reads the surface, chooses the best match, clicks it."""
    import surface

    found = surface.read(kind)
    items = _prefer_songs(_worth_clicking(found["items"]))
    transcript.append(f"read {len(items)} things from the {found['kind']}")

    # Results are links; the bare buttons on a music page are transport
    # controls. Nudging towards links breaks the tie between 'Blackbird · Song ·
    # The Beatles' and a stray Play button that happens to sit beside it.
    number, label, why = surface.choose(query, items, prefer_type="link")
    if number is None:
        return f"Could not pick anything: {why}"

    clicked = surface.click(number, found["kind"])
    transcript.append(f"{why}; {clicked}")
    return None


def play_on_apple_music(query: str, region: str = "in") -> str:
    """Finds and plays something on Apple Music, in the desktop app if it is open and
    otherwise in Brave. Give the song, album or artist in plain words exactly as it was
    asked for -- 'blackbird', 'bohemian rhapsody by queen'. It searches, looks at the
    real results and clicks whichever one actually matches, so it does not depend on
    results coming back in the same order every time. Use this for any request to play
    or find something on Apple Music."""
    query = (query or "").strip()
    if not query:
        return "Nothing was given to search for."

    transcript = []

    # ---- 1. the desktop app, if it is already there ----------------------
    app_window = _window_open(_APP_TITLES, excluding=_BROWSER_MARKERS)
    if app_window:
        transcript.append(f"found the Apple Music app already open ({app_window})")
        _skill("desktop_focus_window", title_keyword=app_window)
        # app_search opens, focuses, finds the search box and submits in one
        # call -- the sequence that is most of the failures when done by hand.
        _skill("app_search", app_name=app_window, query=query)
        problem = _pick_and_click(query, "desktop", transcript)
        if problem:
            return f"In the Apple Music app: {problem}\n- " + "\n- ".join(transcript)
        return (f"Playing '{query}' in the Apple Music app.\n- "
                + "\n- ".join(transcript))

    # ---- 2/3. Brave, opening it if it is not already up -------------------
    brave = _window_open(("brave", "chrome", "chromium"))
    transcript.append("Brave was already open" if brave
                      else "Brave was not open, so it is being opened")

    url = f"https://music.apple.com/{region}/search?term={quote(query, safe='')}"
    opened = str(_skill("browser_go_to", url=url))
    transcript.append(f"went to the search page: {opened[:120]}")

    # Wait for the results themselves, not for the page to say it has loaded.
    # Apple Music is a single-page app: it reports 'loaded' with an empty shell
    # and fills the results in afterwards, so a fixed pause is either too short
    # or wasted time. Waiting for the search term to actually appear is the
    # condition that matters, and it exits the moment it is true.
    # Wait for the whole query, not its first word. A single word can match
    # text left over from the previous page and return instantly, so the read
    # that follows happens against results that are about to be replaced.
    import surface
    settled = surface.wait_for(
        query, float(_setting("PAGE_SETTLE_TIMEOUT", 12.0)), "browser")
    transcript.append(settled[:120])

    # Always the DOM for a page. surface.read handles attaching, and says so
    # plainly if the browser is not in automation mode rather than quietly
    # reading pixels and returning a worse answer that looks like the same one.
    problem = _pick_and_click(query, "browser", transcript)

    if problem:
        return f"In Brave: {problem}\n- " + "\n- ".join(transcript)

    # A search result opens the song; some pages then need a nudge to start it.
    _skill("press_key", key="space")
    return f"Playing '{query}' on Apple Music in Brave.\n- " + "\n- ".join(transcript)
