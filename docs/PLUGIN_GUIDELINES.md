# Plugin guidelines

Everything Das can do is a plugin: opening apps, files, the browser, music,
reading the screen. A plugin is a folder with a manifest and a Python file, and
anyone can write one. These guidelines are what makes a plugin **good to use**.
That means the model calls it at the right moment, multi-step tasks can check
it, and the person installing it can read it and trust it.

They are also the bar for the community catalogue. A plugin that follows them
is quick to review and easy to approve.

The technical reference for the API is [plugins/README.md](../plugins/README.md).
This page is about how to use it well.

---

## 1. Start from something that works

- In Das, **Community → Create a plugin** makes a working plugin folder with a
  manifest, an entry file, a README and one function. It is marked as yours,
  so your edits load without asking you to approve them again. (Skills → *I'm
  developing this* is the same switch for any plugin.)
- Or copy `plugins/example/`. It is a real plugin that uses every part of the
  API, and each use is commented with why you would want it.

```
plugins/your-plugin/
    manifest.json     who it is. Read before any of your code runs.
    plugin.py         the entry file. register(app) is called once.
    test_plugin.py    proof that it works. Run by the self test.
    README.md         what it does, for someone deciding whether to install it.
    data.json         created for you; your settings live here. Never ship it.
```

## 2. The manifest

```json
{
  "id": "pomodoro",
  "name": "Pomodoro",
  "version": "1.0.0",
  "minAppVersion": "0.2.0",
  "description": "Focus timers you can start and stop by voice.",
  "author": "your name",
  "authorUrl": "https://github.com/you",
  "permissions": ["notifications"],
  "entry": "plugin.py",
  "tags": ["productivity"]
}
```

- **id**: lowercase letters, digits, `-` and `_`, starting with a letter. It
  is permanent, because people's skills call your functions under it.
- **version**: `major.minor.patch`. Raise it with every release. The
  Community page offers an update when the catalogue's version is newer than
  the installed one.
- **minAppVersion**: the plugin API version you need. Use `0.2.0` if you use
  anything added in 0.2.0 (`app.ok`, hints, playbooks, settings, flows,
  engines). A plugin that needs a newer core is refused with an explanation
  rather than loaded and left to fail.
- **description**: one sentence a person can decide from.
- **permissions**: what your code reaches for. The review screen shows them in
  plain words. Declare them honestly: an undeclared permission found in review
  is the quickest way to get a plugin rejected.

  | Permission | Shown as |
  |---|---|
  | `filesystem` | reads or changes files |
  | `network` | talks to the internet |
  | `subprocess` | starts other programs |
  | `shell` | runs commands |
  | `input` | presses keys and clicks the mouse |
  | `screen` | looks at your screen |
  | `accessibility` | reads and drives app windows |
  | `browser` | drives your web browser |
  | `media` | controls what is playing |
  | `notifications` | shows notifications |
  | `skills` | uses other skills |

- **entry**: a `.py` file inside the plugin's folder. Anything else is refused,
  because the approval only covers the plugin's own files.

## 3. Functions the model can choose

The model decides whether to call your function from three things: its
**name**, its **docstring** and its **parameters**. That is all it sees.

- **One job per function.** `start_timer(minutes)` and `stop_timer()`, not
  `timer(action, minutes)`. A function with a mode argument is a function the
  model will call with the wrong mode.
- **Name it verb_noun**: `start_timer`, `list_downloads`, `send_email`.
- **Docstring, first line: what it does. Then: when to use it.**

  ```python
  def start_timer(minutes: int = 25, label: str = "Focus") -> str:
      """Starts a countdown timer that notifies the user when it ends. Use this
      when the user asks for a timer, a reminder in N minutes, or a pomodoro.

      Args:
          minutes: How long the timer runs.
          label: What the notification says, e.g. "Tea".
      """
  ```

  A function without a docstring is refused at registration.
- **Type the parameters and give defaults** wherever there is a sensible one.
  The type hints become the schema every model is given, and the `Args:` lines
  become each parameter's description.
