"""
================================================================
GUARD - the assistant may not rewrite the assistant
================================================================
Every other module here is about giving the assistant more reach: more tools,
more apps, more of the filesystem. This one is the single place that takes
something away, and it takes away exactly one thing -- the ability to modify
its own source code.

WHY THIS IS NOT PARANOIA

It already happened. On 27 August a recorded macro replayed
type_text_into_active_window while PyCharm held the foreground, and the word
'loser' -- the search term from recordings/play_youtube.json -- was typed
into assistant.py at the caret, three times. The result was a SyntaxError at
line 404 and an assistant that could not start at all. Nothing malicious, no
model deciding anything; a tool did precisely what it was asked to do, to the
wrong window.

That is the shape of every realistic version of this problem. Not an attack:
a model that has been told it can run Python deciding, helpfully, that the fix
for a bug it just hit is to edit controls.py. A script with a path typo that
resolves to the project directory. A macro replayed against the wrong window.
All of those end the same way -- the program breaks itself, and the thing that
would normally tell you what went wrong is the thing that is broken.

WHAT IS PROTECTED, AND WHY IT IS A WHITELIST

The rule is inverted from what you would expect. Rather than listing the files
that are precious, everything inside the project directory is protected and a
short list of places is carved back out as writable:

    plugins/      Every capability lives here. Plugins are installed,
                  uninstalled and keep their own settings, so this has to be
                  writable or the extension point does not work at all.
    tools/        Gemini writes single-file tools here. This is the whole
                  point of toolsmith.py, so freezing it would remove it.
    recordings/   Macros you record. Same argument.
    cache/        Derived data, rebuilt on demand, worth nothing.
    __pycache__/  Not ours.

A whitelist because the blacklist version is wrong the first time somebody
adds a module and forgets to list it. New file, no thought required, already
protected.

WHAT THIS DOES NOT DO, STATED PLAINLY

It is an in-process guard. It sits on the tool surfaces -- the file tools, the
script runner, the shell runner, the typing tools -- and those are the routes
the assistant actually takes. It is not a sandbox. A script that builds a path
at runtime out of pieces, or shells out to something that writes for it, will
get past the static check in scan_code(). Defending against that needs the OS,
not Python, and the honest summary is:

    stops accidents and confused models        yes, which is the real risk
    stops a determined adversary with exec     no

Anything that says otherwise is selling something.
"""
import os
import re

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

# Places inside the project the assistant is genuinely meant to write to.
# Paths are relative to PROJECT_DIR and matched as directory prefixes.
#
# .venv, .git and .idea used to be on this list, and none of them belongs on
# it. A package written into .venv is imported by the next start as if it were
# part of Python; a hook written into .git runs on the next commit; a run
# configuration in .idea runs when somebody presses the green button. Each is a
# way for something the assistant wrote to execute without anyone approving
# it, which is the one thing this whole design refuses.
WRITABLE_SUBDIRS = (
    "plugins",
    "tools",
    "recordings",
    "cache",
    "__pycache__",
    "build",
    "dist",
)

# Things no tool may READ, let alone write. With a cloud model as the brain,
# anything a tool returns is sent to that provider, so reading keys.txt is not
# a local act -- it is mailing every key in it to whoever runs the model.
SECRET_FILENAMES = (
    "keys.txt", ".env", "face_embeddings.pkl",
)
SECRET_SUBDIRS = (
    "config",
    "authorized_faces",
)

# Scratch files the app itself drops in the project directory. They are not
# source, they are rebuilt constantly, and refusing to overwrite them would
# break screen capture rather than protect anything.
WRITABLE_FILENAMES = (
    "temp_screenshot.jpg",
    "temp_response.mp3",
)

# Files worth naming even though the rule above already covers them, because
# these are the ones a mistake is most expensive on. Used for the message the
# model is shown, and for the editor-window check further down.
CORE_FILENAMES = (
    "assistant.py", "actions.py", "controls.py", "registry.py", "models.py",
    "tasks.py", "macros.py", "desktop.py", "browser.py", "vision.py",
    "surface.py", "windows.py", "music.py", "cloud.py", "toolsmith.py",
    "fastpath.py", "inputrecorder.py", "stepeditor.py", "runtime.py",
    "selftest.py", "login.py", "guard.py", "agent.py", "prefs.py",
    "keystore.py", "trust.py", "hardware.py", "pluginapi.py", "windowfocus.py", "memory.py",
    "guidelines.py",
    "keys.txt", ".env", "requirements.txt", "trust.json", "settings.json",
)


def _normalise(path: str) -> str:
    """
    An absolute, symlink-free, case-folded path.

    All three matter on Windows. 'ASSISTANT.PY' is the same file as
    'assistant.py'; 'tools\\..\\assistant.py' is the same file as
    'assistant.py'; and a junction pointing into the project is the same file
    as whatever it points at. A containment check that skips any of these is
    a containment check that can be walked around by typing the path
    differently.
    """
    try:
        expanded = os.path.expandvars(os.path.expanduser(str(path or "")))
        return os.path.normcase(os.path.realpath(os.path.abspath(expanded)))
    except Exception:
        # A path so malformed it cannot be resolved is not a path we are going
        # to let a write go to.
        return os.path.normcase(str(path or ""))


