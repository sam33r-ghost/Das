# Code & Shell

Writes and runs Python scripts, and runs single shell commands.

This is the assistant's most capable tool. Anything with a loop, a calculation,
or more than two or three files in it should be **one script** rather than a
chain of single-purpose calls that runs out of tool hops halfway through.

## What it provides

| Function | |
|---|---|
| `run_python_script(code, timeout, working_dir)` | writes the code to a file, runs it, returns what it printed |
| `run_shell_command(command, timeout)` | one command line through `cmd.exe`, with its exit code |

## What every script gets for free

```python
import sys, os, io, shutil, glob, re, json, math, time, pathlib
from pathlib import Path
HOME, DESKTOP, DOWNLOADS, DOCUMENTS   # the user's REAL folders
```

`print()` is reconfigured to UTF-8 first. Without that, one accented or emoji
filename raises `UnicodeEncodeError` and the script dies partway through —
*after* it has already moved half the files.

The folder variables matter for the same reason they do in the files plugin: a
model writing `os.path.expanduser("~/Desktop")` is wrong whenever OneDrive is
backing the Desktop up, and the script then works perfectly on a folder nobody
can see.

## Four things that made this unreliable

Each has a check in `test_plugin.py`.

**The model sends broken JSON.** A multi-line script inside a JSON string value
is the hardest thing for a small model to emit correctly. It arrives fenced in
markdown, as a list of lines, or with newlines still escaped as literal `\n`.
All three used to reach the interpreter as a syntax error or an empty file.

**A syntax error looked like a crash.** The script is compiled before it runs,
so an unclosed brace comes back as `'{' was never closed (line 2)` — something
the model can fix in one go — rather than a traceback against a file it never
saw. Nothing is executed.

**Tracebacks pointed at the wrong lines.** The preamble means line 1 of the
model's code is not line 1 of the file. Line numbers are shifted back before
the model sees them, or it spends its next turn studying a line it did not
write.

**A hung script hung the assistant.** `subprocess.run(timeout=...)` kills only
the direct child; anything that child spawned keeps running and keeps the pipe
open, so the read never returns — on the very timeout meant to prevent it. The
whole process tree now goes, via `taskkill /T`. The check for this returns in
about two seconds where it used to take thirty.

Two smaller ones: each run gets its own temp file (the old code reused one
path, so two scripts at once overwrote each other's source and the traceback
pointed at the wrong script), and a script that printed nothing is reported as
a problem rather than as success — the model can only report what it was shown.

## The guard

Both functions call `guard.scan_code` / `guard.scan_command` and refuse
anything that names the assistant's own source *and* writes. That stops the
realistic case: a model that has hit a bug deciding, helpfully, to go and fix
`controls.py`.

**It is not a sandbox.** A script that assembles a path at runtime gets
through, because no in-process check can contain arbitrary Python handed to a
subprocess. It stops accidents and confused models — the real risk — and does
not stop anyone who can already run code.

Refusal is checked against the *normalised* source, not the raw argument,
because the model sends code fenced and escaped and the two are different
strings.

## The catastrophic-command list

`run_shell_command` refuses a short, anchored list: `format`, `diskpart`,
`vssadmin delete shadows`, `cipher /w`, `bcdedit`, whole-drive `del /s` and
`rd /s`, and `reg delete HKLM`.

Precedent for this is the old `actions.py`, which kept a `PROTECTED_PROCESSES`
set so `kill_process` could not take out `lsass`. Same idea for the shell.

It is **not** a security boundary and does not pretend to be — it is short,
anchored, and trivially written around. It exists so a model that has misread a
request is not one confident sentence away from formatting a drive. The test
also asserts it does not eat ordinary commands, because a guard that refuses
real work teaches the model its tools are unreliable, and then it improvises.

## No fast path

Deliberately. Everything here executes arbitrary code, and a regex that decides
a sentence means "run this" is a regex that will one day be wrong about it. The
second saved is not worth the machine.

## Tests

18 checks. Two of them have to actually wait for a timeout, so this plugin is
most of the suite's runtime (about 5 of 10 seconds).

```bash
python selftest.py
```
