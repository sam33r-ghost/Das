"""
The Windows skills: finding apps, the commands that skip the model, and the
read-only skills, run for real -- they only look. With --live, a few reversible
actions run for real too: Calculator is opened and closed, the volume goes up
a step and back down.
"""
import time

TITLE = "Windows: apps, commands and system skills"
MODEL = False
NEEDS = ("registry",)

# A sentence, and the skill the fast path should send it to with no model call.
COMMANDS = [
    ("go to https://github.com", "browser_go_to"), ("visit www.wikipedia.org", "browser_go_to"),
    ("open notepad", "open_app"), ("open calculator", "open_app"), ("launch brave", "open_app"),
    ("open file explorer", "open_app"), ("open settings", "open_app"),
    ("volume up", "volume_up"), ("volume down", "volume_down"), ("mute", "toggle_mute"),
    ("pause", "media_play_pause"), ("pause the music", "media_play_pause"),
    ("next song", "media_next_track"), ("previous track", "media_previous_track"),
    ("play loser", "play_music"), ("play loser on youtube", "play_music"),
    ("what is playing", "now_playing"), ("go to github.com", "browser_go_to"),
]
# Commands that must NOT be taken by the fast path: they need the model or the browser.
NOT_COMMANDS = ["give let down by radiohead a like on youtube", "play songs like the beatles and like the video",
                "open notepad and type hello", "what is the weather in delhi", "open notes.txt"]


def cases(bench):
    import fastpath
    reg = bench.registry
    windows = reg.PLUGINS["windows"].module

    def call(skill, /, **kwargs):
        return reg.FUNCTIONS[skill](**kwargs)

    def finds_apps():
        found, transcript = {}, []
        for query, expected in [("notepad", "Notepad"), ("calculator", "Calculator"), ("calc", "Calculator"),
                                ("file explorer", "File Explorer"), ("settings", "Settings")]:
            entry = windows.find_app(query)
            found[query] = entry and entry["name"]
            transcript.append(f"find_app({query!r}) -> {found[query]}")
        wrong = {q: n for q, n in found.items() if not n}
        return not wrong, f"not found: {wrong}" if wrong else "all found", transcript

    def invents_no_app():
        entry = windows.find_app("blorpzindle")
        return entry is None, f"find_app('blorpzindle') -> {entry}", []

    def commands_route():
        wrong, transcript = [], []
        for sentence, tool in COMMANDS:
            match = fastpath.resolve(sentence)
            got = match.tool if match else None
            transcript.append(f"{sentence!r} -> {got}{dict(match.args) if match else ''}")
            if got != tool:
                wrong.append(f"{sentence!r} -> {got} (wanted {tool})")
        return not wrong, "; ".join(wrong) or f"{len(COMMANDS)} commands routed", transcript

    def leaves_jobs_to_the_model():
        taken, transcript = [], []
        for sentence in NOT_COMMANDS:
            match = fastpath.resolve(sentence)
            transcript.append(f"{sentence!r} -> {match.tool if match else 'the model'}")
            if match:
                taken.append(f"{sentence!r} -> {match.tool}")
        return not taken, "; ".join(taken) or "none taken by the fast path", transcript

    def lists_installed_apps():
        everything = str(call("list_installed_apps"))
        some = str(call("list_installed_apps", contains="note"))
        ok = everything.count("\n") > 10 and "Notepad" in some
        return ok, f"{everything.splitlines()[0]}; 'note' finds Notepad: {'Notepad' in some}", [everything[:600], some]

    def read_only_skills_answer():
        transcript, bad = [], []
        for name in ("now_playing", "get_system_status", "desktop_list_windows"):
            if name not in reg.FUNCTIONS:
                continue
            started = time.time()
            try:
                result = str(call(name))
            except Exception as e:
                result = f"RAISED {type(e).__name__}: {e}"
            transcript.append(f"{name}() in {time.time() - started:.1f}s -> {' '.join(result.split())[:200]}")
            if not result.strip() or result.startswith("RAISED") or "Traceback" in result:
                bad.append(name)
        return not bad, f"no answer from {bad}" if bad else "all answered in a sentence", transcript

    def honest_about_missing_things():
        transcript = []
        opened = call("open_app", name="blorpzindle")
        closed = call("close_app", app_name="blorpzindle")
        transcript += [f"open_app('blorpzindle') -> {opened}", f"close_app('blorpzindle') -> {closed}"]
        ok = getattr(opened, "ok", None) is False or "no" in str(opened).lower()
        ok = ok and ("not" in str(closed).lower() or "no " in str(closed).lower())
        return ok, "both refused in a sentence" if ok else "claimed to act on an app that does not exist", transcript

    def live_calculator():
        if not bench.live:
            return None, "run with --live to open and close Calculator for real", []
        transcript = []
        opened = call("open_app", name="calculator")
        transcript.append(f"open_app('calculator') -> {opened}")
        seen = False
        for _ in range(16):
            time.sleep(0.5)
            if "calculator" in str(call("desktop_list_windows")).lower():
                seen = True
                break
        closed = call("close_app", app_name="calculator")
        transcript.append(f"close_app('calculator') -> {closed}")
        time.sleep(1.5)
        gone = "calculator" not in str(call("desktop_list_windows")).lower()
        return seen and gone, f"window appeared={seen}, closed={gone}", transcript

    def live_volume():
        if not bench.live:
            return None, "run with --live to step the volume up and back down", []
        up = call("volume_up", steps=1)
        down = call("volume_down", steps=1)
        ok = getattr(up, "ok", True) is not False and getattr(down, "ok", True) is not False
        return ok, f"{up} / {down}", [str(up), str(down)]

    return [
        ("common apps are found by everyday names", finds_apps),
        ("an app that doesn't exist is not invented", invents_no_app),
        ("commands go straight to their skill", commands_route),
        ("jobs that need thought are not taken by the fast path", leaves_jobs_to_the_model),
        ("the installed apps are listed", lists_installed_apps),
        ("read-only skills answer in a sentence", read_only_skills_answer),
        ("opening or closing a missing app is refused honestly", honest_about_missing_things),
        ("LIVE: Calculator opens and closes", live_calculator),
        ("LIVE: the volume steps up and back down", live_volume),
    ]
