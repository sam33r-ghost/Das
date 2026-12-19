# Music

Plays a named song. Three functions: `play_music`, `open_music_search`,
`music_status`.

This is the third attempt at "play a song" and the first that is not automation
of a user interface. The first drove the Apple Music web player by clicking;
the second read the page with OCR. Both worked in a demo and neither worked
twice, because a web player is somebody else's private implementation and it
changes.

## Three contracts, none involving a pixel

| | |
|---|---|
| **Finding** | a search that returns an identifier for the exact track. Apple's iTunes Search API is public and needs no key. Spotify's needs credentials. |
| **Starting** | a protocol handler. `spotify:track:<id>` and `musics://<url>` are published, documented addresses. Handing one to the shell is not automation — it is the same mechanism as clicking a link. |
| **Confirming** | SMTC, the system media session. After asking for a song, read back what is *actually* playing. |

### The confirming step is the point

Every previous version could report success while nothing played. This one asks
Windows what is coming out of the speakers and compares it to what was asked
for. If they do not match, it says so.

The match is deliberately loose — a player reports
`Blackbird - Remastered 2009` for a request of `blackbird`, and that is the
right track — but not so loose that a different song passes. Both directions
are tested.

## What it needs from other plugins

Reading the session and driving transport belong to the **windows** plugin, and
they are asked for **by name**, never imported:

```python
registry.shared("windows", "read_sessions")
registry.shared("windows", "transport")
```

These are *readers* — functions called for fresh data — not shared snapshots.
What is playing changes while you are looking at it, and `_confirm()` polls in
a loop, so a cached list would answer the same thing forever. That distinction
is now written into `app.share()`'s contract.

Browser fallback goes through `registry.call("browser_go_to", ...)`. If no
browser plugin is installed, that comes back as a sentence instead of an
ImportError.

**With no media session provider installed, this plugin says so on load** — it
cannot confirm anything started, and silently claiming success is the exact
failure the confirmation step exists to prevent.

## Two things that make playback actually repeatable

Both were found the slow way and both are preserved verbatim:

**Stop before starting.** Over a five-song run, the two that worked were the two
that started from silence. Every attempt made *while* audio was playing left the
previous track playing and reported failure. Pausing first costs a second and
makes the request idempotent.

**Blank the page between tracks.** Navigating from one Apple Music page to
another hands the request to the app's own router, which increasingly declines
to act on it — the first two songs of a session worked and everything after
silently kept playing the previous track. Going via `about:blank` tears the app
down so each track is a fresh load.

## Spotify needs Premium

The Spotify path works but is gated in a way the documentation does not make
obvious: as of 2026 the search endpoint answers `403 Active premium
subscription required` for credentials belonging to a free account. The
credentials are valid and the token is issued; only the search is refused. So
creating a developer app is not enough, and this cannot be the default route.

Credentials come from `app.config` first (`spotify_client_id` /
`spotify_client_secret`), then the environment, then the project's `keys.txt`.
A community install should not need to touch a file in the project root.

## Fast path

One rule: `play <something>` / `put on <something>`. A bare `play` means
*resume*, which is the windows plugin's transport control — this pattern
requires something to play, so the two do not collide.

## Tests

**Nothing in the default suite plays anything.** Starting a track is loud and
interrupts whatever the person running the suite is listening to.

14 checks cover the chain of decisions that ends in a track being handed to a
protocol handler. Two of them hit the real iTunes API, because a music lookup
tested only against a fixture proves nothing about whether it finds the right
song; they are read-only and skip rather than fail when offline. The
determinism check runs against a fixture instead, so it measures the *scorer*
and not what the catalogue happened to return twice.

One live check actually plays and then pauses:

```bash
PROJECTOS_TEST_MUSIC=1 python selftest.py
```

## A bug this plugin found in the core

`registry.reload()` — which imports every plugin and calls its `register()` —
used to sit in the middle of `registry.py`, *above* `call()`, `have()`,
`runnable()` and `shared()`. This plugin asked for `registry.shared()` while
registering and got `module has no attribute 'shared'`, which reads like a typo
rather than an ordering problem. `reload()` is now the last line in the file,
with a regression check here that reads the source and fails if any public
helper is defined after it.
