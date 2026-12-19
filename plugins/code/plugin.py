"""
================================================================
CODE & SHELL - writing a script beats twenty tool calls
================================================================
The most capable thing the assistant has, and the one worth getting right.
Anything with a loop, a calculation, or more than two or three files in it is
one script rather than a chain of single-purpose calls that runs out of tool
hops halfway through.

THE FOUR THINGS THAT MADE THIS UNRELIABLE, AND WHAT EACH NEEDED

  THE MODEL SENDS BROKEN JSON.  A multi-line Python script inside a JSON
  string value is the single hardest thing for a small model to emit
  correctly. It arrives fenced in markdown, or as a list of lines, or with the
  newlines still escaped as a literal backslash-n. All of those used to reach
  the interpreter as a syntax error or an empty file. _normalise_code takes
  whatever actually arrived and turns it back into source.

  A SYNTAX ERROR LOOKED LIKE A CRASH.  The script is compiled before it is
  run, so an unclosed brace comes back as "'{' was never closed at line 2" --
  something the model can fix in one go -- rather than a traceback against a
  file it never saw.

  TRACEBACKS POINTED AT THE WRONG LINES.  Every script gets a preamble, so
  line 1 of the model's code is not line 1 of the file. Line numbers in the
  traceback are shifted back before the model sees them, or it spends its next
  turn studying a line it did not write.

  A HUNG SCRIPT HUNG THE ASSISTANT.  A timeout that kills only the direct
  child leaves anything it spawned running, still holding the pipe, so the
  read never returns. The whole process tree goes.

WHAT THE GUARD DOES AND DOES NOT DO HERE

Both functions ask guard.scan_code / guard.scan_command first, and both refuse
anything that names the assistant's own source and writes. That stops the
realistic case: a model that has hit a bug deciding, helpfully, to go and fix
controls.py.

It is not a sandbox, and this file will not pretend otherwise. A script that
assembles a path at runtime gets through, because no in-process check can
contain arbitrary Python handed to a subprocess. The honest summary is that
this stops accidents and confused models, which is the real risk, and does not
stop an adversary who can already run code.
"""
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time

_app = None

# Everything the script gets for free. Two jobs.
#
# print() must survive non-ASCII filenames: the default Windows console
# encoding is cp1252, so one accented or emoji filename raises
# UnicodeEncodeError and the script dies partway through -- AFTER it has
# already moved half the files.
#
# And the script must be given the REAL user folders. A model writing
# os.path.expanduser("~/Desktop") is wrong whenever OneDrive is backing the
# Desktop up, and the script then works perfectly on a folder nobody can see.
_PREAMBLE = '''# -*- coding: utf-8 -*-
import sys, os, io, shutil, glob, re, json, math, time, pathlib
from pathlib import Path
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HOME = r"{home}"
DESKTOP = r"{desktop}"
DOWNLOADS = r"{downloads}"
DOCUMENTS = r"{documents}"
# ---- the model's code begins on the next line ----
'''


def _folders():
    settings = _app.settings
    home = getattr(settings, "USER_HOME", None) or os.path.expanduser("~")
    return {
        "home": home,
        "desktop": getattr(settings, "DESKTOP_DIR", None) or home,
        "downloads": getattr(settings, "DOWNLOADS_DIR", None) or home,
        "documents": getattr(settings, "DOCUMENTS_DIR", None) or home,
    }


def _normalise_code(code) -> str:
    """
    Turns whatever the model actually sent into runnable source.

    Small models are inconsistent about this in three specific ways, and all
    three used to arrive as a syntax error or an empty file.
    """
    if isinstance(code, (list, tuple)):
        code = "\n".join(str(line) for line in code)
    code = str(code or "")

    fence = re.match(r"^\s*```[a-zA-Z]*\s*\n(.*?)```\s*$", code, re.DOTALL)
    if fence:
        code = fence.group(1)
    code = code.replace("```python", "").replace("```py", "").replace("```", "")

    # One long line whose only line breaks are the two characters \ and n.
    if "\n" not in code and "\\n" in code:
        code = code.replace("\\n", "\n").replace("\\t", "\t")

    return textwrap.dedent(code).strip() + "\n"


# A user folder written by name at the start of a string: 'Desktop/notes.txt',
# '~/Documents/x', '/Downloads/y' -- or 'Desktop' alone as the first piece of a
# join: os.path.join('Desktop', 'notes.txt'), Path('Desktop') / 'notes.txt'.
_NAMED_FOLDER = re.compile(
    r"""(?P<quote>['"])(?:~?[\\/]+)?(?P<name>desktop|documents|downloads)"""
    r"""(?:(?=[\\/])|(?P=quote)(?=\s*,|\s*\)\s*/))""", re.IGNORECASE)


