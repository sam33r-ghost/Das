"""
================================================================
FILES - reading and changing the user's own files
================================================================
The first capability rebuilt as a plugin. It was ten functions inside the old
actions.py; this is the same ten, with the path handling fixed and every write
routed through the guard.

WHERE A NAME RESOLVES TO, WHICH IS THE WHOLE PROBLEM

The model says create_file("notes.txt"). Where does that go? The old code
answered three different ways in three different functions, and two of them
were wrong:

  * _resolve_path returned any path with a directory component unchanged, so
    "Sorted/PDFs/x.txt" resolved against the process's CURRENT WORKING
    DIRECTORY -- whatever folder the app happened to be launched from.
  * list_directory did os.path.expanduser(path) and nothing else, so
    list_directory("Downloads") looked for a folder called Downloads inside
    the launch directory and reported that it did not exist.
  * _resolve_dest_path got it right, and its docstring describes the bug the
    other two still had.

The cure is one resolver, used by everything, that never consults the working
directory. Absolute paths are used as-is. A bare name is looked for in the
user's real folders. And the folder NAMES resolve to the folders themselves,
because "list_directory('Downloads')" is what the model actually says and it
should not mean "a folder called Downloads inside the Desktop".

WHY THE USER'S FOLDERS ARE ASKED FOR, NOT BUILT

controls.py gets Desktop, Downloads and Documents from Windows itself rather
than gluing the username onto "C:\\Users\\...". When OneDrive is backing those
folders up, the built path does not exist at all -- and the symptom is not an
error, it is every file command quietly working on a folder nobody can see.

WHAT IS NOT RESTRICTED, DELIBERATELY

There is no boundary confining these functions to Desktop/Downloads/Documents.
Those are where relative names LAND, not a fence. People keep files in
C:\\work and D:\\photos, and an assistant that cannot read them is not much of
an assistant. The one hard boundary is the guard: nothing here can touch the
assistant's own source code, whatever path it is handed.
"""
import os
import re
import shutil
import time

_app = None

# Filled in by register(). The order matters: the first entry is where a
# relative name lands when it does not already exist anywhere.
_BASES = []
_NAMED = {}


def _setup_folders():
    global _BASES, _NAMED
    settings = _app.settings
    desktop = getattr(settings, "DESKTOP_DIR", None)
    downloads = getattr(settings, "DOWNLOADS_DIR", None)
    documents = getattr(settings, "DOCUMENTS_DIR", None)
    home = getattr(settings, "USER_HOME", None) or os.path.expanduser("~")

    _BASES = [p for p in (desktop, downloads, documents) if p]
    if not _BASES:
        _BASES = [home]

    _NAMED = {"desktop": desktop, "downloads": downloads,
              "documents": documents, "home": home}
    _NAMED = {k: v for k, v in _NAMED.items() if v}


def _unpasted(path):
    """
    "C:\\x\\backups\\C:\\x\\report.txt" -> "C:\\x\\backups\\report.txt".

    A skill joining "{{folder}}\\{{file}}" when the file was given as a full path
    pastes a second path into the first, which Windows rejects ("The filename,
    directory name, or volume label syntax is incorrect"). What was meant is
    the folder, and the file's own name in it.
    """
    second = re.search(r"[A-Za-z]:[\\/]", path[3:])
    if not second or not re.match(r"^[A-Za-z]:[\\/]", path):
        return path
    cut = second.start() + 3
    head = path[:cut]                        # "...\\backups\\" or "...\\backups\\backup_"
    return head + os.path.basename(path[cut:].rstrip("\\/"))


