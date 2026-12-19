"""
================================================================
DAS - the entry point
================================================================
Run this file. It opens the window (ui/app.py); everything the window does
lives in modules of its own:

    agent.py       one turn of conversation, with whichever brain is chosen
    brains/        every language model, behind one door, per role
    tasks.py       multi-step jobs: plan, choose, run, audit, recover
    registry.py    what the assistant can do, and what it may run
    toolsmith.py   turning work into permanent skills
    community/     plugins other people made
    speech/        hearing and speaking, on any hardware
    ui/            the window

This file used to be all of it -- the chat loop, the speech threads and the
window in fifteen hundred lines, wired to one local model. The names other
code imported from it still resolve (see __getattr__ at the bottom), so
nothing that did `from assistant import call_tool` breaks.
"""
# FIRST, above everything, and it has to stay there. runtime sets
# KMP_DUPLICATE_LIB_OK before any native library loads; the Intel OpenMP
# runtime reads it once when its DLL initialises, and by the time numpy or
# torch is imported it is already too late. Without it, loading speech
# recognition alongside the voice aborts the process with OMP: Error #15 --
# no traceback, nothing to catch, the app simply disappears.
import runtime            # noqa: F401  (imported for its import-time effect)

import os
import sys

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CLEAN_EXIT = "[Das] closed cleanly"


def _log_when_windowless():
    """
    Das.exe starts Das with pythonw, which has no console: sys.stdout and
    sys.stderr are None, and a library that writes to them (a download bar, a
    warning) crashes. Both go to config/das.log instead -- the last run's log is
    kept as das.previous.log -- along with the trace of a native crash, which
    otherwise leaves nothing behind at all.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    folder = os.path.join(PROJECT_DIR, "config")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "das.log")
    try:
        os.replace(path, os.path.join(folder, "das.previous.log"))
    except OSError:
        pass
    # Did the last session end cleanly? It says so as its last line when it does.
    ended_badly = False
    try:
        with open(os.path.join(folder, "das.previous.log"), encoding="utf-8", errors="replace") as f:
            ended_badly = CLEAN_EXIT not in f.read()[-400:]
    except OSError:
        pass
    stream = open(path, "w", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stdout or stream
    sys.stderr = sys.stderr or stream
    # Native crash traces go to a file of their own. On Windows the handler also
    # reports exceptions that are raised and then handled -- COM errors such as
    # 0x80010108 "object disconnected" and 0x8001010D, which UI Automation and
    # Qt's accessibility raise and recover from all the time -- so its file is
    # full of dumps from sessions that never crashed. Only a session that ended
    # without its clean-exit line crashed; the next start says so in das.log.
    crash = os.path.join(folder, "crash.log")
    try:
        os.replace(crash, os.path.join(folder, "crash.previous.log"))
    except OSError:
        pass
    import faulthandler
    faulthandler.enable(open(crash, "w", encoding="utf-8", errors="replace", buffering=1))
    if ended_badly:
        print("[Das] the last session did not end cleanly (a crash, or it was ended from "
              "outside); its last native trace, if any, is at the end of "
              "config/crash.previous.log")
    import atexit
    atexit.register(lambda: print(CLEAN_EXIT, flush=True))


def _instance_name():
    return "Das.Assistant." + (os.environ.get("USERNAME") or "user")


def _tell_running_das():
    """True if Das is already running -- it has been asked to come forward."""
    from PyQt6.QtNetwork import QLocalSocket
    socket = QLocalSocket()
    socket.connectToServer(_instance_name())
    if not socket.waitForConnected(400):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(400)
    socket.disconnectFromServer()
    return True


def _listen_for_second_starts(window):
    """Starting Das again (Das.exe, twice) brings this window forward instead of
    opening a second Das with a second island and a second talk key."""
    from PyQt6.QtNetwork import QLocalServer
    server = QLocalServer(window)
    QLocalServer.removeServer(_instance_name())          # left behind by a crash
    if not server.listen(_instance_name()):
        print(f"[Das] could not watch for a second start: {server.errorString()}")
        return

    def arrived():
        # Any connection is a second start: there is nothing else to say.
        while server.hasPendingConnections():
            connection = server.nextPendingConnection()
            connection.disconnected.connect(connection.deleteLater)
            window.bring_forward()

    server.newConnection.connect(arrived)


def _set_app_id():
    """Groups the window under Das's own taskbar icon instead of Python's."""
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Das.Assistant")
    except Exception:
        pass


def main():
    _set_app_id()
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtWidgets import QApplication, QSplashScreen

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Das Assistant")
    app.setOrganizationName("Das")
    if _tell_running_das():
        return
    # Only now: a second start must not touch the running Das's log.
    _log_when_windowless()

    import prefs
    from ui import theme, icons
    theme.apply(app, prefs.get("ui.theme", "system"))
    app.setWindowIcon(icons.app_icon())

    # Loading every plugin takes a few seconds on a cold start. Something on
    # screen during that is the difference between "starting" and "broken".
    splash = QSplashScreen(icons.app_icon().pixmap(160, 160))
    splash.showMessage("Starting Das…", Qt.AlignmentFlag.AlignBottom
                       | Qt.AlignmentFlag.AlignHCenter, theme.qcolor("text"))
    splash.show()
    app.processEvents()

    import registry  # noqa: F401  (loads and approves-or-holds every plugin)
    from ui.app import MainWindow
    window = MainWindow()
    _listen_for_second_starts(window)
    window.show()
    splash.finish(window)
    sys.exit(app.exec())


# ================================================================
# THE OLD NAMES
# ================================================================
_MOVED = {
    "call_tool": "agent", "parse_tool_arguments": "agent", "extract_tool_calls": "agent",
    "strip_tool_noise": "agent", "strip_thinking": "agent", "trim_history": "agent",
    "clip_tool_result": "agent", "looks_like_refusal": "agent",
    "looks_like_failed_tool_call": "agent", "extract_python_block": "agent",
    "wants_code_only": "agent",
    "clean_text_for_speech": "speech.textprep", "clean_text_for_ui": "ui.text",
}


def __getattr__(name):
    if name == "AVAILABLE_FUNCTIONS":
        import registry
        return registry.FUNCTIONS
    if name in _MOVED:
        import importlib
        return getattr(importlib.import_module(_MOVED[name]), name)
    raise AttributeError(f"module 'assistant' has no attribute {name!r}")


if __name__ == "__main__":
    main()
