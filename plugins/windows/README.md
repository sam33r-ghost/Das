# Windows

Launches apps, opens Settings pages, and reads and controls whatever is
actually playing — by **asking the operating system**, never by driving its
interface.

## What it provides

| Function | |
|---|---|
| `open_app(name)` | launch by the shell identifier Windows keeps for every installed app |
| `list_installed_apps(contains)` | what is actually installed |
| `refresh_app_list()` | rebuild the catalogue after installing something |
| `now_playing()` | what is playing, from which app, playing or paused |
| `media_play_pause()` / `media_next_track()` / `media_previous_track()` | |
| `volume_up(steps)` / `volume_down(steps)` / `toggle_mute()` | |
| `open_windows_setting(page)` | 55 Settings pages by name |

## Why none of this drives a UI

**Opening an app** used to mean: press Start, type a name, wait for a search
index to guess, press Enter, hope. Four fragile steps, ~2 seconds, and a
different answer depending on what Windows Search felt like ranking first that
day. Windows keeps a launch identifier for every installed application — 387 on
the machine this was written on. Launching by that identifier is exact, cannot
open the wrong app, and takes about 20ms.

**Controlling playback** used to mean pressing media keys and hoping the right
window had focus. Media keys are a *broadcast*: they reach whichever player
Windows last decided was in charge, which is not always the one you meant.
SMTC — the contract behind the volume-key overlay — names the player and acts
on that exact session, whatever has focus. The keypress stays only as a
fallback for players that never register a session, and when it is used the
tool **says so**, because a silent fallback hides the fact that the command may
have reached a different player.

**Changing a setting** used to mean clicking through the Settings app. Every
page has an `ms-settings:` address.

### The pattern, for whoever adds the next one

Ask whether Windows publishes an interface for this. It usually does — a
protocol handler, a shell namespace, a WinRT class, a PowerShell cmdlet. Reach
for the accessibility tree only when the answer is genuinely no, and for OCR
only when the answer is no twice.

## Two subtleties preserved from the original

**`Spotify` is ambiguous.** It is both an installed program and a browser
shortcut to its web player, under the same name. A launch id that is a file
path outranks a browser extension, so you get the application. Within a tier,
the shorter name wins — `Spotify` beats `Spotify Web Helper`.

**Playback status and metadata are fetched separately.** They used to share one
`try/except`, so a track with no title threw away the *status* too, and a
player that was demonstrably playing reported `unknown`. Plenty of things that
play have no title: a bare `.wav`, a video call, a game.

## Fast path

This plugin contributes 13 rules — volume, transport, `now_playing`, app
launching, settings pages. These are the most-said sentences in the whole
assistant, and the ones where waiting a second for a model to rediscover that
"volume up" means volume up is most obviously silly.

They used to live in the core `fastpath.py` table. They moved here with the
capability, and the assertions that they route correctly moved with them — so
a plugin cannot quietly reroute `mute` to something that mutes more than the
audio without a test noticing. `fastpath.py` now holds only the mechanism:
sentence cleaning, compound rejection, name validation, and confirming the
target tool would really run.

## What is deliberately not here

Locking, sleeping, shutting down and restarting. They belong in their own
plugin, so a capability containing `shutdown_system` can be switched off on its
own without also losing the ability to open Settings.

## Tests

16 checks. Almost every function here has a visible side effect — launching an
app, changing the volume, skipping a track — so **nothing in the suite launches,
opens or changes anything**. What is tested is the *decision* each tool would
make: which app it resolved to, which settings address it picked, what it read
from the media session. That is where the bugs were. The one call that would
really do something is replaced for the duration of the check and asserted on.

```bash
python selftest.py
```
