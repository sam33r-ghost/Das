---
id: inside-apps
title: Working inside a desktop app
when: click, button, menu, type in, type into, field, text box, search box, search bar, search in, inside, dialog, checkbox, tick, toolbar, in the app, in the window
tools: app_search, desktop_map_active_window, desktop_click_item_by_index, desktop_type_item_by_index, desktop_find_and_click, desktop_read_window, desktop_scroll, desktop_focus_window, desktop_open_app, map_window_by_ocr, press_hotkey, click_at
---

## Do it like this
1. Search inside an app ("find X in Spotify", "search Y in Settings"): app_search(app_name=..., query=...) opens it, searches and lists what is shown, in one call. Then click the result by its number.
2. Otherwise bring the app to the front with desktop_open_app(app_name=...) or desktop_focus_window(title_keyword=...), then desktop_map_active_window() for a numbered list of everything on screen.
3. Act on a number: desktop_click_item_by_index(index=3), or desktop_type_item_by_index(index=2, text='hello', submit=True).
4. When you know a button's label: desktop_find_and_click(name_keyword='Save').
5. To read what the app shows: desktop_read_window().
6. After every click or typing that changes the screen, map again before using numbers.

## If it fails
1. The item is not in the list: desktop_scroll(direction='down'), then map again.
2. The list is empty or makes no sense (games, unusual apps): map_window_by_ocr() and use its numbers.
3. A keyboard shortcut does it (ctrl+f find, ctrl+s save, ctrl+n new): press_hotkey(keys='ctrl+f').
4. The wrong window was in front: desktop_focus_window(title_keyword=...), then map again.
5. Last resort: click_at(x=..., y=...) at a position read from the screen.

## Never
- Never use these skills on a web page -- the browser has its own.
- Never reuse numbers from an older listing.
- Never type into a window you have not brought to the front.
