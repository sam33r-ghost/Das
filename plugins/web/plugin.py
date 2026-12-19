"""
================================================================
WEB SEARCH - looking something up, and opening the page about it
================================================================
Most questions that need the web need a few lines of it: a date, a price, the
name of who won. Driving a real browser for that is seconds of window-opening
for something a search result already answers, so this plugin asks for results
directly, and reads pages as text when a snippet is not enough.

WHERE RESULTS COME FROM, AND WHY IN THIS ORDER

Search engines no longer answer scripts honestly. Measured from one home
connection in 2026: DuckDuckGo, Yahoo, Brave Search and Mojeek all answered
with a robot check, and Bing answered -- with results for a different query.
"rebellion of 1857" came back as results for "rebellion": a games company and
two dictionaries. A result list like that, handed to a model, is worse than
none. So:

  Wikipedia's own search API comes first wherever it fits. It is free, needs
  no key, is meant to be called by programs, and for any encyclopedic topic it
  finds the right article ("Indian Rebellion of 1857").

  A named site with its own search -- YouTube, IMDb, Reddit, GitHub -- is
  searched on that site, by opening its results page. Nothing to be blocked.

  Bing is still asked, and its results are kept only if they actually contain
  what was asked for.

  When nothing clearly matches, the search happens in the user's own browser,
  which no engine blocks, and the reply says so.

When a page has to be interacted with (logged in, clicked through, played),
that is the browser plugin's job, not this one.
"""
import re
import html
import urllib.parse

_app = None

_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept-Language": "en;q=0.9"}

# Wikipedia asks programs to say who they are, with a way to get in touch.
_WIKIPEDIA_HEADERS = {"User-Agent": "DasAssistant/1.0 (desktop assistant; "
                                    "https://github.com/sam33r-ghost/Das)"}

_IGNORED_WORDS = frozenset(("the", "and", "for", "page", "about", "article", "with", "from",
                            "what", "who", "how", "when", "where", "which", "does", "did",
                            "are", "was", "were", "is", "of", "on", "in", "to", "a", "an",
                            "me", "my", "show", "open", "find", "wikipedia", "wiki"))


def _words(text):
    """The words that decide whether a result is about the right thing."""
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if len(w) > 2 and w not in _IGNORED_WORDS}


def _hits(result, words, with_snippet=False):
    """How many of the asked-for words a result contains."""
    title, snippet, link = result
    haystack = f"{title} {link} {snippet if with_snippet else ''}".lower()
    return sum(1 for w in words if w in haystack)


# ================================================================
# SOURCES
# ================================================================
def _search_wikipedia(query, wanted):
    import requests
    response = requests.get("https://en.wikipedia.org/w/api.php", params={
        "action": "query", "list": "search", "srsearch": query, "srlimit": wanted,
        "format": "json", "srprop": "snippet"}, headers=_WIKIPEDIA_HEADERS, timeout=10)
    response.raise_for_status()
    found = []
    for hit in response.json().get("query", {}).get("search", []):
        title = hit.get("title", "")
        snippet = html.unescape(re.sub(r"<[^>]+>", "", hit.get("snippet", "")))
        link = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        found.append((f"{title} - Wikipedia", snippet, link))
    return found


def _bing_link(href):
    """Bing wraps results in a click-tracking redirect; this unwraps it."""
    if "bing.com/ck/a" not in href:
        return href
    try:
        import base64
        query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        encoded = (query.get("u") or [""])[0]
        if encoded.startswith("a1"):
            encoded = encoded[2:]
            return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
    except Exception:
        pass
    return href


def _search_bing(query, wanted):
    import requests
    from bs4 import BeautifulSoup
    response = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en"},
                            headers=_HEADERS, timeout=12)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    found = []
    for block in soup.select("li.b_algo"):
        title_el = block.select_one("h2 a")
        if not title_el:
            continue
        snippet_el = block.select_one(".b_caption p") or block.select_one("p")
        found.append((title_el.get_text(" ", strip=True),
                      snippet_el.get_text(" ", strip=True) if snippet_el else "",
                      _bing_link(title_el.get("href", ""))))
        if len(found) >= wanted:
            break
    return found


def _relevant(found, words):
    """
    Results that say what was asked for: every word of a short query, two thirds
    of a long one. Engines that answer a script with results for part of the
    query -- "rebellion" for "rebellion of 1857" -- are filtered out here.
    """
    if not words:
        return list(found)
    need = len(words) if len(words) <= 3 else (2 * len(words) + 2) // 3
    return [r for r in found if _hits(r, words, with_snippet=True) >= need]


