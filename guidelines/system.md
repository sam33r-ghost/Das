---
id: system
title: Windows settings and the PC itself
when: settings, setting, wifi, wi-fi, bluetooth, display, brightness, night light, dark mode, battery, cpu, ram, memory usage, disk, storage, notification, notifications, remind, reminder, timer, alarm, windows update, performance
tools: open_windows_setting, get_system_status, send_notification, set_alarm, set_reminder, set_timer, list_alarms, cancel_alarm, open_app
---

## Do it like this
1. A Windows Settings page: open_windows_setting(page='bluetooth') -- wifi, bluetooth, display, sound, battery, notifications, windows update, privacy and so on.
2. How the PC is doing (processor, memory, battery, disk): get_system_status().
3. A note in the corner of the screen, right now: send_notification(title=..., message=...).
4. Alarms, reminders and timers: set_alarm(time='4 pm tomorrow'), set_reminder(time=..., message=...), set_timer(duration='10 minutes'); list_alarms() and cancel_alarm(which=...). Windows rings them even when Das is closed. Never open the Clock app to set one.
5. send_notification cannot wait -- it shows its note at once. It is not a reminder.

## If it fails
1. The page is not known: open_windows_setting(page=<a simpler word>), or open the Settings app itself with open_app(name='Settings').

## Never
- Never change security settings yourself (firewall, antivirus, accounts, passwords, execution policy) -- open the page and let the user decide.
