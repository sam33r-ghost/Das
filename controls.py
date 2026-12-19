"""
================================================================
CONTROLS - Central Assistant Configuration
================================================================
"""
import os
import ctypes
import ctypes.wintypes

# ---- Identity ----
WAKE_WORD = "boss"
ASSISTANT_DISPLAY_NAME = WAKE_WORD.capitalize()

# ================================================================
# USER ACCOUNT & FOLDERS
# ================================================================
# You do NOT need to type your Windows username anywhere. It is detected
# automatically, and the real Desktop / Downloads / Documents locations are
# asked of Windows itself rather than guessed as "C:\Users\<name>\Desktop".
#
# That distinction matters: if OneDrive is backing up your folders, your real
# Desktop is under OneDrive and the guessed path does not exist at all, which
# is why file commands can appear to do nothing.
#
# Only set these if the automatic answer is ever wrong.
WINDOWS_USERNAME = None      # None = detect (e.g. from the logged-in account)
USER_HOME = None             # None = detect
DESKTOP_DIR = None           # None = ask Windows
DOWNLOADS_DIR = None         # None = ask Windows
DOCUMENTS_DIR = None         # None = ask Windows


_KNOWN_FOLDERS = {
    "Desktop":   "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Pictures":  "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "Music":     "{4BD8D571-6D19-48D3-BE97-422220080E43}",
    "Videos":    "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
}


def _known_folder(name: str):
    """Asks Windows where a user folder actually is, OneDrive redirection included."""
    if os.name != "nt" or name not in _KNOWN_FOLDERS:
        return None
    try:
        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        guid = GUID()
        if ctypes.windll.ole32.CLSIDFromString(
                ctypes.c_wchar_p(_KNOWN_FOLDERS[name]), ctypes.byref(guid)) != 0:
            return None

        pointer = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(pointer)) != 0:
            return None
        try:
            path = pointer.value
        finally:
            ctypes.windll.ole32.CoTaskMemFree(pointer)
        return path if path and os.path.isdir(path) else None
    except Exception:
        return None


def _resolve_user_folder(name: str, override):
    if override:
        return os.path.expandvars(os.path.expanduser(override))
    found = _known_folder(name)
    if found:
        return found
    return os.path.join(USER_HOME, name)


USER_NAME = (WINDOWS_USERNAME or os.environ.get("USERNAME")
             or os.environ.get("USER") or os.path.basename(os.path.expanduser("~")))
USER_HOME = USER_HOME or os.environ.get("USERPROFILE") or os.path.expanduser("~")

DESKTOP_DIR = _resolve_user_folder("Desktop", DESKTOP_DIR)
DOWNLOADS_DIR = _resolve_user_folder("Downloads", DOWNLOADS_DIR)
DOCUMENTS_DIR = _resolve_user_folder("Documents", DOCUMENTS_DIR)

# Where relative filenames are looked for, and where new files land. The first
# entry is the default destination.
USER_FOLDERS = [DESKTOP_DIR, DOWNLOADS_DIR, DOCUMENTS_DIR]

# ---- Local AI Backend (Ollama) ----
# Default model for standard chat & fast tool execution.
#
# CHOOSING A MODEL FOR A 6GB CARD. The job here is tool calling, not writing
# code, and those are different skills. qwen2.5-coder is a code-completion
# model with a tool template bolted on; it is also 4.7GB, which on a 6GB card
# leaves almost nothing for the KV cache at 8k context, let alone Whisper.
# That squeeze is part of why it behaves erratically.
#
# Better fits, smallest first (sizes are the Q4_K_M Ollama downloads):
#   qwen3.5:4b      3.4GB  best balance; scores 50.3 on BFCL-V4 vs 39.9 for
#                          the previous 4B generation. Also multimodal, so it
#                          can replace moondream and free that memory too.
#   qwen3:4b        2.5GB  more headroom, still native tool calling.
#   granite4.1:3b   2.1GB  smallest of the three, tool-trained.
# To switch:  ollama pull <name>   then change the line below.
OLLAMA_MODEL_NAME = "qwen3.5:4b"