_PROJECT = _normalise(PROJECT_DIR)
_WRITABLE_DIRS = tuple(_normalise(os.path.join(PROJECT_DIR, name))
                       for name in WRITABLE_SUBDIRS)
_WRITABLE_NAMES = frozenset(os.path.normcase(n) for n in WRITABLE_FILENAMES)
_SECRET_DIRS = tuple(_normalise(os.path.join(PROJECT_DIR, name))
                     for name in SECRET_SUBDIRS)
_SECRET_NAMES = frozenset(os.path.normcase(n) for n in SECRET_FILENAMES)


def _inside(path: str, directory: str) -> bool:
    """True when `path` is `directory` itself or anything beneath it."""
    if path == directory:
        return True
    return path.startswith(directory + os.sep)


def is_protected(path: str) -> bool:
    """True when writing to this path would modify the assistant itself."""
    resolved = _normalise(path)

    if not _inside(resolved, _PROJECT):
        return False                      # outside the project: not our business
    if os.path.normcase(os.path.basename(resolved)) in _WRITABLE_NAMES:
        return False
    if any(_inside(resolved, allowed) for allowed in _WRITABLE_DIRS):
        return False
    return True


def check(path: str, action: str = "write to") -> str:
    """
    None when the write may proceed, or a sentence explaining why it may not.

    A string rather than an exception on purpose: every tool in this codebase
    returns a sentence the model can read and act on, and a guard that raises
    inside the agent loop turns a refused write into a dead conversation.
    """
    if not is_protected(path):
        return None
    return (f"Refused: '{os.path.basename(str(path))}' is part of the assistant's own "
            f"source code, and I am not allowed to {action} it. This protection "
            f"exists because editing my own code while running breaks me in ways I "
            f"cannot then report. If this genuinely needs changing, the user has to "
            f"do it in their editor. Do not try to work around this -- say plainly "
            f"that you cannot.")


def is_secret(path: str) -> bool:
    """True for the key file, the app's own config, and the face-unlock data."""
    resolved = _normalise(path)
    if not _inside(resolved, _PROJECT):
        return False
    if os.path.normcase(os.path.basename(resolved)) in _SECRET_NAMES:
        return True
    return any(_inside(resolved, secret) for secret in _SECRET_DIRS)


def check_read(path: str) -> str:
    """None when a tool may read this path, or a sentence explaining why not."""
    if not is_secret(path):
        return None
    return (f"Refused: '{os.path.basename(str(path))}' holds the assistant's keys or "
            f"settings, and no tool may read it -- what a tool reads can be sent to "
            f"a cloud model. If the user needs something from it, they can open it "
            f"themselves.")


def check_all(*paths, action: str = "write to") -> str:
    """The first objection among several paths, or None if all are fine."""
    for path in paths:
        if not path:
            continue
        problem = check(path, action=action)
        if problem:
            return problem
    return None


# ================================================================
# SCRIPTS AND SHELL COMMANDS
# ================================================================
# run_python_script hands arbitrary Python to a subprocess, which no in-process
# check can contain. What it can do is refuse the obvious cases, and the
# obvious cases are the realistic ones: a model that has decided to fix its own
# bug writes the filename it wants to edit into the script, in plain sight.
#
# Deliberately matched on the TEXT rather than on anything clever. A script
# that merely mentions 'controls.py' in a print statement is refused too. That
# is a false positive and it is the right trade: the cost is one rewritten
# script, and the alternative is a check that can be defeated by string
# concatenation, which is no check at all.

_MENTIONS_PROJECT = re.compile(
    re.escape(os.path.basename(PROJECT_DIR)) + r"[\\/]", re.IGNORECASE)
_MENTIONS_CORE = re.compile(
    r"\b(?:" + "|".join(re.escape(n) for n in CORE_FILENAMES) + r")\b",
    re.IGNORECASE)

# Writing is the concern. A script that READS its own source to answer a
# question about itself is fine and occasionally useful, so the refusal only
# fires when the text also shows an intent to modify something.
_WRITE_INTENT = re.compile(
    r"open\s*\([^)]*['\"][wax]|"                  # open(path, 'w'/'a'/'x')
    r"\.write\s*\(|\.writelines\s*\(|"
    r"\bshutil\.(?:move|copy|copy2|copyfile|rmtree)\b|"
    r"\bos\.(?:remove|unlink|rename|replace|truncate)\b|"
    r"\bpathlib\b.*\bwrite_text\b|\.write_text\s*\(|\.write_bytes\s*\(|"
    r"\bsend2trash\b",
    re.IGNORECASE | re.DOTALL)


# Reading a secret is refused on mention alone, unlike writing source: there is
# no harmless reason for a generated script to open the key file.
_MENTIONS_SECRET = re.compile(
    r"\bkeys\.txt\b|\btrust\.json\b|[\\/]config[\\/]settings\.json\b|"
    r"\bkeyring\s*\.\s*get_password\b|\bCredRead\b|\bface_embeddings\.pkl\b",
    re.IGNORECASE)


