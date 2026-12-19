"""
================================================================
UI / SESSION - the conversation, the voice and the ears
================================================================
Everything that takes time runs on its own QThread and reports back through
signals, so the window never waits for a model:

    AgentWorker     one turn of the conversation (agent.run_turn)
    SpeakWorker     reading a reply aloud with the chosen voice engine
    ListenWorker    recording while a key or the mic button is held, then
                    transcribing with the chosen speech engine
    HotkeyWatcher   the global push-to-talk key

Session ties them together: it owns the history, cancels a turn that a new
message supersedes, stops speaking the moment you start talking, and keeps a
superseded thread referenced until it has finished on its own. Killing a
thread mid-request leaves the socket and interpreter state undefined; letting
Python collect a QThread that is still running aborts the process.
"""
import threading

from PyQt6.QtCore import QObject, QThread, pyqtSignal

import prefs


class _Bridge:
    """agent.Events, turned into Qt signals on the worker."""

    def __init__(self, worker):
        self.worker = worker

    def status(self, text):
        self.worker.status.emit(str(text))

    def tool_started(self, call_id, name, args):
        self.worker.tool_started.emit(str(call_id), str(name), dict(args or {}))

    def tool_finished(self, call_id, name, result, seconds, ok, trace=None):
        self.worker.tool_finished.emit(str(call_id), str(name), str(result), float(seconds),
                                       ok, trace)

    def capability_missing(self, goal, name):
        self.worker.capability_missing.emit(str(goal), str(name))

    def task_event(self, kind, payload):
        self.worker.task_event.emit(str(kind), dict(payload or {}))

    def cancelled(self):
        return self.worker.is_cancelled()


class AgentWorker(QThread):
    status = pyqtSignal(str)
    tool_started = pyqtSignal(str, str, dict)
    tool_finished = pyqtSignal(str, str, str, float, object, object)
    task_event = pyqtSignal(str, dict)
    capability_missing = pyqtSignal(str, str)
    turn_done = pyqtSignal(object)

    def __init__(self, prompt, history, system, look_at_screen=False):
        super().__init__()
        self.prompt = prompt
        self.history = [dict(m) for m in history]
        self.system = system
        self.look_at_screen = look_at_screen
        self._cancelled = threading.Event()

    def cancel(self):
        self._cancelled.set()

    def is_cancelled(self):
        return self._cancelled.is_set()

    def run(self):
        import agent
        import models
        from agent import Events

        class Bridge(_Bridge, Events):
            pass

        with models.busy():
            try:
                result = agent.run_turn(self.prompt, self.history, self.system,
                                        look_at_screen=self.look_at_screen,
                                        events=Bridge(self))
            except Exception as e:
                import traceback
                traceback.print_exc()
                result = agent.TurnResult(f"Something went wrong: {e}", self.history,
                                          error="crash")
        if not self._cancelled.is_set():
            self.turn_done.emit(result)


class SpeakWorker(QThread):
    def __init__(self, text):
        super().__init__()
        self.text = text
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def run(self):
        import models
        from speech import tts
        from speech.textprep import clean_text_for_speech
        with models.busy():
            try:
                tts.speak(clean_text_for_speech(self.text), self.stop_event)
            except Exception as e:
                print(f"[Voice] {e}")


class ListenWorker(QThread):
    """Records while keep_listening is set, then transcribes."""

    heard = pyqtSignal(str)
    failed = pyqtSignal(str)
    level = pyqtSignal(float)

    def __init__(self, max_seconds=60):
        super().__init__()
        self.keep_listening = threading.Event()
        self.keep_listening.set()
        self.max_seconds = max_seconds

    def release(self):
        self.keep_listening.clear()

    def run(self):
        import models
        from speech import stt
        from speech.audio import Microphone
        try:
            audio = Microphone().record(self.keep_listening.is_set,
                                        max_seconds=self.max_seconds,
                                        level=self.level.emit)
            if len(audio) < 16000 * 0.3:
                self.failed.emit("Hold the key while you speak.")
                return
            with models.busy():
                text = stt.transcribe(audio)
            if text:
                self.heard.emit(text)
            else:
                self.failed.emit("I could not make out any words.")
        except Exception as e:
            self.failed.emit(f"The microphone failed: {e}")