# Vision model used when analyzing screenshots.
#
# This is the same model as above on purpose. qwen3.5:4b is multimodal, so
# pointing both at it means one model is resident instead of two -- no 1.7GB
# of moondream sitting alongside, and no swap between them every time the
# screen is looked at, which was a large part of the delay on a screen query.
#
# It is also simply better at this. On a real screenshot of this very app,
# moondream returned the single word "urn"; qwen3.5 named the window, read the
# model name out of the conversation in it, and summarised what was being
# asked. It costs about 16 seconds against moondream's 4 -- but four seconds
# of nothing is not the cheaper option, and most of that 16 is generation,
# which is what VISION_MAX_TOKENS below exists to bound. Uncapped it was 46.
#
# Set this back to "moondream" if you would rather have the speed and can live
# with the quality, and pull it again if it has since been removed.
OLLAMA_VISION_MODEL_NAME = "qwen3.5:4b"

MAX_TOOL_HOPS = 12

# ---- What one request may spend (brains/meter.py) ----
# Every model call one request makes -- brain, planner, auditor, navigator --
# counted together. Past a limit the request stops and says what it got done,
# instead of running on (one request once made 238 calls in 394 seconds).
# 0 = no limit. These are the defaults; Settings > Tasks overrides them.
# Everyday requests measured at 0-3 calls (python -m testbench cost); a web
# job takes about one call per page.
LOCAL_MAX_MODEL_CALLS = 40
LOCAL_MAX_TOKENS = 0            # local tokens cost only time, which the next line caps
LOCAL_MAX_SECONDS = 240
# A cloud model's calls and tokens come out of a quota.
CLOUD_MAX_MODEL_CALLS = 20
CLOUD_MAX_TOKENS = 80_000
CLOUD_MAX_SECONDS = 240

# A task started from inside another task's step (a recorded skill's "work it
# out live" fallback) plans at most this many steps, retries once, never replans.
NESTED_TASK_STEPS = 3

# Making a skill (create_tool) is slow by nature on a local builder -- a 9B that
# does not fit the graphics card took 90 s a call -- so a request that asks for
# one may run this many seconds past its usual limit.
BUILDER_EXTRA_SECONDS = 300

# Common commands ("volume up", "open notepad") go straight to their tool with
# no model call at all. See fastpath.py; switchable in Settings.
FASTPATH_ENABLED = True

# Context window handed to Ollama. The default for most models is 4096,
# which a tool-heavy conversation blows past in well under a dozen turns.
#
# 8192 was actively broken, and the way it broke was not obvious. The tool
# definitions alone serialised to about 8,400 tokens, and the system prompt to
# another 1,800 -- over budget before the user had typed anything. Ollama trims
# the FRONT of an over-long prompt, which is precisely where the tool schemas
# sit, so the model would make one tool call and then genuinely stop being able
# to see that it had tools at all.
#
# The fix is two-sided: this is bigger, and TOOL_TOKEN_BUDGET below stops the
# tool block from growing without limit as macros and generated tools are added.
#
# 12288 is sized for a 6GB card running a 4B model: ~2.5GB of weights plus
# ~1.8GB of KV cache leaves room for the vision model to load alongside. On a
# larger GPU this can go to 32768 and the budget below can rise with it.
OLLAMA_NUM_CTX = 12288

# How many tokens of tool definitions may be sent in one turn. The working set
# is chosen per prompt: the core tools always, then whatever best matches what
# was asked, until this runs out. Small models also choose badly from long
# lists -- twenty-odd options is about the practical limit -- so this improves
# the picking as well as the arithmetic. registry.window_report("some prompt")
# shows exactly what a given request would send.
TOOL_TOKEN_BUDGET = 3500

# The same budget when the brain is a cloud model. It was 6000, "because more
# choice helps" -- but every token of it is sent, and paid for out of the quota,
# on every call, and the local budget already routes every testbench case
# (python -m testbench routing: 32/32 on the 4B, 48/48 on the 9B). Raise it only
# with a measurement that says the extra choice is worth it.
CLOUD_TOOL_TOKEN_BUDGET = 3500

