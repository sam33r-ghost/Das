# Writing a plugin

Everything the assistant can *do* is a plugin. The core is the conversation,
the models, the screen reader, speech in and speech out, plus the machinery for
gaining new abilities. Files, the browser, desktop automation and music are all
plugins: all replaceable, none of them special.

This page is the reference for the plugin API (version **0.2.0**). For what
makes a plugin good to use, and the rules for listing one in the community
catalogue, read [docs/PLUGIN_GUIDELINES.md](../docs/PLUGIN_GUIDELINES.md).

Start from **Community → Create a plugin** in the app, or copy
`plugins/example/`. It is a working plugin that uses every part of the API once.

## The folder

```
plugins/your-plugin/
    manifest.json     who this is. Read before any of your code runs.
    plugin.py         the entry file. register(app) is called once.
    test_plugin.py    your proof. Run by the core self test.
    README.md         what it does, for someone deciding whether to install it.
    data.json         created for you; your settings live here.
```

Installing a plugin is putting its folder here: **Community → Install**,
**Skills → Install from file…**, or copying it in. There is no registration
step, no list to add yourself to, and no core file to edit. A new plugin is
listed straight away, switched off until it is approved (see *Approval*).

## manifest.json

```json
{
  "id": "your-plugin",
  "name": "Your Plugin",
  "version": "1.0.0",
  "minAppVersion": "0.2.0",
  "description": "One sentence a person can decide from.",
  "author": "you",
  "authorUrl": "https://...",
  "permissions": ["filesystem"],
  "entry": "plugin.py",
  "tags": ["productivity"]
}
```

`id` must be lowercase letters, digits, `-` and `_`, starting with a letter.
`version` and `minAppVersion` are `major.minor.patch`. A plugin declaring a
`minAppVersion` newer than the running core is refused with an explanation
rather than loaded and left to fail somewhere confusing. `entry` must be a
`.py` file inside the plugin's folder.

`permissions` is descriptive, not enforced. It is shown to the person approving
the plugin, next to the permissions the review screen finds in the code itself,
so a mismatch is visible. Declare it honestly. The vocabulary is in the
guidelines.

## plugin.py

```python
_app = None

def add_note(text: str) -> str:
    """Writes a short note to the user's notes file. Use this when the user
    asks you to remember or jot down something for later."""
    if not text.strip():
        return _app.fail("There was nothing to write down.")
    ...
    return _app.ok(f"Noted. Saved to {path}", data={"path": path})

def read_notes(limit: int = 10) -> str:
    """Reads back the user's most recent notes."""
    ...

def register(app):
    global _app
    _app = app
    app.add_function(add_note, verify_with="read_notes")
    app.add_function(read_notes, read_only=True)
```

Only what you register becomes a tool, so helpers can stay ordinary public
functions. Keep the registered set small. A small model chooses badly from a
long list well before it runs out of context.

### Docstrings are not documentation

The docstring is the entire basis on which the model decides whether to call
your function. First line: what it does. Then: when to use it. Google-style
`Args:` lines become the parameters' descriptions. A function without a
docstring is rejected at registration, because a tool the model can never
correctly choose is worse than no tool: it still costs room in every request.

### Return a sentence, and say whether it worked

Every tool returns a string, and that string is read aloud. No JSON, no
tracebacks, no `None`. Catch your own errors and return the problem as a
sentence. The model relays it and can often act on it.

`app.ok(text)` and `app.fail(text)` return an `Outcome`, which is a `str` with
`.ok` (and `.data` for anything structured). Everything that read your result
as a string still does, and the task engine knows for certain whether the step
worked instead of judging from the wording.

## The API

### Registering

| Call | What it does |
|---|---|
| `app.add_function(fn, name=None, *, read_only=False, verify_with=None, changes_screen=None, hidden=False)` | register a tool. The hints help multi-step tasks: `read_only` means it only looks; `verify_with` names a read-only function that shows whether this one worked; `changes_screen` makes replays pause after it. `hidden` keeps a function callable by name (recordings, plans, other plugins) but stops offering it to the model -- for one a better function has replaced. |
| `app.add_fastpath_rule(pattern, name, argmap=None)` | route a sentence (a regex) straight to a function, with no model call |
| `app.add_playbook(name, triggers, guidance)` | the older, shorter way to teach how a job using your functions is done. Prefer a `guidelines.md` (below). A playbook is used only when no guideline covers its skills. |
| `app.add_setting(key, label, default=None, kind="text", choices=None, help="")` | a setting on the Skills page. Kinds: `text`, `number`, `bool`, `choice`, `secret`. |
| `app.add_flow("name.flow.json")` | a skill made of steps, kept beside the plugin as the JSON the step editor shows |
| `app.add_brain_provider(provider)` | a language model provider (a `brains.base.Provider` subclass), usable for any role |
| `app.add_speech_engine(engine)` | a speech-to-text engine (shaped like `speech.stt.SpeechEngine`) |
| `app.add_voice_engine(engine)` | a text-to-speech engine (shaped like `speech.tts.VoiceEngine`) |

### Guidelines: how your kind of job is done

