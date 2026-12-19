"""
Alarms, reminders and timers -- rung by Windows itself.

WHY NOT THE CLOCK APP

"Set an alarm for 4 pm" used to send Das into the Windows Clock app: open it,
find Alarm, Add an alarm, then spin the hour and minute pickers by clicking.
The pickers start wherever they like, so no recording or plan can set them
reliably, and a small model clicked "Timer" when it meant the time field. The
Clock app has no programmable interface at all.

So the alarm is not set IN an app. Windows has a scheduler for notifications:
a toast handed to it with a delivery time is shown at that time by Windows,
whether or not Das (or anything else) is still running. An alarm toast loops
its sound and stays on screen until it is snoozed or dismissed -- the buttons
are Windows' own. Nothing here keeps a thread awake waiting.

The toasts are scheduled through Windows PowerShell, which can reach the
notification classes without another Python package, under PowerShell's own
app identity (Windows only delivers toasts for an app it knows). The details
are passed on stdin as JSON, never pasted into the script.

TIMES

parse_when() reads the way people say it: "4 pm tomorrow", "tommorow at 4",
"16:30", "in 20 minutes", "friday at 9", "tonight at 8", "noon". When it cannot
tell, it says so rather than guessing a time -- an alarm at the wrong time is
worse than a question.
"""
import datetime as dt
import json
import re
import subprocess
import uuid

_app = None

GROUP = "das-alarms"
POWERSHELL_APP_ID = ("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\"
                     "powershell.exe")

# ================================================================
# READING A TIME
# ================================================================
_TYPOS = {
    r"\btom+or+ow\b": "tomorrow", r"\btomm?or+ow\b": "tomorrow", r"\btmrw?\b": "tomorrow",
    r"\btomorow\b": "tomorrow", r"\btommorrow\b": "tomorrow", r"\btonite\b": "tonight",
    r"\bmins?\b": "minutes", r"\bhrs?\b": "hours", r"\bsecs?\b": "seconds",
}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
                 "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
                 "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
_UNIT_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}


def _normalise(text):
    text = " " + str(text or "").lower().strip() + " "
    for typo, right in _TYPOS.items():
        text = re.sub(typo, right, text)
    text = text.replace("o'clock", "").replace("oclock", "")
    text = re.sub(r"\ba\.m\.?", "am", text)
    text = re.sub(r"\bp\.m\.?", "pm", text)
    return " ".join(text.split())


def parse_duration(text):
    """Seconds in "10 minutes", "an hour and a half", "1h 30m", "90 seconds"; else None."""
    text = _normalise(text)
    total = 0.0
    if re.search(r"\bhalf an? hour\b", text):
        total += 1800
        text = re.sub(r"\bhalf an? hour\b", " ", text)
    if re.search(r"\b(?:an? )?hour and a half\b", text):
        total += 5400
        text = re.sub(r"\b(?:an? )?hour and a half\b", " ", text)
    pattern = (r"\b(\d+(?:\.\d+)?|" + "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True))
               + r")\s*(seconds?|s|minutes?|m|hours?|h|days?|d)\b")
    for amount, unit in re.findall(pattern, text):
        value = float(_NUMBER_WORDS.get(amount, amount) if not amount[0].isdigit() else amount)
        key = {"s": "second", "m": "minute", "h": "hour", "d": "day"}.get(unit, unit.rstrip("s"))
        total += value * _UNIT_SECONDS[key]
    return int(total) if total > 0 else None