# A skill that worked and already says so in a plain sentence ("Playing Loser
# by Tame Impala on YouTube.") is the reply, as it is: the brain is not asked to
# say it again, which on a local model costs a whole call -- seconds. False: the
# brain always words the reply itself.
SKILL_RESULT_IS_REPLY = True

# Characters of guidelines (guidelines/*.md) given to the brain per message:
# the core rules, then the one or two guidelines for the job at hand -- about
# 1,800 tokens locally, room for the core and two guidelines. The core rules
# are the same every time and stay in the model's cache; the job's guidelines
# travel with the request. guidelines.explain("some request") shows which.
GUIDELINE_BUDGET_CHARS = 7200
CLOUD_GUIDELINE_BUDGET_CHARS = 7200   # was 12000; see CLOUD_TOOL_TOKEN_BUDGET

# Reasoning models (Qwen3 and later) think before answering unless told not to.
# For tool calling that is mostly latency -- the decision is which function to
# call. Set to None to leave the model's own default alone, or True if you want
# the reasoning for hard multi-step jobs and can afford the seconds.
OLLAMA_THINK = False

# ---- When a cloud model does not answer (brains._call) ----
# A cloud call that has not answered in this many seconds is given up and the
# next model in the chain is tried. Overloaded Gemini models were measured
# hanging for a full minute; a healthy one answers a tool call in 2-10 s.
CLOUD_TIMEOUT_SECONDS = 40
# A model that timed out, was overloaded or out of quota is skipped for this
# long (ten minutes at least for quota), so every message does not wait on it.
FAILED_MODEL_REST_SECONDS = 180
# When every cloud model in the chain failed, answer with the local model
# rather than not at all. The reply says it was answered on this PC.
CLOUD_FALLS_BACK_TO_LOCAL = True

# ---- Conversation Memory (prevents unbounded history growth) ----
# The system prompt is always kept. Beyond that, only the most recent
# MAX_HISTORY_MESSAGES entries are sent to the model. Without this the
# payload grows every single turn until it overruns the context window and
# the backend starts erroring out mid-conversation.
MAX_HISTORY_MESSAGES = 30

# Individual tool results are clipped to this many characters before being
# stored in history. Things like browser_get_page_text and OCR dumps are
# useful once, but keeping them verbatim forever is what fills the context.
MAX_TOOL_RESULT_CHARS = 4000

# Low temperature keeps the model on the rails when choosing tools. Raise it
# and it starts inventing tool names and narrating actions instead of
# performing them.
OLLAMA_TEMPERATURE = 0.15

# ---- Python scripting (the model's most capable tool) ----
# Batch file work is done by generating a script rather than dozens of
# single-file tool calls, so the limit needs to allow real work.
PYTHON_SCRIPT_TIMEOUT = 120
PYTHON_SCRIPT_MAX_OUTPUT = 6000
# Where generated scripts run, so relative paths mean something sensible.
# None = the user's Desktop.
SCRIPT_WORKING_DIR = None

# When the model writes a script in a code block instead of calling
# run_python_script, run it anyway. It did the hard part -- executing it is the
# step it forgot. Set False to have it only ever run scripts it explicitly
# called the tool for. Asking to "just show me the code" always wins over this.
AUTO_RUN_CODE_BLOCKS = True

# ---- Task layer (plan then execute, see tasks.py) ----
# Multi-step goals are planned first and then run one step at a time, checking
# each result before the next. Keep the plan short: small models write better
# three-step plans than eight-step ones.
TASK_MAX_STEPS = 8
TASK_MAX_REVISIONS = 2

# Which app to use when someone says "play X" without naming one.
DEFAULT_MUSIC_APP = "Apple Music"

# How long to let an app finish drawing itself before looking for its controls.
APP_SETTLE_SECONDS = 1.5

# When a reply looks like a mangled tool call rather than an answer, re-ask
# once with a correction before giving up. This is what rescues the "replies
# with nonsense instead of doing the thing" case.
TOOL_CALL_RETRIES = 1

