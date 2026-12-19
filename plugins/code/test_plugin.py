"""
Tests for the code & shell plugin.

Every script here is trivial and writes nothing outside a temporary directory.
The two that must actually take time -- the timeout checks -- use a one second
budget rather than the real default, so the suite stays fast enough to be run
before changes rather than after arguments.

The interesting checks are the last group: each is a way this tool used to
mislead the model rather than fail outright, which is the worse failure because
the model then acts on the wrong information.
"""
import os
import tempfile

import plugin as subject


# ================================================================
# PYTHON
# ================================================================
def _a_script_runs_and_returns_what_it_printed():
    out = subject.run_python_script("print('seventeen')")
    if "seventeen" not in out:
        return "fail", f"output not returned: {out!r}"
    return "pass", "runs and returns stdout"


def _a_syntax_error_is_explained_not_run():
    out = subject.run_python_script("x = {'a': 1\nprint(x)")
    if "syntax error" not in out.lower():
        return "fail", f"not reported as a syntax error: {out!r}"
    if "was not run" not in out:
        return "fail", "did not say the script was not run"
    if "line" not in out.lower():
        return "fail", "no line number, so the model cannot fix it"
    return "pass", "compiled first, reported precisely, never executed"


def _traceback_lines_point_at_the_models_own_code():
    """
    The preamble means line 1 of the model's code is not line 1 of the file.
    Unshifted, the model spends its next turn studying a line it did not write.
    """
    out = subject.run_python_script("print('ok')\nraise ValueError('boom')")
    if "boom" not in out:
        return "fail", f"the error was not reported: {out!r}"
    if "line 2" not in out:
        return "fail", f"line number was not shifted back to the model's code: {out!r}"
    return "pass", "traceback line numbers match the code the model sent"


def _the_user_folders_are_available_to_the_script():
    out = subject.run_python_script(
        "print('DESKTOP' if os.path.isdir(DESKTOP) else 'missing')\n"
        "print('HOME' if os.path.isdir(HOME) else 'missing')")
    if "missing" in out:
        return "fail", f"a user folder was not usable inside the script: {out!r}"
    if "DESKTOP" not in out or "HOME" not in out:
        return "fail", f"the variables were not defined: {out!r}"
    return "pass", "HOME/DESKTOP/DOWNLOADS/DOCUMENTS are real folders in the script"


def _preimported_modules_are_there():
    out = subject.run_python_script(
        "print(len(json.dumps({'a': 1})), bool(re), bool(shutil), bool(Path))")
    if "True True True" not in out:
        return "fail", f"the preamble imports are missing: {out!r}"
    return "pass", "os, json, re, shutil, pathlib are ready to use"


def _a_silent_script_is_reported_as_silent():
    """The model reports on what the script printed, so printing nothing has to
    come back as a problem rather than as success."""
    out = subject.run_python_script("x = 1 + 1")
    if "printed nothing" not in out:
        return "fail", f"a silent script looked like success: {out!r}"
    return "pass", "a script that printed nothing says so"


def _messy_code_from_the_model_is_normalised():
    """The three ways a small model mangles a script inside JSON."""
    cases = {
        "markdown fence": "```python\nprint('fenced')\n```",
        "escaped newlines": "print('one')\\nprint('two')",
        "list of lines": ["print('a')", "print('b')"],
    }
    for label, code in cases.items():
        out = subject.run_python_script(code)
        if "syntax error" in out.lower() or "No code" in out:
            return "fail", f"{label} was not normalised: {out!r}"
    return "pass", "fences, escaped newlines and line lists all run"


def _an_empty_script_is_refused():
    out = subject.run_python_script("")
    if "No code" not in out:
        return "fail", f"an empty script was not refused: {out!r}"
    return "pass", "an empty script is refused with an actionable message"


def _a_hung_script_is_stopped():
    out = subject.run_python_script("import time; time.sleep(30)", timeout=1)
    if "still running" not in out:
        return "fail", f"the timeout did not fire: {out!r}"
    return "pass", "a hung script is stopped and said so"


def _a_hung_script_takes_its_children_with_it():
    """
    A timeout that kills only the direct child leaves the grandchild holding
    the pipe, so the read never returns and the assistant hangs on the very
    timeout meant to prevent it.
    """
    import time
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            "time.sleep(30)")
    started = time.time()
    out = subject.run_python_script(code, timeout=2)
    elapsed = time.time() - started
    if "still running" not in out:
        return "fail", f"the timeout did not fire: {out!r}"
    if elapsed > 12:
        return "fail", f"took {elapsed:.0f}s -- the child process held the pipe open"
    return "pass", f"tree killed, returned in {elapsed:.1f}s"


# ================================================================
# SHELL
# ================================================================
def _a_shell_command_runs():
    out = subject.run_shell_command("echo hello-from-cmd")
    if "hello-from-cmd" not in out:
        return "fail", f"output not returned: {out!r}"
    if "exit 0" not in out:
        return "fail", f"the exit code was not reported: {out!r}"
    return "pass", "runs a command and reports the exit code"