def _search(query, wanted):
    """(results, problems): Wikipedia's matches first, then Bing's relevant ones."""
    words = _words(query)
    found, problems = [], []
    for name, source in (("Wikipedia", _search_wikipedia), ("Bing", _search_bing)):
        try:
            results = source(query, wanted)
        except Exception as e:
            problems.append(f"{name}: {e}")
            continue
        # Only what is plainly about the thing asked for, judged on the title
        # and the summary: "Indian Rebellion of 1857" never says "sepoy" in its
        # title, but its summary does. For "weather in delhi today" Wikipedia
        # has nothing that passes, which is right.
        relevant = _relevant(results, words)
        if name != "Wikipedia" and results and not relevant:
            problems.append(f"{name} answered with results about something else")
        known = {r[2] for r in found}
        found += [r for r in relevant if r[2] not in known]
    return found[:wanted], problems


_last_browser_search = [0.0]
BROWSER_SEARCH_GAP = 45.0           # seconds; a model retrying would otherwise flash page after page


def _search_in_browser(query):
    """The results page in the user's own browser, as text -- which no engine blocks.
    At most one every BROWSER_SEARCH_GAP seconds: it is visible, and a model that
    rephrases its search four times should not open four pages."""
    import time
    if not (_app.has("browser_open") and _app.has("browser_get_page_text")):
        return None
    if time.time() - _last_browser_search[0] < BROWSER_SEARCH_GAP:
        return None
    _last_browser_search[0] = time.time()
    opened = _app.call("browser_open", url="https://www.bing.com/search?q="
                       + urllib.parse.quote_plus(query))
    if getattr(opened, "ok", None) is False or str(opened).lower().startswith(
            ("could not", "failed", "error")):
        return None
    text = str(_app.call("browser_get_page_text", max_chars=3500))
    return text if len(text.strip()) > 80 else None


def web_search(query: str, results: int = 5) -> str:
    """Searches the web and returns the top results as titles, snippets and links,
    without opening a browser window. Use this to look up any fact, name, date, price
    or piece of news before answering. Follow with read_webpage only when a result's
    snippet does not already answer the question. To OPEN or SHOW a page about
    something, use open_search_result instead -- it searches and opens in one step."""
    query = " ".join(str(query or "").split())
    if not query:
        return _app.fail("There was nothing to search for.")
    # A small brain asked "which browser do I like?" searched the web for
    # "<the user's name> preferred browser". The web does not know them, and
    # the search sends their name to the engines; what Das remembers does.
    user = str(getattr(_app.settings, "USER_NAME", "") or "")
    if len(user) >= 3 and re.search(rf"\b{re.escape(user)}\b", query, re.IGNORECASE):
        return _app.fail(f"That is about {user}, which the web cannot answer. Answer from what "
                         f"you remember about them, or ask them.")
    wanted = max(1, min(int(results or 5), 10))
    found, problems = _search(query, wanted)
    if found:
        lines = [f"{n}. {title}\n   {snippet}\n   {link}"
                 for n, (title, snippet, link) in enumerate(found, start=1)]
        return _app.ok(f"Web results for '{query}':\n" + "\n".join(lines))
    seen = _search_in_browser(query)
    if seen:
        return _app.ok(f"The search engines would not answer a program, so I searched for "
                       f"'{query}' in your browser. The results page says:\n{seen}")
    detail = f" ({'; '.join(problems)})" if problems else ""
    return _app.fail(f"No useful results came back for '{query}'{detail}.")


# ================================================================
# OPENING THE PAGE ABOUT SOMETHING
# ================================================================
# Sites people name when they ask for "the X page about Y", and the domain a
# result on that site has.
_SITE_DOMAINS = {
    "wikipedia": "wikipedia.org", "wiki": "wikipedia.org", "youtube": "youtube.com",
    "imdb": "imdb.com", "reddit": "reddit.com", "github": "github.com",
    "stackoverflow": "stackoverflow.com", "stack overflow": "stackoverflow.com",
    "britannica": "britannica.com", "linkedin": "linkedin.com", "quora": "quora.com",
    "medium": "medium.com", "twitter": "x.com",
}