# ================================================================
# IDLE UNLOADING - free RAM and VRAM when you are not using it
# ================================================================
# While idle, everything is released except the push-to-talk listener, which
# costs nothing. Models reload on demand, and the reload is overlapped with
# work you are already waiting for, so it does not feel like a delay:
#   * Whisper starts loading the moment you PRESS the talk key, and finishes
#     while you are still speaking.
#   * The Ollama model starts loading the moment you press the talk key or
#     type the first character -- NOT when you submit. Submitting is too late:
#     the request goes out in the same instant, so the load is not hidden
#     behind anything and you wait the full 4.7 seconds for it.
IDLE_UNLOAD_ENABLED = True

# Seconds of no interaction before models are released. Set generously enough
# that a pause mid-conversation does not cost you a reload.
IDLE_UNLOAD_SECONDS = 300

# How often the idle watchdog checks. Cheap; it only looks at a timestamp.
IDLE_CHECK_INTERVAL = 15

# Which pieces to release when idle.
IDLE_UNLOAD_WHISPER = True   # ~150 MB VRAM for base.en
IDLE_UNLOAD_KOKORO = True    # ~350 MB
IDLE_UNLOAD_OLLAMA = True    # the big one: several GB of VRAM

# How long Ollama keeps the model resident after a request. This is passed on
# every call, so Ollama also frees VRAM on its own if the app is killed.
# Formats: "30m", "30s", or 0 to unload immediately after each reply.
#
# Deliberately LONGER than IDLE_UNLOAD_SECONDS, so that the watchdog above is
# the only thing deciding when to let the model go. At 5m the two were racing:
# Ollama counts from the last REQUEST while the watchdog counts from the last
# time you did anything, so a long message typed slowly, or a conversation with
# a pause in it, could have the model evicted underneath a user who never
# stopped using the app. One authority, and it is the one that knows whether
# you are still there.
OLLAMA_KEEP_ALIVE = "30m"

# Warm the models back up in the background as soon as you start interacting,
# rather than waiting until they are actually needed. This is what makes the
# reload feel instant. Turn off only if you are very short on VRAM.
PRELOAD_ON_ACTIVITY = True

# Load the whole local stack when the window opens, instead of waiting for the
# first thing you say. The work is the same either way -- several gigabytes of
# weights off disk -- but this way it happens while you are still reading the
# window rather than while you are waiting for an answer. Loading runs on
# background threads, so the app is usable immediately and each model reports
# itself ready in the chat as it arrives.
#
# Idle unloading is unaffected: leave it alone long enough and the memory is
# still released. This decides when loading STARTS, not how long it stays.
PRELOAD_AT_STARTUP = True

# ---- Screen Understanding (screenshot -> OCR -> qwen) ----
# 'auto' tries rapidocr, then tesseract, then easyocr.
# Force one with 'rapidocr' | 'tesseract' | 'easyocr'.
OCR_BACKEND = "auto"
OCR_MIN_CONFIDENCE = 0.35   # drop OCR guesses below this confidence
OCR_MAX_CHARS = 6000        # cap on how much screen text is fed to the model
OCR_USE_GPU = False         # only used by the easyocr backend
TESSERACT_PATH = None       # e.g. r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# When True, a screen capture is ALSO described by the vision model and that
# caption is sent to the talking model alongside the OCR text. Set to False to
# skip the vision model entirely (much faster, OCR text only).
SCREEN_USE_VISION_MODEL = True

# Hard cap on how long the screen caption may be, in tokens. This is a latency
# control, not a style preference: asked to be concise, the model still writes
# a couple of thousand characters of bulleted description, and generating that
# on this GPU costs about forty seconds. The caption only supplies layout
# context -- OCR provides the exact text -- so a few sentences is the whole job.
VISION_MAX_TOKENS = 160

# ---- Recording your own clicks ----
# When True, starting a recording also watches your real mouse and keyboard,
# not just the tools the assistant calls. Movement is never captured: each
# click is resolved to the CONTROL underneath it, so replay finds the button
# again even if the window has moved.
RECORD_YOUR_INPUT = True

# Size of the picture kept for each recorded click. This grab happens on the
# event thread, because a moment later the screen shows the result of the click
# rather than its target -- so it is kept small deliberately. A region this size
# costs single-digit milliseconds; a full-screen grab costs five times that and
# would start backing up the click queue.
STEP_SHOT_WIDTH = 720
STEP_SHOT_HEIGHT = 420