class HotkeyWatcher(QThread):
    """Watches the global push-to-talk key. Emits pressed/released."""

    pressed = pyqtSignal()
    released = pyqtSignal()
    unavailable = pyqtSignal(str)

    def __init__(self, hotkey):
        super().__init__()
        self.hotkey = (hotkey or "ctrl+b").lower().strip()
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        try:
            import keyboard
        except ImportError:
            self.unavailable.emit("Push-to-talk needs the 'keyboard' package.")
            return
        down = False
        while self._running:
            try:
                now = keyboard.is_pressed(self.hotkey)
            except Exception:
                now = False
            if now and not down:
                down = True
                self.pressed.emit()
            elif down and not now:
                down = False
                self.released.emit()
            self.msleep(25)


class Session(QObject):
    """One conversation: who said what, and the threads doing the work."""

    reply = pyqtSignal(object)           # agent.TurnResult
    status = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)
    speaking_changed = pyqtSignal(bool)
    listening_changed = pyqtSignal(bool)
    heard = pyqtSignal(str)
    hearing_failed = pyqtSignal(str)
    mic_level = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.history = []
        self.worker = None
        self.speaker = None
        self.listener = None
        self._retired = []

    # ---- the system prompt ------------------------------------------------
    def system_prompt(self):
        import agent
        return agent.system_prompt(*agent.default_names())

    # ---- threads -----------------------------------------------------------
    def _retire(self, thread):
        if thread is None or not thread.isRunning():
            return
        self._retired.append(thread)
        thread.finished.connect(lambda t=thread: self._forget(t))

    def _forget(self, thread):
        if thread in self._retired:
            self._retired.remove(thread)

    @property
    def busy(self):
        return self.worker is not None and self.worker.isRunning()

    # ---- talking -------------------------------------------------------------
    def send(self, text, look_at_screen=False):
        import models
        self.stop_speaking()
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self._retire(self.worker)
        models.preload_for_prompt()
        worker = AgentWorker(text, self.history, self.system_prompt(), look_at_screen)
        worker.turn_done.connect(self._turn_done)
        self.worker = worker
        self.busy_changed.emit(True)
        worker.start()
        return worker

    def cancel(self):
        import stopper
        if self.worker is not None and self.worker.isRunning() or stopper.busy():
            # Whatever is acting -- a skill, a replay it started, a task --
            # stops at its next step, not when the model is next asked.
            stopper.request("you pressed Stop")
        if self.worker is not None and self.worker.isRunning():
            self.worker.cancel()
            self._retire(self.worker)
            self.worker = None
            self.busy_changed.emit(False)
            self.status.emit("Stopped.")

    def _turn_done(self, result):
        if self.sender() is not self.worker:
            return                      # a superseded turn finishing late
        import models
        self.history = list(result.history or self.history)
        self.worker = None
        self.busy_changed.emit(False)
        models.touch()
        self.reply.emit(result)
        if result.reply and prefs.get("speech.tts.enabled", True) and not result.error:
            self.speak(result.reply)

    def new_conversation(self):
        self.cancel()
        self.stop_speaking()
        self.history = []

    # ---- speaking ------------------------------------------------------------
    def speak(self, text):
        self.stop_speaking()
        speaker = SpeakWorker(text)
        speaker.finished.connect(lambda s=speaker: self._speech_ended(s))
        self.speaker = speaker
        self.speaking_changed.emit(True)
        speaker.start()

    def _speech_ended(self, speaker):
        if speaker is self.speaker:
            self.speaker = None
            self.speaking_changed.emit(False)

    def stop_speaking(self):
        if self.speaker is not None and self.speaker.isRunning():
            self.speaker.stop()
            self._retire(self.speaker)
        self.speaker = None
        self.speaking_changed.emit(False)

    # ---- listening -----------------------------------------------------------
    def start_listening(self):
        import models
        if self.listener is not None and self.listener.isRunning():
            return
        self.stop_speaking()                 # barge-in: talking over it stops it
        models.preload_for_listening()
        listener = ListenWorker()
        listener.heard.connect(self.heard.emit)
        listener.failed.connect(self.hearing_failed.emit)
        listener.level.connect(self.mic_level.emit)
        listener.finished.connect(lambda l=listener: self._listening_ended(l))
        self.listener = listener
        self.listening_changed.emit(True)
        listener.start()

    def stop_listening(self):
        if self.listener is not None:
            self.listener.release()

    def _listening_ended(self, listener):
        if listener is self.listener:
            self.listener = None
        self.listening_changed.emit(False)

    # ---- closing ---------------------------------------------------------------
    def shutdown(self):
        if self.worker is not None:
            self.worker.cancel()
        self.stop_speaking()
        self.stop_listening()
        for thread in [self.worker, self.speaker, self.listener] + list(self._retired):
            if thread is not None and thread.isRunning():
                thread.wait(2500)