def parse_when(text, now=None):
    """
    The moment a person means, as a datetime -- or (None, why) when it cannot tell.

    Returns (datetime, None) or (None, reason).
    """
    now = now or dt.datetime.now()
    said = _normalise(text)
    if not said:
        return None, "no time was given"

    # "in 20 minutes", "in an hour and a half"
    relative = re.match(r"^(?:in|after)\s+(.+)$", said) or re.search(r"\bin\s+(.+)$", said)
    if relative:
        seconds = parse_duration(relative.group(1))
        if seconds:
            return now + dt.timedelta(seconds=seconds), None

    day = None                      # days from today, when the words say which day
    if re.search(r"\bday after tomorrow\b", said):
        day = 2
    elif re.search(r"\btomorrow\b", said):
        day = 1
    elif re.search(r"\btoday\b|\btonight\b|\bthis (?:morning|afternoon|evening)\b", said):
        day = 0
    else:
        for index, name in enumerate(_WEEKDAYS):
            if re.search(rf"\b{name}\b", said):
                day = (index - now.weekday()) % 7
                break

    hint = None                     # "am" or "pm" when the words imply it
    if re.search(r"\b(?:evening|tonight|afternoon|night)\b", said):
        hint = "pm"
    elif re.search(r"\bmorning\b", said):
        hint = "am"

    hour = minute = None
    meridiem = None
    if re.search(r"\bnoon\b|\bmidday\b", said):
        hour, minute, meridiem = 12, 0, "pm"
    elif re.search(r"\bmidnight\b", said):
        hour, minute, meridiem = 0, 0, "am"
        if day is None:
            day = 1
    else:
        found = (re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b", said)
                 or re.search(r"\b(\d{1,2})\s*(am|pm)\b", said)
                 or re.search(r"\b(?:at|for|by)\s+(\d{1,2})\b(?!\s*(?:minutes|hours|seconds))", said)
                 or re.fullmatch(r"(\d{1,2})(?:\s+\w+)*", said))
        if found:
            groups = found.groups()
            hour = int(groups[0])
            if len(groups) > 1 and groups[1] and groups[1].isdigit():
                minute = int(groups[1])
            meridiem = next((g for g in groups[1:] if g in ("am", "pm")), None)
            minute = minute or 0
    if hour is None:
        return None, f"I could not tell what time '{text}' means"
    if hour > 23 or minute > 59:
        return None, f"'{text}' is not a time of day"

    meridiem = meridiem or hint
    if meridiem == "pm" and hour < 12:
        hour += 12
    elif meridiem == "am" and hour == 12:
        hour = 0

    base = now.date() + dt.timedelta(days=day or 0)
    if meridiem or hour > 12 or hour == 0:
        candidates = [dt.datetime.combine(base, dt.time(hour, minute))]
    else:
        # "at 4" with no am or pm: the next 4 o'clock that has not passed.
        candidates = [dt.datetime.combine(base, dt.time(hour % 12, minute)),
                      dt.datetime.combine(base, dt.time(hour % 12 + 12, minute))]
    future = [c for c in candidates if c > now]
    if future:
        return min(future), None
    if day is not None:                       # a day was said, and it is all past
        return None, f"{describe(candidates[-1], now)} has already passed"
    return candidates[0] + dt.timedelta(days=1), None


def ambiguous(text) -> bool:
    """True when the time had no am or pm and could have meant either."""
    said = _normalise(text)
    if re.search(r"\b(?:am|pm|noon|midnight|morning|evening|tonight|afternoon|night)\b", said) \
            or re.match(r"^(?:in|after)\s", said):
        return False
    hours = [int(h) for h in re.findall(r"\b(\d{1,2})(?::\d{2})?\b", said)]
    return any(1 <= h <= 12 for h in hours)


def describe(when, now=None):
    """'4:00 PM tomorrow (Sat 20 Dec)', '7:30 AM today', '9:00 PM on Friday 26 Dec'."""
    now = now or dt.datetime.now()
    clock = when.strftime("%I:%M %p").lstrip("0")
    days = (when.date() - now.date()).days
    stamp = f"{when.strftime('%a')} {when.day} {when.strftime('%b')}"
    if days == 0:
        return f"{clock} today"
    if days == 1:
        return f"{clock} tomorrow ({stamp})"
    if 1 < days < 7:
        return f"{clock} on {when.strftime('%A')} {when.day} {when.strftime('%b')}"
    return f"{clock} on {stamp} {when.year}"


def _in_words(seconds):
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    if minutes:
        parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if secs and not hours:
        parts.append(f"{secs} second{'s' if secs != 1 else ''}")
    return " ".join(parts) or "0 seconds"


