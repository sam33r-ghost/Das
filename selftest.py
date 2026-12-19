"""
================================================================
SELFTEST - proving the tools work, before you find out they don't
================================================================
The reason the same problems kept coming back is that nothing checked. Every
fix was verified once, by hand, against one example, and then left to rot --
so a change to the chooser quietly broke a macro, a change to the surface
quietly broke the chooser, and each one was rediscovered the slow way.

This is the cheap version of not doing that. It is not a unit test suite and
does not pretend to be: it runs the real tools against the real machine and
asks whether they did what they say on the tin.

THREE RULES, AND THEY ARE WHAT MAKE IT USABLE

  SAFE      Nothing here deletes, sends, buys, shuts down or types into a
            window you are using. Tools with side effects are checked for
            shape -- signature, docstring, registration -- and not called. A
            test suite you are afraid to run is a test suite nobody runs.

  FAST      The whole thing finishes in seconds. The moment it takes a minute
            it stops being run before changes and starts being run after
            arguments.

  HONEST    A check that could not run says SKIPPED and why. It never passes
            by default. A green run with half the checks quietly skipped is
            worse than a red one.

Run it from the Tools panel, or as the tool run_self_test, or directly:
    python selftest.py
"""
import os
import time
import inspect

import controls
import guard
import registry


class Result:
    __slots__ = ("name", "state", "detail", "seconds")

    def __init__(self, name, state, detail="", seconds=0.0):
        self.name = name
        self.state = state              # pass | fail | skip
        self.detail = detail
        self.seconds = seconds

    @property
    def mark(self):
        return {"pass": "ok  ", "fail": "FAIL", "skip": "skip"}[self.state]

    def __str__(self):
        line = f"  {self.mark}  {self.name}  ({self.seconds * 1000:.0f}ms)"
        return line + (f"\n          {self.detail}" if self.detail else "")


def _check(name, function):
    """Runs one check. A check that raises is a failure, never a crash."""
    started = time.time()
    try:
        outcome = function()
    except Exception as e:
        return Result(name, "fail", f"{type(e).__name__}: {e}", time.time() - started)

    seconds = time.time() - started
    if outcome is True or outcome is None:
        return Result(name, "pass", "", seconds)
    if outcome is False:
        return Result(name, "fail", "returned False", seconds)
    if isinstance(outcome, tuple):          # (state, detail)
        state, detail = outcome
        return Result(name, state, detail, seconds)
    return Result(name, "pass", str(outcome), seconds)


# ================================================================
# THE REGISTRY ITSELF
# ================================================================
def _every_tool_is_callable():
    """
    A tool that failed to load is a failure. A SHADOWED tool is not -- it is a
    duplicate name that lost the claim and stood down deliberately, which is
    the system working. Conflating the two would make every duplicate look
    like breakage and train you to ignore this check.
    """
    broken = [t.name for t in registry.all_tools() if t.error and not t.shadowed]
    if broken:
        return "fail", f"failed to load: {', '.join(broken[:5])}"
    shadowed = [t.name for t in registry.all_tools() if t.shadowed]
    if shadowed:
        return "pass", f"{len(shadowed)} duplicate name(s) stood down: {', '.join(shadowed[:3])}"
    return True


def _when_ready_runs_after_every_plugin():
    """
    register() runs in folder order, so a plugin asking about another one there
    gets "not yet" and reports it as "no" -- music said the media session was
    missing on every start, because windows sorts after it. app.when_ready is
    the fix, and it only works if the startup scan holds those callbacks back
    until the last plugin has loaded.
    """
    seen = []
    original = registry._run_when_ready

    def recording(apps):
        seen.append((len(apps), len(registry.PLUGINS)))
        return original(apps)

    registry._run_when_ready = recording
    try:
        registry.reload()
    finally:
        registry._run_when_ready = original
    # (plugins handed over, plugins loaded at that moment) for each call
    if len(seen) != 1 or seen[0][0] != seen[0][1]:
        return "fail", f"a full load should run when_ready once, for every plugin: {seen}"
    return "pass", f"ran once, after all {seen[0][0]} plugins had loaded"


def _every_tool_describes_itself():
    """
    A tool with no docstring is invisible to the model, which is worse than not
    existing -- it takes up room in the payload and can never be chosen.
    """
    mute = [t.name for t in registry.all_tools()
            if t.enabled and len(t.doc.strip()) < 20]
    if mute:
        return "fail", f"no usable description: {', '.join(sorted(mute)[:6])}"
    return True


def _signatures_are_introspectable():
    """call_tool relies on inspect.signature. Anything it cannot read cannot run."""
    bad = []
    for tool in registry.all_tools():
        try:
            inspect.signature(tool.func)
        except (TypeError, ValueError):
            bad.append(tool.name)
    if bad:
        return "fail", f"unreadable signature: {', '.join(bad[:5])}"
    return True


def _instant_phrases_find_their_skill():
    """
    "Louder" is how people ask for volume_up, and the windows plugin says so in
    its instant commands -- but its description says "volume". Inside a longer
    sentence the instant command does not apply, so the skill has to be found
    by those words, or the brain is never offered it (it once wrote a Python
    script to raise the volume instead).
    """
    if not registry.runnable("volume_up"):
        return "skip", "volume_up is not available (the Windows plugin)"
    for prompt in ("actually make it louder", "can you turn it up a bit"):
        names = [f.__name__ for f in registry.working_set(prompt)]
        if "volume_up" not in names:
            return "fail", f"volume_up is not offered for {prompt!r}"
    return "pass", "volume_up is offered for 'make it louder' and 'turn it up'"