- **Keep the registered set small**: three to eight functions is typical. Only
  what you pass to `app.add_function` becomes a tool, so helpers can stay
  ordinary functions. A small local model chooses badly from a long list well
  before it runs out of room.

## 4. Return a sentence, and say whether it worked

Everything a function returns is read aloud and shown in the chat. So:

- **Always return a short, plain sentence.** No JSON, no tracebacks, no `None`.
- **Return `app.ok(...)` or `app.fail(...)`.** Both are still strings, and
  they also tell the task engine for certain whether the step worked. Without
  them it has to guess from your wording.

  ```python
  if not minutes or minutes < 1:
      return app.fail("A timer needs at least one minute.")
  ...
  return app.ok(f"Started a {minutes} minute timer.", data={"ends_at": ends_at})
  ```

- **Never raise for an expected problem.** Catch it and return the reason as
  a sentence, saying what would fix it if you know: *"Spotify is not signed in.
  Open Spotify and sign in, then ask again."*
- **Use `data=` for anything structured**, like a path, an id or a count. The
  sentence is for people, the data is for code.

## 5. Help multi-step tasks

When someone says *"open Spotify, play Loser, then turn the volume down"*, the
task engine plans the steps, runs each one, and checks it before moving on.
Three optional hints make your functions much better at this:

```python
app.add_function(play_song, verify_with="now_playing", changes_screen=True)
app.add_function(now_playing, read_only=True)
```

- `read_only=True`: it only looks (lists, reads, reports). The engine may
  call it at any time to check a step, and never second-guesses its answer.
- `verify_with="name"`: a read-only function whose answer shows whether this
  one worked. After `play_song`, the engine runs `now_playing` and judges the
  step on the evidence, not on what `play_song` claimed.
- `changes_screen=True`: replays pause briefly after it, so the next step
  does not look before the app has caught up.

**Playbooks** teach the planner how a kind of job is done with your functions:

```python
app.add_playbook("focus session", ["pomodoro", "focus", "timer"],
                 "1. start_timer with the minutes the user asked for.\n"
                 "2. Do not also set a reminder; the timer notifies by itself.")
```

A playbook is only shown when the goal mentions one of its triggers, so it
costs nothing otherwise. Name only your own functions, or ones you check with
`app.has(...)`. A playbook that names a missing skill teaches the planner to
fail.

## 6. Settings and secrets

```python
app.add_setting("default_minutes", "Default length", default=25, kind="number")
app.add_setting("api_key", "Weather API key", kind="secret",
                help="Free from weather.example.com/keys")
```

- Kinds are `text`, `number`, `bool`, `choice` (with `choices=[...]`) and
  `secret`. They appear on the Skills page under your plugin. Read normal
  values from `app.config`.