# Typing is gathered into one step after this long without a keystroke.
# Anyone typing a URL pauses to watch autocomplete, and at 1.2s that split one
# entry into three steps and three slots. Adjacent typing is rejoined when the
# macro is built either way, so this only affects what the editor shows first.
TYPING_FLUSH_SECONDS = 2.5

# Pause after a step that changed the screen, to let the app catch up. Steps
# that only read something are not delayed at all.
MACRO_STEP_PAUSE = 0.4

# When a recorded control cannot be found by name or automation id, fall back to
# clicking where it was when the macro was recorded. This is what rescues things
# that live outside any window -- the taskbar and the Start button are not
# top-level windows, so the map that would contain them is never the active one.
# It is position-based and therefore breaks if the layout moves, so the run
# report always says "clicked by position" rather than hiding it. Set to False
# to make such steps fail loudly instead.
MACRO_CLICK_BY_POSITION = True

# Whether a browser page may be read by OCR when its DOM is unreachable.
#
# Off, deliberately. OCR on a rendered page is guesswork: it runs neighbouring
# text together, cannot tell a link from a caption, and produces items like
# 'Blackbird The Beatles (The White Album) The Beatles' that happen to match
# and happen not to. The DOM gives real link text and exact positions. When the
# DOM is unavailable the honest answer is to say the browser is not in
# automation mode, not to return a worse answer that looks like the same one.
SURFACE_OCR_FALLBACK = False

# ---- Music ----
# How long to wait for a player to report that it actually started, before
# giving up and saying so. Success returns the moment the system confirms the
# right track, so this only bounds the failing case -- and a failure that takes
# twenty seconds to admit itself is worse than one that takes six.
MUSIC_CONFIRM_SECONDS = 6

# ---- Waiting, which is what makes a macro repeatable ----
# Nearly every macro that "works sometimes" is failing for one reason: the
# control was going to appear, and the replay looked too early. A person
# demonstrating the job waits for the screen without thinking about it; a
# replay does not, unless told to.
#
# How long to keep looking for a recorded control before giving up on it, and
# how often to look. Eight seconds sounds generous and costs nothing when the
# control is already there -- the loop exits on the first successful look.
MACRO_RESOLVE_TIMEOUT = 8.0
MACRO_RESOLVE_INTERVAL = 0.5

# A step that failed gets one more attempt after this pause. Once, not twice:
# a second retry starts hiding real breakage behind a longer runtime.
MACRO_RETRY_PAUSE = 1.2

# How long to wait for the page to actually show what was searched for, before
# reading it. A single-page app answers 'loaded' long before it has rendered
# any results, so a fixed sleep is either too short or wasted time.
PAGE_SETTLE_TIMEOUT = 12.0

# How close two candidates must score before the model is asked to choose.
#
# 0.0 means only an exact tie. Everything else is decided by score and then by
# the page's own ordering -- both of which give the same answer every single
# run, which is the whole point.
#
# Raising this hands more decisions to the model. It is not obviously an
# improvement: asked to choose between 'Bohemian Rhapsody - Queen' scoring 0.91
# and a 2011 a cappella mix scoring 0.71, a 4B model picked the mix. Raise it
# only if you would rather have flexibility than the same answer twice.
CHOOSE_TIE_BAND = 0.0

# How sure a 'look and choose' step must be before it clicks. Below this it
# refuses and says what it saw instead of clicking something wrong.
CHOOSE_MIN_SCORE = 0.35

# ---- Native Desktop App Automation ----
DESKTOP_WALK_MAX_DEPTH = 14   # modern apps nest controls deeply; 6 was far too shallow
DESKTOP_MAX_ELEMENTS = 60     # hard cap on how many elements get listed
DESKTOP_SEARCH_TIMEOUT = 1    # seconds uiautomation waits when resolving a control

# Hard limits on the tree walk. Reading a property off a UI element is a
# cross-process call, and a big app has tens of thousands of them, so the walk
# is bounded by BOTH wall-clock time and node count. Whichever comes first
# wins, and the model gets a partial list instead of a hang.
DESKTOP_WALK_SECONDS = 6
DESKTOP_MAX_NODES = 4000
# Cap on children read from any single node. A long list view can have
# thousands, and enumerating them is a cross-process call each.
DESKTOP_MAX_SIBLINGS = 400

