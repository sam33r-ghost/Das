# Desktop

Automates native Windows applications: opens and focuses windows, maps what is
clickable, and clicks or types into it by number.

10 functions. Ported rather than rewritten — the two-tier strategy below is the
whole value of this module and it was arrived at by watching the single-tier
version fail.

## Why the obvious version does not work

The first implementation used UI Automation, walked the tree, and clicked
things. It worked on a couple of Win32 apps and nothing else, for four
separate reasons:

- **It mapped the wrong window.** `GetForegroundControl()` returns whatever has
  focus — and while the user is typing a command, that is the assistant's own
  chat window. It listed its own text box and reported that Spotify had nothing
  in it.
- **COM was never initialised on the calling thread.** Every command runs in a
  fresh QThread and UI Automation is a COM API, so those calls were undefined
  behaviour.
- **It walked the tree unpruned.** Reading a property off a UI element is a
  cross-process call and a real app has tens of thousands of them. The tool
  looked hung and the agent gave up.
- **It assumed every app has an accessibility tree.** Electron and CEF apps —
  Spotify, Discord, Slack — build one only when they detect a screen reader,
  and games, installers and custom-drawn UIs never do.

## Two tiers

| | |
|---|---|
| **Tier 1** | UI Automation, pruned, bounded by *both* a wall-clock budget and a node count |
| **Tier 2** | OCR — when a window exposes nothing useful, read the screen and make every visible label a target at real coordinates |

Both produce the same numbered list, so the model learns one workflow:

```
desktop_map_active_window → desktop_click_item_by_index / desktop_type_item_by_index
```

Tier 2 is what makes this work on *most* apps rather than a lucky subset.

### The budgets

`DESKTOP_WALK_SECONDS` (6) and `DESKTOP_MAX_NODES` (4000), whichever comes
first, plus `DESKTOP_MAX_SIBLINGS` (400) to bound fan-out — a single list view
can have thousands of children and enumerating them is a cross-process call
each. The model gets a partial list instead of a hang.

The test for this walks a synthetic tree and confirms the walk stops: it gets
through ~115,000 nodes in 300ms before the deadline cuts it off.

## Sharing the listing, and why

Every mapping publishes its elements via `app.share("last_elements", ...)`.

A recorded macro replaying *"click item 3"* has to know **which control** that
was. The numbering comes from a fresh scan every time, so the index alone means
nothing tomorrow. `macros.py` reads the descriptor back through
`registry.shared()` and re-finds the control by type and automation id.

This is what `share()` was added to the plugin API for. A tool returns a
*string* — right for the model, useless for anything needing the structure
behind it. Before this, `macros.py` reached for an ad-hoc attribute on the
plugin object, which was not part of any contract.

Only plain data is shared. **A live COM pointer belongs to the thread that
created it** and blows up when touched from the next command's thread — the
same lesson as the COM bullet above. The recorded pixel box is dropped too:
it is the part that goes stale.

An automation id beats a name when there is one, so a recording survives the
app being relabelled or used in another language.

## No fast path

Everything here depends on what is on screen *right now*, and a regex cannot
know that. "Click the second one" is meaningless without the listing that
produced the numbering.

## Tests

**Nothing in the default suite clicks, types, focuses or launches anything.**
This plugin drives the machine it runs on: a check that clicked would click
whatever the person running the suite has in front of them.

15 checks cover every decision made *before* the click — that we refuse to map
our own window, that an out-of-range or un-mapped index is refused without
touching the mouse, that a descriptor matches its own control and rejects a
near miss, that both walk budgets bite, that the listing reaches `macros`, and
that typing is refused when the target is our own source in an editor.

One live check maps a real window. It is read-only and genuinely useful, but it
costs seconds and reads whatever is in front of you, so it is opt-in:

```bash
PROJECTOS_TEST_DESKTOP=1 python selftest.py
```