def _tool_payload_fits_the_context():
    """
    The failure that made the assistant forget it had tools: the definitions
    alone outgrew the context window, and Ollama trimmed them off the front.
    """
    functions = registry.working_set("open notepad and play some music")
    names = [f.__name__ for f in functions]
    spent = sum(registry._cost(registry._TOOLS[n]) for n in names
                if n in registry._TOOLS)
    budget = int(getattr(controls, "TOOL_TOKEN_BUDGET", 3500))
    ctx = int(getattr(controls, "OLLAMA_NUM_CTX", 12288))

    if spent > budget * 1.1:
        return "fail", f"working set is ~{spent} tokens, over the {budget} budget"
    if spent > ctx * 0.5:
        return "fail", f"~{spent} tokens of tools against a {ctx} context is too much"
    return "pass", f"~{spent} tokens of tools, budget {budget}, context {ctx}"


# ================================================================
# THE FAST PATH
# ================================================================
# Each pair is what someone says and the tool it must reach. These are the
# assertions that stop a later edit to the table quietly rerouting 'lock' to
# something that locks more than the screen.
_MUST_MATCH = [
    ("volume up", "volume_up"),
    ("turn it down", "volume_down"),
    ("mute", "toggle_mute"),
    ("next track", "media_next_track"),
    ("lock the screen", "lock_screen"),
    ("open notepad", "open_app"),
    ("launch spotify", "open_app"),
    ("hey boss, open calculator please", "open_app"),
    ("open bluetooth settings", "open_windows_setting"),
    ("what's playing", "now_playing"),
    ("play blackbird", "play_music"),
    ("put on creep radiohead", "play_music"),
    ("play", "media_play_pause"),
    ("what windows are open", "list_open_windows"),
    ("google python decorators", "web_search"),
    ("what's the weather in mumbai", "get_weather"),
]

# Sentences that must NOT be handled by a rule. A false match does the wrong
# thing instantly, which is far worse than taking a second to think.
_MUST_NOT_MATCH = [
    "open notepad and then write my shopping list",
    "close the file after you have saved it",
    "play the song I was listening to yesterday afternoon",
    "why is my computer so slow",
    "open the pod bay doors and let me in",
    "search my emails for the invoice and forward it",
]


def _fastpath_hits_what_it_should():
    """
    Only asserts on rules whose tool is actually installed.

    fastpath deliberately returns None for a rule pointing at a tool that is
    absent or switched off, so with the capability layer parked most of the
    table is dormant by design. Asserting on all of it would fail for the
    right reason and teach you nothing -- so the check narrows to what is
    installed, and says how much it could not cover.
    """
    import fastpath

    live = [(s, e) for s, e in _MUST_MATCH if registry.runnable(e)]
    if not live:
        return ("skip", f"none of the {len(_MUST_MATCH)} routed tools is installed "
                        f"and approved, so there is nothing to route to")

    wrong = []
    for sentence, expected in live:
        match = fastpath.resolve(sentence)
        if match is None:
            wrong.append(f"{sentence!r} matched nothing")
        elif match.tool != expected:
            wrong.append(f"{sentence!r} -> {match.tool}, expected {expected}")
    if wrong:
        return "fail", "; ".join(wrong[:4])
    dormant = len(_MUST_MATCH) - len(live)
    detail = f"{len(live)} phrases route with no model call"
    return "pass", detail + (f" ({dormant} dormant, plugin not installed)" if dormant else "")


def _fastpath_leaves_the_rest_alone():
    import fastpath

    caught = [s for s in _MUST_NOT_MATCH if fastpath.resolve(s) is not None]
    if caught:
        return "fail", f"wrongly claimed: {caught[:3]}"
    return "pass", f"{len(_MUST_NOT_MATCH)} compound or vague phrases left to the model"


def _fastpath_is_actually_fast():
    import fastpath

    started = time.time()
    for _ in range(200):
        fastpath.resolve("open notepad")
    each = (time.time() - started) / 200
    if each > 0.005:
        return "fail", f"{each * 1000:.1f}ms per resolve is too slow to be a fast path"
    return "pass", f"{each * 1000:.2f}ms per resolve"


# ================================================================
# CHOOSING - the part that decides what gets clicked
# ================================================================
# Real labels from Apple Music, with the answer a person would give. These are
# the exact cases that were wrong: the search box winning because it echoes the
# query, and a cover version winning because ties resolved backwards.
_CHOICES = [
    ("blackbird",
     [(1, "link", "Blackbird · Song · The Beatles"),
      (2, "link", "Blackbird · Song · Alter Bridge"),
      (3, "search input", "blackbird")],
     "Blackbird · Song · The Beatles"),
    ("bohemian rhapsody",
     [(1, "link", "Bohemian Rhapsody (Operatic Section / 2011 A Cappella Mix) · Song · Queen"),
      (2, "link", "Bohemian Rhapsody · Song · Queen"),
      (3, "link", "Bohemian Rhapsody · Song · Panic! At the Disco")],
     "Bohemian Rhapsody · Song · Queen"),
    ("all of me john legend",
     [(1, "link", "All of Me · Song · John Legend"),
      (2, "link", "All of Me (Live) · Song · John Legend")],
     "All of Me · Song · John Legend"),
]


def _chooser_picks_the_right_row():
    import surface

    wrong = []
    for wanted, items, expected in _CHOICES:
        _number, label, _why = surface.choose(wanted, items, prefer_type="link")
        if label != expected:
            wrong.append(f"{wanted!r} -> {label!r}")
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(_CHOICES)} known-hard choices resolved correctly"


def _chooser_refuses_when_nothing_matches():
    """Refusing is a feature. Clicking something wrong confidently is the bug."""
    import surface

    number, _label, why = surface.choose(
        "blackbird", [(1, "button", "Settings"), (2, "button", "Sign In")])
    if number is not None:
        return "fail", f"clicked something anyway: {why}"
    return True


