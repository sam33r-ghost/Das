"""
Tests for the example plugin, and the template for testing any plugin.

The core self test discovers plugins/*/test_plugin.py and runs every CHECKS
entry, so a plugin ships with its own proof and that proof runs whenever the
suite runs. The three rules from selftest.py apply here too, and the first one
is the one plugin authors get wrong:

  SAFE     A test must not do the thing the plugin does for real. This one
           points the plugin at a temporary file so it never touches the
           user's actual notes, and puts it back afterwards.

  FAST     Milliseconds. A slow plugin test makes the whole suite slow, and a
           slow suite stops being run.

  HONEST   Return ("skip", why) when a check genuinely cannot run. Never pass
           by default.

A check returns True to pass, or a (state, detail) tuple where state is
"pass", "fail" or "skip".
"""
import os
import tempfile

import plugin as subject


def _with_temp_notes(body):
    """Runs body() against a throwaway notes file, then restores the setting."""
    previous = subject._app.config.get("notes_file")
    path = os.path.join(tempfile.gettempdir(), "projectos-example-test.txt")
    if os.path.exists(path):
        os.remove(path)
    subject._app.config.set("notes_file", path)
    try:
        return body(path)
    finally:
        if previous is None:
            subject._app.config._data.pop("notes_file", None)
            subject._app.config.save()
        else:
            subject._app.config.set("notes_file", previous)
        if os.path.exists(path):
            os.remove(path)


def _a_note_is_written_and_read_back():
    def body(path):
        result = subject.add_note("kettle needs descaling")
        if not os.path.isfile(path):
            return "fail", f"add_note said {result!r} but wrote no file"
        back = subject.read_notes()
        if "descaling" not in back:
            return "fail", f"the note was not read back: {back!r}"
        return "pass", "written and read back"
    return _with_temp_notes(body)


def _an_empty_note_is_refused():
    """A plugin should say what it did nothing about, not silently do nothing."""
    def body(_path):
        result = subject.add_note("   ")
        if "nothing" not in result.lower():
            return "fail", f"an empty note was not refused: {result!r}"
        return True
    return _with_temp_notes(body)


def _notes_are_ordered_and_limited():
    def body(_path):
        for n in range(5):
            subject.add_note(f"item {n}")
        back = subject.read_notes(limit=2)
        if "item 4" not in back or "item 0" in back:
            return "fail", f"limit=2 did not return the last two: {back!r}"
        return "pass", "returns the most recent notes"
    return _with_temp_notes(body)


def _writing_to_the_assistants_own_source_is_refused():
    """
    The check every plugin that writes should copy.

    It proves the guard is actually consulted rather than merely imported --
    point the plugin at a core source file and confirm it refuses and leaves
    the file alone.
    """
    target = os.path.join(subject._app.guard.PROJECT_DIR, "registry.py")
    before = os.path.getsize(target)

    previous = subject._app.config.get("notes_file")
    subject._app.config.set("notes_file", target)
    try:
        result = subject.add_note("this must never be written")
    finally:
        if previous is None:
            subject._app.config._data.pop("notes_file", None)
            subject._app.config.save()
        else:
            subject._app.config.set("notes_file", previous)

    if not result.startswith("Refused"):
        return "fail", f"the guard was not consulted: {result!r}"
    if os.path.getsize(target) != before:
        return "fail", "registry.py was modified, which should be impossible"
    return "pass", "refuses to write to the assistant's own source"


def _missing_capabilities_degrade_rather_than_crash():
    """note_this_screen must cope with no screen-reading plugin installed."""
    if subject._app.has("read_screen_text"):
        return "skip", "read_screen_text is installed, so the absent path is untested here"
    result = subject.note_this_screen()
    if "cannot read the screen" not in result.lower():
        return "fail", f"did not degrade cleanly: {result!r}"
    return "pass", "says so plainly when the capability is absent"


CHECKS = [
    ("example: a note is written and read back", _a_note_is_written_and_read_back),
    ("example: an empty note is refused", _an_empty_note_is_refused),
    ("example: notes are ordered and limited", _notes_are_ordered_and_limited),
    ("example: will not write to our own source", _writing_to_the_assistants_own_source_is_refused),
    ("example: missing capabilities degrade cleanly", _missing_capabilities_degrade_rather_than_crash),
]