def _named_folders(body, folders) -> str:
    """
    The user's folders, written by name, made into their real paths.

    The file skills take 'Desktop/notes.txt' -- so the model writes it in its
    scripts too, where it meant Desktop/Desktop/notes.txt, because a script
    runs IN the desktop. Every time, the script failed with FileNotFoundError,
    and a small model asked to fix it wrote the same path again.
    """
    def real(match):
        quote, whole = match.group("quote"), match.group(0)
        path = folders[match.group("name").lower()].replace("\\", "/")
        # 'Desktop' alone was matched with its closing quote; 'Desktop/x' without.
        return quote + path + (quote if whole.endswith(quote) and len(whole) > 1 else "")
    return _NAMED_FOLDER.sub(real, body)


def _clip(text, limit=None) -> str:
    limit = int(limit or getattr(_app.settings, "PYTHON_SCRIPT_MAX_OUTPUT", 6000))
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [{len(text) - limit} more characters]"


def _run(command, timeout, cwd=None, env=None):
    """
    Runs a subprocess and kills the whole tree if it overruns.

    subprocess.run(timeout=...) kills only the direct child. Anything that
    child spawned keeps running and keeps the pipe open, so the read never
    returns and the assistant hangs on a timeout that was supposed to prevent
    exactly that. taskkill /T takes the tree.

    Returns (returncode, stdout, stderr, timed_out).
    """
    try:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace",
            cwd=cwd, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:
        return None, "", str(e), False

    try:
        out, err = process.communicate(timeout=timeout)
        return process.returncode, out or "", err or "", False
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                           capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            process.kill()
        try:
            out, err = process.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        return None, out or "", err or "", True


# ================================================================
def run_python_script(code: str, timeout: int = 0, working_dir: str = "") -> str:
    """Writes Python code to a file and runs it, returning everything it printed
    plus any error. This is the best tool for jobs touching many files at once --
    sorting or organising a folder, bulk renaming, finding duplicates,
    summarising a spreadsheet, any loop or calculation. Prefer ONE script over
    many individual tool calls. The script already has os, shutil, glob, re,
    json and pathlib imported, and the variables HOME, DESKTOP, DOWNLOADS and
    DOCUMENTS set to the user's real folders -- use those rather than writing
    paths by hand. Always print() what you did, because what it prints is the
    only thing you can report back. Send the code as one string with real
    newlines and no markdown fences."""
    body = _normalise_code(code)

    # Checked against the NORMALISED source, not the raw argument. The model
    # sends code fenced, escaped and occasionally as a list of lines, so
    # scanning what arrived would scan a different string from the one that
    # actually runs.
    refusal = _app.guard.scan_code(body)
    if refusal:
        return refusal

    if not body.strip():
        return ("No code was received. Send the script as the 'code' argument, "
                "as a single string with real newlines.")

    # Compile first. The model's scripts are frequently one unclosed brace away
    # from valid, and a precise message is something it can act on in one go.
    try:
        compile(body, "script.py", "exec")
    except SyntaxError as e:
        pointer = ""
        if e.text:
            pointer = f"\n    {e.text.rstrip()}"
            if e.offset:
                pointer += "\n    " + " " * max(0, e.offset - 1) + "^"
        return (f"The script has a syntax error and was not run: {e.msg} "
                f"(line {e.lineno}).{pointer}\nFix that line and send the whole "
                f"script again.")

    body = _named_folders(body, _folders())
    preamble = _PREAMBLE.format(**_folders())
    offset = preamble.count("\n")

    timeout = int(timeout or getattr(_app.settings, "PYTHON_SCRIPT_TIMEOUT", 120))

    # A unique file per run. The old version reused one path, so two scripts
    # running at once overwrote each other's source and the traceback pointed
    # at code from the other one.
    handle, path = tempfile.mkstemp(prefix="projectos-script-", suffix=".py")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as script:
            script.write(preamble + body)
    except Exception as e:
        return f"Could not write the script: {e}"

    cwd = (working_dir or getattr(_app.settings, "SCRIPT_WORKING_DIR", None)
           or _folders()["desktop"])
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"

    started = time.time()
    code_returned, stdout, stderr, timed_out = _run(
        [sys.executable, "-X", "utf8", path], timeout, cwd=cwd, env=env)
    elapsed = time.time() - started

    if timed_out:
        return (f"The script was still running after {timeout}s and was stopped "
                f"(along with anything it started). Make it do less work, or print "
                f"progress as it goes so there is something to report."
                + (f"\nIt printed this first:\n{_clip(stdout)}" if stdout.strip() else ""))

    if code_returned is None:
        return f"The script could not be started: {stderr or 'unknown reason'}"

    stdout, stderr = stdout.strip(), stderr.strip()

    if code_returned == 0:
        try:
            os.remove(path)
        except Exception:
            pass
        if not stdout:
            return ("The script ran successfully but printed nothing, so I cannot "
                    "tell the user what changed. Add print() statements saying what "
                    "it did, and run it again.")
        return _clip(stdout)

    # Report line numbers against the code the model WROTE, not the file that
    # was built around it, or every traceback points at a line it never saw.
    if offset:
        stderr = re.sub(
            r'(File "[^"]*", line )(\d+)',
            lambda m: f"{m.group(1)}{max(1, int(m.group(2)) - offset)}",
            stderr)
    detail = "\n".join(part for part in (stdout, stderr) if part)
    hint = ""
    if "FileNotFoundError" in stderr or "No such file or directory" in stderr:
        # 'Desktop/notes.txt' from a script that already runs IN the Desktop:
        # the commonest failure of a model-written script, and a one-line fix.
        hint = (f"\nThe script runs in {cwd}. Build paths from the DESKTOP, DOCUMENTS, "
                f"DOWNLOADS and HOME variables, e.g. os.path.join(DESKTOP, 'notes.txt'), "
                f"instead of writing 'Desktop/...' by hand.")
    return (f"The script failed after {elapsed:.1f}s (exit {code_returned}). Read "
            f"the error, fix the code and run it again:\n{_clip(detail)}{hint}\n"
            f"[the failing script was kept at {path}]")


