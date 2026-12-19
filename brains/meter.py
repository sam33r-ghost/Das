"""
================================================================
BRAINS / METER - every model call one request makes, counted and capped
================================================================
One request can reach the models many times: the brain, the planner for each
step, the auditor after it, the navigator on every page. Each is cheap alone;
together they are what made "hello" slow and one request empty a free
Gemini quota, and nothing counted them per request.

agent.run_turn opens a meter for the request. brains._call -- the one door
every model call goes through -- asks it before each call and tells it after:

    calls     role, provider, model, tokens in and out, seconds, for each call
    totals    the same, summed, for the turn log and the reply's footer

and it stops the request, with a ProviderError of kind "budget", when the next
call would go over a limit (limits(), Settings > Tasks):

    calls     how many times one request may ask a model
    tokens    tokens sent and received, all calls together
    seconds   how long the request may keep asking

A cloud model gets tighter limits than a local one: its calls and tokens come
out of a quota (a free Gemini key allows a few hundred requests a day), while a
local call costs only time. A stopped request says what it got done and why
it stopped; it never silently runs on.

The meter follows the request across threads: a call made from a worker
thread (the browser's) finds the request's meter even though Python's context
does not travel there by itself.
"""
import contextvars
import threading
import time

import controls
import prefs

from brains.base import ProviderError

_current = contextvars.ContextVar("das_meter", default=None)
_active = None                      # the request in progress, for other threads
_lock = threading.Lock()


# (setting, default for a local model, default for a cloud one); 0 = no limit.
LIMITS = {
    "calls": ("budget.max_model_calls", "LOCAL_MAX_MODEL_CALLS", 40,
              "CLOUD_MAX_MODEL_CALLS", 20),
    "tokens": ("budget.max_tokens", "LOCAL_MAX_TOKENS", 0,
               "CLOUD_MAX_TOKENS", 80_000),
    "seconds": ("budget.max_seconds", "LOCAL_MAX_SECONDS", 240,
                "CLOUD_MAX_SECONDS", 240),
}


def limits(cloud=None) -> dict:
    """{calls, tokens, seconds} one request may spend, for a local or cloud setup."""
    if cloud is None:
        cloud = uses_cloud()
    out = {}
    for name, (setting, local_key, local_default, cloud_key, cloud_default) in LIMITS.items():
        key = setting + (".cloud" if cloud else ".local")
        value = prefs.get(key, None)
        if value is None:
            value = getattr(controls, cloud_key, cloud_default) if cloud \
                else getattr(controls, local_key, local_default)
        out[name] = max(0, int(value or 0))
    return out


def uses_cloud() -> bool:
    """True when the brain or the planner is a cloud model -- the ones called most."""
    try:
        import brains
        for role in ("brain", "planner"):
            if brains.provider(brains.resolve(role)["provider"]).kind == "cloud":
                return True
    except Exception:
        pass
    return False


class Meter:
    def __init__(self, max_calls=None, max_tokens=None, parent=None, max_seconds=None):
        self.max_calls = int(max_calls or 0)        # 0 = no limit
        self.max_tokens = int(max_tokens or 0)
        self.max_seconds = float(max_seconds or 0)
        self.parent = parent                        # a meter around this one (the testbench's)
        self.began = time.time()
        self.calls = []
        self.stopped = ""                           # why the budget stopped the request

    # ---- totals ----------------------------------------------------------------
    @property
    def tokens_in(self):
        return sum(c["input"] for c in self.calls)

    @property
    def tokens_out(self):
        return sum(c["output"] for c in self.calls)

    @property
    def seconds(self):
        return round(sum(c["seconds"] for c in self.calls), 2)

    def by_role(self):
        roles = {}
        for call in self.calls:
            entry = roles.setdefault(call["role"], {"calls": 0, "input": 0, "output": 0,
                                                    "seconds": 0.0})
            entry["calls"] += 1
            entry["input"] += call["input"]
            entry["output"] += call["output"]
            entry["seconds"] = round(entry["seconds"] + call["seconds"], 2)
        return roles

    def summary(self):
        return {"calls": len(self.calls), "input": self.tokens_in, "output": self.tokens_out,
                "seconds": self.seconds, "by_role": self.by_role(),
                "by_model": self.by_model(), "stopped": self.stopped}

    def by_model(self):
        """{model: calls} -- which models really answered, backups included."""
        models = {}
        for call in self.calls:
            models[call["model"]] = models.get(call["model"], 0) + 1
        return models

    def allow_more_time(self, seconds):
        """
        Gives this request, and the ones it is part of, more seconds.

        For work the user asked for by name that is slow by nature -- having the
        builder write a skill on a local model takes minutes -- not for loops.
        """
        self.allow_more(seconds=seconds)

    def allow_more(self, calls=0, seconds=0):
        """
        Raises this request's limits (and those of the requests around it).

        A request of eight jobs in a row needs more calls and time than one of
        a single job -- the limits are for one job's worth of work, and a long
        chain is several requests in one sentence. Never for retries or loops.
        """
        meter = self
        while meter is not None:
            if meter.max_seconds and seconds:
                meter.max_seconds += float(seconds)
            if meter.max_calls and calls:
                meter.max_calls += int(calls)
            meter = meter.parent

    # ---- the door ------------------------------------------------------------------
    def check(self, role):
        """Raises before a call that would go over a limit."""
        why = ""
        if self.max_calls and len(self.calls) >= self.max_calls:
            why = (f"this request has already asked a model {len(self.calls)} times, the most "
                   f"one request may (Settings > Tasks)")
        elif self.max_tokens and self.tokens_in + self.tokens_out >= self.max_tokens:
            why = (f"this request has already used {self.tokens_in + self.tokens_out:,} tokens, "
                   f"the most one request may (Settings > Tasks)")
        elif self.max_seconds and time.time() - self.began >= self.max_seconds:
            why = (f"this request has been working for {time.time() - self.began:.0f} seconds, "
                   f"the longest one request may (Settings > Tasks)")
        if why:
            self.stopped = why
            raise ProviderError(f"I stopped: {why}.", kind="budget")
        if self.parent is not None:
            self.parent.check(role)

    def add(self, role, provider, model, usage, seconds):
        usage = usage or {}
        self.calls.append({"role": role, "provider": provider, "model": model,
                           "input": int(usage.get("input") or 0),
                           "output": int(usage.get("output") or 0),
                           "seconds": round(seconds, 2)})
        if self.parent is not None:
            self.parent.add(role, provider, model, usage, seconds)


def start(max_calls=None, max_tokens=None, max_seconds=None):
    """Opens a meter for this request. Returns (meter, token for finish)."""
    global _active
    meter = Meter(max_calls, max_tokens, parent=current(), max_seconds=max_seconds)
    token = _current.set(meter)
    with _lock:
        _active = meter
    return meter, token


def finish(token):
    global _active
    meter = _current.get()
    _current.reset(token)
    with _lock:
        if _active is meter:
            _active = meter.parent


def current():
    """The meter of the request this call belongs to, or None outside a request."""
    meter = _current.get()
    if meter is not None:
        return meter
    with _lock:
        return _active


class timed:
    """with meter.timed(role) as stop: ... -- for the door in brains._call."""

    def __init__(self, role):
        self.role = role
        self.meter = current()
        self.began = 0.0

    def __enter__(self):
        if self.meter is not None:
            self.meter.check(self.role)
        self.began = time.time()
        return self

    def done(self, provider, model, usage):
        if self.meter is not None:
            self.meter.add(self.role, provider, model, usage, time.time() - self.began)

    def __exit__(self, *_exc):
        return False
