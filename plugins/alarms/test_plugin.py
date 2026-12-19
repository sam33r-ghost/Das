"""
Tests for the alarms plugin. SAFE: nothing is scheduled with Windows here --
the scheduler is replaced with a stand-in -- so running the suite never sets a
real alarm on the user's PC.
"""
import datetime as dt

import plugin as subject

NOW = dt.datetime(2026, 12, 19, 2, 30)          # a Saturday, half past two at night


def _at(text):
    when, why = subject.parse_when(text, NOW)
    return when.strftime("%a %d %H:%M") if when else f"none: {why}"


def _times_people_say():
    expected = {
        "4 pm tommorow": "Sun 20 16:00", "4pm": "Sat 19 16:00", "16:00": "Sat 19 16:00",
        "4:30 pm tomorrow": "Sun 20 16:30", "in 20 minutes": "Sat 19 02:50",
        "in an hour and a half": "Sat 19 04:00", "friday at 9": "Fri 25 09:00",
        "tonight at 8": "Sat 19 20:00", "noon": "Sat 19 12:00", "midnight": "Sun 20 00:00",
        "tmrw 9:15": "Sun 20 09:15", "at 7 tomorrow morning": "Sun 20 07:00",
        "day after tomorrow 6 am": "Mon 21 06:00",
    }
    wrong = [f"{text!r} -> {_at(text)}, wanted {want}"
             for text, want in expected.items() if _at(text) != want]
    if wrong:
        return "fail", "; ".join(wrong[:3])
    return "pass", f"{len(expected)} phrasings read right"


def _nonsense_is_a_question_not_a_guess():
    for text in ("sometime", "25:00", "2 am today"):
        if not _at(text).startswith("none"):
            return "fail", f"{text!r} was read as {_at(text)}"
    return True


def _durations():
    cases = {"10 minutes": 600, "an hour and a half": 5400, "1h 30m": 5400,
             "half an hour": 1800, "two hours": 7200, "banana": None}
    wrong = {k: subject.parse_duration(k) for k, v in cases.items() if subject.parse_duration(k) != v}
    return ("fail", f"wrong: {wrong}") if wrong else True


def _setting_and_cancelling_without_windows():
    """The skills, with Windows' scheduler replaced, and the saved list restored."""
    scheduled = {}

    def fake(request):
        if request["op"] == "add":
            scheduled[request["tag"]] = request["at"]
        elif request["op"] == "remove":
            for tag in request["tags"]:
                scheduled.pop(tag, None)
        return [{"tag": t, "at": a} for t, a in scheduled.items()]

    real, saved = subject._scheduler, subject._app.config.get("alarms")
    subject._scheduler = fake
    subject._app.config._data["alarms"] = []
    try:
        set_result = subject.set_alarm("in 2 hours", "test")
        listed = str(subject.list_alarms())
        cancelled = subject.cancel_alarm("test")
        after = str(subject.list_alarms())
    finally:
        subject._scheduler = real
        if saved is None:
            subject._app.config._data.pop("alarms", None)
        else:
            subject._app.config._data["alarms"] = saved
        subject._app.config.save()
    if not set_result.ok or "test" not in listed or not cancelled.ok or "No alarms" not in after:
        return "fail", f"{set_result} | {listed} | {cancelled} | {after}"
    return True


def _not_set_unless_windows_lists_it():
    """A schedule that takes the alarm but does not hold it must not read as 'set'."""
    real, saved = subject._scheduler, subject._app.config.get("alarms")
    subject._scheduler = lambda request: []
    subject._app.config._data["alarms"] = []
    try:
        result = subject.set_alarm("in 2 hours")
    finally:
        subject._scheduler = real
        if saved is None:
            subject._app.config._data.pop("alarms", None)
        else:
            subject._app.config._data["alarms"] = saved
        subject._app.config.save()
    return True if not result.ok else ("fail", str(result))


CHECKS = [
    ("alarms: times as people say them", _times_people_say),
    ("alarms: an unclear time is a question, not a guess", _nonsense_is_a_question_not_a_guess),
    ("alarms: timer lengths", _durations),
    ("alarms: set, list and cancel (Windows stood in for)", _setting_and_cancelling_without_windows),
    ("alarms: not called set unless Windows lists it", _not_set_unless_windows_lists_it),
]