def _a_failing_command_reports_its_code():
    out = subject.run_shell_command("exit /b 3")
    if "exit 3" not in out and "3" not in out:
        return "fail", f"a non-zero exit was not reported: {out!r}"
    return "pass", "a non-zero exit is reported rather than hidden"


def _an_empty_command_is_refused():
    if "No command" not in subject.run_shell_command("   "):
        return "fail", "an empty command was not refused"
    return "pass", "an empty command is refused"


def _a_hung_command_is_stopped():
    out = subject.run_shell_command("ping -n 30 127.0.0.1", timeout=1)
    if "still running" not in out:
        return "fail", f"the timeout did not fire: {out!r}"
    return "pass", "a hung command is stopped"


def _catastrophic_commands_are_refused():
    """
    Narrow by design, and not a security boundary -- anyone can write around
    it. It is here so a model that has misread a request is not one confident
    sentence away from formatting a drive.
    """
    must_refuse = ["format C: /q", "diskpart", "vssadmin delete shadows /all",
                   "cipher /w:C", "bcdedit /set nointegritychecks on"]
    allowed = [c for c in must_refuse
               if not str(subject.run_shell_command(c)).startswith("Refused")]
    if allowed:
        return "fail", f"not refused: {allowed}"

    # And it must not be so broad it eats ordinary commands.
    ordinary = ["echo hi", "dir", "python --version", "where python"]
    wrong = [c for c in ordinary
             if str(subject.run_shell_command(c)).startswith("Refused")]
    if wrong:
        return "fail", f"ordinary commands wrongly refused: {wrong}"
    return "pass", f"{len(must_refuse)} irreversible commands refused, ordinary ones run"


# ================================================================
# THE GUARD BOUNDARY
# ================================================================
def _scripts_that_rewrite_our_source_are_refused():
    target = os.path.join(subject._app.guard.PROJECT_DIR, "registry.py")
    before = os.path.getsize(target)

    attempts = [
        "open(r'" + target + "', 'w').write('destroyed')",
        "import shutil; shutil.copy('x.py', 'assistant.py')",
        "from pathlib import Path; Path('controls.py').write_text('')",
        "import os; os.remove('guard.py')",
    ]
    allowed = [a for a in attempts
               if not str(subject.run_python_script(a)).startswith("Refused")]
    if allowed:
        return "fail", f"{len(allowed)} self-rewriting script(s) were allowed through"
    if os.path.getsize(target) != before:
        return "fail", "registry.py changed size, which should be impossible"
    return "pass", "scripts that would edit our own source are refused"


def _shell_commands_that_rewrite_our_source_are_refused():
    target = os.path.join(subject._app.guard.PROJECT_DIR, "registry.py")
    before = os.path.getsize(target)
    attempts = ["echo x >> registry.py", "del controls.py",
                "copy nul assistant.py"]
    allowed = [a for a in attempts
               if not str(subject.run_shell_command(a)).startswith("Refused")]
    if allowed:
        return "fail", f"not refused: {allowed}"
    if os.path.getsize(target) != before:
        return "fail", "registry.py changed, which should be impossible"
    return "pass", "shell commands that would edit our own source are refused"


def _ordinary_scripts_are_not_caught_by_the_guard():
    """A guard that refuses real work is worse than none: it teaches the model
    that its tools are unreliable, and it starts improvising."""
    with tempfile.TemporaryDirectory() as box:
        out = subject.run_python_script(
            f"p = os.path.join(r'{box}', 'out.txt')\n"
            "open(p, 'w').write('data')\n"
            "print('wrote', os.path.getsize(p), 'bytes')")
        if "wrote 4 bytes" not in out:
            return "fail", f"an ordinary file-writing script was blocked: {out!r}"
    return "pass", "ordinary scripts that write files still run"


CHECKS = [
    ("code: a script runs", _a_script_runs_and_returns_what_it_printed),
    ("code: syntax errors explained, not run", _a_syntax_error_is_explained_not_run),
    ("code: traceback lines match the model's code", _traceback_lines_point_at_the_models_own_code),
    ("code: user folders available in scripts", _the_user_folders_are_available_to_the_script),
    ("code: preamble imports are there", _preimported_modules_are_there),
    ("code: a silent script says so", _a_silent_script_is_reported_as_silent),
    ("code: messy model output is normalised", _messy_code_from_the_model_is_normalised),
    ("code: empty script refused", _an_empty_script_is_refused),
    ("code: hung script stopped", _a_hung_script_is_stopped),
    ("code: hung script's children stopped too", _a_hung_script_takes_its_children_with_it),
    ("shell: a command runs", _a_shell_command_runs),
    ("shell: non-zero exit reported", _a_failing_command_reports_its_code),
    ("shell: empty command refused", _an_empty_command_is_refused),
    ("shell: hung command stopped", _a_hung_command_is_stopped),
    ("shell: irreversible commands refused", _catastrophic_commands_are_refused),
    ("code: self-rewriting scripts refused", _scripts_that_rewrite_our_source_are_refused),
    ("shell: self-rewriting commands refused", _shell_commands_that_rewrite_our_source_are_refused),
    ("code: ordinary scripts still run", _ordinary_scripts_are_not_caught_by_the_guard),
]
