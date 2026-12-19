"""
================================================================
SETUP_DAS - first run, in one command
================================================================
    .venv\\Scripts\\python.exe setup_das.py           # check, then fix what is missing (asks first)
    .venv\\Scripts\\python.exe setup_das.py --check   # only report; changes nothing
    .venv\\Scripts\\python.exe setup_das.py --yes     # fix everything without asking

install.ps1 makes the virtual environment and then runs this. Each step looks
before it acts, so running it again on a working setup changes nothing:

  1. Python 3.13 and the packages in requirements.txt
  2. Playwright's Chromium (the testbench's throwaway browser)
  3. This PC's hardware, and the preset that fits it
  4. Ollama, running, with the preset's model pulled
  5. Whisper on the GPU (NVIDIA only: the CUDA libraries, about 1 GB)
  6. Das.exe, the launcher
  7. Settings: the preset applied, on a first run only -- existing settings
     are never touched

It never reads or prints API keys; keys are added in the app (Models -> Accounts).
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# A package per line of requirements.txt that matters most, by import name.
KEY_MODULES = ["PyQt6", "playwright", "faster_whisper", "pynput", "uiautomation", "pyautogui",
               "rapidocr_onnxruntime", "keyring", "requests"]
OLLAMA_URL = "http://localhost:11434"


class Setup:
    def __init__(self, check_only, assume_yes):
        self.check_only = check_only
        self.assume_yes = assume_yes
        self.problems = []

    # ------------------------------------------------------------------
    def say(self, mark, text):
        print(f"  {mark:<5} {text}")

    def ask(self, question):
        if self.check_only:
            return False
        if self.assume_yes:
            return True
        try:
            return input(f"        {question} [Y/n] ").strip().lower() in ("", "y", "yes")
        except EOFError:
            return False

    def run(self, command, what):
        print(f"        running: {' '.join(command)}")
        done = subprocess.run(command, cwd=HERE)
        if done.returncode != 0:
            self.problem(f"{what} failed (exit {done.returncode})")
            return False
        return True

    def problem(self, text):
        self.problems.append(text)
        self.say("FIX", text)

    # ------------------------------------------------------------------
    def python(self):
        version = sys.version_info
        if (version.major, version.minor) != (3, 13):
            self.problem(f"Python {version.major}.{version.minor} -- Das is tested on 3.13 "
                         f"(see README: Why Python 3.13)")
        else:
            self.say("ok", f"Python {sys.version.split()[0]}")
        if not sys.prefix.lower().startswith(os.path.join(HERE, ".venv").lower()):
            self.say("note", "not running from this folder's .venv -- packages go to "
                             f"{sys.prefix}")
        missing = [m for m in KEY_MODULES if importlib.util.find_spec(m) is None]
        if not missing:
            self.say("ok", "packages from requirements.txt")
            return
        self.say("--", f"missing packages: {', '.join(missing)}")
        if self.ask("Install requirements.txt now?"):
            self.run([sys.executable, "-m", "pip", "install", "-r", "requirements.txt"],
                     "pip install")
        else:
            self.problem("packages missing: pip install -r requirements.txt")

    def chromium(self):
        import glob
        browsers = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or \
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright")
        present = bool(glob.glob(os.path.join(browsers, "chromium-*")))
        if present:
            self.say("ok", "Playwright Chromium (for the testbench)")
        elif self.ask("Download Playwright's Chromium (about 150 MB)?"):
            self.run([sys.executable, "-m", "playwright", "install", "chromium"], "playwright install")
        else:
            self.problem("Playwright Chromium missing: python -m playwright install chromium")

    def hardware(self):
        import hardware
        from brains import presets
        self.info = hardware.detect()
        self.preset = presets.get(presets.recommend(self.info))
        self.say("ok", f"this PC: {hardware.describe(self.info)}")
        self.say("ok", f"preset that fits: {self.preset['label']} ({self.preset['fits']})")

    def ollama(self):
        brain = self.preset.get("brain")
        model = brain[1] if brain and brain[0] == "ollama" else None
        if model is None:
            self.say("ok", "Ollama not needed for this preset")
            return
        if shutil.which("ollama") is None and not os.path.exists(
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")):
            self.problem("Ollama is not installed: https://ollama.com/download "
                         "(or: winget install Ollama.Ollama), then run this again")
            return
        tags = self._ollama_models()
        if tags is None:
            self.problem("Ollama is installed but not running: start it from the Start menu, "
                         "or run 'ollama serve'")
            return
        self.say("ok", f"Ollama running, {len(tags)} model(s)")
        if any(t == model or t == model + ":latest" for t in tags):
            self.say("ok", f"model {model}")
        elif self.ask(f"Download the {model} model for the {self.preset['label']} preset "
                      f"(a few GB)?"):
            self.run(["ollama", "pull", model], f"ollama pull {model}")
        else:
            self.problem(f"model missing: ollama pull {model}")

    def _ollama_models(self):
        try:
            with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=3) as response:
                return [m["name"] for m in json.load(response).get("models", [])]
        except Exception:
            return None

    def whisper_gpu(self):
        if not self.info.get("cuda"):
            self.say("ok", "no NVIDIA GPU: Whisper runs on the CPU")
            return
        if importlib.util.find_spec("nvidia.cublas") is not None:
            self.say("ok", "Whisper on the GPU (CUDA libraries present)")
        elif self.ask("Install the CUDA libraries so speech recognition runs on the GPU "
                      "(about 1 GB, about 20x faster)?"):
            self.run([sys.executable, "-m", "pip", "install", "nvidia-cublas-cu12",
                      "nvidia-cudnn-cu12==9.*"], "CUDA libraries")
        else:
            self.say("note", "Whisper will run on the CPU (pip install nvidia-cublas-cu12 "
                             "\"nvidia-cudnn-cu12==9.*\" for the GPU)")

    def launcher(self):
        if os.path.exists(os.path.join(HERE, "Das.exe")):
            self.say("ok", "Das.exe")
        elif self.ask("Build Das.exe, the launcher (a few seconds)?"):
            self.run([sys.executable, os.path.join("launcher", "build.py")], "launcher build")
        else:
            self.say("note", "no Das.exe: start Das with python assistant.py")

    def settings(self):
        import prefs
        if os.path.exists(prefs.SETTINGS_FILE):
            self.say("ok", "settings already made -- left as they are")
            return
        if self.ask(f"Set Das up with the {self.preset['label']} preset?"):
            from brains import presets
            presets.apply(self.preset["id"])
            self.say("ok", f"{self.preset['label']} preset applied (change it under Models)")
        else:
            self.say("note", "pick a preset on the Models page on the first run")


def main():
    parser = argparse.ArgumentParser(description="Das first-run setup")
    parser.add_argument("--check", action="store_true", help="only report; change nothing")
    parser.add_argument("--yes", action="store_true", help="fix everything without asking")
    parser.add_argument("--recommend", action="store_true",
                        help="print the preset that fits this PC, as JSON (for Setup.exe)")
    parser.add_argument("--settings", action="store_true",
                        help="apply that preset if Das has no settings yet (for Setup.exe)")
    args = parser.parse_args()
    if args.recommend or args.settings:
        setup = Setup(check_only=not args.settings, assume_yes=True)
        setup.info, setup.preset = None, None
        import hardware
        from brains import presets
        setup.info = hardware.detect()
        setup.preset = presets.get(presets.recommend(setup.info))
        if args.recommend:
            brain = setup.preset.get("brain")
            print(json.dumps({"preset": setup.preset["id"], "label": setup.preset["label"],
                              "model": brain[1] if brain and brain[0] == "ollama" else None,
                              "cuda": bool(setup.info.get("cuda")),
                              "pc": hardware.describe(setup.info)}))
            return 0
        setup.settings()
        return 0
    setup = Setup(args.check, args.yes)
    print("Das setup" + (" -- checking only" if args.check else ""))
    for step in (setup.python, setup.chromium, setup.hardware, setup.ollama, setup.whisper_gpu,
                 setup.launcher, setup.settings):
        try:
            step()
        except Exception as e:
            setup.problem(f"{step.__name__}: {e}")
    print()
    if setup.problems:
        print(f"{len(setup.problems)} thing(s) to fix:")
        for text in setup.problems:
            print(f"  - {text}")
        return 1
    print("Ready. Start Das with Das.exe (or python assistant.py), then type or hold Ctrl+B "
          "and speak.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
