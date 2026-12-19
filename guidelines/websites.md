---
id: websites
title: Websites and the browser
when: website, websites, site, web page, webpage, browser, tab, tabs, link, url, log in, sign in, youtube, gmail, github, reddit, amazon, flipkart, netflix, instagram, facebook, twitter, linkedin, chatgpt, google docs, google drive, .com, www, http, like, subscribe, star, upvote, add to cart, comment
tools: browser_do, browser_go_to, open_search_result, browser_click, browser_type, browser_look, browser_select, browser_get_page_text, browser_status, browser_refresh, browser_search_google, browser_list_tabs, browser_switch_tab, browser_go_back, browser_restart_with_debugging
avoid: desktop_find_and_click, desktop_click_item_by_index, desktop_type_item_by_index, desktop_map_active_window, map_window_by_ocr, click_at, type_text_into_active_window, browser_click_item_by_index, browser_list_clickable_items
priority: 1
---

## Do it like this
1. Anything to do on a website beyond opening it -- like a video, subscribe, star a repo, find a product, add to cart, fill in a form: browser_do(goal=<the request, in the user's words>). One call: it searches, clicks and types until the goal is met, and says what it did.
2. Just open a site: browser_go_to(url='github.com') -- an address, or a known name like 'youtube' or 'gmail'.
3. Open the page about a topic on a known site: open_search_result(query='rn-svnit', site='github').
4. One quick action on the page already open: browser_click(target='Subscribe'), browser_type(target='Search', text=..., submit=True), browser_select(target='Sort by', option=...).
5. See the page: browser_look() lists its buttons, links and boxes with their state. Read its words: browser_get_page_text().
6. The browser is the user's own Brave, so their sites are already signed in.

## If it fails
1. browser_do asked something -- to sign in, or for a yes before buying, sending, posting or deleting: ask the user exactly that.
2. The user says yes to what browser_do asked about: browser_do(goal=<the same goal>, allow=<the name of that button>).
3. browser_click found nothing by that name: browser_look(focus=<a word or two>), then browser_click with the exact name or its ref.
4. The page did not load or looks wrong: browser_status(), then browser_refresh() or browser_go_to(...) again.
5. Brave cannot be controlled: ask the user before calling browser_restart_with_debugging().

## Ask the user when
- A site needs signing in, a password, or a payment.
- browser_do stops to ask before buying, paying, sending, posting or deleting.

## Never
- Never open a website with open_app or desktop_open_app.
- Never use the desktop window skills on a web page -- the browser has its own.
- Never type passwords, card numbers or other secrets.