# ================================================================
# WINDOWS' NOTIFICATION SCHEDULER
# ================================================================
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$req = [Console]::In.ReadToEnd() | ConvertFrom-Json
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.UI.Notifications.ScheduledToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$n = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($req.app)
if ($req.op -eq 'add') {
  $doc = New-Object Windows.Data.Xml.Dom.XmlDocument
  $doc.LoadXml($req.xml)
  $when = [DateTimeOffset]::new([datetime]::ParseExact($req.at, 'yyyy-MM-ddTHH:mm:ss', $null))
  $t = New-Object Windows.UI.Notifications.ScheduledToastNotification $doc, $when
  $t.Tag = $req.tag; $t.Group = $req.group
  $n.AddToSchedule($t)
}
if ($req.op -eq 'remove') {
  foreach ($x in @($n.GetScheduledToastNotifications())) {
    if ($x.Group -eq $req.group -and ($req.tags -contains $x.Tag)) { $n.RemoveFromSchedule($x) }
  }
}
@($n.GetScheduledToastNotifications() | Where-Object { $_.Group -eq $req.group } |
  ForEach-Object { @{ tag = $_.Tag; at = $_.DeliveryTime.LocalDateTime.ToString('yyyy-MM-ddTHH:mm:ss') } }) |
  ConvertTo-Json -Compress
"""


def _scheduler(request):
    """Runs one request against Windows' toast schedule; returns what is scheduled now."""
    payload = dict(request, app=POWERSHELL_APP_ID, group=GROUP)
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", _SCRIPT],
        input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8",
        timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        raise RuntimeError(detail[-1] if detail else f"PowerShell exited {result.returncode}")
    text = (result.stdout or "").strip()
    if not text:
        return []
    listed = json.loads(text)
    return listed if isinstance(listed, list) else [listed]


def _escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _toast_xml(kind, title, body):
    """The notification Windows shows: an alarm loops until snoozed or dismissed."""
    title, body = _escape(title), _escape(body)
    if kind in ("alarm", "timer"):
        return (f'<toast scenario="alarm"><visual><binding template="ToastGeneric">'
                f'<text>{title}</text><text>{body}</text></binding></visual>'
                f'<actions><input id="snoozeTime" type="selection" defaultInput="10">'
                f'<selection id="5" content="5 minutes"/><selection id="10" content="10 minutes"/>'
                f'<selection id="20" content="20 minutes"/><selection id="60" content="1 hour"/>'
                f'</input><action activationType="system" arguments="snooze" '
                f'hint-inputId="snoozeTime" content=""/>'
                f'<action activationType="system" arguments="dismiss" content=""/></actions>'
                f'<audio src="ms-winsoundevent:Notification.Looping.Alarm" loop="true"/></toast>')
    return (f'<toast scenario="reminder"><visual><binding template="ToastGeneric">'
            f'<text>{title}</text><text>{body}</text></binding></visual>'
            f'<actions><action activationType="system" arguments="dismiss" content=""/></actions>'
            f'<audio src="ms-winsoundevent:Notification.Reminder"/></toast>')


# ================================================================
# WHAT IS SET
# ================================================================
def _saved():
    return list(_app.config.get("alarms", []) or [])


def _save(alarms):
    _app.config.set("alarms", alarms)


def _current():
    """The alarms still to ring: saved ones that Windows still has scheduled."""
    try:
        scheduled = {entry.get("tag") for entry in _scheduler({"op": "list"})}
    except Exception as e:
        _app.log(f"could not read the schedule: {e}")
        scheduled = None
    now = dt.datetime.now()
    kept = []
    for alarm in _saved():
        at = dt.datetime.fromisoformat(alarm["at"])
        if at <= now:
            continue
        if scheduled is not None and alarm["id"] not in scheduled:
            continue                      # cleared in Windows, or rung and gone
        kept.append(alarm)
    if kept != _saved():
        _save(kept)
    return sorted(kept, key=lambda a: a["at"])


def _schedule(kind, when, title, body, label):
    now = dt.datetime.now()
    if when <= now + dt.timedelta(seconds=2):
        return _app.fail("That time has already passed -- say a time that is still to come.")
    alarm_id = f"{kind[0]}{uuid.uuid4().hex[:10]}"
    at = when.strftime("%Y-%m-%dT%H:%M:%S")
    try:
        scheduled = _scheduler({"op": "add", "xml": _toast_xml(kind, title, body),
                                "tag": alarm_id, "at": at})
    except Exception as e:
        return _app.fail(f"Windows would not schedule the {kind}: {e}")
    # Not "set" because nothing complained: set because Windows' own schedule,
    # read back, now holds it at that time.
    if not any(entry.get("tag") == alarm_id and str(entry.get("at", "")).startswith(at[:16])
               for entry in scheduled or []):
        return _app.fail(f"Windows took the {kind} but does not list it afterwards, so it "
                         f"would not ring. Nothing was set.")
    alarms = [a for a in _saved() if dt.datetime.fromisoformat(a["at"]) > now]
    alarms.append({"id": alarm_id, "kind": kind, "at": when.strftime("%Y-%m-%dT%H:%M:%S"),
                   "label": label})
    _save(alarms)
    return None


