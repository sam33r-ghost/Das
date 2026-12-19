"""
Standalone test: does Selenium + Brave work AT ALL on this machine,
with zero Das code involved? Run this directly:

    python test_brave.py

Read the printed output carefully - it'll tell you exactly what's wrong.
"""
import subprocess
import os

BRAVE_PATH = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"

# --- Step 1: does Brave even launch normally, outside Selenium? ---
print("=== Step 1: Launching Brave normally (no automation) ===")
if not os.path.exists(BRAVE_PATH):
    print(f"BRAVE_PATH does not exist: {BRAVE_PATH}")
    print("Fix the path first, then rerun this script.")
    raise SystemExit(1)

proc = subprocess.Popen([BRAVE_PATH, "--version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
out, err = proc.communicate(timeout=10)
print("Brave --version output:", out.decode(errors="ignore").strip() or err.decode(errors="ignore").strip())

# --- Step 2: what chromedriver version does Selenium Manager resolve? ---
print("\n=== Step 2: Checking installed chromedriver ===")
try:
    result = subprocess.run(["chromedriver", "--version"], capture_output=True, text=True, timeout=5)
    print("chromedriver --version:", result.stdout.strip() or result.stderr.strip())
except FileNotFoundError:
    print("chromedriver is not on PATH (Selenium Manager will try to auto-fetch one instead).")

# --- Step 3: try an actual Selenium launch, with FULL chromedriver logging ---
print("\n=== Step 3: Selenium launch attempt (verbose) ===")
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

automation_profile = os.path.join(os.path.expanduser("~"), "AppData", "Local", "NovaAutomationProfile")
os.makedirs(automation_profile, exist_ok=True)
log_path = os.path.join(os.path.expanduser("~"), "chromedriver_debug.log")

options = Options()
options.binary_location = BRAVE_PATH
options.add_argument(f"--user-data-dir={automation_profile}")
options.add_argument("--no-first-run")
options.add_argument("--no-default-browser-check")

# If you've set CHROMEDRIVER_PATH in controls.py, this will use that;
# otherwise it uses whatever Selenium Manager resolved (should be the
# matching 151.x build already cached).
service = Service(log_output=log_path, service_args=["--verbose"])

try:
    driver = webdriver.Chrome(service=service, options=options)
    print("SUCCESS: Brave launched under Selenium.")
    print("Page title of a blank tab:", driver.title)
    driver.get("https://example.com")
    print("Navigated OK, title now:", driver.title)
    driver.quit()
except Exception as e:
    print("FAILED:", e)
finally:
    print(f"\nFull chromedriver log written to: {log_path}")
    print("Paste the LAST ~40 lines of that file back to me.")