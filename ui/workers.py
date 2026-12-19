"""
================================================================
UI / WORKERS - anything slow happens off the window's thread
================================================================
A builder call can take a minute; a model download, ten. Doing either on the
UI thread freezes the window -- which is exactly what the old "Have Gemini
write it" button did. Everything slow goes through run() here instead: the
work happens on a QThread, and its result arrives back on the UI thread as a
signal.

Threads are kept referenced until they finish. A QThread that Python garbage-
collects while its OS thread is still running is a hard crash, not an error.
"""
import traceback

from PyQt6.QtCore import QThread, pyqtSignal

_alive = set()


class Task(QThread):
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(object)

    def __init__(self, work, pass_progress=False):
        super().__init__()
        self._work = work
        self._pass_progress = pass_progress
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def run(self):
        try:
            if self._pass_progress:
                result = self._work(self.progress.emit)
            else:
                result = self._work()
            self.done.emit(result)
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")


def run(work, on_done=None, on_failed=None, on_progress=None):
    """
    Runs work() on a background thread.

    If on_progress is given, work receives one argument -- a function to call
    with progress values -- and each call arrives at on_progress on the UI thread.
    """
    task = Task(work, pass_progress=on_progress is not None)
    if on_done:
        task.done.connect(on_done)
    if on_failed:
        task.failed.connect(on_failed)
    if on_progress:
        task.progress.connect(on_progress)
    _alive.add(task)
    task.finished.connect(lambda t=task: _alive.discard(t))
    task.start()
    return task


def wait_all(milliseconds=3000):
    for task in list(_alive):
        if task.isRunning():
            task.wait(milliseconds)