def scan_secrets(text: str) -> str:
    """None when a script or command leaves the secrets alone."""
    found = _MENTIONS_SECRET.search(str(text or ""))
    if not found:
        return None
    return (f"Refused: that would read '{found.group(0)}', which holds the assistant's "
            f"keys or approvals. No script may touch it. Do the job without it, or "
            f"tell the user plainly that it needs doing by hand.")


def scan_code(code: str) -> str:
    """
    None when a script may run, or a sentence explaining why it may not.

    Two conditions, both required: it names something of ours, and it does
    something that writes. Either alone is ordinary.
    """
    text = str(code or "")
    if not text.strip():
        return None

    secret = scan_secrets(text)
    if secret:
        return secret

    names = _MENTIONS_PROJECT.search(text) or _MENTIONS_CORE.search(text)
    if not names or not _WRITE_INTENT.search(text):
        return None

    return (f"Refused: that script looks like it would modify the assistant's own "
            f"source code (it names '{names.group(0)}' and writes to disk), and I am "
            f"not allowed to change my own code. Rewrite it to work only on the "
            f"user's own files -- use the DESKTOP, DOWNLOADS and DOCUMENTS variables "
            f"-- or tell the user plainly that this needs doing by hand in their "
            f"editor.")


# Shell commands are one line and the redirection operators are the whole
# story, so the same two-condition idea is much simpler to express.
_SHELL_WRITE = re.compile(
    r">>?|\b(?:del|erase|rm|move|ren|rename|copy|xcopy|robocopy|attrib|"
    r"set-content|add-content|out-file|remove-item|move-item|copy-item)\b",
    re.IGNORECASE)


def scan_command(command: str) -> str:
    """None when a shell command may run, or a sentence explaining why not."""
    text = str(command or "")
    if not text.strip():
        return None

    secret = scan_secrets(text)
    if secret:
        return secret

    names = _MENTIONS_PROJECT.search(text) or _MENTIONS_CORE.search(text)
    if not names or not _SHELL_WRITE.search(text):
        return None

    return (f"Refused: that command looks like it would modify the assistant's own "
            f"source code (it names '{names.group(0)}' and writes or deletes). I am "
            f"not allowed to change my own code. Say plainly that this needs doing "
            f"by hand.")


# ================================================================
# TYPING INTO AN EDITOR THAT HAS OUR SOURCE OPEN
# ================================================================
# This is the route that actually caused the damage, and it is the one nobody
# thinks of, because no file tool is involved at all. type_text_into_active
# _window pastes into whatever holds the foreground -- and during a macro
# replay that can easily be the editor the user left open on assistant.py.
#
# So before typing, look at what is about to receive it. Editors put the
# filename in the window title, which is not a guarantee of anything but is
# exactly right in the case that has already bitten us once.

_EDITOR_HINTS = ("pycharm", "visual studio", "vscode", "code", "sublime",
                 "notepad", "vim", "emacs", "atom", "idea")


def _foreground_title() -> str:
    try:
        import ctypes
        handle = ctypes.windll.user32.GetForegroundWindow()
        if not handle:
            return ""
        length = ctypes.windll.user32.GetWindowTextLengthW(handle)
        buffer = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(handle, buffer, length + 1)
        return buffer.value or ""
    except Exception:
        return ""


def check_typing_target(title: str = None) -> str:
    """
    None when it is safe to type into a window.

    Pass a window title to check that one; pass nothing and the window
    currently holding the foreground is checked instead. Both callers exist:
    the desktop tools already know which window they resolved, while
    type_text_into_active_window by definition does not.

    Only refuses on the specific combination that has already gone wrong: a
    window that looks like a code editor, whose title names one of our source
    files. A browser tab called 'assistant.py' on GitHub is not an editor, and
    an editor with an unrelated file open is not our problem.
    """
    title = title if title is not None else _foreground_title()
    if not title:
        return None

    lowered = title.lower()
    if not any(hint in lowered for hint in _EDITOR_HINTS):
        return None

    for name in CORE_FILENAMES:
        if name.lower() in lowered:
            return (f"Refused: the window in front is a code editor with '{name}' open, "
                    f"which is part of my own source. Typing into it would corrupt me "
                    f"-- this has happened before. Focus the window you actually meant "
                    f"first, then try again.")
    return None


def status() -> str:
    """A short description of what is protected, for the Tools panel and tests."""
    return (f"Self-modification is blocked. Everything under {PROJECT_DIR} is "
            f"read-only to me except " + ", ".join(WRITABLE_SUBDIRS) + ". "
            f"Keys and settings ({', '.join(SECRET_FILENAMES + SECRET_SUBDIRS)}) "
            f"cannot be read by any tool.")


def looks_like_write(source: str) -> bool:
    """
    True when a block of Python source appears to write to disk.

    Public because the self test uses it to find functions that write without
    consulting the guard, and that check must agree exactly with what scan_code
    considers a write. Two copies of this rule would drift, and the direction
    it would drift is towards the check quietly passing things.
    """
    return bool(_WRITE_INTENT.search(str(source or "")))
