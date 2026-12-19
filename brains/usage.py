"""
================================================================
BRAINS / USAGE - what each model has cost you today
================================================================
If a cloud model is on a free tier or a small budget, the useful number is not
the price list -- it is how many tokens this assistant actually spent, per
model, per day. Every call reports its usage here; the Models page shows it.

Saved lazily and at most every few seconds: losing the last second of counts in
a crash is fine, and a disk write per model call is not.
"""
import os
import json
import time
import threading

import prefs

USAGE_FILE = os.path.join(prefs.CONFIG_DIR, "usage.json")
KEEP_DAYS = 31

_lock = threading.Lock()
_data = None
_dirty = False
_last_save = 0.0


def _load():
    global _data
    if _data is None:
        try:
            with open(USAGE_FILE, "r", encoding="utf-8") as handle:
                _data = json.load(handle)
        except Exception:
            _data = {}
    return _data


def _today():
    return time.strftime("%Y-%m-%d")


def record(provider, model, usage, role=""):
    global _dirty
    if not usage:
        return
    with _lock:
        data = _load()
        day = data.setdefault(_today(), {})
        entry = day.setdefault(f"{provider}/{model}", {"calls": 0, "input": 0, "output": 0,
                                                       "roles": {}})
        entry["calls"] += 1
        entry["input"] += int(usage.get("input") or 0)
        entry["output"] += int(usage.get("output") or 0)
        if role:
            entry["roles"][role] = entry["roles"].get(role, 0) + 1
        _dirty = True
    _maybe_save()


def _maybe_save(force=False):
    global _dirty, _last_save
    with _lock:
        if not _dirty or (not force and time.time() - _last_save < 5):
            return
        data = _load()
        for day in sorted(data)[:-KEEP_DAYS]:
            data.pop(day, None)
        try:
            os.makedirs(os.path.dirname(USAGE_FILE), exist_ok=True)
            temporary = USAGE_FILE + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=1)
            os.replace(temporary, USAGE_FILE)
            _dirty = False
            _last_save = time.time()
        except Exception as e:
            print(f"[Usage] could not save: {e}")


def flush():
    _maybe_save(force=True)


def today():
    """{"provider/model": {"calls", "input", "output", "roles"}} for today."""
    with _lock:
        return json.loads(json.dumps(_load().get(_today(), {})))


def summary(days: int = 7):
    """Totals per provider/model over the last few days."""
    with _lock:
        data = _load()
        totals = {}
        for day in sorted(data)[-days:]:
            for key, entry in data[day].items():
                total = totals.setdefault(key, {"calls": 0, "input": 0, "output": 0})
                for field in ("calls", "input", "output"):
                    total[field] += int(entry.get(field) or 0)
        return totals
