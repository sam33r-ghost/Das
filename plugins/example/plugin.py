"""
The template plugin. Copy this folder, rename it, and delete what you do not need.

It is a real, working plugin rather than a sketch -- it keeps a scratch notes
file -- because a template you cannot run is a template you cannot trust. Every
part of the plugin API is used at least once below, and each use is commented
with why you would want it.

THE FOUR FILES

    manifest.json     who this plugin is. Read before any code runs.
    plugin.py         this file. register(app) is the entry point.
    test_plugin.py    proof it works. Run by the core self test.
    README.md         what it does, for a human deciding whether to install it.

THE ONE RULE THAT MATTERS

Never import another plugin. Ask for capabilities by name with app.call(), so
that a better plugin can replace the one you were expecting without your code
changing. See plugins/README.md.
"""
import os
import time

# The PluginAPI handed to register(). Stored at module level so the tool
# functions below can reach it -- they are called by the assistant with only
# their own arguments, so this is how they get back to the core.
_app = None

DEFAULT_NOTES_FILE = "projectos-notes.txt"


def _notes_path():
    """
    Where the notes file lives.

    Read from this plugin's own settings, falling back to the user's real
    Desktop. Note that it asks app.settings for the Desktop rather than
    building a path out of the username: when OneDrive is backing up the
    Desktop the guessed path does not exist, and the plugin would silently
    write somewhere nobody can see.
    """
    configured = _app.config.get("notes_file")
    if configured:
        return configured
    desktop = getattr(_app.settings, "DESKTOP_DIR", None) or os.path.expanduser("~")
    return os.path.join(desktop, DEFAULT_NOTES_FILE)


def add_note(text: str) -> str:
    """Writes a short note to the user's notes file, stamped with the time. Use
    this when the user asks you to remember, jot down, note or write down
    something for later. Returns where it was saved."""
    # app.fail and app.ok return the sentence as always -- it is still a string
    # -- and also say outright whether it worked. The task engine reads that
    # instead of guessing from the wording, so a multi-step task that depends
    # on this note knows for certain whether to carry on.
    if not (text or "").strip():
        return _app.fail("There was nothing to write down.")

    path = _notes_path()

    # THE MANDATORY STEP for any plugin that writes. The guard refuses paths
    # that are part of the assistant's own source code. Skipping this check is
    # how a plugin with one bad argument overwrites actions.py -- so it is not
    # optional politeness, and the core self test will fail your plugin if it
    # writes without consulting the guard.
    refusal = _app.guard.check(path, action="write a note to")
    if refusal:
        return _app.fail(refusal)

    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"[{time.strftime('%Y-%m-%d %H:%M')}] {text.strip()}\n")
    except Exception as e:
        return _app.fail(f"Could not write the note: {e}")

    _app.config.set("last_note_at", time.time())
    # data= carries anything structured worth keeping alongside the sentence.
    return _app.ok(f"Noted. Saved to {path}", data={"path": path})


def read_notes(limit: int = 10) -> str:
    """Reads back the most recent notes the user asked you to write down. Use
    this when they ask what they noted, or what is on their list."""
    path = _notes_path()
    if not os.path.isfile(path):
        return "There are no notes yet."
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = [l.strip() for l in handle if l.strip()]
    except Exception as e:
        return f"Could not read the notes: {e}"

    if not lines:
        return "The notes file is empty."
    recent = lines[-max(1, int(limit)):]
    return f"The last {len(recent)} note(s):\n" + "\n".join(recent)


def note_this_screen() -> str:
    """Reads what is currently on screen and saves it as a note. Use this when
    the user says to note down, save or remember what they are looking at."""
    # Asking for a capability BY NAME rather than importing it. If no plugin
    # provides screen reading, this degrades to a sentence instead of an
    # ImportError -- which is the normal condition in a plugin system, not an
    # error worth crashing over.
    if not _app.has("read_screen_text"):
        return ("I cannot read the screen right now -- no installed plugin "
                "provides that. Tell me what to note instead.")

    seen = str(_app.call("read_screen_text"))
    if not seen or seen.lower().startswith(("no readable", "error")):
        return f"I could not read anything off the screen. ({seen})"
    return add_note(seen[:500])


def register(app):
    """
    Called once when the plugin loads. Register everything you provide here.

    Anything you do NOT register stays private to the plugin, so helpers can be
    ordinary public functions without becoming tools the model has to choose
    between. Keep the registered set small: a small model picks badly from long
    lists well before it runs out of context.
    """
    global _app
    _app = app

    # The hints are optional and only make multi-step tasks better.
    #   verify_with  a read-only function that shows whether this one worked;
    #                the task engine runs it after add_note to check the step.
    #   read_only    it only looks, so the task engine may call it freely and
    #                never needs to double-check its answer.
    app.add_function(add_note, verify_with="read_notes")
    app.add_function(read_notes, read_only=True)
    app.add_function(note_this_screen)

    # A setting the user can change on the Skills page, saved in app.config.
    # kind="secret" would keep it in Windows Credential Manager instead, read
    # back with app.secret("key") -- the place for an API key.
    app.add_setting("notes_file", "Notes file", default="",
                    help="Where notes are kept. Empty means a file on your Desktop.")

    # How a job involving these functions is done, for the planner. Shown only
    # when a goal mentions one of the triggers, so it costs nothing otherwise.
    app.add_playbook("keep notes", ["note", "jot", "write down", "remember"],
                     "1. add_note saves the text.\n"
                     "2. read_notes shows the latest notes, to confirm it was saved.\n"
                     "To note what is on screen, use note_this_screen in one step.")

    # Sentences that should reach a function with no model call at all. Keep
    # these narrow and anchored: a rule that fires when it should not does the
    # wrong thing instantly, which is far worse than the second saved.
    app.add_fastpath_rule(r"^(?:read|show)\s+(?:me\s+)?my\s+notes$", "read_notes")

    app.log(f"ready, notes at {_notes_path()}")
