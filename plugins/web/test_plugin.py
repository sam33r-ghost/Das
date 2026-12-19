"""
Tests for the web plugin. None of them touch the network or open anything: the
sources, the browser and the opener are replaced for the length of each check,
so what is tested is everything around them -- choosing a source, throwing out
results about something else, picking the right page, and never guessing.
"""
import base64

import plugin as subject

_RESULTS = {
    "india": ("Indian Rebellion of 1857 - Wikipedia", "The Indian Rebellion of 1857 was...",
              "https://en.wikipedia.org/wiki/Indian_Rebellion_of_1857"),
    "company": ("Rebellion | Official Rebellion website", "Games developer.",
                "https://rebellion.com/"),
    "dictionary": ("REBELLION | English meaning - Cambridge", "Rebellion: violent action...",
                   "https://dictionary.cambridge.org/dictionary/english/rebellion"),
}


def _swapped(**replacements):
    """Replaces module attributes; returns a function that puts them all back."""
    originals = {name: getattr(subject, name) for name in replacements}
    for name, value in replacements.items():
        setattr(subject, name, value)

    def restore():
        for name, value in originals.items():
            setattr(subject, name, value)
    return restore


def _never_opens():
    """Stand-ins for everything that would put something on screen."""
    opened = []

    def record(link):
        opened.append(link)
        return None
    return opened, {"_open_url": record, "_search_in_browser": lambda query: None}


def _bing_redirects_are_unwrapped():
    target = "https://example.com/a page?x=1"
    encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    wrapped = f"https://www.bing.com/ck/a?!&&p=abc&u=a1{encoded}&ntb=1"
    if subject._bing_link(wrapped) != target:
        return "fail", f"unwrapped to {subject._bing_link(wrapped)!r}"
    if subject._bing_link("https://example.com/") != "https://example.com/":
        return "fail", "an ordinary link was changed"
    return "pass", "click-tracking links lead to the real page"


def _nothing_to_search_is_refused():
    for result in (subject.web_search("   "), subject.read_webpage(""),
                   subject.open_search_result("  ")):
        if getattr(result, "ok", None) is not False:
            return "fail", f"an empty request was not refused: {result!r}"
    return True


def _results_about_something_else_are_dropped():
    _opened, quiet = _never_opens()
    restore = _swapped(_search_wikipedia=lambda q, n: [],
                       _search_bing=lambda q, n: [_RESULTS["company"], _RESULTS["dictionary"]],
                       **quiet)
    try:
        result = subject.web_search("rebellion of 1857")
    finally:
        restore()
    if getattr(result, "ok", None) is not False or "rebellion.com" in result:
        return "fail", f"results that never mention 1857 were passed on: {result!r}"
    return "pass", "an engine answering a different question is not believed"


def _wikipedia_comes_first_and_a_broken_source_is_survived():
    def broken(query, wanted):
        raise RuntimeError("offline")

    restore = _swapped(_search_wikipedia=lambda q, n: [_RESULTS["india"]], _search_bing=broken,
                       _search_in_browser=lambda q: None)
    try:
        result = subject.web_search("rebellion of 1857")
    finally:
        restore()
    if not getattr(result, "ok", False) or "Indian_Rebellion_of_1857" not in result:
        return "fail", f"the Wikipedia result was not used: {result!r}"
    return True


def _the_page_meant_is_opened():
    opened, quiet = _never_opens()
    restore = _swapped(_search_wikipedia=lambda q, n: [_RESULTS["india"]],
                       _search=lambda q, n: ([], []), **quiet)
    try:
        result = subject.open_search_result("rebellion of 1857")
    finally:
        restore()
    if opened != [_RESULTS["india"][2]] or not getattr(result, "ok", False):
        return "fail", f"opened {opened} ({result!r})"
    return "pass", "'rebellion of 1857' opens Indian Rebellion of 1857, not a games company"


def _a_named_site_is_searched_on_that_site():
    opened, quiet = _never_opens()
    restore = _swapped(**quiet)
    try:
        subject.open_search_result("inception", "imdb")
        subject.open_search_result("tame impala loser", "youtube")
    finally:
        restore()
    if opened != ["https://www.imdb.com/find/?q=inception",
                  "https://www.youtube.com/results?search_query=tame+impala+loser"]:
        return "fail", f"opened {opened}"
    return True


def _no_clear_match_shows_the_results_instead_of_guessing():
    opened, quiet = _never_opens()
    restore = _swapped(_search_wikipedia=lambda q, n: [],
                       _search=lambda q, n: ([_RESULTS["company"]], []), **quiet)
    try:
        result = subject.open_search_result("rebellion of 1857")
    finally:
        restore()
    if not opened or "bing.com/search" not in opened[0] or "rebellion.com" in opened[0]:
        return "fail", f"opened {opened} instead of the search results"
    if "pick from these" not in str(result):
        return "fail", f"did not say it could not tell: {result!r}"
    return "pass", "an unsure match opens the results and says so"


class _Page:
    status_code = 200
    headers = {"Content-Type": "text/html; charset=utf-8"}
    text = ("<html><head><title>Kettles</title><script>var tracking = 1;</script></head>"
            "<body><nav>Home | Shop</nav><article><h1>Descaling a kettle</h1>"
            "<p>Boil equal parts water and vinegar.</p></article>"
            "<footer>Copyright</footer></body></html>")

    def raise_for_status(self):
        pass


def _a_page_is_read_as_its_main_text():
    import requests
    original = requests.get
    requests.get = lambda url, **kwargs: _Page()
    try:
        result = subject.read_webpage("example.com/kettles")
    finally:
        requests.get = original
    text = str(result)
    if not getattr(result, "ok", False):
        return "fail", f"the page was not read: {text!r}"
    if "vinegar" not in text or "tracking" in text or "Home | Shop" in text:
        return "fail", f"the main text was not separated from the rest: {text!r}"
    if "https://example.com/kettles" not in text:
        return "fail", "an address without https:// was not completed"
    return "pass", "scripts, menus and footers are left out"


CHECKS = [
    ("web: Bing links are unwrapped", _bing_redirects_are_unwrapped),
    ("web: nothing to search is refused", _nothing_to_search_is_refused),
    ("web: results about something else are dropped", _results_about_something_else_are_dropped),
    ("web: Wikipedia first, broken sources survived", _wikipedia_comes_first_and_a_broken_source_is_survived),
    ("web: the page meant is the page opened", _the_page_meant_is_opened),
    ("web: a named site is searched on that site", _a_named_site_is_searched_on_that_site),
    ("web: no clear match shows the results", _no_clear_match_shows_the_results_instead_of_guessing),
    ("web: a page is read as its main text", _a_page_is_read_as_its_main_text),
]