# ================================================================
# THE SKILLS
# ================================================================
def set_alarm(time: str, label: str = "") -> str:
    """Sets an alarm that rings at a time of day, with Snooze and Dismiss, even if Das is
    closed. Use for 'set an alarm for 4 pm tomorrow', 'wake me up at 7', 'alarm at 6:30'.
    time is what the user said ('4 pm tomorrow', 'tomorrow at 7:30 am', 'friday at 9',
    'in 20 minutes'); label is an optional name for it."""
    when, why = parse_when(time)
    if when is None:
        return _app.fail(f"{why}. Say it like '4 pm tomorrow' or '7:30 am'.")
    failed = _schedule("alarm", when, label or "Alarm", f"{describe(when)}", label)
    if failed is not None:
        return failed
    other = " Say 'pm' or 'am' if you meant the other one." if ambiguous(time) else ""
    return _app.ok(f"Alarm set for {describe(when)}"
                   + (f" ('{label}')" if label else "") + " -- confirmed in Windows' schedule. "
                   "It rings as a notification with Snooze and Dismiss, even if Das is closed. "
                   "It is not in the Clock app's list (that app cannot be set by programs); "
                   "ask 'what alarms do I have' to see it." + other,
                   data={"at": when.isoformat()})


def set_reminder(time: str, message: str) -> str:
    """Sets a reminder: at the time, a notification shows the message and stays until
    dismissed. Use for 'remind me to call mom at 5 pm', 'remind me tomorrow at 9 about
    the meeting'. time is when ('5 pm', 'tomorrow at 9', 'in 2 hours'); message is what
    to be reminded of."""
    when, why = parse_when(time)
    if when is None:
        return _app.fail(f"{why}. Say it like '5 pm' or 'tomorrow at 9 am'.")
    message = str(message or "").strip() or "Reminder"
    failed = _schedule("reminder", when, "Reminder", message, message)
    if failed is not None:
        return failed
    other = " Say 'pm' or 'am' if you meant the other one." if ambiguous(time) else ""
    return _app.ok(f"Reminder set for {describe(when)}: {message}.{other}",
                   data={"at": when.isoformat()})


def set_timer(duration: str, label: str = "") -> str:
    """Starts a countdown timer that rings when it ends, even if Das is closed. Use for
    'set a timer for 10 minutes', 'timer 25 minutes', 'an hour and a half timer'.
    duration is how long ('10 minutes', '1h 30m', 'half an hour')."""
    seconds = parse_duration(duration)
    if not seconds:
        return _app.fail(f"I could not tell how long '{duration}' is. Say it like "
                         f"'10 minutes' or '1 hour 30 minutes'.")
    when = dt.datetime.now() + dt.timedelta(seconds=seconds)
    failed = _schedule("timer", when, label or "Timer", f"{_in_words(seconds)} are up.",
                       label or f"{_in_words(seconds)} timer")
    if failed is not None:
        return failed
    return _app.ok(f"Timer set for {_in_words(seconds)} -- it rings at "
                   f"{when.strftime('%I:%M %p').lstrip('0')}.", data={"at": when.isoformat()})


def list_alarms() -> str:
    """Lists the alarms, reminders and timers still to ring. Use for 'what alarms do I
    have', 'did you set my alarm', 'show my reminders'."""
    alarms = _current()
    if not alarms:
        return _app.ok("No alarms, reminders or timers are set.", data={"alarms": []})
    lines = []
    for number, alarm in enumerate(alarms, start=1):
        when = dt.datetime.fromisoformat(alarm["at"])
        label = f" -- {alarm['label']}" if alarm.get("label") else ""
        lines.append(f"{number}. {alarm['kind'].title()} at {describe(when)}{label}")
    return _app.ok("\n".join(lines), data={"alarms": alarms})


