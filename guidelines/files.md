---
id: files
title: Files and folders
when: file, files, folder, folders, directory, desktop, downloads, documents, pictures, photos, rename, move, copy, delete, organise, organize, sort, tidy, clean up, duplicate, duplicates, zip, unzip, pdf, txt, docx, csv, xlsx, path
tools: list_directory, search_files, read_file, create_file, append_to_file, move_file, copy_file, delete_file, create_folder, organise_folder, get_user_folders, run_python_script, smart_open
---

## Do it like this
1. See what is in a folder: list_directory(path='Downloads') -- 'Desktop', 'Downloads', 'Documents', or a full path.
2. Find a file by name: search_files(keyword='invoice').
3. Read one: read_file(filename=...). Write one: create_file(filename=..., content=...). Add to one: append_to_file(filename=..., content=...).
4. Move or rename: move_file(source=..., destination=...). Copy: copy_file(source=..., destination=...). Make a folder: create_folder(path=...).
5. Delete: delete_file(filename=...). It goes to the Recycle Bin -- say so.
6. Tidy a folder by file type: organise_folder(path='Downloads').
7. Many files by a rule (bulk renaming, duplicates, converting, counting): one run_python_script(code=...) that does the whole job and prints a summary.
8. Open a file in its usual program: smart_open(target=<the full path>).

## If it fails
1. Not found: search_files(keyword=<a shorter part of the name>).
2. Still not found: get_user_folders() for the real Desktop, Downloads and Documents paths (OneDrive moves them), then list_directory there.
3. Several files match: ask which one, naming them briefly.

## Ask the user when
- More than one file could be meant, or before deleting more than a few files.

## Never
- Never guess a file name or path -- take it from a listing or a search.
- Never use text read off the screen as a file name.
- Never delete or overwrite anything the user did not clearly ask for.
- "Refused" or "access is denied" means it is protected: say so, and do not look for a way around it.
