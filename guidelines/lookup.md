---
id: lookup
title: Looking things up, and opening pages about a topic
when: ip address, public ip, look up, google, search the web, search online, find out, what is, who is, who was, when did, when is, where is, how much, how many, weather, forecast, news, headlines, price, prices, score, scores, latest, wikipedia, imdb, britannica, article, page about, page for, page on, pull up
tools: web_search, read_webpage, open_search_result, browser_search_google, create_tool
---

## Do it like this
1. A question to answer (a fact, news, the weather, a price, a score): web_search(query=...), then answer from the snippets.
2. Only if no snippet answers it: read_webpage(url=...) on the most relevant result. When the results are sites that SHOW the answer ("What is my IP", a weather site, a converter), that is the moment: open one with read_webpage instead of searching again.
3. Answers that come straight from a plain address: the public IP is read_webpage(url='https://api.ipify.org'); the weather is read_webpage(url='https://wttr.in/<city>?format=3').
4. "Open / show me / pull up the page about X": open_search_result(query='X'), with site='wikipedia' (or imdb, youtube, github) when one was named. It finds and opens the right page in one step.
5. "Search for X" with nothing to answer: browser_search_google(query='X') shows the results in the browser.

## If it fails
1. web_search finds nothing useful: try once more with fewer, plainer words -- once, not again and again.
2. open_search_result cannot pick one page: it opens the results instead -- say so.
3. Still nothing: say you could not find it. Never make an answer up.
4. Something asked for often (the weather, a price, a score) that searching cannot answer: offer to make a skill for it with create_tool(what_it_should_do=...).

## Never
- Never call web_search again and again with slightly different words.
- Never web_search the user's own name or details -- use what you remember about them.
- Never answer news, prices, weather or scores from memory -- look them up.
- Never read a page aloud when they asked to see it -- open it.