# Sites with a search of their own: opening it there cannot be blocked, and
# shows the user the site's real results.
_SITE_SEARCH = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "imdb": "https://www.imdb.com/find/?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "github": "https://github.com/search?q={q}",
    "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
    "britannica": "https://www.britannica.com/search?query={q}",
}

_SITE_NAMES = {"youtube": "YouTube", "imdb": "IMDb", "reddit": "Reddit", "github": "GitHub",
               "stackoverflow": "Stack Overflow", "stack overflow": "Stack Overflow",
               "britannica": "Britannica"}

_REFERENCE_SITES = ("wikipedia.org", "britannica.com")


def _best_result(found, domain, query="", with_snippet=False):
    """
    The result on the named site, if there is one. Otherwise the result that
    holds the most of what was asked for -- in its title and address, and its
    summary too when with_snippet -- then anything but a disambiguation page,
    then reference sites, then the order they came in.

    The summary matters for Wikipedia: "Indian Rebellion of 1857" never says
    "sepoy mutiny" in its title, but its summary does, and the page whose title
    does is the disambiguation list nobody wants to land on.
    """
    if domain:
        for result in found:
            if domain in urllib.parse.urlparse(result[2]).netloc.lower():
                return result
    words = _words(query)

    def score(item):
        position, result = item
        host = urllib.parse.urlparse(result[2]).netloc.lower()
        return (_hits(result, words, with_snippet),
                "disambiguation" not in result[0].lower(),
                any(site in host for site in _REFERENCE_SITES), -position)
    return max(enumerate(found), key=score)[1]


def _open_url(link):
    """Opens a link where the user will see it. None on success, else why not."""
    if _app.has("browser_open"):
        # Das's own window in the user's browser, so it can carry on from
        # there ("scroll down", "click the second link").
        opened = _app.call("browser_open", url=link)
        failed = getattr(opened, "ok", None) is False or str(opened).lower().startswith(
            ("could not", "failed", "error", "nothing provides"))
        if not failed:
            return None
    try:
        import os
        os.startfile(link)                       # the default browser
        return None
    except Exception as e:
        return f"Could not open {link}: {e}"


def _opened(link, title, how=""):
    problem = _open_url(link)
    if problem:
        return _app.fail(problem)
    return _app.ok(f"Opened {title}{how} ({link}).", data={"url": link, "title": title})


def open_search_result(query: str, site: str = "") -> str:
    """Finds the page about something and opens it in the browser, in one step. Use
    this whenever the user asks to open, show, pull up or go to a page, article or
    website about a topic -- 'open the Wikipedia page for the 1857 rebellion', 'show
    me the IMDb page for Inception'. Give the topic as query, and the site if they
    named one (wikipedia, youtube, imdb, reddit...). Better than web_search followed
    by opening a link yourself."""
    query = " ".join(str(query or "").split())
    site = " ".join(str(site or "").lower().split())
    if not query:
        return _app.fail("There was nothing to look for.")
    words = _words(query)

    # 1. A site with a search of its own: its results page, on the site itself.
    if site in _SITE_SEARCH:
        link = _SITE_SEARCH[site].format(q=urllib.parse.quote_plus(query))
        return _opened(link, f"{_SITE_NAMES.get(site, site.title())}'s results for '{query}'")

    # 2. Wikipedia, when it was asked for, or when an article is plainly about
    #    the thing: every word that was asked for is in its title.
    try:
        articles = _search_wikipedia(query, 5)
    except Exception:
        articles = []
    if articles:
        best = _best_result(articles, "", query, with_snippet=True)
        # Asked for by name, or every word is in the title -- not merely in the
        # summary, or "python decorators" would open an article about syntax.
        if site in ("wikipedia", "wiki") or (words and _hits(best, words) >= len(words)):
            return _opened(best[2], best[0])

    # 3. The web, keeping only what is about the thing.
    domain = _SITE_DOMAINS.get(site, site if "." in site else "")
    search_for = query if not site or site in query.lower() else f"{query} {site}"
    found, _problems = _search(search_for, 8)
    if found:
        best = _best_result(found, domain, query)
        on_site = not domain or domain in urllib.parse.urlparse(best[2]).netloc.lower()
        if on_site and (not words or _hits(best, words) >= len(words)):
            return _opened(best[2], best[0])

    # 4. Nothing clearly the one: the results themselves, in the user's browser,
    #    where they are real -- rather than guessing and opening the wrong page.
    link = "https://www.bing.com/search?q=" + urllib.parse.quote_plus(search_for)
    return _opened(link, f"the search results for '{search_for}'",
                   how=" -- no single page clearly matched, so pick from these")