def _resolve(path, prefer_existing=True):
    """
    The one place a filename becomes a real path.

    prefer_existing is the difference between reading and writing. Reading
    should find the file wherever it already is, so all three folders are
    searched. Writing a NEW file has nothing to find, so it lands in the first
    base -- the Desktop -- which is where the user is looking.
    """
    text = str(path or "").strip().strip('"').strip("'")
    if not text:
        return _BASES[0]

    # "Desktop/price.txt", "/Desktop/price.txt", "~/Desktop/price.txt": a path
    # that starts with one of the user's folders by name means that folder.
    # Read literally, "/Desktop/x" is E:\Desktop\x -- the root of whatever drive
    # Das runs from -- and "Desktop/x" is a Desktop folder inside the Desktop.
    # Both were written by a model asked to save "on my desktop".
    pieces = [p for p in re.split(r"[\\/]+", text) if p]
    if pieces and not re.match(r"^[A-Za-z]:", text) and not text.startswith("\\\\"):
        lead = pieces[0].lower()
        if lead == "~":
            pieces = pieces[1:]
            base = _NAMED.get("home")
            if base:
                return os.path.normpath(os.path.join(base, *pieces)) if pieces else base
        elif lead in _NAMED and lead != "home":
            return os.path.normpath(os.path.join(_NAMED[lead], *pieces[1:]))

    expanded = _unpasted(os.path.expandvars(os.path.expanduser(text)))

    # "Downloads" means the Downloads folder, not a folder of that name
    # inside the Desktop. This is what the model actually says.
    named = _NAMED.get(expanded.strip("\\/").lower())
    if named:
        return named

    # "\\x" with no drive is rooted, not relative: since Python 3.13 isabs()
    # says False for it, and joining it to the Desktop kept only the drive.
    if os.path.isabs(expanded) or re.match(r"^[\\/](?![\\/])", expanded):
        absolute = os.path.normpath(expanded)
        # "/Users/username/Desktop/x", "C:\Users\you\Desktop\x": a profile path
        # made up by the model. When that folder does not exist, the folder it
        # names -- the user's Desktop -- is what was meant.
        segments = absolute.split(os.sep)
        lowered = [s.lower() for s in segments]
        if "users" in lowered:
            at = lowered.index("users")
            if at + 2 < len(segments) and lowered[at + 2] in _NAMED \
                    and lowered[at + 2] != "home" \
                    and not os.path.isdir(os.path.abspath(os.sep.join(segments[:at + 3]))):
                return os.path.normpath(os.path.join(_NAMED[lowered[at + 2]],
                                                     *segments[at + 3:]))
        return os.path.abspath(absolute)

    # Deliberately NOT os.path.abspath: that resolves against the working
    # directory, which is the bug described at the top of this file.
    if prefer_existing:
        for base in _BASES:
            candidate = os.path.normpath(os.path.join(base, expanded))
            if os.path.exists(candidate):
                return candidate
    return os.path.normpath(os.path.join(_BASES[0], expanded))


def _short(path):
    """A path with the user's home folder collapsed, for reading aloud."""
    home = _NAMED.get("home")
    if home and str(path).lower().startswith(home.lower()):
        return "~" + str(path)[len(home):]
    return str(path)


def _size(count):
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.0f}{unit}" if unit == "B" else f"{count:.1f}{unit}"
        count /= 1024.0


# ================================================================
# READING
# ================================================================
def get_user_folders() -> str:
    """Returns the real paths of the user's Desktop, Downloads and Documents
    folders. Call this if a file path is unclear or a file operation cannot find
    something, rather than guessing at a C:\\Users path -- when OneDrive is
    backing up these folders the guessed path does not exist."""
    lines = []
    for label in ("desktop", "downloads", "documents", "home"):
        folder = _NAMED.get(label)
        if not folder:
            continue
        missing = "" if os.path.isdir(folder) else "   (does not exist)"
        lines.append(f"{label.title()}: {folder}{missing}")
    lines.append(f"New files land in {_BASES[0]} unless you give a full path.")
    return "\n".join(lines)


