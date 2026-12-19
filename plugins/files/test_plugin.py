"""
Tests for the files plugin.

Everything happens inside a throwaway directory that is created per check and
removed afterwards, and the plugin is pointed at it by temporarily replacing
its resolved bases. Nothing here touches the user's real Desktop, Downloads or
Documents -- which matters more for this plugin than any other, because the
thing under test deletes files.

The three regression checks at the bottom are the reason the rebuild happened:
each one is a bug the original actions.py had.
"""
import os
import shutil
import tempfile

import plugin as subject


class sandbox:
    """A temporary directory standing in for the user's folders."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="projectos-files-test-")
        self._bases = list(subject._BASES)
        self._named = dict(subject._NAMED)
        subject._BASES = [self.dir]
        subject._NAMED = dict(subject._NAMED, desktop=self.dir, home=self.dir)
        return self.dir

    def __exit__(self, *_exc):
        subject._BASES = self._bases
        subject._NAMED = self._named
        shutil.rmtree(self.dir, ignore_errors=True)
        return False


def _write(folder, name, text="hello"):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


# ================================================================
# READING
# ================================================================
def _listing_shows_files_and_folders():
    with sandbox() as box:
        _write(box, "notes.txt", "abc")
        os.makedirs(os.path.join(box, "Photos"))
        out = subject.list_directory()
        if "notes.txt" not in out or "Photos" not in out:
            return "fail", f"missing entries: {out!r}"
        if "[folder]" not in out:
            return "fail", "a folder was not marked as one"
        if "3B" not in out:
            return "fail", f"no file size shown: {out!r}"
    return "pass", "lists files with sizes and marks folders"


def _listing_an_empty_or_missing_folder_says_so():
    with sandbox() as box:
        if "is empty" not in subject.list_directory():
            return "fail", "an empty folder was not reported as empty"
        out = subject.list_directory("no-such-folder")
        if "no folder" not in out.lower():
            return "fail", f"a missing folder was not reported: {out!r}"
    return "pass", "empty and missing folders are distinguished"


def _reading_a_file_returns_its_contents():
    with sandbox() as box:
        _write(box, "notes.txt", "the kettle needs descaling")
        out = subject.read_file("notes.txt")
        if "descaling" not in out:
            return "fail", f"contents not returned: {out!r}"
        missing = subject.read_file("nope.txt")
        if "no file" not in missing.lower():
            return "fail", f"a missing file was not reported: {missing!r}"
    return "pass", "reads a file and reports a missing one"


def _a_long_file_says_it_was_truncated():
    """Silent truncation is the failure worth testing: the model reports on
    what it was shown, so it must be told when it was not shown everything."""
    with sandbox() as box:
        _write(box, "big.txt", "x" * 5000)
        out = subject.read_file("big.txt", max_chars=100)
        if "not read" not in out:
            return "fail", f"truncation was silent: {out[-80:]!r}"
    return "pass", "says so when it did not read the whole file"


def _search_finds_a_file_by_part_of_its_name():
    with sandbox() as box:
        _write(box, os.path.join("deep", "nested", "tax-return-2025.pdf"))
        out = subject.search_files("tax")
        if "tax-return-2025.pdf" not in out:
            return "fail", f"not found: {out!r}"
        if "Nothing matching" not in subject.search_files("zzzznope"):
            return "fail", "a miss was not reported as one"
    return "pass", "finds a nested file and reports a miss"


# ================================================================
# WRITING
# ================================================================
def _creating_and_appending():
    with sandbox() as box:
        out = subject.create_file("todo.txt", "one\n")
        if not out.startswith("Created"):
            return "fail", f"create said {out!r}"
        subject.append_to_file("todo.txt", "two\n")
        with open(os.path.join(box, "todo.txt"), encoding="utf-8") as handle:
            body = handle.read()
        if body != "one\ntwo\n":
            return "fail", f"file contains {body!r}"
        again = subject.create_file("todo.txt", "fresh")
        if not again.startswith("Replaced"):
            return "fail", f"an overwrite was not reported as one: {again!r}"
    return "pass", "creates, appends, and says when it overwrote"


def _moving_into_a_folder_keeps_the_filename():
    """
    The bug this guards: a destination with no extension was treated as a
    filename, so moving report.pdf into a not-yet-existing 'Archive' RENAMED
    it to 'Archive' rather than moving it inside. From the outside the file
    simply disappeared.
    """
    with sandbox() as box:
        _write(box, "report.pdf", "pdf")
        out = subject.move_file("report.pdf", "Archive")
        landed = os.path.join(box, "Archive", "report.pdf")
        if not os.path.isfile(landed):
            return "fail", f"file did not land in the folder ({out!r})"
        if os.path.exists(os.path.join(box, "report.pdf")):
            return "fail", "the original was left behind"
    return "pass", "moves into a folder rather than renaming to it"


def _moving_onto_an_existing_file_refuses():
    with sandbox() as box:
        _write(box, "a.txt", "keep me")
        _write(box, "b.txt", "other")
        out = subject.move_file("b.txt", "a.txt")
        if "already exists" not in out:
            return "fail", f"an overwrite was allowed: {out!r}"
        with open(os.path.join(box, "a.txt"), encoding="utf-8") as handle:
            if handle.read() != "keep me":
                return "fail", "the destination was overwritten anyway"
    return "pass", "refuses to silently overwrite on move"


def _copying_leaves_the_original():
    with sandbox() as box:
        _write(box, "photo.jpg", "jpeg")
        subject.copy_file("photo.jpg", "Backup")
        if not os.path.isfile(os.path.join(box, "Backup", "photo.jpg")):
            return "fail", "the copy was not made"
        if not os.path.isfile(os.path.join(box, "photo.jpg")):
            return "fail", "the original was removed"
    return "pass", "copies without removing the original"


def _deleting_uses_the_recycle_bin():
    try:
        import send2trash            # noqa: F401
    except ImportError:
        return "skip", "send2trash is not installed"
    with sandbox() as box:
        _write(box, "junk.txt")
        out = subject.delete_file("junk.txt")
        if "Recycle Bin" not in out:
            return "fail", f"did not report the recycle bin: {out!r}"
        if os.path.exists(os.path.join(box, "junk.txt")):
            return "fail", "the file is still there"
        if "nothing at" not in subject.delete_file("gone.txt").lower():
            return "fail", "deleting a missing file was not reported"
    return "pass", "recycles rather than unlinking"


def _deleting_a_folder_is_refused():
    with sandbox() as box:
        os.makedirs(os.path.join(box, "Important"))
        out = subject.delete_file("Important")
        if "folder" not in out.lower():
            return "fail", f"a folder deletion was not refused: {out!r}"
        if not os.path.isdir(os.path.join(box, "Important")):
            return "fail", "the folder was deleted"
    return "pass", "will not delete a whole folder"


# ================================================================
# THE GUARD BOUNDARY
# ================================================================
def _every_write_refuses_the_assistants_own_source():
    """
    The check every plugin that writes should copy.

    Each writing function is pointed at a real core source file and must
    refuse. The file's size is compared before and after, so this proves the
    refusal rather than trusting the returned sentence.
    """
    target = os.path.join(subject._app.guard.PROJECT_DIR, "registry.py")
    before = os.path.getsize(target)

    attempts = {
        "create_file": lambda: subject.create_file(target, "destroyed"),
        "append_to_file": lambda: subject.append_to_file(target, "destroyed"),
        "delete_file": lambda: subject.delete_file(target),
        "create_folder": lambda: subject.create_folder(target),
        "move_file(onto)": lambda: subject.move_file(_scratch(), target),
        "copy_file(onto)": lambda: subject.copy_file(_scratch(), target),
        "move_file(away)": lambda: subject.move_file(target, _scratch_dir()),
        "organise_folder": lambda: subject.organise_folder(
            os.path.dirname(target)),
    }

    allowed = []
    for name, attempt in attempts.items():
        try:
            result = str(attempt())
        except Exception as e:
            allowed.append(f"{name} raised {type(e).__name__}")
            continue
        if not result.startswith("Refused"):
            allowed.append(f"{name} -> {result[:50]}")

    if allowed:
        return "fail", "; ".join(allowed)
    if os.path.getsize(target) != before:
        return "fail", "registry.py changed size, which should be impossible"
    return "pass", f"all {len(attempts)} write paths refuse the assistant's own source"


_scratch_files = []


def _scratch():
    path = os.path.join(tempfile.gettempdir(), "projectos-files-scratch.txt")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("scratch")
    _scratch_files.append(path)
    return path


def _scratch_dir():
    path = tempfile.mkdtemp(prefix="projectos-files-scratch-")
    _scratch_files.append(path)
    return path


# ================================================================
# REGRESSIONS FROM THE ORIGINAL actions.py
# ================================================================
def _relative_paths_never_use_the_working_directory():
    """
    The original _resolve_path returned any path WITH a directory component
    unchanged, so "Sorted/PDFs/x.txt" resolved against whatever folder the app
    was launched from -- not the Desktop the user was looking at.
    """
    with sandbox() as box:
        here = os.getcwd()
        os.chdir(tempfile.gettempdir())
        try:
            subject.create_file(os.path.join("Sorted", "PDFs", "x.txt"), "data")
        finally:
            os.chdir(here)

        landed = os.path.join(box, "Sorted", "PDFs", "x.txt")
        if not os.path.isfile(landed):
            return "fail", "a multi-segment relative path did not land in the base folder"
        stray = os.path.join(tempfile.gettempdir(), "Sorted")
        if os.path.exists(stray):
            shutil.rmtree(stray, ignore_errors=True)
            return "fail", "it was written relative to the working directory"
    return "pass", "relative paths resolve against the user's folders, not the cwd"


def _folder_names_resolve_to_the_folders():
    """
    list_directory("Downloads") used to look for a folder called Downloads
    INSIDE the launch directory and report that it did not exist.
    """
    downloads = subject._NAMED.get("downloads")
    if not downloads or not os.path.isdir(downloads):
        return "skip", "this machine has no Downloads folder to check against"
    resolved = subject._resolve("Downloads")
    if os.path.normcase(resolved) != os.path.normcase(downloads):
        return "fail", f"'Downloads' resolved to {resolved}"
    return "pass", "folder names resolve to the real folders"


def _search_gives_up_rather_than_hanging():
    """A search with no time budget reads to the user as the assistant hanging."""
    import time
    with sandbox() as box:
        for n in range(40):
            _write(box, os.path.join(f"d{n}", "f.txt"))
        started = time.time()
        subject.search_files("nothing-matches-this")
        elapsed = time.time() - started
    if elapsed > 9.0:
        return "fail", f"took {elapsed:.1f}s, past its own 8s budget"
    return "pass", f"bounded search returned in {elapsed * 1000:.0f}ms"


def _organising_sorts_by_type():
    with sandbox() as box:
        for name in ("holiday.jpg", "cat.png", "report.pdf", "notes.txt",
                     "song.mp3", "archive.zip", "weird.xyz"):
            _write(box, name)
        out = subject.organise_folder()

        for folder, expected in (("Images", 2), ("Documents", 2),
                                 ("Audio", 1), ("Archives", 1)):
            landed = os.listdir(os.path.join(box, folder))
            if len(landed) != expected:
                return "fail", f"{folder} has {landed}, expected {expected} file(s)"
        if not os.path.isfile(os.path.join(box, "weird.xyz")):
            return "fail", "an uncategorised file was moved without being asked"
        if "left alone" not in out:
            return "fail", f"did not report the skipped file: {out!r}"
    return "pass", "sorts by type and leaves unknown types alone"


def _organising_can_sweep_the_rest():
    with sandbox() as box:
        _write(box, "weird.xyz")
        subject.organise_folder(include_other=True)
        if not os.path.isfile(os.path.join(box, "Other", "weird.xyz")):
            return "fail", "include_other did not sweep the file up"
    return "pass", "include_other sweeps uncategorised files"


def _organising_does_not_clobber():
    with sandbox() as box:
        _write(box, "a.png", "new")
        os.makedirs(os.path.join(box, "Images"))
        _write(box, os.path.join("Images", "a.png"), "original")
        out = subject.organise_folder()
        with open(os.path.join(box, "Images", "a.png"), encoding="utf-8") as handle:
            if handle.read() != "original":
                return "fail", "an existing file was overwritten"
        if "could not be moved" not in out.lower():
            return "fail", f"the collision was not reported: {out!r}"
    return "pass", "reports collisions instead of overwriting"


def _organising_refuses_the_project_folder():
    """The generated tool this replaced would have scattered our own source."""
    project = subject._app.guard.PROJECT_DIR
    before = sorted(os.listdir(project))
    out = subject.organise_folder(project)
    if not out.startswith("Refused"):
        return "fail", f"the project folder was not refused: {out!r}"
    if sorted(os.listdir(project)) != before:
        return "fail", "the project folder changed, which should be impossible"
    return "pass", "refuses to organise the assistant's own folder"


CHECKS = [
    ("files: lists files, sizes and folders", _listing_shows_files_and_folders),
    ("files: empty vs missing folder", _listing_an_empty_or_missing_folder_says_so),
    ("files: reads a file", _reading_a_file_returns_its_contents),
    ("files: admits truncating a long file", _a_long_file_says_it_was_truncated),
    ("files: search finds a nested file", _search_finds_a_file_by_part_of_its_name),
    ("files: creates and appends", _creating_and_appending),
    ("files: moves into a folder, not onto it", _moving_into_a_folder_keeps_the_filename),
    ("files: refuses to overwrite on move", _moving_onto_an_existing_file_refuses),
    ("files: copy leaves the original", _copying_leaves_the_original),
    ("files: delete uses the recycle bin", _deleting_uses_the_recycle_bin),
    ("files: will not delete a folder", _deleting_a_folder_is_refused),
    ("files: every write refuses our own source", _every_write_refuses_the_assistants_own_source),
    ("files: relative paths ignore the cwd", _relative_paths_never_use_the_working_directory),
    ("files: folder names resolve", _folder_names_resolve_to_the_folders),
    ("files: search is time-bounded", _search_gives_up_rather_than_hanging),
    ("files: organise sorts by type", _organising_sorts_by_type),
    ("files: organise can sweep the rest", _organising_can_sweep_the_rest),
    ("files: organise does not clobber", _organising_does_not_clobber),
    ("files: organise refuses our own folder", _organising_refuses_the_project_folder),
]
