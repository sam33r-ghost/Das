# Browser

Drives **your own Brave**, in one tab of its own that stays in the background,
with your logins, cookies and extensions intact.

22 functions: navigation, search, reading a page, listing what is clickable and
clicking it by number, tab switching.

## Two hard problems, solved once

This plugin is a port rather than a rewrite. Both of these were solved
painfully and neither is obvious enough to want to rediscover.

### Playwright's sync API is not thread-safe

Every object it returns — `Page`, `ElementHandle` — is tied to the OS thread
that created it. Touching one from another thread raises
`greenlet.error: cannot switch to a different thread`. The assistant spins up a
brand-new QThread for *every* user command, so `browser_open()` and
`browser_click_item_by_index()` land on different threads as a matter of
course.

So every Playwright call is funnelled through one dedicated, long-lived worker
thread that owns the browser for the life of the app. Public functions enqueue
work and block for the result.

Every job is time-boxed. If a page wedges — one that never fires `load`, a
native dialog swallowing input, a browser killed mid-call — the caller gets a
sentence instead of blocking forever, and the worker is marked *poisoned* so
the next call builds a clean one. The original did a bare `done.wait()` with no
timeout, which is how a single stuck page could freeze the whole assistant
permanently.

### One tab of its own, in the background

An isolated profile is logged out of everything, which makes most real requests
impossible. But attaching over CDP and calling `new_page()` puts the automation
tab in front of whatever you are working in, and a window of its own (the
previous answer) was raised over your work on every job.

So Das keeps **one tab** in your real profile:

- It is created with CDP `Target.createTarget` and `background: true`, so it
  opens behind the tab you are on and never comes to the front.
- Its id is saved as `automation_tab` in this plugin's `data.json`. Every
  session, after a restart of Das too, finds that tab again instead of opening
  another. Only once you close it is a new one made.
- A hidden tab is not drawn, and Playwright's clicks wait for animation frames
  that never come: an ordinary click timed out after 8 s. Focus emulation
  (`Emulation.setFocusEmulationEnabled`) on that one tab makes it behave as if
  it were on screen: the same click takes 0.02 s, and the tab you are looking
  at stays the one you see.
- A link that would open a new tab is followed in Das's tab instead, and a
  tab that Das's tab opens anyway (`window.open`) is folded back into it.
  Tabs you open yourself are never touched.

`browser_switch_tab` works in one of *your* tabs without bringing it to the
front. `browser_close` closes Das's tab and forgets it.

## Reading a page

A page is read the way a screen reader reads it (`_SNAPSHOT_JS`), because
sites already describe themselves that way, and keep it accurate, for people
who cannot see them:

- **role** — button, link, textbox, checkbox, tab… from ARIA, or from the tag.
  An element made clickable by script alone (a `<div>` with a pointer cursor)
  counts too.
- **name** — the accessible name: `aria-labelledby`, `aria-label`, a `<label>`,
  `alt`, placeholder, and only then the text. YouTube's Like button is "like
  this video along with 1,164,148 other people", not its counter "1.2K", which
  is what the older listing showed.
- **state** — pressed, checked, expanded, selected, disabled, what a box holds.
- **ref** — `e12`, stamped on the element for as long as it lives.

The whole page is read, through open shadow roots. These come first:

- an open dialog (only its contents, when it blocks the page)
- what appeared since the last look, marked *(new)*
- what matches the job at hand
- the boxes to type into

"The second result" means the second card: the ancestor most repeated among
its siblings is the list, and a card's first link is its result. A thumbnail
and a title linking to one address count as one. Reading YouTube takes about
50 ms.

Likes and comments hide from a reader in five common ways, and each is handled:

- **an icon button with no name** (a bare heart) is named from what the site's
  code calls it: an svg title, `data-testid`, its id or class words, so it reads as
  `"like (icon)"`. Hashed class names are ignored.
- **content built only when scrolled to** (YouTube's comments, reviews, the rest
  of a feed): a target that is not found sends the page down a screen at a time,
  reading it again each time, until it turns up or the page ends.
- **a box you click before you can type** ("Add a comment..."): it is read as
  clickable, and typing into it clicks it first, then types into the editor that
  appears.
- **buttons shown only on hover** (Reply, More actions) are listed as
  `[shows on hover]`, and the row is hovered before the click.
- **iframes** (comment widgets, embedded forms) are read too. Their refs carry
  the frame, like `f2e7`.

After an action, the report also says what **text** appeared ("new text on the
page: 'Lovely shots!'"). A posted comment often adds no new control, only words.
Without this, the report said "nothing visibly changed", which invites posting
the comment a second time.

`browser_look` shows it. `browser_click`, `browser_type` and `browser_select`
find their target by name, with no model involved, and report what the action
changed. That report is how pop-ups and sign-in prompts get noticed. The same
layer is shared as `surface` for `navigator.py`'s `browser_do`, which does a
whole job on a site in one call.

The older numbered tools (`browser_list_clickable_items`,
`browser_click_item_by_index`, `browser_map_dom`…) are now read through the
same snapshot. They are hidden from the model, which uses the tools above,
and still callable by name, so recordings that use them keep working.

## Configuration

Read through `_setting()`: this plugin's own `data.json` first, then your
`controls.py`, then the default. That ordering is what lets someone install
this from a community list and point it at their browser without editing a core
file they did not write.

Keys: `BRAVE_PATH`, `BRAVE_USER_DATA_DIR`, `BRAVE_PROFILE_DIRECTORY`,
`BROWSER_MODE` (`attach` / `isolated`), `BROWSER_DEBUG_PORT`,
`BROWSER_ON_RUNNING_BRAVE` (`restart` / `ask` / `isolated`), and the four
timeouts.

## Fast path

One rule: `go to <url>`. Everything else either needs a page already open or
depends on what is on it, and a regex can know neither — the point of a browser
session is that it has state, and the fast path is stateless by design.

## Tests

**No check in the default suite opens a browser you can see.** A test run that
hijacks the foreground or restarts Brave is a test run nobody does twice, and
the SAFE rule in `selftest.py` exists for exactly that reason. The two
page-reading checks use Playwright's own Chromium, headless, with a throwaway
profile and a page written into it. Nothing appears on screen, and your Brave
and your accounts are never touched. Without that Chromium, they skip.

13 checks cover what the browser is not needed for, which is most of what
actually breaks: URL and setting resolution, Brave discovery, that the CDP port
is loopback-only, that the selectors and chrome regex compile, and the worker
thread's contract — that a wedged job times out, poisons the worker and returns
a sentence. That last one runs against the **real** `run()` method with a
stand-in worker, because a test that reimplements what it is testing proves
only that it agrees with itself.

Two live checks drive a real browser and are skipped by default:

```bash
PROJECTOS_TEST_BROWSER=1 python selftest.py
```

Be aware: if Brave is already running *without* the automation port and
`BROWSER_ON_RUNNING_BRAVE` is `restart`, these will close and reopen it. Set it
to `ask` first if that would be disruptive.