def list_directory(path: str = "", limit: int = 100) -> str:
    """Lists the files and folders in a directory, with sizes. Call this BEFORE
    organising, moving or renaming anything, so you pass real filenames to the
    other tools rather than guessed ones. Accepts a full path, or 'Desktop',
    'Downloads', 'Documents'. Defaults to the Desktop."""
    target = _resolve(path)
    if not os.path.isdir(target):
        if os.path.isfile(target):
            return _app.fail(f"'{_short(target)}' is a file, not a folder. Use read_file for it.")
        return _app.fail(f"There is no folder at '{_short(target)}'. Call get_user_folders "
                f"if you are not sure where to look.")

    try:
        entries = sorted(os.listdir(target), key=str.lower)
    except PermissionError:
        return _app.fail(f"'{_short(target)}' cannot be opened -- Windows refused access.")
    except Exception as e:
        return _app.fail(f"Could not list '{_short(target)}': {e}")
    if not entries:
        return f"'{_short(target)}' is empty."

    limit = max(1, int(limit))
    folders, files = [], []
    for name in entries[:limit]:
        full = os.path.join(target, name)
        if os.path.isdir(full):
            folders.append(f"  [folder] {name}")
        else:
            try:
                files.append(f"  {name}  ({_size(os.path.getsize(full))})")
            except OSError:
                files.append(f"  {name}")

    out = [f"{_short(target)} contains {len(entries)} item(s):"]
    out += folders + files
    if len(entries) > limit:
        out.append(f"  ... and {len(entries) - limit} more not shown.")
    return "\n".join(out)


def read_file(filename: str, max_chars: int = 5000) -> str:
    """Reads and returns the contents of a text file. Say clearly if the file is
    longer than what you were shown -- the end may be missing."""
    path = _resolve(filename)
    # With a cloud brain, what this returns is sent to the provider. The key
    # file and the app's settings never leave the machine that way.
    refusal = _app.guard.check_read(path) if hasattr(_app.guard, "check_read") else None
    if refusal:
        return refusal
    if os.path.isdir(path):
        return _app.fail(f"'{_short(path)}' is a folder. Use list_directory for it.")
    if not os.path.isfile(path):
        return _app.fail(f"There is no file at '{_short(path)}'. Call list_directory to see "
                f"the real filenames before trying again.")

    limit = max(1, int(max_chars))
    try:
        total = os.path.getsize(path)
        with open(path, encoding="utf-8", errors="replace") as handle:
            content = handle.read(limit)
    except PermissionError:
        return _app.fail(f"'{_short(path)}' cannot be read -- Windows refused access.")
    except Exception as e:
        return _app.fail(f"Could not read '{_short(path)}': {e}")
    if not content.strip():
        return f"'{_short(path)}' is empty."
    if len(content) >= limit and total > limit:
        return (content + f"\n\n[This is the first {limit} characters of "
                          f"{_size(total)}. The rest was not read.]")
    # Counted here, not by eye: asked "how many lines?", a model reading the
    # text answered 2 for a file of 3.
    lines = len(content.rstrip("\n").split("\n"))
    return content.rstrip("\n") + f"\n\n[{lines} line{'s' if lines != 1 else ''}]"


def search_files(keyword: str, search_path: str = "", limit: int = 25) -> str:
    """Searches the user's folders for filenames containing a word, and returns
    the full paths. Use this when the user refers to a file but you do not know
    where it is."""
    keyword = str(keyword or "").strip().lower()
    if not keyword:
        return _app.fail("Give me something to search for.")
    roots = [_resolve(search_path)] if search_path else list(_BASES)
    limit = max(1, int(limit))

    # A time budget, not just a count. Documents can hold a hundred thousand
    # files, and a search that is still walking after twenty seconds reads to
    # the user as the assistant having hung. Partial results now beat complete
    # results later, as long as it says which it gave.
    deadline = time.time() + 8.0
    matches, ran_out = [], False

    for root in roots:
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            if time.time() > deadline:
                ran_out = True
                break
            dirnames[:] = [d for d in dirnames if not d.startswith((".", "$"))]
            for name in filenames:
                if keyword in name.lower():
                    matches.append(os.path.join(dirpath, name))
                    if len(matches) >= limit:
                        break
            if len(matches) >= limit:
                break
        if len(matches) >= limit or ran_out:
            break

    if not matches:
        where = _short(roots[0]) if search_path else "the usual folders"
        return f"Nothing matching '{keyword}' was found in {where}."

    out = [f"{len(matches)} file(s) matching '{keyword}':"]
    out += [f"  {p}" for p in matches]
    if len(matches) >= limit:
        out.append("  (stopped at the limit -- there may be more.)")
    elif ran_out:
        out.append("  (search timed out -- there may be more.)")
    return "\n".join(out)


