"""
================================================================
STOPPER - one switch that stops whatever Das is doing
================================================================
A replay of a recording once kept clicking after its window was closed: the
step editor had no stop button, closing it stopped nothing, and every wait in
the replay was a plain sleep. Each runner had its own idea of "cancelled", and
most had none.

So there is one switch, and everything that acts checks it:

    agent.call_tool     every skill, at any depth, refuses to start once the
                        switch is thrown -- the one door all actions go through
    macros.run_flow     checks between steps; its waits wake up at once
    tasks.TaskEngine    stops planning
    agent's brain loop  stops asking the model

Throwing it: the Stop button (chat, island, step editor), closing the step
editor while it runs, or pressing Esc on the real keyboard while a replay or a
task is acting. Esc that the replay itself presses does not count -- Windows
marks simulated keys as injected, and only a person's key stops it.

The switch is reset when the next piece of work starts from the top (a new
message, a new run in the editor), never by work nested inside a stopped one.
"""
import threading
import time

_stop = threading.Event()
_reason = ""
_lock = threading.Lock()
_depth = 0                  # how many pieces of work are running, nested or not
_watching = 0               # how many of them want Esc to stop them
_listener = None


def request(reason="you pressed Stop"):
    """Throws the switch: nothing new starts until the next request begins."""
    global _reason
    with _lock:
        if not _stop.is_set():
            _reason = reason
            _stop.set()
    print(f"[Stop] {reason}")


def requested() -> bool:
    return _stop.is_set()


def reason() -> str:
    return _reason or "you stopped it"


def sleep(seconds) -> bool:
    """Sleeps, waking at once if stopped. True when it slept the whole time."""
    return not _stop.wait(max(0.0, float(seconds or 0)))


class work:
    """
    with stopper.work(): ...   around a request, a replay or a task.

    The outermost one starts with the switch reset; nested ones leave it as it
    is, so a stop thrown during a request also stops what that request started.
    esc=True: while this runs, Esc on the real keyboard stops it.
    """

    def __init__(self, esc=False):
        self.esc = esc

    def __enter__(self):
        global _depth, _watching, _reason
        with _lock:
            if _depth == 0:
                _stop.clear()
                _reason = ""
            _depth += 1
            if self.esc:
                _watching += 1
                start_watching = _watching == 1
            else:
                start_watching = False
        if start_watching:
            _watch_esc()
        return self

    def __exit__(self, *_exc):
        global _depth, _watching
        with _lock:
            _depth = max(0, _depth - 1)
            stop_watching = False
            if self.esc:
                _watching = max(0, _watching - 1)
                stop_watching = _watching == 0
        if stop_watching:
            _unwatch_esc()
        return False


def busy() -> bool:
    with _lock:
        return _depth > 0


# ---- Esc on the real keyboard ---------------------------------------------------
def _watch_esc():
    global _listener
    try:
        from pynput import keyboard
    except ImportError:
        return

    def on_press(key, injected=False):
        # Keys the replay sends are injected; only a person's Esc stops it.
        if key == keyboard.Key.esc and not injected:
            request("you pressed Esc")

    try:
        listener = keyboard.Listener(on_press=on_press)
        listener.daemon = True
        listener.start()
    except Exception as e:
        print(f"[Stop] could not watch for Esc: {e}")
        return
    with _lock:
        _listener = listener


def _unwatch_esc():
    global _listener
    with _lock:
        listener, _listener = _listener, None
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            pass


def wait_until_idle(timeout=5.0) -> bool:
    """For tests and shutdown: True once nothing is running."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not busy():
            return True
        time.sleep(0.02)
    return not busy()
