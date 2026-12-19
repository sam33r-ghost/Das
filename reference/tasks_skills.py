"""
PARKED - the two capability functions that used to live in tasks.py.

app_search drives desktop applications and web_search scrapes DuckDuckGo.
Neither is orchestration, so neither belongs in the core planner; both are
waiting to be rebuilt as proper plugins with tests. Kept here verbatim so the
rebuild has the working original to check itself against.

This file is NOT imported by anything. See plugins/README.md.
"""
import controls


# ================================================================
# SKILLS - the sequences a small model cannot be trusted with
# ================================================================
_MUSIC_APPS = {
    "apple music": "Apple Music", "applemusic": "Apple Music",
    "itunes": "iTunes", "spotify": "Spotify",
    "music": None,  # resolved from controls.DEFAULT_MUSIC_APP
}

# Apps where a keyboard shortcut is the most reliable way into the search box,
# because their search field is drawn rather than exposed as a control.
_SEARCH_SHORTCUTS = {
    "spotify": ("ctrl", "l"),
    "apple music": ("ctrl", "f"),
    "itunes": ("ctrl", "f"),
    "file explorer": ("ctrl", "e"),
    "explorer": ("ctrl", "e"),
}


def _looks_like_search_box(element) -> bool:
    name = (element.get("name") or "").lower()
    if element.get("type") == "Edit":
        return True
    return any(word in name for word in ("search", "find", "what do you want"))


def app_search(app_name: str, query: str, wait_seconds: int = 3) -> str:
    """Opens a desktop application, finds its search box, searches for something
    and returns the numbered list of what is then on screen. Use this for any
    "find/play X in <app>" request -- playing a song in Apple Music or Spotify,
    finding a setting, searching a folder. It replaces the whole sequence of
    opening the app, waiting for it, locating the search field and typing, which
    is where multi-step attempts usually go wrong. Follow it with
    desktop_click_item_by_index on whichever numbered result is the right one."""
    import desktop
    from actions import press_hotkey, send_to_clipboard
    import pyautogui

    resolved = _MUSIC_APPS.get((app_name or "").lower().strip(), app_name)
    if resolved is None:
        resolved = getattr(controls, "DEFAULT_MUSIC_APP", "Apple Music")
    resolved = resolved or app_name

    opened = desktop.desktop_open_app(resolved)
    if "Could not launch" in opened:
        return opened
    time.sleep(max(0, float(getattr(controls, "APP_SETTLE_SECONDS", 1.5))))

    listing = desktop.desktop_map_active_window()
    typed = False

    # 1. A real search field in the accessibility tree is the cleanest route.
    for index, element in enumerate(desktop._last_elements):
        if _looks_like_search_box(element):
            result = desktop.desktop_type_item_by_index(index + 1, query, submit=True)
            typed = not result.startswith("Failed")
            break

    # 2. Otherwise the app's own search shortcut, which works even when the
    #    field is custom-drawn and invisible to UI Automation.
    if not typed:
        shortcut = _SEARCH_SHORTCUTS.get(resolved.lower())
        if shortcut:
            press_hotkey("+".join(shortcut))
            time.sleep(0.6)
            try:
                pyautogui.FAILSAFE = False
                send_to_clipboard(query)
                time.sleep(0.15)
                pyautogui.hotkey("ctrl", "a")
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.2)
                pyautogui.press("enter")
                typed = True
            except Exception as e:
                return f"Opened {resolved} but could not type into it: {e}"

    # 3. Last resort: an on-screen label that says "search".
    if not typed:
        clicked = desktop.desktop_find_and_click("search")
        if not clicked.startswith(("Nothing matching", "Failed")):
            time.sleep(0.4)
            try:
                pyautogui.FAILSAFE = False
                send_to_clipboard(query)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.2)
                pyautogui.press("enter")
                typed = True
            except Exception:
                typed = False

    if not typed:
        return (f"Opened {resolved} but could not find anywhere to search. "
                f"Here is what is on screen:\n{listing}")

    time.sleep(max(1.0, float(wait_seconds)))
    results = desktop.desktop_map_active_window()
    return (f"Searched {resolved} for '{query}'. What is on screen now:\n{results}\n"
            "Pick the number that best matches what was asked for and click it with "
            "desktop_click_item_by_index.")


def web_search(query: str, results: int = 5) -> str:
    """Searches the web and returns the top results as titles, snippets and
    links, without opening a browser window. Use this to look up any fact,
    name, date, price or piece of news before answering. Follow with
    browser_go_to and browser_get_page_text only when a full page is needed."""
    import urllib.parse
    import requests
    from bs4 import BeautifulSoup

    try:
        response = requests.get(
            f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(query)}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=12,
        )
        soup = BeautifulSoup(response.text, "html.parser")
    except Exception as e:
        return f"Could not reach the search engine: {e}"

    found = []
    for block in soup.select(".result")[: max(1, int(results)) * 2]:
        title_el = block.select_one(".result__a")
        snippet_el = block.select_one(".result__snippet")
        if not title_el:
            continue
        title = title_el.get_text(" ", strip=True)
        snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
        link = title_el.get("href", "")
        if "uddg=" in link:  # DuckDuckGo wraps the real URL in a redirect
            try:
                link = urllib.parse.unquote(link.split("uddg=")[1].split("&")[0])
            except Exception:
                pass
        found.append(f"{len(found) + 1}. {title}\n   {snippet}\n   {link}")
        if len(found) >= int(results):
            break

    if not found:
        return f"No results found for '{query}'."
    return f"Web results for '{query}':\n" + "\n".join(found)