# ================================================================
# WRITING
# ================================================================
# Every function below consults the guard before touching anything. That is
# not defensive style, it is the plugin contract: the core self test fails any
# plugin that writes without doing this, because one bad argument is all that
# stands between a file tool and the assistant's own source code.
def create_file(filename: str, content: str = "") -> str:
    """Creates a text file with the given content, overwriting it if it already
    exists. Relative names land on the Desktop; give a full path to put it
    somewhere else."""
    path = _resolve(filename, prefer_existing=False)

    refusal = _app.guard.check(path, action="create or overwrite")
    if refusal:
        return refusal

    if os.path.isdir(path):
        return _app.fail(f"'{_short(path)}' is a folder, so it was not overwritten.")
    existed = os.path.isfile(path)
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(str(content))
    except PermissionError:
        return _app.fail(f"'{_short(path)}' could not be written -- Windows refused access.")
    except Exception as e:
        return _app.fail(f"Could not create '{_short(path)}': {e}")
    verb = "Replaced" if existed else "Created"
    return f"{verb} {_short(path)} ({len(str(content))} characters)."


def append_to_file(filename: str, content: str) -> str:
    """Adds text to the end of a text file, creating it if it does not exist.
    Use this rather than read_file plus create_file when adding to something."""
    path = _resolve(filename)

    refusal = _app.guard.check(path, action="append to")
    if refusal:
        return refusal

    if os.path.isdir(path):
        return _app.fail(f"'{_short(path)}' is a folder, so nothing was appended.")
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        text = str(content)
        # "Add the line 'charger'" to a file holding "passport" once made
        # "passportcharger": what is added starts on a line of its own.
        if text and not text.startswith(("\n", "\r")) and os.path.isfile(path) \
                and os.path.getsize(path):
            with open(path, "rb") as existing:
                existing.seek(-1, os.SEEK_END)
                if existing.read(1) not in (b"\n", b"\r"):
                    text = "\n" + text
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    except PermissionError:
        return _app.fail(f"'{_short(path)}' could not be written -- Windows refused access.")
    except Exception as e:
        return _app.fail(f"Could not append to '{_short(path)}': {e}")
    return f"Added {len(str(content))} characters to {_short(path)}."


def create_folder(path: str) -> str:
    """Creates a folder. Relative names are created on the Desktop, next to the
    files you are probably sorting. Use this before moving files into it."""
    target = _resolve(path, prefer_existing=False)

    refusal = _app.guard.check(target, action="create a folder at")
    if refusal:
        return refusal

    if os.path.isdir(target):
        return f"{_short(target)} already exists."
    if os.path.isfile(target):
        return _app.fail(f"'{_short(target)}' is already a file, so no folder was made.")
    try:
        os.makedirs(target, exist_ok=True)
    except Exception as e:
        return _app.fail(f"Could not create '{_short(target)}': {e}")
    return f"Created the folder {_short(target)}."


