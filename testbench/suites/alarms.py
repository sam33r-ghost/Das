"""
Alarms, reminders and timers: times read the way people say them, and -- with
--live -- the real thing, judged by Windows' own schedule rather than by the
skill's word.

Live cases set test alarms at 3 AM some days ahead, read Windows' schedule
back, then cancel exactly those (by their label). The user's own alarms are
never touched; a test alarm left behind by a crash would ring at 3 AM, so each
live case removes its own whatever happens.
"""
import datetime as dt
import json
import subprocess

TITLE = "Alarms: times as people say them; with --live, set and cancelled in Windows for real"
MODEL = False
NEEDS = ("registry",)

NOW = dt.datetime(2026, 12, 19, 2, 30)          # a Saturday, half past two at night
LABEL = "das-testbench"

# What people typed or said (several straight from the turn log), and when it means.
TIMES = {
    "4 pm tommorow": "Sun 20 16:00", "4pm": "Sat 19 16:00", "16:00": "Sat 19 16:00",
    "4:30 pm tomorrow": "Sun 20 16:30", "in 20 minutes": "Sat 19 02:50",
    "in an hour and a half": "Sat 19 04:00", "friday at 9": "Fri 25 09:00",
    "tonight at 8": "Sat 19 20:00", "noon": "Sat 19 12:00", "midnight": "Sun 20 00:00",
    "tmrw 9:15": "Sun 20 09:15", "at 7 tomorrow morning": "Sun 20 07:00",
    "day after tomorrow 6 am": "Mon 21 06:00", "4 p.m. tomorrow": "Sun 20 16:00",
    "tomorrow at 4": "Sun 20 04:00",
}
NOT_TIMES = ["sometime", "25:00", "2 am today", "whenever"]


def _windows_schedule():
    """(tag, local time) of every Das alarm Windows holds -- read directly, not via Das."""
    script = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
$n = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe')
@($n.GetScheduledToastNotifications() | Where-Object { $_.Group -eq 'das-alarms' } |
  ForEach-Object { @{ tag = $_.Tag; at = $_.DeliveryTime.LocalDateTime.ToString('yyyy-MM-ddTHH:mm') } }) | ConvertTo-Json -Compress
"""
    out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, timeout=30,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
    listed = json.loads(out) if out else []
    return [listed] if isinstance(listed, dict) else listed


def cases(bench):
    reg = bench.registry
    import inspect
    import types
    if "set_alarm" not in reg.FUNCTIONS:
        return [("the alarms plugin is loaded", lambda: (False, "no set_alarm skill", []))]
    # The plugin's own module, reached through its skill: its parser and scheduler.
    plugin = types.SimpleNamespace(**inspect.unwrap(reg.FUNCTIONS["set_alarm"]).__globals__)

    def reading():
        wrong = []
        for text, want in TIMES.items():
            when, why = plugin.parse_when(text, NOW)
            got = when.strftime("%a %d %H:%M") if when else f"none ({why})"
            if got != want:
                wrong.append(f"{text!r} -> {got}, wanted {want}")
        for text in NOT_TIMES:
            when, _why = plugin.parse_when(text, NOW)
            if when is not None:
                wrong.append(f"{text!r} was guessed as {when:%a %d %H:%M}, should be a question")
        lines = [f"{t!r}" for t in TIMES] + [f"not a time: {t!r}" for t in NOT_TIMES]
        return (not wrong, "; ".join(wrong[:3]) or f"{len(TIMES) + len(NOT_TIMES)} phrasings read right",
                lines)

    def live(skill, **kwargs):
        def check():
            if not bench.live:
                return None, "needs --live (sets a real test alarm, then cancels it)", []
            func = reg.FUNCTIONS[skill]
            transcript = []
            before = {e["tag"] for e in _windows_schedule()}
            try:
                said = func(**kwargs)
                transcript.append(f"{skill}({kwargs}) -> {said}")
                after = _windows_schedule()
                new = [e for e in after if e["tag"] not in before]
                transcript.append(f"Windows now holds: {after}")
                if not getattr(said, "ok", False):
                    return False, f"the skill failed: {said}", transcript
                if len(new) != 1:
                    return False, f"Das said set, but Windows gained {len(new)} alarms", transcript
                listed = str(reg.FUNCTIONS["list_alarms"]())
                transcript.append(f"list_alarms -> {listed}")
                if LABEL not in listed and kwargs.get("message", "") not in listed:
                    return False, "Windows has it but list_alarms does not show it", transcript
                cancelled = reg.FUNCTIONS["cancel_alarm"](which=kwargs.get("label")
                                                          or kwargs.get("message"))
                transcript.append(f"cancel_alarm -> {cancelled}")
                left = {e["tag"] for e in _windows_schedule()}
                if new[0]["tag"] in left:
                    return False, "cancel_alarm said done, but Windows still holds it", transcript
                return True, f"set at {new[0]['at']}, confirmed in Windows, cancelled", transcript
            finally:
                # Whatever happened, no test alarm is left to ring at 3 AM.
                stray = [e["tag"] for e in _windows_schedule() if e["tag"] not in before]
                if stray:
                    plugin._scheduler({"op": "remove", "tags": stray})
                    transcript.append(f"removed leftovers: {stray}")
        return check

    when = f"{(dt.date.today() + dt.timedelta(days=3)):%A} at 3 am"
    return [
        ("times as people say them", reading),
        ("an alarm is really set and cancelled", live("set_alarm", time=when, label=LABEL)),
        ("a reminder is really set and cancelled",
         live("set_reminder", time=when, message=LABEL)),
    ]