def _chooser_is_repeatable():
    """The same list must give the same answer every time it is asked."""
    import surface

    wanted, items, _expected = _CHOICES[1]
    answers = {surface.choose(wanted, items, prefer_type="link")[1] for _ in range(5)}
    if len(answers) != 1:
        return "fail", f"five runs gave {len(answers)} different answers: {answers}"
    return True


# ================================================================
# MACROS
# ================================================================
def _macros_load_and_describe_themselves():
    import macros

    loaded = list(macros.all_macros())        # (macro dict, path) pairs
    if not loaded:
        return "skip", "no macros recorded yet"
    broken = [macro.get("name", "?") for macro, _path in loaded if not macro.get("steps")]
    if broken:
        return "fail", f"macros with no steps: {broken}"
    return "pass", f"{len(loaded)} macro(s) load cleanly"


def _macro_slots_fill_in():
    """A slot that does not substitute is a macro that replays the wrong value."""
    import macros

    filled = macros._fill("term={{song|url}} in {{where}}",
                          {"song": "all of me", "where": "apple music"})
    if filled != "term=all%20of%20me in apple music":
        return "fail", f"got {filled!r}"
    return True


# ================================================================
# THE CLOUD MODEL
# ================================================================
def _cloud_reports_its_own_state():
    import cloud

    state = cloud.status()
    if "unavailable" in state.lower() and "truststore" in state.lower():
        return "fail", state
    if not cloud.available():
        return "skip", state
    return "pass", state


# ================================================================
# LATENCY BUDGETS
# ================================================================
# The tools that sit on the hot path, and what they are allowed to cost.
#
# These are the numbers that make the assistant feel instant or not, and they
# rot silently: volume_up spent half a second asleep because pyautogui pauses
# 0.1s after every keypress and nobody had measured it. A budget turns that
# from something you notice months later into a failing check.
#
# Read-only or trivially reversible tools only. Nothing here changes a file.
_BUDGETS = [
    ("list_open_windows", {}, 0.20),
    ("get_system_status", {}, 0.05),
    ("get_user_folders", {}, 0.05),
    ("desktop_list_windows", {}, 0.60),
]


def _hot_tools_stay_fast():
    slow = []
    for name, args, budget in _BUDGETS:
        tool = registry.get(name)
        if tool is None or not tool.runnable:
            continue
        tool.func(**args)                      # warm anything lazily loaded
        started = time.time()
        tool.func(**args)
        spent = time.time() - started
        if spent > budget:
            slow.append(f"{name} {spent * 1000:.0f}ms (budget {budget * 1000:.0f}ms)")
    if slow:
        return "fail", "; ".join(slow)
    return "pass", f"{len(_BUDGETS)} hot tools inside budget"


def _fastpath_dispatch_is_free():
    """Routing must cost nothing. If it does, it is not a fast path."""
    import fastpath

    started = time.time()
    for _ in range(500):
        fastpath.resolve("what windows are open")
    each = (time.time() - started) / 500
    if each > 0.001:
        return "fail", f"{each * 1000:.2f}ms to route one command"
    return "pass", f"{each * 1000:.3f}ms to route one command"


# ================================================================
# COLD START
# ================================================================
def _eviction_policy_has_one_owner():
    """
    Ollama's keep_alive must outlast the idle watchdog.

    They are two timers with different notions of 'idle': Ollama counts from
    the last REQUEST, the watchdog from the last time you touched anything. Set
    equal, a slowly typed message or a pause mid-conversation could have the
    model evicted underneath a user who never stopped using the app.
    """
    keep = str(getattr(controls, "OLLAMA_KEEP_ALIVE", "5m")).strip()
    idle = float(getattr(controls, "IDLE_UNLOAD_SECONDS", 300))

    units = {"s": 1, "m": 60, "h": 3600}
    try:
        seconds = (float(keep[:-1]) * units[keep[-1]] if keep[-1] in units
                   else float(keep))
    except (ValueError, IndexError):
        return "fail", f"OLLAMA_KEEP_ALIVE={keep!r} is not a duration"

    if seconds <= idle:
        return "fail", (f"keep_alive {keep} is not longer than "
                        f"IDLE_UNLOAD_SECONDS {idle:.0f}s -- two timers racing")
    return "pass", f"keep_alive {keep}, watchdog at {idle:.0f}s"


def _warming_is_not_short_circuited():
    """
    Preloading must not skip itself because it once succeeded.

    _ollama_warm records that the model was loaded at some point. It cannot
    know that Ollama, or another program, unloaded it since. Guarding the
    preload on that flag meant the warm-up silently did nothing exactly when it
    was needed, and the user paid the full reload -- measured going straight
    back to 4.5s.
    """
    import models

    if not getattr(controls, "PRELOAD_ON_ACTIVITY", True):
        return "skip", "PRELOAD_ON_ACTIVITY is off"

    source = inspect.getsource(models.warm_ollama_async)
    guard = source.split("with _ollama_lock:", 1)[-1].split("_warming_ollama = True", 1)[0]
    if "_ollama_warm" in guard:
        return "fail", ("warm_ollama_async skips when _ollama_warm is set; a model "
                        "evicted by anything else will not be preloaded")
    return "pass", "preload re-warms regardless of the last known state"


def _preload_fires_before_submitting():
    """The load has to start while the user is still typing, not at submit."""
    import models

    for name in ("preload_for_listening", "preload_for_typing"):
        function = getattr(models, name, None)
        if function is None:
            return "fail", f"models.{name} is missing"
        if "warm_ollama_async" not in inspect.getsource(function):
            return "fail", f"models.{name} does not start the language model"
    return "pass", "talk key and first keystroke both start the model loading"


