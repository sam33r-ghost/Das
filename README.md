<div align="center">

# Das

**A local-first AI assistant that operates your Windows PC.**

It opens apps, clicks through native windows, works in your own signed-in
browser, moves files, sets alarms and plays music, from a sentence typed or
spoken. When it can't do something yet, it learns how, and every new skill is
tested before you approve it.

![Windows 11](https://img.shields.io/badge/Windows-11-0078D4?logo=windows11&logoColor=white)
![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Runs locally](https://img.shields.io/badge/runs%20locally-Ollama%20%C2%B7%20Qwen%203.5-8A2BE2)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

![Das: a request planned into steps, each checked as it runs](docs/demos/das-demo.gif)

<sub>An animated walkthrough of the interface (<a href="docs/demos">docs/demos</a>), not a screen capture.</sub>

</div>

---

**Das** (दास, "servant" in Hindi) runs on your own machine with a free local
model, or with any cloud model you have a key for. Three ideas shape it:

- **Any model, for any job.** The brain you talk to, the planner, the auditor
  that checks each step, the builder that writes new skills, and the eyes that
  read the screen are separate roles. Each can be a local model (Ollama, LM
  Studio) or ChatGPT, Claude, Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI
  or Together, and you can switch between two messages.
- **It learns what it can't do yet.** Describe a job and the builder writes a
  skill. Show it once and it records one. Or keep a multi-step task that
  worked. A strong cloud model can write a skill once; a free local model then
  runs it as often as you like.
- **Nothing runs unreviewed.** Every capability is a plugin. Plugins, new
  skills and recordings stay switched off until you've read and approved them.
  Approval is tied to a fingerprint of the code, so changing a single byte
  sends it back for review.

## Contents

[Quick start](#quick-start) ·
[What it can do](#what-it-can-do) ·
[Measured, not promised](#measured-not-promised) ·
[How it works](#how-it-works) ·
[Teaching it new skills](#teaching-it-new-skills) ·
[Safety](#trust-and-safety) ·
[Engineering notes](#engineering-notes) ·
[Project layout](#project-layout) ·
[Testing](#testing) ·
[Limitations](#limitations)

---

## Quick start

**Double-click `Setup.exe`** in the Das folder. A single window with a
progress bar installs everything for your user account, and needs no
administrator rights:

1. **Python 3.13** from python.org, if you don't have it
2. **Das's packages**, into a `.venv` of its own (about 3 GB; 5 GB with the GPU libraries)
3. **The GPU speech libraries**, on NVIDIA PCs
4. **Ollama**, and the **AI model that fits your graphics card** (2 to 6 GB)
5. **`Das.exe`**, plus a Start menu shortcut (and a desktop one if you tick the box)
6. **The settings preset** for your hardware

Then click **Launch Das**. Every step checks before it acts, so a stopped
install carries on where it left off, and running Setup again on a working
install changes nothing.

Prefer a terminal? From a clone:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

[SETUP.md](SETUP.md) covers each step, how to do it all by hand, voices,
API keys and troubleshooting.

**Then try:**

| Type, or hold <kbd>Ctrl</kbd>+<kbd>B</kbd> and say | What happens |
|---|---|
| *what's my public IP* | read from the web and answered in one line, with no browser window |
| *set an alarm for 7 am tomorrow called gym* | a real Windows notification, read back from Windows' own schedule to confirm it's set; it appears under **Coming up** in the sidebar |
| *open purple rain* | there's no app by that name, so it plays the song |
| *like the latest video from Veritasium on YouTube* | done in your own Brave, where you're already signed in |
| *open Spotify, play Loser by Beck, then turn the volume down* | three steps, each checked before the next one starts |
| *make a skill that zips a folder* | the builder writes it, rehearses it on a scratch copy of your folder, and asks you to approve it |
| **Teach → Show me once**, then do a job yourself | your clicks become a skill that still works after the window has moved |

## What it can do

| Plugin | Gives Das |
|---|---|
| **windows** | Launches installed apps by their real Windows identifier, opens Settings pages directly, controls what's playing and the volume, and reads notifications and system status. It asks Windows rather than clicking through it. |
| **desktop** | Automates native apps: lists and focuses windows, maps what can be clicked, clicks and types by name, and falls back to OCR for apps with no accessibility tree. |
| **browser** | Drives your own Brave, with your logins and extensions. It reads a page the way a screen reader does (names, roles and states), acts by name, and reports what each action changed. |
| **web** | Searches and reads pages without opening a browser window, and opens "the Wikipedia page for…" in one step. |
| **files** | Reads, writes, moves, copies, searches and organises files in your *real* Desktop, Downloads and Documents (which are somewhere else when OneDrive backs them up). Deletes go to the Recycle Bin. |
| **music** | Plays a named song after looking it up in a real catalogue, then checks with Windows what actually started. Uses Spotify or Apple Music if installed, otherwise YouTube. |
| **alarms** | Alarms, reminders and timers as Windows notifications, checked against Windows' own schedule. Understands "7am tomorrow", "in 20 minutes" and "next friday at 3pm". |
| **code** | Writes and runs short Python scripts and shell commands, for anything with a loop, a calculation or many files. |
| **input** | Keyboard, mouse and clipboard. Recordings replay through it. |
| **example** | A working template that uses every part of the plugin API. |

Anyone can write a plugin: a folder with a manifest and a Python file. See the
[plugin guidelines](docs/PLUGIN_GUIDELINES.md), the
[API reference](plugins/README.md) and [sharing on Community](docs/COMMUNITY.md).

---

## Measured, not promised

Every capability has a suite in [testbench/](testbench/README.md) that runs it
for real: local test websites in a throwaway browser, a scratch folder, a test
window, and live Windows. Every run is recorded in
[testbench/SCORECARD.md](testbench/SCORECARD.md), so a regression shows up as
a number, not a hunch. Model suites repeat each case, because a small model
that's right two times in three is a bug a single try won't catch.

These numbers come from a laptop RTX 3060 (6 GB), with every role on the local
**Qwen 3.5 4B**:

| Suite | Result |
|---|---|
| Picking the right skill for a request | **93/93** tries (31 cases taken from real requests that once went wrong, 3 tries each) |
| Whole jobs on websites (like, search, add to cart; never post or buy without a yes) | **11/11** |
| Recorded jobs replayed (window moved, dropdown choice, Enter key, real Calculator) | **21/21** |
| Browser and Windows skills | **25/26** (the miss: Calculator closed slower than a live check waited) |
| Alarms set, found in Windows' schedule, and cancelled | **3/3** |
| New skills written by the builder, judged by what's on disk afterwards | **78%** of tries, with **0 false claims** of success |
| Speech recognition, 5 seconds of speech | **0.08 s** on the GPU, 1.6 s on the CPU |

The builder line is the one to read closely. A 4B model can't always write a
working skill, but when it fails, it says so. A skill that "worked" is checked
against the disk, not against what Das reports.

```powershell
python -m testbench all --model qwen3.5:4b    # about 8 minutes; adds --live for the real-PC checks
```

---

## How it works

```
  voice / text ─▶ ui/ (Qt window) ─▶ agent.py ── one conversation turn
                                        │
                ┌───────────────────────┼─────────────────────────┐
                ▼                       ▼                         ▼
          fastpath.py              tasks.py                   brains/
          regex → skill            plan · select · run        one door to every model:
          ~50 ms, no model         audit · recover            roles, providers, fallbacks
                │                       │                         │
                └──────────┬────────────┘            Ollama · OpenAI-compatible
                           ▼                         Claude · Gemini · plugins
                     registry.py ── the one place that knows what Das can do
                           │            (trust.py: approvals by fingerprint)
     ┌──────────┬──────────┼───────────┬─────────────┬──────────────┐
     ▼          ▼          ▼           ▼             ▼              ▼
  plugins/   skills    recordings/  toolsmith.py  community/     guard.py
  one folder (plugin   steps you    the builder:  catalogue,     no writes to
  per skill  folders)  recorded     drafts        safe install   its own source
```

### One message, start to finish

1. **Instant commands** go straight to their skill, with no model involved:
   "volume up", "open notepad", "remember that…". When one fails ("open
   youtube" finds no such app), the failure is passed to the brain along with
   the other ways to do it.
2. **Several jobs in one sentence** go to the task engine. If they all happen
   on websites, they go to the browser's own loop instead.
3. **Conversation** ("thanks", a joke, a question it can answer itself) gets
   no skills at all. Offered skills, a small model will use one on anything,
   so this is decided before the model sees the message.
4. **Everything else** goes to the brain, along with the skills that are
   relevant and the [guidelines](guidelines/README.md) for that kind of job.
   Guidelines are short Markdown files that say which skill to use, the backup
   routes when it fails, and what "done" looks like.
5. **When one skill did the whole job** and already said so in a plain
   sentence, that sentence is the reply. On a local model that saves a whole
   model call.

### Multi-step tasks

*"Open Spotify, play Loser, then turn the volume down a bit"* is three jobs,
and the third only makes sense if the second worked.

1. **Plan.** The planner writes the steps, the skill each is expected to use,
   and what will be true once it has worked.
2. **Select and run.** Each step gets one call, with the earlier results in
   view, so step three can use what step one found.
3. **Audit,** cheapest check first: the skill's own answer (`app.ok` or
   `app.fail`), then a read-only check it names (after *play*, ask *what's
   playing*), then the auditor model, given the evidence.
4. **Recover,** in order: retry if it looks like timing, repair the call with
   the error in view, switch to a different skill, re-plan the rest, or ask
   you. A failed step is never reported as done.

### Any model, for any job

| Role | Does | Called | A good choice |
|---|---|---|---|
| **Brain** | talks with you and picks skills | every message | fast: a local Qwen, Gemini Flash, GPT-5 mini |
| **Planner** | splits big requests into steps | per task | the brain (default), or something stronger |
| **Auditor** | checks each step really worked | when a result is unclear | the planner (default) |
| **Builder** | writes and polishes new skills | rarely | your strongest model: Claude, GPT-5, Gemini Pro |
| **Vision** | describes the screen | per screen question | the brain if it can see, or a small vision model |

Every role can list fallback models, which take over when one is rate-limited
or down. History is stored in a neutral format, so a conversation can move
between providers mid-chat. Every call's tokens are counted per role, and
**Models → Usage** shows the last seven days. Hardware presets set it all up in
one click:

| Preset | Fits | Brain | Hearing |
|---|---|---|---|
| **Light** | any PC | Qwen 3.5 2B | Whisper tiny, CPU |
| **Balanced** | NVIDIA, 4 to 8 GB | Qwen 3.5 4B | Whisper base, GPU |
| **Performance** | NVIDIA, 12 GB+ | Qwen 3.5 9B | Whisper small, GPU |
| **Cloud** | any PC with a key | the best cloud model you have a key for | Whisper tiny, CPU |

### Websites, in your own browser

A page is read the way a screen reader reads it, covering the whole page in
about 50 ms on YouTube:

```
e152 button "like this video along with 1,164,148 other people" [not pressed]
e7 combobox "Search" [value "loser tame impala"]
e48 link "Tame Impala - Loser (Official Video) · 4:28"
```

`browser_do(goal)` does a whole job with its own small loop. Each step sends
about 1,500 tokens and gets about 20 back (one action as JSON). For a goal that
changes something, only the page showing the change counts as done: opening
the video isn't liking it.

| Never without asking you | Never at all |
|---|---|
| buy, pay, send, post, comment, delete, unsubscribe; like, follow or subscribe unless you asked | type a password or card details, or sign in for you |

---

## Teaching it new skills

When Das can't do something, it says so in one sentence and offers three ways
forward. Each ends in a draft you can read, try, edit or send back with notes.

| Way | What happens |
|---|---|
| **Describe it** | The builder writes the skill as readable steps (or as Python), using skills you already have. |
| **Show me once** | You do the job while Das watches. Each click is recorded as *the control it was on*, not as screen coordinates, so it survives the window moving. |
| **From a task** | A multi-step task that worked becomes one skill. No model needed. |

**How the builder checks its own work.** A draft is run against your actual
request before you see it. A skill that changes files is rehearsed on a
**scratch copy** of the folders involved, and mended there as many times as
it needs. It then runs **once** on the real files, so a fix that takes three
tries never moves your files three times. The result is judged twice: by an
auditor reading every step's output, and by a listing of what actually changed
on disk, which outranks what the skill claims. A skill that can't be kept to a
copy is never re-run after it has changed something.

**Skills made of steps** can be opened and edited in the step editor. A step
can use a skill, pause, wait for text to appear, *look and choose* ("the row
that is the song I asked for"), check that something worked, or run a short
Python script. Every step can retry, carry on, or hand itself to the assistant
when it fails.

---

## Trust and safety

- **Nothing new runs until you approve it,** whether it's a plugin, a
  generated skill, a recording or a community download. Unapproved plugins are
  never imported; the review screen reads their source instead.
- **Approval is a fingerprint of the code.** Change one byte and the plugin
  goes back to review.
- **Approvals live where the assistant can't write.** They're kept in
  `config/trust.json`, which sits outside every folder Das's own tools can
  read or write, so a model with a file tool can't approve its own work.
- **The assistant may not rewrite the assistant.** `guard.py` blocks writes to
  Das's own source, scripts that target it, and typing into an editor that has
  it open.
- **Secrets stay put.** API keys live in Windows Credential Manager, and no
  tool can read them.
- **Deletes go to the Recycle Bin.** Always.
- **Cloud means cloud.** With a cloud model in a role, what that role sees goes
  to that provider. Local models send nothing anywhere.

To be plain about it: the guard is an in-process check on the tools, not a
sandbox. It stops accidents and confused models, which are the real risk. It
won't stop a determined attacker.

---

## Engineering notes

A few problems found by measuring, and how they were fixed. Each one now has a
test case that keeps it fixed.

- **"It said it worked."** Early skills from the builder reported success
  without doing anything. Now skills are judged by their effects: the testbench
  checks the disk, a failing file operation returns `app.fail` instead of a
  polite sentence, and the builder's own check gets a listing of what really
  changed. False claims went from three in one run to **zero** in every run
  since.
- **Mending a skill used to repeat its side effects.** Each try of a draft
  that moves files moved them again. Drafts that change files now rehearse on a
  scratch copy and run once for real. Anything that can't be confined to a copy
  is never run twice.
- **The 9B model was slower than the 4B on a 6 GB card,** about 10 tokens a
  second against 70. Ollama had quietly put half of the 9B on the CPU.
  **Models → This PC** now shows how much of each model fits on the card.
- **Every Qt app was invisible to recording.** Clicks on controls with ids
  starting `QApplication.` were taken to be clicks on Das itself (Das is a Qt
  app too) and dropped. Das's own windows are now recognised by Das's own
  class names.
- **Dropdown choices were recorded as the wrong control.** The recorder
  identifies a clicked control off the input thread, so no clicks are lost. But
  a dropdown's list closes on release, so by then the cursor was over whatever
  sat underneath. Identification now starts when the button goes down.
- **Replays were slow for no reason.** The UI automation library sleeps half a
  second after every focus and every click by default. Without them a click
  takes 0.2 s instead of 2 s, and a five-step job replays in 1.2 s, down from 10.
- **Speech recognition was 20× slower than it needed to be.** Whisper's
  engine needs its own CUDA libraries, which weren't installed or on the DLL
  search path, so it ran on the CPU. A 5-second clip now takes 0.08 s on the
  GPU, down from 1.6 s.
- **Alarms "set" but invisible.** Windows' Clock app only lists its own alarms,
  so an alarm Das set looked missing. Das now reads Windows' notification
  schedule back after setting one, fails if the alarm isn't there, and lists
  upcoming alarms in its own sidebar.

---

## Project layout

```
assistant.py        entry point (or Das.exe / Setup.exe, built from launcher/)
agent.py            one conversation turn
brains/             every model behind one interface: providers, roles, presets, usage
tasks.py            the task engine: plan, select, run, audit, recover
navigator.py        browser_do: a job on a website, one look and one action at a time
toolsmith.py        the builder: drafts, rehearsal on a copy, checks, install
macros.py           recording and running skills made of steps
inputrecorder.py    watching your clicks and typing, as controls not coordinates
registry.py         every skill, plugin and recording, and whether it may run
trust.py            approvals by fingerprint
guard.py            the assistant may not rewrite the assistant
fastpath.py         regex → skill, no model on the hot path
guidelines/         how each kind of job is done, one Markdown file per job
plugins/            one folder per capability
speech/             hearing (Whisper and cloud) and voices (Windows, Piper, Kokoro, Edge, OpenAI)
ui/                 the PyQt6 window: one file per page
setup_das.py        first-run checks (used by Setup.exe and install.ps1)
testbench/          suites that run Das for real, reports, and the scorecard
tests/              unit tests: no network, no models, no real plugins
controls.py         every default, commented (your changes go to config/settings.json)
```

## Testing

| Command | What it does | Time |
|---|---|---|
| `python -m unittest` | 235 unit tests of the logic, with stand-in models and no network | about 3 s |
| `python selftest.py` | the real tools against this PC; anything with side effects is checked for shape only | about 25 s |
| `python -m testbench` | browser, Windows, alarm and recorder suites, no model | about 30 s |
| `python -m testbench all --model qwen3.5:4b` | everything, including the model suites, repeated for pass rates | about 8 min |
| `python -m testbench scorecard` | rebuilds [SCORECARD.md](testbench/SCORECARD.md) from the run history | instant |

The testbench never touches your accounts, settings or files. Websites are
served from 127.0.0.1 into a throwaway browser profile, file jobs run in a
temporary folder, and approvals and memory are swapped for temporary copies.
`--live` adds real-PC checks that undo themselves (an alarm days ahead, the
volume up one step and back). Replays that move the mouse only run when the PC
has been idle for 20 seconds.

## Limitations

- **Windows only.** It relies on UI Automation, Windows notifications and the
  Windows shell.
- **A small local model has limits.** The 4B picks the right skill reliably,
  but writes a working new skill about four times in five. A stronger model as
  the builder does better, and the skill it writes then runs on the local
  model for free.
- **The safety guard isn't a sandbox** (see [Trust and safety](#trust-and-safety)).
- **The browser plugin expects Brave.** Point `BRAVE_PATH` in `controls.py` at
  Chrome to use that instead.

## License

[MIT](LICENSE)
