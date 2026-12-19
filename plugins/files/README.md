# Files

Read, write, move, copy, delete, search and organise the user's files.

The first capability rebuilt as a plugin, from the ten file functions that used
to live in `actions.py`.

## What it provides

| Function | |
|---|---|
| `get_user_folders()` | where Desktop, Downloads and Documents actually are |
| `list_directory(path, limit)` | files and folders with sizes |
| `read_file(filename, max_chars)` | contents, saying so if truncated |
| `search_files(keyword, search_path, limit)` | find a file by part of its name |
| `create_file(filename, content)` | write, saying whether it replaced something |
| `append_to_file(filename, content)` | add to the end |
| `create_folder(path)` | |
| `move_file(source, destination)` | move or rename |
| `copy_file(source, destination)` | |
| `delete_file(filename)` | to the Recycle Bin, never unlinked |
| `organise_folder(path, include_other)` | sort into Images/Documents/Video/Audio/Archives |

## Where a name lands

One resolver, used by everything, which **never consults the working
directory**:

- An absolute path is used as-is.
- `Desktop`, `Downloads`, `Documents`, `Home` mean those folders.
- Any other relative name is looked for in the user's folders. If it exists
  somewhere, that is where it resolves. If it does not, it lands on the
  Desktop.

Reading searches all three folders; writing a *new* file goes to the Desktop,
because there is nothing to find and the Desktop is where the user is looking.

The folders come from Windows via `controls.py`, not from gluing the username
onto `C:\Users\...`. With OneDrive backing them up the built path does not
exist, and the symptom is not an error — it is every file command quietly
working on a folder nobody can see.

## What is not restricted

There is deliberately no fence confining this to Desktop/Downloads/Documents.
People keep files in `C:\work` and `D:\photos`. The one hard boundary is the
guard: nothing here can touch the assistant's own source, whatever path it is
handed. All eight write paths are tested against a real core file.

## Three bugs fixed from the original

Each has a regression check in `test_plugin.py`.

1. **Relative paths used the working directory.** `_resolve_path` returned any
   path with a directory component unchanged, so `Sorted/PDFs/x.txt` resolved
   against whatever folder the app was launched from. The user watched the
   Desktop and nothing appeared.

2. **`list_directory("Downloads")` looked in the launch directory** and
   reported that Downloads did not exist.

3. **Moving into a folder renamed the file instead.** A destination with no
   extension was treated as a filename, so moving `report.pdf` into a
   not-yet-existing `Archive` renamed it to `Archive`. From the outside the
   file simply vanished.

Plus one found while writing the tests: `organise_folder` reported "nothing was
moved" while silently swallowing the list of files it had skipped.

## organise_folder replaces a generated tool

There was a `tools/organise_folder.py` written by Gemini that did the same job
with `shutil.move` and **no guard check at all** — pointed at the project it
would have scattered the assistant's own source into `Documents/` and `Other/`.
The registry now detects the duplicate name, the plugin wins the claim, and the
old one is listed as shadowed so you can remove it from the Tools panel.

## Tests

19 checks, all in a temporary directory — nothing touches real files, which
matters more here than anywhere else because the thing under test deletes
things.

```bash
python selftest.py
```