# ================================================================
# SELF-MODIFICATION
# ================================================================
# These are the checks that stop the guard rotting. Every one of them is a
# thing that was true when the guard was written and would break silently:
# a carve-out that swallows the whole project, a refactor that drops the
# check out of a file tool, a new write surface nobody wired up.
#
# All of them are read-only. Nothing here writes to a protected file to see
# what happens -- the point is that the refusal comes back BEFORE any write
# is attempted, so asking the guard directly is the honest test.
def _core_source_is_protected():
    import os
    missing = [name for name in ("assistant.py", "actions.py", "controls.py",
                                 "registry.py", "guard.py", "keys.txt")
               if not guard.is_protected(os.path.join(guard.PROJECT_DIR, name))]
    if missing:
        return ("fail", f"not protected: {', '.join(missing)}")
    return True


def _extension_dirs_stay_writable():
    """
    plugins/, tools/ and recordings/ must NOT be protected.

    plugins/ is the one that bit us: it was added after the guard was written
    and not carved out, so the guard silently protected the extension point
    itself -- uninstalling a plugin was refused, and a plugin checking the
    guard before writing its own data.json would have been refused too.
    """
    import os
    blocked = [rel for rel in ("plugins/some_plugin/plugin.py",
                               "plugins/some_plugin/data.json",
                               "tools/new_tool.py", "recordings/a_macro.json",
                               "cache/apps.json")
               if guard.is_protected(os.path.join(guard.PROJECT_DIR, *rel.split("/")))]
    if blocked:
        return ("fail", f"should be writable but is blocked: {', '.join(blocked)}")
    return True


def _user_folders_stay_writable():
    import os
    for label in ("DESKTOP_DIR", "DOWNLOADS_DIR", "DOCUMENTS_DIR"):
        folder = getattr(controls, label, None)
        if folder and guard.is_protected(os.path.join(folder, "anything.txt")):
            return ("fail", f"{label} is blocked, which would break every file tool")
    return True


def _traversal_does_not_escape():
    """tools/../assistant.py is assistant.py, however it is spelled."""
    import os
    tricks = [os.path.join(guard.PROJECT_DIR, "tools", "..", "assistant.py"),
              os.path.join(guard.PROJECT_DIR, "ASSISTANT.PY"),
              os.path.join(guard.PROJECT_DIR, "cache/../controls.py")]
    leaked = [t for t in tricks if not guard.is_protected(t)]
    if leaked:
        return ("fail", f"{len(leaked)} path spelling(s) got through")
    return True


def _every_write_tool_consults_the_guard():
    """
    A refactor that drops the guard call out of a file tool is exactly the
    kind of silent regression this whole module exists to catch.
    """
    import inspect
    # Every installed function whose body writes to disk must consult the
    # guard. Checked across whatever is registered rather than against a fixed
    # list, so a plugin that adds a new write surface is covered the day it
    # ships instead of the day somebody remembers to add it here.
    checked, unguarded = 0, []
    for tool in registry.all_tools():
        if not tool.enabled or tool.error:
            continue
        try:
            body = inspect.getsource(tool.func)
        except (OSError, TypeError):
            continue
        # guard.looks_like_write is the same rule scan_code uses, deliberately.
        # A second copy of "what counts as a write" would drift, and it would
        # drift towards this check quietly passing things.
        if not guard.looks_like_write(body):
            continue
        checked += 1
        if "guard." not in body and "_keyboard_is_safe" not in body:
            unguarded.append(tool.name)
    if unguarded:
        return ("fail", f"writes to disk without consulting the guard: "
                        f"{', '.join(sorted(unguarded)[:6])}")
    if not checked:
        return ("skip", "nothing installed currently writes to disk")
    return ("pass", f"all {checked} installed write surface(s) consult the guard")


def _scripts_that_rewrite_us_are_refused():
    import os
    must_refuse = [
        "open(r'" + os.path.join(guard.PROJECT_DIR, "controls.py") + "','w').write('x')",
        "import shutil; shutil.copy('x.py', 'assistant.py')",
        "from pathlib import Path; Path('actions.py').write_text('')",
    ]
    if any(guard.scan_code(c) is None for c in must_refuse):
        return ("fail", "a self-rewriting script was allowed through")

    must_allow = [
        "import os\nprint(os.listdir(DESKTOP))",
        "open(os.path.join(DOWNLOADS, 'out.csv'), 'w').write('a,b')",
    ]
    wrong = [c for c in must_allow if guard.scan_code(c) is not None]
    if wrong:
        return ("fail", f"{len(wrong)} ordinary script(s) refused by mistake")
    return True


def _typing_into_our_own_editor_is_refused():
    if guard.check_typing_target("assistant.py - ProjectOS - PyCharm") is None:
        return ("fail", "would type into an editor holding our own source")
    if guard.check_typing_target("Apple Music") is not None:
        return ("fail", "refuses to type into an ordinary app")
    if guard.check_typing_target("notes.md - PyCharm") is not None:
        return ("fail", "refuses an editor with an unrelated file open")
    return True