# Window titles that are never treated as the "active app" -- without this the
# assistant maps its OWN window, because it has focus while you type.
DESKTOP_IGNORED_WINDOW_KEYWORDS = ["Das Assistant", "OS Core Assistant", "Assistant Dashboard"]

# Electron and CEF apps (Spotify, Discord, Slack) build an accessibility tree
# only when they detect a screen reader; games and custom-drawn UIs never do.
# When a window yields fewer than DESKTOP_MIN_UIA_ELEMENTS controls, the
# window is read with OCR instead and its labels become clickable by position.
# This is what makes automation work on apps rather than a lucky subset.
DESKTOP_OCR_FALLBACK = True
DESKTOP_MIN_UIA_ELEMENTS = 3

# ---- Browser Settings ----
BRAVE_PATH = r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"

# How the assistant gets a browser:
#   "attach"   - drive YOUR Brave, with your logins, cookies and extensions.
#                Attaches to a running Brave when it can, otherwise starts
#                your real profile with automation enabled. (recommended)
#   "isolated" - the old behaviour: a blank throwaway profile, logged out
#                of everything. Useful if you want automation kept separate.
BROWSER_MODE = "attach"

# Where your real Brave profile lives. None = auto-detect
# (%LOCALAPPDATA%\BraveSoftware\Brave-Browser\User Data on Windows).
BRAVE_USER_DATA_DIR = None

# Which profile inside that directory to use. "Default" is your main one;
# secondary profiles are "Profile 1", "Profile 2", and so on. Check
# brave://version -> "Profile Path" if you are unsure.
BRAVE_PROFILE_DIRECTORY = "Default"

# Port Brave exposes its automation interface on. Change only if something
# else on your machine already uses 9222.
BROWSER_DEBUG_PORT = 9222

# What to do when Brave is already open but was NOT started with automation
# enabled (so it cannot be controlled and its profile is locked):
#   "restart"  - close it gracefully and reopen it with your tabs restored
#   "ask"      - do nothing and tell the user, who can approve a restart
#   "isolated" - quietly fall back to the blank throwaway profile
BROWSER_ON_RUNNING_BRAVE = "restart"

# If Brave ignores a polite close request, force it after the timeout.
BROWSER_FORCE_KILL_IF_STUCK = True

# The assistant gets its OWN Brave window rather than a tab wedged in among
# yours, so it can raise and drive its window without fighting you for the
# foreground. If a Brave build refuses to open a window on request, allow
# falling back to a tab rather than failing the command outright.
BROWSER_ALLOW_TAB_FALLBACK = True

# Open a browser window automatically when a browser tool is called before
# browser_open, instead of returning "call browser_open first" mid-chain.
BROWSER_AUTO_OPEN = True

# --- Timeouts. These exist so a stuck page can never freeze the assistant. ---
# Longest any single browser call may take before it is abandoned and the
# browser connection is rebuilt.
BROWSER_CALL_TIMEOUT = 45
# Playwright's own per-action and per-navigation limits.
BROWSER_ACTION_TIMEOUT = 15
BROWSER_NAVIGATION_TIMEOUT = 30

# Seconds to wait for Brave to come up and expose its automation port.
BROWSER_LAUNCH_TIMEOUT = 25

# If your real profile cannot be used for any reason, fall back to the
# isolated profile rather than failing the command outright.
BROWSER_FALLBACK_TO_ISOLATED = True

# ---- Local Text-to-Speech (Kokoro-82M) ----
# Built-in voices: 'af_heart', 'af_bella', 'am_adam', 'am_michael', 'bf_emma'
KOKORO_VOICE = "af_heart"
KOKORO_SPEED = 1.0

# ---- Local Speech-to-Text (Faster-Whisper) ----
WHISPER_MODEL_SIZE = "base.en"  # Options: 'tiny.en', 'base.en', 'small.en'
WHISPER_DEVICE = "cuda"         # Change to "cpu" if you do not have an NVIDIA GPU
WHISPER_COMPUTE_TYPE = "float16" # Use "int8" or "float32" if running on CPU

