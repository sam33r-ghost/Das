---
id: apps
title: Opening, switching and closing apps
when: open, launch, start, close, quit, exit, switch to, app, apps, application, program, install, installed, uninstall, notepad, calculator, paint, file explorer, word, excel, powerpoint, outlook, teams, discord, steam, vs code, vscode, pycharm, chrome, brave, edge, firefox, spotify, whatsapp, telegram, zoom, vlc, obs
tools: open_app, browser_go_to, list_installed_apps, desktop_open_app, desktop_focus_window, close_app, smart_open, refresh_app_list, desktop_list_windows, play_music
---

## Do it like this
1. Open an app: open_app(name='Notepad'). Exact and quick.
2. Open an app to work inside it: desktop_open_app(app_name='Notepad') -- it waits until the window is ready.
3. Switch to an app that is already open: desktop_focus_window(title_keyword='Notepad').
4. Close an app: close_app(app_name='Notepad'). It closes politely, so unsaved work can still be saved.
5. Not sure whether it is an app, a file or a website: smart_open(target=...).
6. Is it installed? list_installed_apps(contains='spot').

## If it fails
1. "No installed app called X" and X is a song, artist or album ("open purple rain"): play_music(query=X) plays it. Not a web search.
2. "No installed app called X" and X is a website or web service (YouTube, Gmail, WhatsApp, Instagram, Netflix, ChatGPT, Spotify, Google Docs): browser_go_to(url='youtube') opens it in the browser. Tell the user it opened in the browser.
3. Otherwise find its real name with list_installed_apps(contains=<part of the name>), then open_app with that name.
4. Installed a moment ago: refresh_app_list(), then try again.
5. Not installed, and no website or song fits: say it is not installed. Do not open something else instead.

## Stop when
- close_app(...) finds nothing by that name running: it is already closed -- say so.

## Never
- Never open a website with open_app or desktop_open_app.
- Never open an app by clicking through the Start menu or typing into Windows search.
- Never close an app the user did not name.
