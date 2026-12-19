# Setting up Das

There are three ways to install Das, and all three end in the same place.

| Way | For | You do |
|---|---|---|
| [**Setup.exe**](#1-setupexe) | most people | double-click it and wait |
| [**install.ps1**](#2-installps1-from-a-terminal) | a clone, from a terminal | one command, answering Y/n |
| [**By hand**](#3-by-hand) | knowing exactly what happened | every step yourself |

Then see [First run](#first-run). If something goes wrong, see
[Troubleshooting](#troubleshooting).

## What you need

| | |
|---|---|
| **Windows 11** | Windows 10 probably works, but isn't tested |
| **Disk space** | about 5 GB for Python and packages (3 GB without an NVIDIA card), plus 2 to 6 GB for a local model |
| **An NVIDIA graphics card** *(optional)* | makes local models and speech recognition fast. Without one, the *Light* preset runs on any PC, and the *Cloud* preset runs on a cloud model |
| **Brave** | the browser plugin works in your real Brave profile, with your logins. To use Chrome, set `BRAVE_PATH` in `controls.py` |
| **An internet connection** | for the install. Once installed, a local model needs none |

You don't need Anaconda, Tesseract (OCR is pip-only), Visual C++ build tools,
or administrator rights.

---

## 1. Setup.exe

Put `Setup.exe` in the Das folder (next to `assistant.py`) and double-click it.

<p align="center"><img src="docs/demos/setup-window.png" width="460" alt="The Setup window after an install: eight steps, each ticked"></p>

| Step | What it does | If it's already there |
|---|---|---|
| **Das's files** | uses the folder Setup is in; if it isn't in a Das folder, it downloads the code | "already here" |
| **Python 3.13** | downloads Python 3.13 from python.org and installs it silently for this user (no admin, no PATH changes) | uses the one you have |
| **Python packages** | makes `.venv` and installs `requirements.txt`, counting packages as it goes | pip confirms each one in seconds |
| **Speech on the graphics card** | NVIDIA only: installs the CUDA libraries Whisper needs (about 1 GB, 20× faster) | skipped |
| **Ollama** | downloads and installs Ollama quietly, then starts it | uses yours |
| **The AI model** | pulls the model that fits your graphics card (Qwen 3.5 2B, 4B or 9B), with download progress | skipped if downloaded |
| **Das.exe and shortcuts** | builds the launcher, adds a Start menu shortcut, and a desktop one if ticked | keeps it |
| **First settings** | applies the [hardware preset](README.md#any-model-for-any-job) for this PC | never touches existing settings |

Untick **Download the local AI model** if you'll only use cloud models.
**Show details** shows everything each step prints; the same goes to
`%TEMP%\das-setup.log`.

If the install stops, whether cancelled, failed or interrupted, run Setup
again. Each step checks first, so it carries on where it stopped. On a working
install, Setup runs in a few seconds and changes nothing.

**Building Setup.exe.** It's C# compiled with the compiler that ships with
Windows, because it has to run before Python exists. From a working install:

```powershell
.\.venv\Scripts\python.exe launcher\build.py
```

That builds `Setup.exe` and `Das.exe` into the project folder. Both are build
output and are kept out of git. To give Das to someone, attach `Setup.exe` to
a GitHub release alongside the code.

For automated testing, Setup takes `--folder PATH`, `--auto` (start at once),
`--no-shortcuts` and `--close-when-done` (exit code 0 means installed).

---

## 2. install.ps1, from a terminal

From the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

It finds Python 3.13, makes `.venv` and installs the packages. Then it runs
`setup_das.py`, which checks the rest (Ollama, the model, GPU speech, the
launcher, settings) and asks before each download. If Python 3.13 isn't
installed, it says so and stops:

```powershell
winget install Python.Python.3.13
```

`setup_das.py` works on its own too:

```powershell
.\.venv\Scripts\python.exe setup_das.py --check
```

| Flag | Does |
|---|---|
| *(none)* | checks each thing and offers to fix what's missing |
| `--check` | only reports; changes nothing |
| `--yes` | fixes everything without asking |
| `--recommend` | prints the preset that fits this PC, as JSON |
| `--settings` | applies that preset, only if there are no settings yet |

---

## 3. By hand

### Python and the virtual environment

Install **Python 3.13** from [python.org](https://www.python.org/downloads/).
Tick *Add python.exe to PATH*, and leave *tcl/tk* checked (`pyautogui` needs
`tkinter`). Then, in the project folder, make the venv with 3.13
specifically, not whatever `python` happens to resolve to:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe" -m venv .venv
```

```powershell
.\.venv\Scripts\python.exe -m pip install --upgrade pip
```

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Calling the venv's Python by its path works without activating it, and
without PowerShell's script policy getting in the way. If you'd rather
activate it (`.\.venv\Scripts\Activate.ps1`) and Windows refuses with
*running scripts is disabled*, allow local scripts for your account once:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### A local model

Install [Ollama](https://ollama.com/download), then pull the model for your
graphics card:

| Graphics card | Preset | Model |
|---|---|---|
| none, or under 4 GB | Light | `ollama pull qwen3.5:2b` |
| NVIDIA, 4 to 8 GB | Balanced | `ollama pull qwen3.5:4b` |
| NVIDIA, 12 GB or more | Performance | `ollama pull qwen3.5:9b` |

Pick the model that fits on the card *whole*. On a 6 GB card the 9B spills
half onto the CPU and is several times slower than the 4B.

### Speech recognition on the GPU (NVIDIA)

Whisper runs on CTranslate2, which needs its own CUDA libraries. It doesn't
use torch's:

```powershell
.\.venv\Scripts\python.exe -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
```

That's about 1 GB. Das finds the libraries inside the venv by itself. A
5-second clip then takes 0.08 s, against 1.6 s on the CPU.

### The launcher, and a check

```powershell
.\.venv\Scripts\python.exe launcher\build.py
```

```powershell
.\.venv\Scripts\python.exe selftest.py
```

The self-test runs the real tools against this PC and prints `ok`, `FAIL` or
`skip` for each. It's safe: nothing in it deletes, sends, buys or types into a
window you're using. For the testbench, which uses its own throwaway browser,
also run `.\.venv\Scripts\python.exe -m playwright install chromium`.

---

## First run

Start **Das.exe**, or `.\.venv\Scripts\python.exe assistant.py` to see its
output in the console. `Das.exe` writes that output to `config/das.log`
instead. Starting Das while it's already running brings the open window
forward.

1. **Approve the plugins.** **Skills** lists each plugin with its source.
   Nothing runs until you approve it. After an update, a plugin whose code
   changed asks again.
2. **Check the models.** **Models → This PC** shows your hardware, the preset
   that fits it, and how much of each local model fits on the graphics card.
   One click applies a preset.
3. **Add API keys,** if you want cloud models, under **Models → Accounts**.
4. **Talk:** type in the box, or hold <kbd>Ctrl</kbd>+<kbd>B</kbd> and speak.

### API keys

Keys typed into **Models → Accounts** are stored in **Windows Credential
Manager** (encrypted for your user by Windows, under *Nova Assistant*). Das
also reads, in this order:

1. **Environment variables:** `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`,
   `GEMINI_API_KEY` (or `GOOGLE_API_KEY`), `OPENROUTER_API_KEY`,
   `GROQ_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, `XAI_API_KEY`,
   `TOGETHER_API_KEY`
2. **Credential Manager**
3. **`keys.txt`** in the project folder (gitignored), as `name = value` lines:

   ```
   gemini = your-key
   anthropic = sk-ant-...
   ```

   A bare line with no name counts as the Gemini key. Save the file as UTF-8.

A key is only ever sent to the provider it's named for. No tool Das can call
is able to read `keys.txt`, `config/` or Credential Manager.

### Voices

The Windows voice works with nothing extra. For a more natural one, install one
of these and choose it under **Models → Voice**:

| Voice | Install | Notes |
|---|---|---|
| Windows | nothing | instant, robotic, offline |
| Piper | `pip install piper-tts` | natural, offline, fast on any CPU; downloads a ~60 MB voice the first time |
| Edge | `pip install edge-tts` | very natural, free, needs the internet |
| OpenAI | nothing | needs an OpenAI key |
| Kokoro | see below | the most natural offline voice; best with a GPU |

**Kokoro on Python 3.13.** Two of its packages claim to be incompatible with
3.13, and neither really is: Kokoro pins `numpy==1.26.4`, and misaki declares
`Requires-Python <3.13` although it's pure Python. Skip both checks and supply
the dependencies yourself:

```powershell
pip install --no-deps "kokoro==0.7.16"
```

```powershell
pip install torch transformers loguru regex espeakng-loader num2words phonemizer-fork "spacy>=3.8,<3.9"
```

```powershell
pip install --no-deps --ignore-requires-python "misaki==0.7.16"
```

```powershell
python -m spacy download en_core_web_sm
```

Don't use `pip install "misaki[en]"`: on 3.13 it picks a misaki older than
Kokoro accepts. Kokoro downloads its voice model (~330 MB) the first time it
speaks. `pip check` will complain that kokoro wants numpy 1.26.4; that's
expected, and safe to ignore. The default torch on Windows is CPU-only, which
is fine for Kokoro. For the GPU build:

```powershell
pip install torch --index-url https://download.pytorch.org/whl/cu128
```

---

## Updating

```powershell
git pull
```

Then run `Setup.exe` (or `install.ps1`) again to pick up new packages.
Plugins whose code changed wait for your approval in **Skills**.

## Uninstalling

1. Close Das, and delete the Das folder. Your settings, approvals and memory
   are in its `config/` folder, so they go with it.
2. Delete the **Das** shortcuts from the Start menu and the desktop.
3. To free the model's space: `ollama rm qwen3.5:4b` (or whichever you pulled).
   Uninstall Ollama and Python 3.13 from **Settings → Apps** if nothing else
   uses them.
4. To remove saved keys, open **Credential Manager → Windows Credentials**
   and delete the *Nova Assistant* entries.

---

## Troubleshooting

**Setup says it couldn't download Das.**
Setup only downloads the code when it isn't already in a Das folder, and that
needs the repository to be public. Put `Setup.exe` in the Das folder and run it
there.

**Setup stopped at a step.**
Click **Show details**, or open `%TEMP%\das-setup.log`. Fix what it says, then
run Setup again; it continues from that step.

**Replies are slow.**
Check **Models → This PC**. When a local model doesn't fit on the graphics
card, Ollama quietly runs the rest on the CPU, and every reply slows down
several times. Pick a model that fits whole. Setting `OLLAMA_FLASH_ATTENTION=1`
and `OLLAMA_KV_CACHE_TYPE=q8_0` (as environment variables, before Ollama
starts) leaves more room on the card.

**`cudnn64_9.dll` or `cublas64_12.dll is not found`.**
Install the GPU speech libraries (see
[above](#speech-recognition-on-the-gpu-nvidia)), or choose *CPU only* under
**Models → Hearing**.

**The app disappears with no error when I speak.**
Two OpenMP runtimes are clashing (torch's and CTranslate2's). `runtime.py`
must be the first import in `assistant.py`, above numpy.

**The brain says Ollama isn't running.**
Start Ollama from the Start menu, or choose a cloud brain. **Models → Roles →
Test** sends one tiny request and says exactly what went wrong.

**Every cloud call fails as if the server were down.**
A proxy that inspects HTTPS is re-signing traffic. `truststore` (in
`requirements.txt`) handles that; check it installed.

**It never speaks.**
**Models → Voice** shows which voice is in use and why the others aren't
available.

**File commands seem to do nothing.**
OneDrive backs up your folders, so your real Desktop is under OneDrive. Das
asks Windows where the folders are rather than guessing; check the paths Das
reports.

**A recording clicks the wrong thing.**
A step that can't find its control by name falls back to its position inside
the window. Open the steps and set that step to *let the assistant work it
out*, or record it again.

**Das says it can't do something it clearly can.**
The skill is switched off, or waiting for approval. Check **Skills**.

**pip installs into the wrong Python, or asks for C++ build tools.**
pip is running under another Python. That's often the newest one on PATH, and
wheels ending in `cp314` give it away. Use the venv's Python explicitly:
`.\.venv\Scripts\python.exe -m pip install -r requirements.txt`.

**A "Windows fatal exception" in `config/crash.log`.**
Usually harmless: Python's fault handler also logs COM errors that Windows
handled itself (`0x80010108`, `0x8001010d`). The log says whether the last
session ended cleanly. That's the line to check.

---

## Why Python 3.13

3.13 is the version Das is tested on, with the package set below, and the one
the Kokoro steps were worked out for. `requirements.txt` also installs on 3.14,
but Das hasn't been tested there. 3.12 installs, but pulls kokoro 0.9 and
rapidocr 1.4, whose API changes you'd be debugging instead of using.

Verified on Python 3.13.9, Windows 11: PyQt6 6.11 · faster-whisper 1.2.1 ·
ctranslate2 4.8.2 · numpy 2.5.2 · sounddevice 0.5.6 · rapidocr-onnxruntime
1.2.3 · anthropic 1.13 · keyring 25.7 · playwright 1.62 · pywin32 312 ·
uiautomation 2.0.29 · winrt-runtime 3.2.1.

## Settings you might change by hand

Defaults live in [`controls.py`](controls.py), with a comment at each one.
Changes made in the app go to `config/settings.json` and are laid over the
defaults, so `controls.py` is never rewritten.

| Setting | Default | |
|---|---|---|
| `HOLD_TO_TALK_KEY` | `"ctrl+b"` | e.g. `caps lock`, `f8`, `alt+v` (also under Settings → Talking) |
| `WAKE_WORD` / `WAKE_WORD_ENABLED` | `"boss"` / `False` | always-listening mode |
| `BRAVE_PATH` | Brave's default install | point at `chrome.exe` to use Chrome |
| `DEFAULT_MUSIC_APP` | `"Apple Music"` | |
| `OLLAMA_NUM_CTX` | `12288` | context window for local models |
| `IDLE_UNLOAD_SECONDS` | `300` | release local models after this long idle |
| `MAX_TOOL_HOPS` | `12` | skill calls before a turn is cut off |

## Optional: face unlock

`reference/login.py` is a lock screen that unlocks when it recognises your
face. Das doesn't import it. It needs `deepface`, `opencv-python` and `scipy`,
which pull in TensorFlow (about 600 MB). Put reference photos in
`authorized_faces/`. Both that folder and the embeddings it builds are
gitignored, because biometric data doesn't belong in a repository.