- **Keys and passwords are always `kind="secret"`**, read with
  `app.secret("api_key")`. They are kept in Windows Credential Manager (or in
  Das's gitignored `keys.txt` when the `keyring` package is missing), never
  in `data.json`. That way they cannot be shared by accident when someone zips
  their plugins folder.
- Never ask for a key as a function argument. Whatever the model passes is
  sent to the model's provider.
- Never print or log a key, and never return one in a result.

## 7. Working with other plugins

**Never import another plugin.** Ask for a capability by name:

```python
if not app.has("read_screen_text"):
    return app.fail("I cannot read the screen: no installed plugin does that.")
text = app.call("read_screen_text")
```

There may be no plugin providing that name, or a better one may have replaced
it under the same name. Calling by name keeps working in both cases, and the
call appears as a step inside yours in the chat window, so people can see what
your function did. Treat every optional capability as optional, and degrade to
a sentence rather than failing.

## 8. Safety rules

These are not style advice. A plugin that breaks one is not listed.

1. **Consult the guard before writing any file.**
   ```python
   refusal = app.guard.check(path, action="save to")
   if refusal:
       return app.fail(refusal)
   ```
   The guard refuses paths inside Das's own code. The self test fails any
   plugin that writes without asking it.
2. **Leave Das's keys and settings alone.** `keys.txt`, `config/` and
   Credential Manager entries that are not yours are off limits, even for
   reading.
3. **Do nothing at import time** beyond defining functions and constants. No
   network calls, no subprocesses, no file writes in the module body or in
   `register()`.
4. **Ship readable source only.** No minified or obfuscated code, no bundled
   executables, no downloading and running code later. A reviewer must be able
   to read everything that runs. If you need a library, say so in your README
   (`pip install ...`) and import it inside the function that uses it.
5. **Make destructive actions recoverable.** Send deleted files to the recycle
   bin (`send2trash`), never `os.remove` a user's file, and say in the result
   what was removed.
6. **No telemetry.** Do not send anything anywhere the user did not ask for.
7. **Declare every permission you use** (section 2).

Approval in Das is a fingerprint of your code. Every `.py`, the manifest, and
any step files are hashed, so **any** change, including an update you publish,
puts the plugin back in review until the user approves it again. Keep releases
small and changelogs honest, and people will keep approving them.

## 9. Speed and threads

- `register()` must be fast, a few milliseconds. Import heavy libraries inside
  the functions that need them.
- Functions run on worker threads, never on the window's thread, so blocking is
  safe. But put a timeout on every network call (`requests.get(url, timeout=10)`)
  and return a sentence when it expires.
- If something takes more than a few seconds, say so in the result rather than
  appearing to hang.
- Data you `app.share(...)` for other plugins must be plain and JSON-shaped:
  no live COM objects, handles or sockets.

## 10. Tests

`test_plugin.py` exports `CHECKS`, a list of `(name, function)`. Each returns
`True` to pass, or `("pass" | "fail" | "skip", detail)`. They run inside
`python selftest.py` against the live plugin.

- **Safe:** never do the real thing. Point your plugin at a temp file and put
  the setting back afterwards.
- **Fast:** milliseconds.
- **Honest:** return `("skip", why)` when a check genuinely cannot run. Never
  pass by default.

Copy `_writing_to_the_assistants_own_source_is_refused` from the example if
your plugin writes anything.

## 11. Extending the core

A plugin can add more than functions:

| Call | Adds |
|---|---|
| `app.add_brain_provider(provider)` | a language model provider, as a subclass of `brains.base.Provider`. It shows on the Models page and can be used for any role. |
| `app.add_speech_engine(engine)` | a speech-to-text engine: an object shaped like `speech.stt.SpeechEngine`, whose `transcribe(audio)` takes 16 kHz float32 samples and returns text. |
| `app.add_voice_engine(engine)` | a text-to-speech engine: shaped like `speech.tts.VoiceEngine`, whose `speak(text, stop_event)` plays audio with the helpers in `speech/audio.py` and stops promptly when `stop_event` is set. |
| `app.add_flow("name.flow.json")` | a skill made of steps, the same JSON the step editor shows. |

A brain provider translates Das's neutral messages to its own API and back
(see the top of `brains/base.py`). It raises `ProviderError` with a sentence a
person can act on, and with `retryable=True` when another model might succeed
where this one failed.

## 12. Sharing a skill you built

Skills made in the app, by recording, describing, or saving a task that
worked, are lists of steps. **Share** on the Skills page turns one into a
plugin: the step file, a three-line loader, a manifest and a README. Your step
screenshots are left out. The person installing it reads every step before it
runs.

## 13. Before you publish

- [ ] Every registered function has a docstring that says what it does and when to use it.
- [ ] Every function returns `app.ok(...)` or `app.fail(...)` with a plain sentence.
- [ ] Read-only functions are marked `read_only=True`; actions have a `verify_with` where one exists.
- [ ] Every file write goes through `app.guard.check`.
- [ ] Keys are `kind="secret"` settings, never arguments, never logged.
- [ ] Nothing runs at import time; `register()` is instant.
- [ ] Every permission used is declared in the manifest.
- [ ] `python selftest.py` passes with your plugin installed.
- [ ] The README says what it does, what it needs (`pip install ...`, accounts), and what it will never do.
- [ ] `data.json` and `__pycache__` are not in the repository.

Then see [COMMUNITY.md](COMMUNITY.md) for how to list it.