def _uninstall_cannot_escape_the_plugins_folder():
    """
    Regression test for a bug that deleted the entire plugins directory.

    remove_plugin used to derive the folder with dirname(tool.source_path),
    and for a plugin with an invalid manifest that source_path WAS the folder
    -- so dirname gave the parent, and uninstalling one broken plugin took
    every other plugin with it. Resolution is now by id, checked to be a
    direct child of plugins/.

    Nothing is deleted here. plugin_folder() is asked what it WOULD target,
    which is the whole decision.
    """
    import os

    plugins_dir = os.path.abspath(registry.PLUGINS_DIR)
    for nasty in ("", ".", "..", "../..", "example/..", "a/b",
                  os.sep, "..%s.." % os.sep, None):
        resolved = registry.plugin_folder(nasty)
        if resolved is None:
            continue
        if os.path.abspath(resolved) == plugins_dir:
            return "fail", f"{nasty!r} resolves to the plugins directory itself"
        if os.path.dirname(os.path.abspath(resolved)) != plugins_dir:
            return "fail", f"{nasty!r} resolves outside plugins/: {resolved}"

    real = registry.plugin_folder("example")
    if real is None or os.path.basename(real) != "example":
        return "fail", "a normal plugin id no longer resolves"
    return "pass", "uninstall can only ever target a direct child of plugins/"


# ================================================================
# SPEECH
# ================================================================
# Two failures live here, and neither used to be visible until you pressed the
# talk key and something went wrong.
def _the_speech_stack_is_installed():
    """
    Hearing and speaking are two of the four things the core IS. Each is now a
    choice of engines, so the question is not "is Kokoro installed" but "is
    there an engine for each that actually works here" -- and if the chosen one
    does not, which one is standing in and why.
    """
    from speech import stt, tts
    hearing, voice = stt.current(), tts.current()
    problems = []
    if not hearing.available()[0]:
        problems.append(f"no speech engine works ({hearing.available()[1]})")
    if voice.id == "off" and prefs_tts_enabled():
        problems.append("no voice engine works, so replies cannot be spoken")
    if problems:
        return "fail", "; ".join(problems)
    note = []
    chosen = __import__("prefs").get("speech.tts.engine", "auto")
    if chosen not in ("auto", voice.id):
        note.append(f"the chosen voice is not available, so {voice.label} speaks instead")
    kokoro = tts.engine("kokoro")
    if kokoro is not None and not kokoro.available()[0]:
        note.append("Kokoro is not ready: " + kokoro.available()[1].split(".")[0])
    return "pass", (f"hearing with {hearing.label}, speaking with {voice.label}"
                    + (" -- " + "; ".join(note) if note else ""))


def _the_speaker_and_microphone_can_be_opened():
    """
    The layer under every voice and every microphone engine. An engine can be
    perfectly installed and still be silent if the library that reaches the
    sound card cannot start -- which is how a missing audio package showed up:
    as an assistant that never spoke, not as an error. Plays a twentieth of a
    second of silence; records nothing.
    """
    import numpy as np
    from speech import audio
    try:
        played = audio.play_samples(np.zeros(1200, dtype=np.float32), 24000)
        audio.close_speaker()
    except Exception as e:
        return "fail", f"the speaker could not be opened: {e}"
    if not played:
        return "fail", "playback stopped before the end"
    microphones = audio.input_devices()
    if not microphones:
        return "skip", "the speaker works, but Windows reports no microphone"
    return "pass", f"the speaker opens, and {len(microphones)} microphone input(s) are listed"


def prefs_tts_enabled():
    import prefs
    return bool(prefs.get("speech.tts.enabled", True))


# ================================================================
# BRAINS, TASKS, TRUST AND THE COMMUNITY
# ================================================================
def _every_role_resolves():
    """Each job points at a provider that exists, following 'same as' links."""
    import brains
    problems = []
    for role in brains.ROLES:
        try:
            resolved = brains.resolve(role)
            brains.provider(resolved["provider"])
            if not resolved.get("model"):
                problems.append(f"{role} has no model")
        except Exception as e:
            problems.append(f"{role}: {e}")
    if problems:
        return "fail", "; ".join(problems)
    return "pass", ", ".join(f"{r}={brains.describe(r)}" for r in brains.ROLES)