# ---- Hold to Speech (Push-To-Talk) ----
HOLD_TO_TALK_ENABLED = True
HOLD_TO_TALK_KEY = "ctrl+b"  # e.g. 'ctrl+b', 'caps lock', 'f8', 'alt+v'

# ---- Continuous Wake Word (Optional) ----
WAKE_WORD_ENABLED = False
COMMAND_PAUSE_THRESHOLD = 0.8
BARGE_IN_ENABLED = True
BARGE_IN_PHRASE_TIME_LIMIT = 4
COMMAND_PHRASE_TIME_LIMIT = 10
# ================================================================
# TOOLS, MACROS AND THE CLOUD MODEL
# ================================================================
# ---- Where added capabilities live ----
# Both default to folders beside this file. Tools Gemini writes go in tools/,
# macros you record go in recordings/, and tools/registry.json remembers which
# ones you switched off and which you approved.
TOOLS_DIR = None          # None = <project>/tools
RECORDINGS_DIR = None     # None = <project>/recordings

# ---- Gemini (the model called when the local one cannot do the job) ----
# The key is read from keys.txt, or from GEMINI_API_KEY if you would rather
# keep it out of the project. Nothing here needs editing to get started.
#
# These are chains, not single models. A free-tier key does not get dependable
# access to the big ones -- the pro models return 429 once the daily quota is
# gone, and the full flash model returns 503 when it is busy -- so each request
# walks down the list until something answers rather than failing the task.
GEMINI_MODELS_FAST = ["gemini-flash-lite-latest", "gemini-flash-latest"]
GEMINI_MODELS_STRONG = ["gemini-pro-latest", "gemini-flash-latest",
                        "gemini-flash-lite-latest"]
GEMINI_TIMEOUT_SECONDS = 45

# ================================================================
# BRAINS - which model does which job (first-run defaults)
# ================================================================
# Nothing is tied to one model. Every job is a role -- brain, planner, auditor,
# builder, vision -- and each can be any provider: Ollama or LM Studio on this
# PC, ChatGPT, Claude, Gemini, OpenRouter, Groq, DeepSeek, Mistral, xAI or
# Together. These are only where a fresh install starts; the Models page in
# the app is where you change them, and that choice is saved in
# config/settings.json, not here.
BRAIN_PROVIDER = "ollama"
BRAIN_MODEL = None              # None = OLLAMA_MODEL_NAME above
# The builder writes your skills. Gemini's free tier is the default because it
# needs only a free key; a stronger paid model is worth it here, since what it
# writes runs forever afterwards on whichever brain you use.
BUILDER_PROVIDER = "gemini"
BUILDER_MODEL = None            # None = the first of GEMINI_MODELS_STRONG

# Speech: "whisper" (local) by default; "auto" voice picks the best engine
# that actually works on this machine (Kokoro, then Piper, then Windows).
STT_ENGINE = "whisper"
TTS_ENGINE = "auto"

# ================================================================
# TASKS - multi-step requests
# ================================================================
# How many times one step may be attempted (first try, retry, repair,
# alternative skill) before the task re-plans around it.
TASK_MAX_ATTEMPTS = 3

# ================================================================
# COMMUNITY
# ================================================================
# The live plugin catalogue. Publishing a plugin is a pull request adding an
# entry to this file; community/index.json is the copy that ships with the app.
COMMUNITY_INDEX_URL = ("https://raw.githubusercontent.com/sam33r-ghost/Das/"
                       "main/community/index.json")


# ================================================================
# YOUR CHANGES FROM THE APP
# ================================================================
# Last, and it has to be: settings changed in the app are saved to
# config/settings.json and laid over the defaults above, so every
# getattr(controls, ...) in the program sees them. See prefs.py.
try:
    import prefs as _prefs
    # When prefs is the module being imported (it imports this file), it is
    # still half-built here; it applies the overrides itself when it finishes.
    if hasattr(_prefs, "apply_controls"):
        _prefs.apply_controls()
except Exception as _error:      # a broken settings file must not stop the app
    print(f"[Controls] your saved settings could not be applied: {_error}")