def cancel_alarm(which: str = "") -> str:
    """Cancels alarms, reminders or timers. which is what the user said about it: a time
    ('the 4 pm one'), its label, its number from list_alarms, or 'all'. Leave it empty
    when only one is set."""
    alarms = _current()
    if not alarms:
        return _app.ok("There was nothing to cancel -- no alarms are set.")
    said = _normalise(which)
    if said in ("", "it", "that", "the alarm", "my alarm", "the timer", "my timer") \
            and len(alarms) > 1:
        return _app.fail("Several are set -- say which: " + "; ".join(
            f"{a['kind']} at {describe(dt.datetime.fromisoformat(a['at']))}" for a in alarms))
    if said in ("all", "all of them", "everything", "all alarms", "all my alarms") \
            or (said in ("", "it", "that", "the alarm", "my alarm", "the timer", "my timer")
                and len(alarms) == 1):
        chosen = alarms
    elif any(a["id"] == str(which).strip() for a in alarms):
        chosen = [a for a in alarms if a["id"] == str(which).strip()]   # the window's cancel button
    elif said.isdigit() and 0 < int(said) <= len(alarms):
        chosen = [alarms[int(said) - 1]]
    else:
        chosen = []
        when, _why = parse_when(which)
        for alarm in alarms:
            at = dt.datetime.fromisoformat(alarm["at"])
            if (alarm.get("label") and said in alarm["label"].lower()) \
                    or alarm["kind"] in said.split() and len(alarms) == 1 \
                    or (when is not None and at.hour == when.hour and at.minute == when.minute):
                chosen.append(alarm)
    if not chosen:
        return _app.fail(f"None of the alarms matches '{which}'. Set now: " + "; ".join(
            f"{a['kind']} at {describe(dt.datetime.fromisoformat(a['at']))}" for a in alarms))
    try:
        _scheduler({"op": "remove", "tags": [a["id"] for a in chosen]})
    except Exception as e:
        return _app.fail(f"Windows would not cancel it: {e}")
    gone = {a["id"] for a in chosen}
    _save([a for a in _saved() if a["id"] not in gone])
    return _app.ok("Cancelled " + "; ".join(
        f"the {a['kind']} at {describe(dt.datetime.fromisoformat(a['at']))}" for a in chosen)
        + ".")


# ================================================================
def register(app):
    global _app
    _app = app
    for func in (set_alarm, set_reminder, set_timer, cancel_alarm):
        app.add_function(func, verify_with="list_alarms")
    app.add_function(list_alarms, read_only=True)

    # The sentences people say most, answered with no model at all.
    app.add_fastpath_rule(
        r"^(?:please\s+)?(?:set|make|create|add|put)\s+(?:me\s+)?(?:an?\s+|my\s+)?alarm\s+"
        r"(?:for|at|on)\s+(?P<time>.+)$", "set_alarm", {"time": "time"})
    app.add_fastpath_rule(r"^wake\s+me(?:\s+up)?\s+(?P<time>(?:at|in|tomorrow)\b.+)$",
                          "set_alarm", {"time": "time"})
    app.add_fastpath_rule(
        r"^(?:please\s+)?(?:set|start|put)\s+(?:an?\s+)?timer\s+(?:for\s+)?(?P<d>.+)$",
        "set_timer", {"duration": "d"})
    app.add_fastpath_rule(r"^(?:set|start)\s+(?:an?\s+)?(?P<d>.+?)\s+timer$",
                          "set_timer", {"duration": "d"})
    app.add_fastpath_rule(
        r"^remind\s+me\s+(?:to\s+)?(?P<msg>.+?)\s+(?P<time>(?:at|in|on|tomorrow|tonight|today)\b.+)$",
        "set_reminder", {"time": "time", "message": "msg"})
    app.add_fastpath_rule(
        r"^(?:what|which|show|list|any)\b.*\b(?:alarms?|timers?|reminders?)\b.*$",
        "list_alarms")
    app.add_fastpath_rule(r"^(?:cancel|delete|remove|turn\s+off|stop)\s+(?:all\s+)?(?:my\s+|the\s+)?"
                          r"(?:alarms?|timers?|reminders?)$", "cancel_alarm")

    app.add_playbook(
        "Alarms, reminders and timers",
        ["alarm", "wake", "remind", "reminder", "timer", "countdown"],
        "1. For an alarm call set_alarm with the time exactly as the user said it "
        "('4 pm tomorrow'). For 'remind me to X at Y' call set_reminder. For a countdown "
        "call set_timer.\n"
        "2. Never open the Clock app to set an alarm: these skills set it directly and "
        "Windows rings it even when Das is closed.\n"
        "3. One request can need two: 'an alarm and a reminder for 4 pm' is set_alarm and "
        "set_reminder with the same time.")
