# The community catalogue

The Community page lists plugins other people have made. It works the way
Obsidian's community plugins do. The catalogue is one JSON file in a GitHub
repository, each entry points at the repository where a plugin's code lives,
and publishing a plugin is a pull request that adds an entry.

What is different here is that **nothing installed from the catalogue runs
until you have read it and approved it**, and it goes back for review whenever
its code changes.

---

## Installing a plugin

1. **Community** → find a plugin → **Install**.
2. Das downloads the plugin's folder from GitHub as a zip and checks it:
   - it must come over https,
   - it must be under 25 MB, and unpack to under 100 MB and 2,000 files,
   - no file may land outside the plugin's folder (no absolute paths, no `..`,
     no drive letters),
   - when the entry has a `sha256`, the download must match it exactly.
3. The plugin is copied into `plugins/`, **switched off**. Its functions are
   read from its source without running any of it, so the review screen can
   show you what it would add.
4. The review screen opens. It shows every file, the permissions the plugin
   declares, and the permissions its code appears to use. **Approve and turn
   on** does what it says. **Not now** leaves it installed and off.

You can also install a plugin someone sent you: **Skills → Install from
file…**, then pick a `.zip` or a folder. It goes through the same checks and
the same review.

### Updates

When the catalogue lists a newer version than the one you have, the plugin's
card offers **Update**. An update replaces the folder (the old one goes to the
recycle bin) and, because its code is new, goes back to review like a new
install.

### What "approved" means

Approval is a SHA-256 fingerprint of everything in the plugin that can run:
every `.py` file, the manifest, and any step files. It is kept in
`config/trust.json`, which none of the assistant's tools can read or write.

- Change one byte of an approved plugin and it is switched off and waits for
  review. This covers an update, a local edit, and a file someone else dropped
  in.
- The exception is a plugin you mark as yours (**Skills → I'm developing
  this**). Your own edits load without asking, because you wrote them.
- Approving a plugin approves that exact code, not its name. A different
  plugin installed under the same id is new code and is reviewed as such.

### Removing a plugin

**Skills → the plugin → Uninstall.** The folder goes to the recycle bin.

---

## Publishing a plugin

1. **Write it.** Read the [plugin guidelines](PLUGIN_GUIDELINES.md). Use
   **Community → Create a plugin** for a working starting point, or **Share**
   on the Skills page to turn a skill you built into a plugin.
2. **Put it on GitHub** in a public repository. One plugin per repository is
   simplest. Several plugins in folders of one repository also work (see
   `path` below).
3. **Get the entry.** **Community → Share yours** (or **Skills → Share…**)
   packs your plugin as a zip and writes its catalogue entry for you.
4. **Open a pull request** that adds the entry to the `plugins` list in
   `community/index.json` in the Das repository.
5. Once it is merged, everyone's Community page shows it within the hour.

### The entry

```json
{
  "id": "pomodoro",
  "name": "Pomodoro",
  "author": "your name",
  "description": "Focus timers you can start and stop by voice.",
  "repo": "you/das-pomodoro",
  "path": "",
  "branch": "main",
  "version": "1.0.0",
  "minAppVersion": "0.2.0",
  "tags": ["productivity"],
  "permissions": ["notifications"],
  "homepage": "https://github.com/you/das-pomodoro",
  "sha256": ""
}
```

| Field | Meaning |
|---|---|
| `id` | Must match the `id` in your `manifest.json`. Das refuses a download whose manifest says otherwise. |
| `repo` | `owner/repository` on GitHub. |
| `path` | The plugin's folder inside the repository, or `""` when the manifest is at the top. |
| `branch` | The branch to download. Default `main`. |
| `version` | The version in your manifest. Raise both together when you release. |
| `minAppVersion` | The plugin API version you need (`0.2.0` for anything in the current API). |
| `tags` | A few words people filter by: `productivity`, `music`, `developer`, `web`, `automation`, `files`... |
| `permissions` | The same list as your manifest. It is shown before install. |
| `download` | Optional. A direct https link to a zip, instead of `repo` and `branch`. |
| `sha256` | Optional but recommended. The SHA-256 of that zip. When present, a download that does not match is refused. It only makes sense with a fixed `download` link (a release asset), because a branch's zip changes with every commit. |

### Releasing an update

Raise `version` in your `manifest.json`, push, and open a pull request that
raises `version` in your catalogue entry. People with the plugin see
**Update**. Everyone who updates reviews the new code before it runs, so keep
updates focused and describe what changed in your README.

---

## Maintaining the catalogue

The catalogue Das reads is set by `COMMUNITY_INDEX_URL` in `controls.py`, or
on **Settings → Privacy and safety → Community catalogue address**. By default
it is the raw URL of `community/index.json` on the main branch of the Das
repository, so the catalogue goes live once that file is pushed there.

- The live catalogue is fetched at most once an hour and cached in
  `cache/community/`. If it cannot be reached, Das uses the last saved copy,
  then the copy bundled with the app, so the page is never empty.
- Entries in the live catalogue win over the bundled ones with the same `id`.
  Bundled entries that the live one lacks are still shown.
- `"official": true` marks the plugins that ship with Das. It sorts them first
  and gives them the Official tag. Only the maintainers should set it.

### Reviewing a pull request

Before merging an entry, check:

- [ ] The repository is public and the `id` matches its manifest.
- [ ] The code is readable source: no minified or obfuscated files, no bundled executables, nothing downloaded and run later.
- [ ] Nothing happens at import time, and `register()` only registers.
- [ ] File writes go through `app.guard.check`, and nothing touches `keys.txt` or `config/`.
- [ ] The declared permissions match what the code does.
- [ ] Keys are `kind="secret"` settings, not function arguments.
- [ ] No telemetry, and no network calls the user did not ask for.
- [ ] Functions have docstrings that say when to use them, and return sentences.

Merging is not the safety net, though. Each user still reviews and approves the
exact code on their own machine. The catalogue review is what keeps the list
worth browsing.

---

## For the curious: why this design

- **A JSON file in a repository** means no server to run, no accounts, and a
  full public history of what was listed and when. Pull requests are the
  review queue.
- **Downloading the folder, not a package** means what you review is exactly
  what runs. There is no build step between the source on GitHub and the code
  on your PC.
- **Fingerprints instead of names** means an approval cannot be inherited by
  different code.
- **Approvals kept where tools cannot write** means a model with a file tool
  cannot approve its own work. `config/` is outside every folder the
  assistant's tools may write to, and outside every folder they may read.