Put a `guidelines.md` beside `plugin.py`, or several files in a `guidelines/`
folder, in the format described in
[`guidelines/README.md`](../guidelines/README.md):

```markdown
---
id: notion
title: Notes in Notion
when: notion, my notes, page in notion
tools: notion_search, notion_append
---

## Do it like this
1. Find the page: notion_search(query='shopping list').
2. Add to it: notion_append(page_id=..., text=...).

## If it fails
1. Nothing found: notion_search with fewer words, then ask which page.
```

Your guidelines are handed to the brain, the planner and the auditor whenever
a request is about your kind of job. When one of your functions fails, the
"If it fails" routes are shown under the failure. A line naming a function
that is not installed is left out. The file is part of your plugin's
fingerprint, so a change to it sends the plugin back for review, the same as a
code change. A plugin cannot replace Das's `core`, `planning` or `auditing`
guidelines.

### Results

| Call | What it does |
|---|---|
| `app.ok(text, data=None)` | a result that worked |
| `app.fail(text, data=None)` | a result that did not, with the reason as the sentence |

### Reaching the rest of the system

| Call | What it does |
|---|---|
| `app.call("name", **kw)` | invoke any function by name, whoever provides it. Never raises. |
| `app.has("name")` | is that capability installed and switched on right now? |
| `app.share(key, value)` / `app.shared(key)` | publish plain data, or a reader function, for other plugins |
| `app.when_ready(callback)` | run `callback()` once every plugin has loaded: the place to check what *other* plugins provide |
| `app.guard` | the self-modification guard (see below) |
| `app.vision` | screen capture, OCR, the vision model |
| `app.surface` | read and choose from whatever is on screen, web page or native window |
| `app.settings` | the user's global config (`controls.py`), read-only by convention |
| `app.config` | your own settings, persisted to `data.json` |
| `app.secret(key)` | a `kind="secret"` setting, from Windows Credential Manager (or `keys.txt` without `keyring`) |
| `app.log(msg)` | print, tagged with your plugin id |

### Never import another plugin

This is the one rule that matters.

```python
import desktop                        # NO
from actions import browser_status    # NO

app.call("desktop_map_active_window") # yes
```

There may be no desktop plugin installed. There may be a better one under a
different id. Asking by name costs a dictionary lookup and means a replacement
plugin keeps every caller working. That indirection *is* the swappability.

Calls made with `app.call` are recorded as steps inside your function's own
step, and the chat window can open any function's steps, so what your plugin
did is always visible.

Guard every optional capability with `app.has(...)` and degrade to a sentence
rather than failing:

```python
if not app.has("read_screen_text"):
    return app.fail("I cannot read the screen: no installed plugin does that.")
```

Ask that inside your functions, or in `app.when_ready(...)`, never directly in
`register(app)`. Plugins register one at a time in folder order, so while
yours registers the plugin you are asking about may simply not have loaded
yet, and the answer would be "no" when it is really "not yet".

### If you write to disk, consult the guard

```python
refusal = app.guard.check(path, action="save to")
if refusal:
    return app.fail(refusal)
```

This is not politeness. The guard refuses paths inside the assistant's own
source. Without this check, one bad argument overwrites `registry.py`. That
has happened, from a macro replay, and left the app unable to start. **The core
self test fails any plugin that writes without consulting the guard**, so you
will find out immediately.

## Tests

`test_plugin.py` exports `CHECKS`, a list of `(name, function)`. Each returns
`True` to pass, or `("pass" | "fail" | "skip", detail)`.

```python
CHECKS = [
    ("yours: does the thing", _does_the_thing),
]
```

They run inside the core suite, `python selftest.py`, against the *live*
plugin instance, the one whose `register()` actually ran. Three rules:

- **Safe.** Never do the real thing. Point your plugin at a temp file and put
  the setting back afterwards. A test suite people are afraid to run is one
  nobody runs.
- **Fast.** Milliseconds. A slow suite stops being run before changes and
  starts being run after arguments.
- **Honest.** Return `("skip", why)` when a check genuinely cannot run. Never
  pass by default.

Copy `_writing_to_the_assistants_own_source_is_refused` from the example if
your plugin writes anything.

## Approval

A plugin arrives **switched off**. Its functions are read from its source
without importing it, so they can be shown, but none of its code runs and the
fast path will not route to it until someone opens its review (**Skills →
Review and approve**), reads the code, and approves it. Approval is per plugin,
not per function. Four decisions about one question means the fourth gets made
without reading anything.

What is approved is the exact code: a SHA-256 fingerprint of every file in the
folder that can run, plus the manifest and any step files. Change any of them
and the plugin is switched off until it is reviewed again. Mark a plugin you
are writing yourself as **I'm developing this** on the Skills page, and your
own edits load without the prompt.

That gate is the whole safety story for community code, so it is deliberately
worth the ten seconds it costs.

## What you do not get

No access to the registry, the conversation history, the models, or the Qt
window. Not because plugins are assumed hostile, but because anything exposed
here is a promise, and the internals are still being rebuilt. Ask for what you
need. The API is designed to grow.

`pluginapi.py` is the contract. Its rule is: **add freely, change nothing.**