def move_file(source: str, destination: str) -> str:
    """Moves or renames a file. To organise a folder: list_directory first, then
    create_folder for each category, then move_file once per file. If the
    destination is a folder the file is moved into it."""
    src = _resolve(source)
    dst = _resolve(destination, prefer_existing=False)

    # Both ends matter. Moving a protected file AWAY deletes it just as surely
    # as unlink does, and moving anything ONTO one overwrites it.
    refusal = _app.guard.check_all(src, dst, action="move")
    if refusal:
        return refusal

    if not os.path.exists(src):
        return _app.fail(f"There is no file at '{_short(src)}' -- call list_directory to get "
                f"the real filenames.")

    # A destination with no file extension is meant as a folder. Without this
    # a move into a not-yet-created "Images" silently RENAMES the file to
    # "Images" instead, which looks like the file vanishing.
    if os.path.isdir(dst) or not os.path.splitext(dst)[1]:
        try:
            os.makedirs(dst, exist_ok=True)
        except Exception as e:
            return _app.fail(f"Could not create the destination '{_short(dst)}': {e}")
        dst = os.path.join(dst, os.path.basename(src))
        refusal = _app.guard.check(dst, action="move onto")
        if refusal:
            return refusal

    if os.path.exists(dst):
        return (f"'{_short(dst)}' already exists, so nothing was moved. Give it a "
                f"different name, or delete the old one first.")

    try:
        shutil.move(src, dst)
    except Exception as e:
        return _app.fail(f"Could not move '{_short(src)}': {e}")
    return f"Moved {os.path.basename(src)} to {_short(dst)}."


def copy_file(source: str, destination: str) -> str:
    """Copies a file, leaving the original where it is. If the destination is a
    folder the copy is placed inside it."""
    src = _resolve(source)
    dst = _resolve(destination, prefer_existing=False)

    refusal = _app.guard.check(dst, action="copy over")
    if refusal:
        return refusal

    if not os.path.exists(src):
        return _app.fail(f"There is no file at '{_short(src)}' -- call list_directory to get "
                f"the real filenames.")
    if os.path.isdir(src):
        return _app.fail(f"'{_short(src)}' is a folder. This copies files, not folders.")
    if os.path.isdir(dst) or not os.path.splitext(dst)[1]:
        try:
            os.makedirs(dst, exist_ok=True)
        except Exception as e:
            return _app.fail(f"Could not create the destination '{_short(dst)}': {e}")
        dst = os.path.join(dst, os.path.basename(src))
        refusal = _app.guard.check(dst, action="copy onto")
        if refusal:
            return refusal

    try:
        shutil.copy2(src, dst)
    except Exception as e:
        return _app.fail(f"Could not copy '{_short(src)}': {e}")
    return f"Copied {os.path.basename(src)} to {_short(dst)}."


def delete_file(filename: str) -> str:
    """Sends a file to the Recycle Bin, where the user can get it back. Say what
    you deleted and that it went to the Recycle Bin, not that it is gone."""
    path = _resolve(filename)

    refusal = _app.guard.check(path, action="delete")
    if refusal:
        return refusal

    if not os.path.exists(path):
        return _app.fail(f"There is nothing at '{_short(path)}' to delete.")
    if os.path.isdir(path):
        return (f"'{_short(path)}' is a folder. This deletes files only -- deleting "
                f"a whole folder is not something I will do on my own.")

    # send2trash rather than os.remove wherever possible: a wrong file in the
    # Recycle Bin is an inconvenience, a wrong file unlinked is gone.
    try:
        from send2trash import send2trash
        send2trash(path)
        return f"Moved {os.path.basename(path)} to the Recycle Bin."
    except ImportError:
        return ("send2trash is not installed, so I did not delete anything -- I am "
                "not going to permanently remove a file when the recoverable route "
                "is unavailable. Run: pip install send2trash")
    except Exception as e:
        return _app.fail(f"Could not delete '{_short(path)}': {e}")
