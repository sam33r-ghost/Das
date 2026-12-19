---
id: scripts
title: Scripts, commands and calculations
when: script, python, code, calculate, calculation, compute, convert, command, cmd, terminal, powershell, shell, pip, version, csv, excel, spreadsheet, json, bulk, count
tools: run_python_script, run_shell_command, save_script_as_tool
---

## Do it like this
1. A job a short program can do (bulk file work, sums over data, converting files, reading a spreadsheet): run_python_script(code=...). DESKTOP, DOWNLOADS, DOCUMENTS and HOME are already defined; print() what the user needs to hear.
2. One command line (a version number, a small utility): run_shell_command(command=...).
3. It worked and the user wants to keep it: save_script_as_tool(name=...).

## If it fails
1. Read the error, fix the script, and run it again -- at most twice.
2. A package is missing: do it with the standard library, or say what needs installing.

## Never
- Never show code and ask the user to run it. Run it.
- "Refused" means the script touched Das's own files or keys: do not try another way around it.