# ================================================================
# A narrow refusal list for commands there is no coming back from.
#
# Precedent: the old actions.py kept a PROTECTED_PROCESSES set so kill_process
# could not take out lsass or csrss. This is the same idea for the shell. It
# is NOT a security boundary and nothing here pretends it is -- it is anchored,
# it is short, and anyone determined can trivially write around it. It exists
# because a model that has misread a request should not be one confident
# sentence away from formatting a drive.
_CATASTROPHIC = (
    (re.compile(r"\bformat\s+[a-z]:", re.I), "formatting a drive"),
    (re.compile(r"\bdiskpart\b", re.I), "repartitioning disks"),
    (re.compile(r"\b(?:del|erase)\b.*\/s.*[a-z]:\\?\s*$", re.I), "deleting a whole drive"),
    (re.compile(r"\brd\b.*\/s.*[a-z]:\\?\s*$", re.I), "removing a whole drive"),
    (re.compile(r"\bvssadmin\b.*\bdelete\b.*\bshadows\b", re.I), "deleting shadow copies"),
    (re.compile(r"\bcipher\b.*\/w", re.I), "wiping free space"),
    (re.compile(r"\bbcdedit\b", re.I), "changing the boot configuration"),
    (re.compile(r"\breg\b\s+delete\s+hk(?:lm|ey_local_machine)\b", re.I),
     "deleting a system registry key"),
)


def run_shell_command(command: str, timeout: int = 30) -> str:
    """Runs ONE command line through cmd.exe and returns its output and exit code.
    Use this for a single OS or CLI command that has no dedicated tool -- checking
    a version, running a small utility. For anything longer than one line, or
    anything with a loop or a condition in it, use run_python_script instead: it
    is easier to get right and its errors are readable."""
    command = str(command or "").strip()
    if not command:
        return "No command was given."

    refusal = _app.guard.scan_command(command)
    if refusal:
        return refusal

    for pattern, what in _CATASTROPHIC:
        if pattern.search(command):
            return (f"Refused: that command is {what}, which cannot be undone and "
                    f"which I will not run on my own. If the user genuinely wants "
                    f"it, they need to run it themselves.")

    timeout = max(1, int(timeout or 30))
    code_returned, stdout, stderr, timed_out = _run(
        ["cmd.exe", "/c", command], timeout)

    if timed_out:
        return (f"The command was still running after {timeout}s and was stopped."
                + (f" It printed:\n{_clip(stdout, 2000)}" if stdout.strip() else ""))
    if code_returned is None:
        return f"The command could not be started: {stderr or 'unknown reason'}"

    output = "\n".join(p for p in (stdout.strip(), stderr.strip()) if p)
    if not output:
        return (f"The command finished with exit code {code_returned} and printed "
                f"nothing.")
    return f"[exit {code_returned}]\n{_clip(output, 4000)}"


# ================================================================
def register(app):
    global _app
    _app = app

    app.add_function(run_python_script)
    app.add_function(run_shell_command)

    app.add_playbook(
        "organise, sort or bulk-edit files",
        ["organise", "organize", "sort", "clean up", "tidy", "rename", "duplicate",
         "folder", "files", "desktop", "downloads", "convert", "csv", "spreadsheet"],
        "File work is ONE python script, not many tool calls:\n"
        "1. run_python_script with a script that does the whole job. DESKTOP, DOWNLOADS, "
        "DOCUMENTS and HOME are already defined, and os/shutil/glob/pathlib imported.\n"
        "2. Get real filenames from os.listdir() inside the script -- never from text "
        "read off the screen.\n"
        "3. print() a summary so the result can be reported back.\n"
        "Use move_file or create_folder only for a single named file.")

    # No fast path. Everything here executes arbitrary code, and a regex that
    # decides a sentence means "run this" is a regex that will one day be wrong
    # about it. The second saved is not worth the machine.

    app.log("ready -- python and shell, guarded against editing our own source")