_CATEGORIES = {
    "Images": (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".webp", ".ico",
               ".tiff", ".heic"),
    "Documents": (".pdf", ".doc", ".docx", ".txt", ".rtf", ".odt", ".xls", ".xlsx",
                  ".ppt", ".pptx", ".csv", ".md"),
    "Video": (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v"),
    "Audio": (".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"),
    "Archives": (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"),
}


def organise_folder(path: str = "", include_other: bool = False) -> str:
    """Sorts every file in a folder into subfolders by type -- Images, Documents,
    Video, Audio, Archives. Use this when the user asks to tidy up, organise or
    sort a messy folder. Defaults to the Desktop. Set include_other to True to
    also sweep up files that match no category."""
    target = _resolve(path)

    # The whole folder is checked once, up front. Pointed at the project this
    # would scatter the assistant's own source into Documents/ and Other/ and
    # break it -- which the version of this that shipped as a generated tool
    # would happily have done, because it moved files with no check at all.
    refusal = _app.guard.check(target, action="organise")
    if refusal:
        return refusal

    if not os.path.isdir(target):
        return _app.fail(f"There is no folder at '{_short(target)}' to organise.")
    try:
        entries = os.listdir(target)
    except Exception as e:
        return _app.fail(f"Could not read '{_short(target)}': {e}")
    moved = {}
    skipped = 0
    problems = []

    for name in entries:
        source = os.path.join(target, name)
        if not os.path.isfile(source):
            continue

        extension = os.path.splitext(name)[1].lower()
        category = next((c for c, exts in _CATEGORIES.items() if extension in exts), None)
        if category is None:
            if not include_other:
                skipped += 1
                continue
            category = "Other"

        destination_dir = os.path.join(target, category)
        destination = os.path.join(destination_dir, name)

        # Checked per file as well as per folder. The folder check above cannot
        # know that one entry is a symlink or junction pointing somewhere it
        # should not be followed to.
        if _app.guard.check(source) or _app.guard.check(destination):
            problems.append(f"{name} (protected)")
            continue
        if os.path.exists(destination):
            problems.append(f"{name} (already in {category})")
            continue

        try:
            os.makedirs(destination_dir, exist_ok=True)
            shutil.move(source, destination)
            moved[category] = moved.get(category, 0) + 1
        except Exception as e:
            problems.append(f"{name} ({e})")

    if not moved:
        # Nothing moved is not the same as nothing happened. Files blocked by a
        # name collision or by the guard have to be named here, or the only
        # report the user gets is a flat "nothing was moved" that hides the
        # reason -- which is the kind of quiet half-success this codebase is
        # supposed to be free of.
        detail = ""
        if problems:
            detail += (f" {len(problems)} file(s) could not be moved: "
                       f"{', '.join(problems[:4])}.")
        if skipped:
            detail += f" {skipped} file(s) matched no category."
        return f"Nothing was moved in {_short(target)}.{detail}"

    summary = ", ".join(f"{count} into {category}"
                        for category, count in sorted(moved.items()))
    out = f"Organised {_short(target)}: moved {sum(moved.values())} file(s) -- {summary}."
    if skipped:
        out += f" {skipped} file(s) matched no category and were left alone."
    if problems:
        out += f" Could not move {len(problems)}: {', '.join(problems[:4])}."
    return out


# ================================================================
def register(app):
    global _app
    _app = app
    _setup_folders()

    for func in (get_user_folders, list_directory, read_file, search_files):
        app.add_function(func, read_only=True)
    for func in (create_file, append_to_file, create_folder, move_file, copy_file,
                 delete_file, organise_folder):
        app.add_function(func)

    # Only listings get a fast path. Everything that writes goes through the
    # model on purpose: a regex that decides what "delete the old one" means is
    # a regex that will one day be wrong about it, and the second saved is not
    # worth the file.
    app.add_fastpath_rule(
        r"^(?:list|show|what(?:'s| is)\s+(?:in|on))\s+(?:my\s+)?"
        r"(?P<path>desktop|downloads|documents)$",
        "list_directory", {"path": "path"})

    app.log(f"ready, {len(_BASES)} user folder(s), new files land in {_BASES[0]}")