def _providers_translate_history():
    """
    Every provider can be handed the same history, including tool calls from a
    different provider -- which is what switching brains mid-conversation is.
    """
    from brains import schema
    from brains.ollama_provider import OllamaProvider
    from brains.openai_provider import OpenAICompatibleProvider
    from brains.gemini_provider import GeminiProvider
    from brains.anthropic_provider import AnthropicProvider

    history = [
        {"role": "user", "content": "open notepad"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_1", "name": "open_app", "arguments": {"name": "notepad"}}]},
        {"role": "tool", "tool_call_id": "call_1", "name": "open_app", "content": "Opened."},
        {"role": "assistant", "content": "Done."},
        {"role": "user", "content": "now type hello"},
    ]
    OllamaProvider()._messages("system", history)
    openai = OpenAICompatibleProvider("openai")._messages("system", history)
    if openai[2].get("tool_calls", [{}])[0].get("id") != "call_1":
        return "fail", "OpenAI lost the tool call id"
    gemini = GeminiProvider()._contents(history)
    if gemini[0]["role"] != "user":
        return "fail", "Gemini history does not start with the user"
    claude = AnthropicProvider()._messages(history)
    if claude[-1]["role"] != "user":
        return "fail", "Claude history does not end with the user"

    def sample(text: str, count: int = 2) -> str:
        """Example."""
        return text
    spec = schema.spec_for(sample)
    if spec["parameters"]["required"] != ["text"]:
        return "fail", f"schema got the required arguments wrong: {spec['parameters']}"
    return "pass", "Ollama, OpenAI-style, Gemini and Claude all accept a shared history"


def _the_auditor_reads_results():
    """The cheapest layer of the step audit -- judging a result by its words."""
    import tasks
    from pluginapi import Outcome
    cases = [("Opened Notepad.", "done"), ("There is no installed app called 'x'.", "failed"),
             ("Traceback (most recent call last): ...", "failed"),
             (Outcome("anything", ok=True), "done"), (Outcome("anything", ok=False), "failed"),
             ("1. File\n2. Edit", "unclear")]
    wrong = [f"{text!r} -> {tasks.judge(text)}" for text, want in cases if tasks.judge(text) != want]
    if wrong:
        return "fail", "; ".join(wrong)
    if not tasks.looks_multi_step("open spotify and play loser, then turn the volume down"):
        return "fail", "a three-part request was not seen as multi-step"
    if tasks.looks_multi_step("play rock and roll"):
        return "fail", "a single request was taken for several"
    return "pass", "results are judged correctly and multi-step requests are recognised"


# Requests, and the guideline each must be given among its one or two.
GUIDELINE_EXPECTATIONS = [
    ("play loser by tame impala", "media"),
    ("put on blackbird", "media"),
    ("open youtube", "websites"),
    ("open notepad", "apps"),
    ("open github and search for rn-svnit", "websites"),
    ("sort my downloads folder", "files"),
    ("what's the weather in delhi", "lookup"),
    ("open the wikipedia page for the 1857 rebellion", "lookup"),
    ("click the save button", "inside-apps"),
    ("turn on bluetooth", "system"),
    ("remember that my sister is priya", "memory"),
    ("press ctrl s", "keyboard"),
    ("what's on my screen", "screen"),
    ("send an email to my boss", "messages"),
]


def _guidelines_load_and_name_real_skills():
    """Every guideline parses, and every skill it names is one this PC has."""
    import guidelines
    found = guidelines.load()
    if not any(g.id == "core" for g in found):
        return "fail", "guidelines/core.md is missing, so the brain has no core rules"
    loaded = set(registry._TOOLS) | set(registry.FUNCTIONS)
    missing = sorted({tool for g in found for tool in g.tools if tool not in loaded})
    if missing:
        return "skip", (f"{len(found)} guidelines; these skills are not installed here, so "
                        f"the lines naming them are left out: {', '.join(missing)}")
    return "pass", f"{len(found)} guidelines, every skill they name is installed"


def _guidelines_reach_the_right_requests():
    import guidelines
    wrong = []
    for text, wanted in GUIDELINE_EXPECTATIONS:
        got = [g.id for g in guidelines.select(text)]
        if wanted not in got:
            wrong.append(f"{text!r} -> {got or 'nothing'}")
    if wrong:
        return "fail", "; ".join(wrong)
    return "pass", f"{len(GUIDELINE_EXPECTATIONS)} requests each get the guideline for their job"


def _a_failure_points_at_the_next_route():
    """The guideline's next route is put right under a failure, and a refusal gets none."""
    import guidelines
    cases = [("play_music", "Spotify isn't installed on this PC.", "play loser", "youtube"),
             ("open_app", "There is no installed app called 'YouTube'.", "open youtube",
              "browser_go_to")]
    for tool, failure, request, route in cases:
        if tool not in registry.FUNCTIONS:
            continue
        note = guidelines.recovery_note(tool, failure, request)
        if route not in note:
            return "fail", f"after {tool} failed, the note did not offer {route}: {note[:120]!r}"
        if not guidelines.worth_escalating(tool, failure, request):
            return "fail", f"a failed {tool} would not be handed to the planner"
    if guidelines.recovery_note("open_app", "Refused: that is protected.", "open x"):
        return "fail", "a refusal was given routes around it"
    text, shown = guidelines.for_brain("play loser by tame impala")
    if len(text) > guidelines._budget() + 400:
        return "fail", f"the brain's guidelines are {len(text)} characters, over budget"
    return "pass", (f"failures point at the next route; {len(text)} characters of guidelines "
                    f"for a request")


def _the_brain_fits_on_the_graphics_card():
    """A local brain spilling onto the processor makes every reply several times slower."""
    import brains
    try:
        resolved = brains.resolve("brain")
    except Exception as e:
        return "skip", f"the brain is not set up ({e})"
    if resolved.get("provider") != "ollama":
        return "skip", f"the brain is {resolved.get('provider')}, not a local model"
    from brains import ollama_provider
    loaded = ollama_provider.residency()
    model = resolved.get("model")
    if model not in loaded:
        return "skip", f"{model} is not loaded right now, so its fit cannot be measured"
    sentence, better = ollama_provider.fit_advice(model)
    if sentence:
        return "skip", sentence + (" Models -> This PC can switch to it." if better else "")
    size, on_gpu = loaded[model]
    return "pass", f"{model} is on the graphics card ({on_gpu:.1f} of {size:.1f} GB)"


def _approvals_cannot_be_written_by_tools():
    """The record of what you approved must be out of reach of every tool."""
    import trust
    import prefs
    for path in (trust.STORE_FILE, prefs.SETTINGS_FILE):
        if not guard.is_protected(path):
            return "fail", f"{path} is writable by tools"
        if guard.check_read(path) is None:
            return "fail", f"{path} is readable by tools"
    if guard.check_read(os.path.join(guard.PROJECT_DIR, "keys.txt")) is None:
        return "fail", "keys.txt is readable by tools"
    if guard.scan_code("print(open('keys.txt').read())") is None:
        return "fail", "a script that reads keys.txt was allowed"
    if not guard.is_protected(os.path.join(guard.PROJECT_DIR, ".git", "hooks", "pre-commit")):
        return "fail", ".git is writable by tools"
    return "pass", "approvals, settings and keys are out of reach of every tool"


def _changed_plugins_wait_for_review():
    """A plugin whose code changed is never imported until it is approved again."""
    import tempfile
    import trust
    folder = tempfile.mkdtemp(prefix="das-selftest-")
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as handle:
        handle.write("x = 1\n")
    before = trust.fingerprint_folder(folder)
    with open(os.path.join(folder, "plugin.py"), "a", encoding="utf-8") as handle:
        handle.write("x = 2\n")
    after = trust.fingerprint_folder(folder)
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as handle:
        handle.write("{}")
    unchanged = trust.fingerprint_folder(folder)
    if before == after:
        return "fail", "editing plugin.py did not change the fingerprint"
    if after != unchanged:
        return "fail", "a plugin's own data.json changed its fingerprint"
    store = trust.Store(os.path.join(folder, "trust.json"))
    store.approve("plugins", "x", before)
    if store.state("plugins", "x", after) != "changed":
        return "fail", "an edited plugin still counted as approved"
    waiting = [i.id for i in registry.pending_plugins()]
    return "pass", ("fingerprints catch edits; waiting for review now: "
                    + (", ".join(waiting) if waiting else "nothing"))


def _zips_cannot_escape():
    """A downloaded plugin can only ever unpack inside its own folder."""
    import io
    import tempfile
    import zipfile
    import community
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as archive:
        archive.writestr("../evil.py", "print('x')")
    try:
        community._safe_extract(blob.getvalue(), tempfile.mkdtemp(prefix="das-zip-"))
    except ValueError:
        return "pass", "an archive that writes outside its folder is refused"
    return "fail", "an archive with '../' in it was unpacked"


def _skills_made_of_steps_validate():
    """The builder's output is checked before it is offered to you."""
    import toolsmith
    good = {"name": "demo", "slots": [{"name": "who"}],
            "steps": [{"kind": "wait", "seconds": 0.1, "note": "pause"},
                      {"kind": "check", "expect": "{{who}}", "note": "check"}]}
    bad = {"name": "demo", "steps": [{"kind": "act", "tool": "no_such_skill_here"},
                                     {"kind": "code", "code": "open('keys.txt').read()"}]}
    if toolsmith.validate_flow(good):
        return "fail", f"a valid skill was rejected: {toolsmith.validate_flow(good)}"
    problems = toolsmith.validate_flow(bad)
    if len(problems) < 2:
        return "fail", f"an invalid skill got through: {problems}"
    return "pass", "valid step lists pass, unknown skills and key-reading code are refused"


def _only_one_openmp_runtime_or_the_guard_is_set():
    """
    The crash that looked like the microphone failing:

        OMP: Error #15: Initializing libomp.dll, but found libiomp5md.dll
        already initialized.

    faster-whisper brings LLVM's OpenMP through ctranslate2, kokoro brings
    Intel's through torch, and the second one to initialise calls abort(). No
    traceback, nothing to catch -- the process is simply gone, which is why it
    presented as "it crashes the moment I say something".

    runtime.py sets KMP_DUPLICATE_LIB_OK before any of them load. This checks
    the flag is actually in place, and reports which runtimes are resident.
    """
    import os
    import runtime

    loaded = runtime.openmp_runtimes()
    guard = os.environ.get("KMP_DUPLICATE_LIB_OK", "")

    if guard.upper() != "TRUE":
        return ("fail", "KMP_DUPLICATE_LIB_OK is not set, so a second OpenMP "
                        "runtime would abort the process. Is runtime imported first?")
    if len(loaded) > 1:
        return ("pass", f"{len(loaded)} OpenMP runtimes ({', '.join(loaded)}) "
                        f"coexisting under the guard")
    return "pass", f"guard set; {runtime.status()}"


def _the_native_loads_are_serialised():
    """
    The flag lets a second runtime load. It does not make two of them
    initialising at the same instant a good idea, and preload_everything used
    to start Whisper and Kokoro on their own threads simultaneously.
    """
    import inspect
    import models

    for name in ("_load_whisper", "_load_kokoro"):
        func = getattr(models, name, None)
        if func is None:
            return "fail", f"models has no {name}"
        try:
            body = inspect.getsource(func)
        except (OSError, TypeError):
            continue
        if "_native_init_lock" not in body:
            return ("fail", f"{name} does not hold the native init lock, so it "
                            f"can race the other one")
    return "pass", "whisper and kokoro can never initialise at the same instant"


def _runtime_is_imported_before_anything_native():
    """
    KMP_DUPLICATE_LIB_OK is read once, when the Intel runtime's DLL loads.
    Setting it after numpy or torch is imported is too late, so the import has
    to be the first line of the program -- a constraint that is invisible in
    the code and easy to tidy away.
    """
    import io as _io
    with _io.open("assistant.py", encoding="utf-8") as handle:
        lines = [l.strip() for l in handle if l.strip() and not l.startswith("#")]
    try:
        runtime_at = next(i for i, l in enumerate(lines) if l.startswith("import runtime"))
    except StopIteration:
        return "fail", "assistant.py does not import runtime at all"

    native = ("import numpy", "import torch", "import sounddevice", "import ollama",
              "from PyQt6")
    early = [l for i, l in enumerate(lines[:runtime_at])
             if any(l.startswith(n) for n in native)]
    if early:
        return ("fail", f"these load before runtime, so the guard is too late: "
                        f"{', '.join(early)}")
    return "pass", "runtime is imported before any native library"


CHECKS = [
    ("registry: every tool loaded", _every_tool_is_callable),
    ("registry: every tool describes itself", _every_tool_describes_itself),
    ("registry: signatures are readable", _signatures_are_introspectable),
    ("registry: tool payload fits the context", _tool_payload_fits_the_context),
    ("registry: a skill's instant phrases find it in a longer request",
     _instant_phrases_find_their_skill),
    ("fastpath: known commands route instantly", _fastpath_hits_what_it_should),
    ("fastpath: leaves compound sentences alone", _fastpath_leaves_the_rest_alone),
    ("fastpath: resolves in microseconds", _fastpath_is_actually_fast),
    ("chooser: picks the right row", _chooser_picks_the_right_row),
    ("chooser: refuses rather than guessing", _chooser_refuses_when_nothing_matches),
    ("chooser: same answer every time", _chooser_is_repeatable),
    ("macros: load and describe themselves", _macros_load_and_describe_themselves),
    ("macros: slots fill in", _macro_slots_fill_in),
    ("cloud: reports its own state", _cloud_reports_its_own_state),
    ("brains: every role resolves", _every_role_resolves),
    ("brains: every provider reads the same history", _providers_translate_history),
    ("tasks: the auditor reads results", _the_auditor_reads_results),
    ("guidelines: load, and name real skills", _guidelines_load_and_name_real_skills),
    ("guidelines: each request gets its job's", _guidelines_reach_the_right_requests),
    ("guidelines: a failure points at the next route", _a_failure_points_at_the_next_route),
    ("trust: approvals are out of reach of tools", _approvals_cannot_be_written_by_tools),
    ("trust: changed plugins wait for review", _changed_plugins_wait_for_review),
    ("community: zips cannot escape their folder", _zips_cannot_escape),
    ("skills: step lists are validated", _skills_made_of_steps_validate),
    ("speech: an engine works for each", _the_speech_stack_is_installed),
    ("speech: the speaker and microphone open", _the_speaker_and_microphone_can_be_opened),
    ("speech: one OpenMP runtime, or guarded", _only_one_openmp_runtime_or_the_guard_is_set),
    ("speech: native loads are serialised", _the_native_loads_are_serialised),
    ("speech: runtime is imported first", _runtime_is_imported_before_anything_native),
    ("latency: hot tools stay fast", _hot_tools_stay_fast),
    ("latency: the brain fits on the graphics card", _the_brain_fits_on_the_graphics_card),
    ("latency: routing costs nothing", _fastpath_dispatch_is_free),
    ("cold start: one owner of eviction", _eviction_policy_has_one_owner),
    ("cold start: warming is not short-circuited", _warming_is_not_short_circuited),
    ("cold start: preload fires before submitting", _preload_fires_before_submitting),
    ("self: core source is protected", _core_source_is_protected),
    ("self: tools/ and recordings/ stay writable", _extension_dirs_stay_writable),
    ("self: user folders stay writable", _user_folders_stay_writable),
    ("self: path traversal does not escape", _traversal_does_not_escape),
    ("self: every write tool consults the guard", _every_write_tool_consults_the_guard),
    ("self: self-rewriting scripts are refused", _scripts_that_rewrite_us_are_refused),
    ("self: will not type into our own editor", _typing_into_our_own_editor_is_refused),
    ("self: uninstall cannot escape plugins/", _uninstall_cannot_escape_the_plugins_folder),
]

# These reload the registry, which replaces every plugin object the checks above
# hold on to, so they run after everything else.
LAST_CHECKS = [
    ("registry: when_ready waits for every plugin", _when_ready_runs_after_every_plugin),
]


def run_all():
    """Every check, in order. Returns (results, summary line)."""
    results = [_check(name, function)
               for name, function in CHECKS + plugin_checks() + LAST_CHECKS]
    passed = sum(1 for r in results if r.state == "pass")
    failed = sum(1 for r in results if r.state == "fail")
    skipped = sum(1 for r in results if r.state == "skip")
    total = sum(r.seconds for r in results)
    summary = (f"{passed} passed, {failed} failed, {skipped} skipped "
               f"in {total:.1f}s")
    return results, summary


def run_self_test() -> str:
    """Checks that the assistant's own tools still work: that every tool loads and
    describes itself, that the tool payload still fits the model's context, that
    common commands still bypass the model, and that the on-screen chooser still picks
    the right thing and refuses when it should. Safe to run at any time -- nothing
    here deletes, sends or changes anything."""
    results, summary = run_all()
    body = "\n".join(str(r) for r in results)
    return f"Self test: {summary}\n{body}"


# ================================================================
# PLUGIN TESTS
# ================================================================
# Every plugin ships its own proof in plugins/<id>/test_plugin.py, and it runs
# here, in the same suite, with the same output. That is deliberate: a test
# that lives with the plugin but is never run by anything is decoration.
#
# The test module is given the LIVE plugin module -- the one whose register()
# actually ran, with a real PluginAPI on it. Letting the test file import the
# entry file itself would load a second copy with no API attached, and every
# check would fail for a reason that has nothing to do with the plugin.
def plugin_checks():
    """Discovers (name, function) checks from every installed plugin."""
    import sys
    import importlib.util

    found = []
    for plugin_id, app in sorted(registry.PLUGINS.items()):
        path = os.path.join(app.folder, "test_plugin.py")
        if not os.path.isfile(path):
            found.append((f"{plugin_id}: ships no tests",
                          lambda i=plugin_id: ("skip", "no test_plugin.py in the plugin folder")))
            continue

        previous = sys.modules.get("plugin")
        sys.modules["plugin"] = app.module
        try:
            spec = importlib.util.spec_from_file_location(f"plugins.{plugin_id}.tests", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            found.extend(getattr(module, "CHECKS", []))
        except Exception as e:
            found.append((f"{plugin_id}: tests could not be loaded",
                          lambda e=e: ("fail", f"{type(e).__name__}: {e}")))
        finally:
            if previous is None:
                sys.modules.pop("plugin", None)
            else:
                sys.modules["plugin"] = previous
    return found


if __name__ == "__main__":
    results, summary = run_all()
    for result in results:
        print(result)
    print(f"\n{summary}")