def read_webpage(url: str, max_chars: int = 4000) -> str:
    """Reads a web page and returns its main text, without opening a browser window.
    Use it to answer a question from a page -- after web_search when a result's
    snippet is not enough, or when the user gives you a link to read. Not for when
    they want to see the page: open it with open_search_result or the browser. It
    cannot log in or click; use the browser for that."""
    import requests
    from bs4 import BeautifulSoup

    url = str(url or "").strip()
    if not url:
        return _app.fail("No address was given.")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    try:
        response = requests.get(url, headers=_HEADERS, timeout=15)
        response.raise_for_status()
    except Exception as e:
        return _app.fail(f"Could not open {url}: {e}")

    kind = response.headers.get("Content-Type", "")
    if "html" not in kind and "text" not in kind:
        return _app.fail(f"{url} is not a web page ({kind or 'unknown type'}).")

    soup = BeautifulSoup(response.text, "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "aside",
                     "form", "svg"]):
        tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    title = (soup.title.get_text(strip=True) if soup.title else "") or url
    lines = [line.strip() for line in root.get_text("\n").splitlines()]
    text = "\n".join(line for line in lines if len(line) > 1)
    limit = max(500, int(max_chars or 4000))
    if len(text) > limit:
        text = text[:limit] + f"\n... [the page continues; {len(text) - limit} more characters]"
    if not text.strip():
        return _app.fail(f"{url} has no readable text -- it may need a real browser.")
    return _app.ok(f"{title}\n{url}\n\n{text}")


def register(app):
    global _app
    _app = app
    app.add_function(web_search, read_only=True)
    app.add_function(read_webpage, read_only=True)
    app.add_function(open_search_result, changes_screen=True)

    app.add_fastpath_rule(
        r"^(?:google|search\s+(?:the\s+web|online|the\s+internet)\s+for|look\s+up)\s+(?P<query>.+)$",
        "web_search", {"query": "query"})

    # "Open the page for X" is one obvious job -- search, open the best result
    # -- and a small model left to chain web_search into opening a link would
    # instead search again, or read the page aloud. So these go straight there.
    sites = r"wikipedia|wiki|imdb|youtube|reddit|github|britannica"
    page = {"query": "query", "site": "site"}
    verbs = r"(?:open|show(?:\s+me)?|pull\s+up|bring\s+up|go\s+to|find)"
    app.add_fastpath_rule(          # open the (wikipedia) page for X
        rf"^{verbs}\s+(?:the\s+|a\s+)?(?:(?P<site>{sites})\s+)?(?:page|article|entry|website|site)"
        rf"\s+(?:for|about|on|of)\s+(?P<query>.+)$", "open_search_result", page)
    app.add_fastpath_rule(          # show me X on imdb / open the X wikipedia page
        rf"^{verbs}\s+(?:the\s+)?(?P<query>.+?)\s+(?:on\s+)?(?P<site>{sites})"
        rf"(?:\s+(?:page|article|entry))?$", "open_search_result", page)
    app.add_fastpath_rule(          # X wikipedia page
        rf"^(?P<query>.+?)\s+(?P<site>{sites})\s+(?:page|article|entry)$",
        "open_search_result", page)
    app.add_fastpath_rule(          # show me the X page -- two words or more, so
        # "open the settings page" is still Windows' business
        rf"^{verbs}\s+(?:the\s+)?(?!the\b)(?P<query>\S+(?:\s+\S+)+?)\s+(?:page|article)$",
        "open_search_result", {"query": "query"})

    app.add_playbook(
        "look something up",
        ["look up", "search for", "what is", "who is", "when did", "how much", "weather",
         "news", "google", "price", "find out"],
        "1. web_search for a quick factual answer -- titles and snippets, no window.\n"
        "2. Only if no snippet answers it, read_webpage on the most relevant result.\n"
        "Answer from what you actually read, and say so if the results do not contain "
        "the answer.")
    app.add_playbook(
        "open a page about something",
        ["page", "article", "wikipedia", "website", "site for", "pull up", "show me"],
        "1. open_search_result with the topic (and the site, if one was named) -- it "
        "finds and opens the right page in the browser in one step.\n"
        "Do not web_search over and over, and do not read_webpage: the user wants to see "
        "the page, not hear it.")
    app.log("ready -- search and read without opening a window")
