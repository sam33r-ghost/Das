---
id: keyboard
title: Keys, typing, the clipboard and the mouse
when: press, key, keys, shortcut, hotkey, keyboard, ctrl, alt, shift, paste, clipboard, mouse, click at, coordinates, type out, type this, scroll
tools: press_hotkey, press_key, type_text_into_active_window, set_clipboard, get_clipboard, scroll_screen, click_at, double_click_at, right_click_at
---

## Do it like this
1. A key combination: press_hotkey(keys='ctrl+s'). One key: press_key(key='enter').
2. Type into the window in front: type_text_into_active_window(text=...). When you know the field, type into it with the desktop or browser skill for that field instead.
3. The clipboard: set_clipboard(text=...), get_clipboard().
4. Scroll the window under the mouse: scroll_screen(amount=-3) -- negative scrolls down.
5. Clicking at coordinates is the last resort, because it breaks when a window moves: click_at(x=..., y=...).

## Never
- Never type or press keys when you are not sure which window is in front.
- Never press keys that close, delete or send things unless that is what was asked.
