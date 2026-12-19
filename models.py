"""
================================================================
MODELS - lazy loading and idle unloading of the local AI stack
================================================================
The assistant used to load Whisper and Kokoro at import time and hold both in
VRAM forever, while Ollama kept the 7B model resident on top. Sitting idle it
occupied several gigabytes of GPU memory doing nothing.

Now nothing is loaded until it is needed, and everything is released again
after IDLE_UNLOAD_SECONDS of no interaction. The only thing left running while
idle is the push-to-talk listener, which is a keyboard poll and costs nothing.

The trick that stops this from feeling slow is that reloads never happen at
the moment you are waiting on them. They are started early, against work that
is already going to take time:

    you press the talk key   -> Whisper starts loading while you speak
    you submit a prompt      -> Kokoro and Ollama load while the model thinks

By the time each model is actually called, it is usually already resident. A
reload that does happen in the open is a second or two, not a cold start.
"""
import runtime            # noqa: F401  (must precede any native import)

import gc
import os
import time
import threading

import controls


def _log(message: str):
    print(f"[Models] {message}")


def _empty_cuda_cache():
    """Hands VRAM back to the driver. Without this the memory stays reserved."""
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


class LazyModel:
    """
    One model, loaded on first use and safe to unload at any time.

    Loading is guarded so that two threads asking at once produce one load,
    and the second waits for the first rather than starting a duplicate --
    which on a GPU means two copies of the weights and an out-of-memory error.
    """

    def __init__(self, name, loader, enabled_getter):
        self.name = name
        self._loader = loader
        self._enabled_getter = enabled_getter
        self._instance = None
        self._lock = threading.RLock()
        self._loading = threading.Event()
        self._loading.set()  # not loading

    @property
    def loaded(self) -> bool:
        return self._instance is not None

    def get(self):
        """Returns the model, loading it if necessary. Blocks until ready."""
        if self._instance is not None:
            return self._instance
        self._loading.wait(120)
        with self._lock:
            if self._instance is None:
                self._loading.clear()
                try:
                    started = time.time()
                    _log(f"loading {self.name}...")
                    self._instance = self._loader()
                    _log(f"{self.name} ready in {time.time() - started:.1f}s")
                finally:
                    self._loading.set()
            return self._instance

    def preload_async(self):
        """Starts loading in the background and returns immediately."""
        if self._instance is not None or not self._loading.is_set():
            return
        threading.Thread(target=self._safe_load, daemon=True,
                         name=f"preload-{self.name}").start()

    def _safe_load(self):
        try:
            self.get()
        except Exception as e:
            _log(f"{self.name} failed to load: {e}")

    def unload(self, force: bool = False) -> bool:
        """Releases the model. force ignores the idle-unload switches -- used when a
        setting changed and the next load has to pick it up."""
        if not force and not self._enabled_getter():
            return False
        with self._lock:
            if self._instance is None:
                return False
            self._instance = None
        gc.collect()
        _empty_cuda_cache()
        _log(f"released {self.name}")
        return True


# ================================================================
# LOADERS
# ================================================================
# Whisper and Kokoro must never initialise at the same instant.
#
# They bring different OpenMP runtimes -- ctranslate2 brings LLVM's, torch
# brings Intel's -- and preload_everything used to start both on their own
# threads simultaneously. Even with KMP_DUPLICATE_LIB_OK set, two runtimes
# racing to initialise inside one process is not something to rely on. This
# lock costs nothing: loading is seconds of disk and CPU that were never going
# to overlap usefully anyway.
_native_init_lock = threading.RLock()


def _load_whisper():
    with _native_init_lock:
        return _load_whisper_locked()


def _whisper_settings():
    """(size, device, compute type) from the Models page, resolving 'auto'."""
    import prefs
    size = prefs.get("speech.stt.whisper_model") or controls.WHISPER_MODEL_SIZE
    device = str(prefs.get("speech.stt.device") or "auto").lower()
    if device == "auto":
        try:
            import ctranslate2
            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    if device == "cuda":
        compute = controls.WHISPER_COMPUTE_TYPE if controls.WHISPER_DEVICE == "cuda" else "float16"
    else:
        compute = "int8"
    return size, device, compute


# Why Whisper is running on the CPU although the GPU was asked for, or "".
# Remembered for the session, so it is found out once rather than per load.
whisper_gpu_problem = ""


def is_gpu_library_error(error) -> bool:
    """True for the errors a GPU without its CUDA libraries produces."""
    text = str(error).lower()
    return any(word in text for word in ("cublas", "cudnn", "cudart", "cuda", ".dll"))


def whisper_gpu_failed(error):
    """Records that the GPU cannot run Whisper here; the next load uses the CPU."""
    global whisper_gpu_problem
    whisper_gpu_problem = _gpu_reason(error)
    _log(f"Whisper cannot use the GPU ({error}); switching to the CPU.")
    whisper.unload(force=True)


def _gpu_reason(error) -> str:
    text = str(error)
    if "cublas" in text.lower() or "cudnn" in text.lower():
        return ("the NVIDIA libraries it needs for the GPU (cuBLAS and cuDNN) are not "
                "installed")
    return f"the GPU could not run it ({text[:120]})"


def _whisper_runs(model, size):
    """
    Transcribes a second of silence, which fails if the GPU cannot really run it.

    Building a CUDA model succeeds without the CUDA libraries: CTranslate2 loads
    cuBLAS and cuDNN on the first real encode. So a missing DLL used to surface
    only when you spoke, as "the microphone failed", on every attempt.
    """
    import numpy as np
    segments, _info = model.transcribe(np.zeros(16000, dtype=np.float32), beam_size=1,
                                       vad_filter=False, without_timestamps=True,
                                       language="en" if str(size).endswith(".en") else None)
    for _segment in segments:          # the encode happens as segments are read
        pass


def expose_nvidia_libraries():
    """
    Lets CTranslate2 find cuBLAS and cuDNN installed as pip packages.

    nvidia-cublas-cu12 and nvidia-cudnn-cu12 put their DLLs in
    site-packages/nvidia/*/bin, where Windows does not look; without this,
    Whisper fell back to the CPU with "cublas64_12.dll is not found".
    """
    import site
    import sys
    roots = list(getattr(site, "getsitepackages", lambda: [])()) + [
        os.path.join(sys.prefix, "Lib", "site-packages")]
    found = []
    for root in roots:
        base = os.path.join(root, "nvidia")
        if not os.path.isdir(base):
            continue
        for package in os.listdir(base):
            folder = os.path.join(base, package, "bin")
            if os.path.isdir(folder) and folder not in found:
                found.append(folder)
    for folder in found:
        if folder not in os.environ.get("PATH", ""):
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
        try:
            os.add_dll_directory(folder)
        except (AttributeError, OSError):
            pass
    return found


def _load_whisper_locked():
    global whisper_gpu_problem
    expose_nvidia_libraries()
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        # Named explicitly, because the bare ImportError surfaces in the chat
        # window as "[Mic Error: No module named 'faster_whisper']", which
        # reads like the microphone is broken rather than like a package is
        # missing, and sends you looking in the wrong place.
        raise RuntimeError(
            "Speech recognition is not installed. Run:  pip install faster-whisper"
        ) from e
    size, device, compute = _whisper_settings()
    if device == "cuda" and whisper_gpu_problem:
        device, compute = "cpu", "int8"
    if device == "cpu":
        return WhisperModel(size, device="cpu", compute_type="int8")
    try:
        model = WhisperModel(size, device=device, compute_type=compute)
        _whisper_runs(model, size)
        return model
    except Exception as e:
        whisper_gpu_problem = _gpu_reason(e)
        _log(f"Whisper cannot use the GPU ({e}); using the CPU.")
        model = None
        gc.collect()
        return WhisperModel(size, device="cpu", compute_type="int8")


def _load_kokoro():
    with _native_init_lock:
        try:
            from kokoro import KPipeline
        except ImportError as e:
            raise RuntimeError(
                f"The Kokoro voice is not fully installed (missing "
                f"{getattr(e, 'name', '') or e}). See README.md, step 4 (Pick a voice)."
            ) from e
        return KPipeline(lang_code="a")


whisper = LazyModel("Whisper", _load_whisper,
                    lambda: getattr(controls, "IDLE_UNLOAD_WHISPER", True))
kokoro = LazyModel("Kokoro", _load_kokoro,
                   lambda: getattr(controls, "IDLE_UNLOAD_KOKORO", True))


# ================================================================
# OLLAMA
# ================================================================
_ollama_warm = False
_ollama_lock = threading.Lock()


def keep_alive():
    return getattr(controls, "OLLAMA_KEEP_ALIVE", "5m")


def local_models():
    """
    The Ollama models a role currently uses, brain first.

    With a cloud brain there may be nothing to warm at all, and loading several
    gigabytes into VRAM for a model nobody is calling is the opposite of the
    point of this module.
    """
    found = []
    try:
        import brains
        for role in ("brain", "planner", "vision"):
            try:
                resolved = brains.resolve(role)
            except Exception:
                continue
            if resolved.get("provider") == "ollama" and resolved.get("model") \
                    and resolved["model"] not in found:
                found.append(resolved["model"])
    except Exception:
        found = [controls.OLLAMA_MODEL_NAME]
    return found


def warm_ollama(model_name=None):
    """
    Asks Ollama to load a model without generating anything. An empty prompt
    is the documented way to do this, so the weights are resident by the time
    the real request arrives.
    """
    global _ollama_warm
    targets = [model_name] if model_name else local_models()[:1]
    if not targets:
        return
    try:
        from brains.ollama_provider import OllamaProvider
        OllamaProvider().warm(targets[0], keep_alive=keep_alive())
        with _ollama_lock:
            _ollama_warm = True
    except Exception as e:
        _log(f"could not warm {targets[0]}: {e}")


_warming_ollama = False


def warm_ollama_async(model_name=None):
    """
    Starts loading the model in the background, at most once.

    The guard matters because this is now called from typing: every keystroke
    would otherwise spawn a thread and fire another load request at Ollama, so
    typing 'open notepad' would queue a dozen of them. Already warm, or already
    on the way, means there is nothing to do.
    """
    global _warming_ollama
    if not getattr(controls, "PRELOAD_ON_ACTIVITY", True):
        return
    if model_name is None and not local_models():
        return                      # every role is a cloud model: nothing to load

    # Only the in-flight flag guards here, deliberately NOT _ollama_warm.
    #
    # _ollama_warm records that we once loaded the model; it does not know when
    # something else unloaded it. Ollama's own keep_alive expiring, an `ollama
    # stop`, or another program claiming the VRAM all leave the flag saying
    # "warm" while the weights are gone -- so the preload would skip itself at
    # precisely the moment it was needed, and the user would eat the full
    # reload. That was measurable: a warm-then-evict cycle went straight back
    # to 4.5s because this returned early.
    #
    # Warming an already-loaded model costs 13ms and refreshes its keep_alive,
    # so being wrong in this direction is nearly free.
    with _ollama_lock:
        if _warming_ollama:
            return
        _warming_ollama = True

    def runner():
        global _warming_ollama
        try:
            warm_ollama(model_name)
        finally:
            with _ollama_lock:
                _warming_ollama = False

    threading.Thread(target=runner, daemon=True, name="preload-ollama").start()


def unload_ollama() -> bool:
    """Tells Ollama to drop its models now rather than after its own timeout."""
    global _ollama_warm
    if not getattr(controls, "IDLE_UNLOAD_OLLAMA", True):
        return False
    released = False
    try:
        from brains.ollama_provider import OllamaProvider
        local = OllamaProvider()
        for model_name in set(local_models()) | {controls.OLLAMA_MODEL_NAME}:
            if model_name and local.unload(model_name):
                released = True       # keep_alive=0: unload as soon as this returns
    except Exception as e:
        _log(f"could not unload Ollama models: {e}")
        return False
    with _ollama_lock:
        _ollama_warm = False
    if released:
        _log("asked Ollama to release its models")
    return released


# ================================================================
# ACTIVITY TRACKING & THE IDLE WATCHDOG
# ================================================================
_last_activity = time.time()
_busy = 0
_busy_lock = threading.Lock()
_watchdog = None
_unload_listeners = []


def touch():
    """Marks the assistant as in use. Call on every interaction."""
    global _last_activity
    _last_activity = time.time()


def idle_seconds() -> float:
    return time.time() - _last_activity


class busy:
    """
    Context manager marking real work in progress.

    The watchdog refuses to unload anything while the count is above zero.
    Pulling the weights out from under a running transcription is a crash, not
    a saving.
    """

    def __enter__(self):
        global _busy
        with _busy_lock:
            _busy += 1
        touch()
        return self

    def __exit__(self, *exc):
        global _busy
        with _busy_lock:
            _busy = max(0, _busy - 1)
        touch()
        return False


def is_busy() -> bool:
    with _busy_lock:
        return _busy > 0


def on_unload(callback):
    """Registers a callback (e.g. a UI status line) fired when models unload."""
    _unload_listeners.append(callback)


def preload_for_listening():
    """
    Called the instant the talk key goes down.

    Both models start loading here, not just Whisper. Loading the language
    model costs about 4.7 seconds from cold, and the only place to hide that is
    behind something the user is already spending time on -- and holding a key
    down to speak is several seconds of exactly that. Waiting until the prompt
    is submitted, which is what used to happen, hides nothing at all: the
    request goes out in the same instant, so the user waits for the load either
    way.
    """
    touch()
    if getattr(controls, "PRELOAD_ON_ACTIVITY", True):
        _preload_engine("stt")
        warm_ollama_async()


def _preload_engine(kind):
    """Starts loading whichever local speech or voice engine is chosen."""
    try:
        if kind == "stt":
            from speech import stt as module
        else:
            from speech import tts as module
        engine = module.current()
        if engine.kind == "local":
            engine.preload()
    except Exception as e:
        _log(f"could not preload the {kind} engine: {e}")


def preload_for_typing():
    """
    Called on the first keystroke, for the same reason.

    Typing a sentence takes a couple of seconds. Starting the load on the first
    character means the model is usually resident by the time Enter is pressed,
    so the wait disappears without anything being kept in memory that was not
    going to be needed anyway.
    """
    touch()
    if getattr(controls, "PRELOAD_ON_ACTIVITY", True):
        warm_ollama_async()


def preload_for_prompt():
    """Called when a prompt is submitted, so speech and the LLM load in parallel."""
    touch()
    if getattr(controls, "PRELOAD_ON_ACTIVITY", True):
        _preload_engine("tts")
        warm_ollama_async()


def preload_everything(notify=None):
    """
    Loads the whole local stack as soon as the app opens.

    Everything used to load on first use, which meant the first thing you said
    paid for all of it -- several gigabytes of weights off disk while you sat
    watching a window that looked ready and was not. The work is identical; it
    just happens during the seconds after launch when nobody is waiting.

    Each model loads on its own thread, so a slow one does not hold up the
    others, and none of them block the UI. notify(text) is called as each
    becomes ready, so the chat window can say so rather than looking frozen.

    Idle unloading still applies. Sitting untouched for IDLE_UNLOAD_SECONDS
    releases the memory as before; this changes when loading starts, not the
    policy for giving it back.
    """
    if not getattr(controls, "PRELOAD_AT_STARTUP", True):
        return

    touch()

    def announce(text):
        _log(text)
        if notify:
            try:
                notify(text)
            except Exception:
                pass

    def load(label, work):
        def runner():
            started = time.time()
            try:
                work()
                announce(f"[{label} ready in {time.time() - started:.1f}s]")
            except Exception as e:
                announce(f"[{label} could not load: {e}]")
        threading.Thread(target=runner, daemon=True, name=f"startup-{label}").start()

    # The talking model first: it is the biggest, the slowest, and the one the
    # very first message needs. A cloud brain has nothing to load.
    local = local_models()
    if local:
        load(local[0], lambda: warm_ollama(local[0]))

    from speech import stt, tts
    if getattr(controls, "HOLD_TO_TALK_ENABLED", True) or \
            getattr(controls, "WAKE_WORD_ENABLED", False):
        hearing = stt.current()
        if hearing.kind == "local" and hearing.available()[0]:
            load(hearing.label, lambda: _load_engine_now(hearing))
    voice = tts.current()
    if voice.kind == "local" and voice.id not in ("off", "windows") and voice.available()[0]:
        load(voice.label, lambda: _load_engine_now(voice))


def _load_engine_now(engine):
    """Loads an engine's model on this thread, so the timing reported is real."""
    if getattr(engine, "id", "") == "whisper":
        whisper.get()
    elif getattr(engine, "id", "") == "kokoro":
        kokoro.get()
    else:
        engine.preload()


def unload_all(reason: str = "idle") -> str:
    """Releases everything that is safe to release. Returns a short report."""
    released = []
    if whisper.unload():
        released.append("Whisper")
    if kokoro.unload():
        released.append("Kokoro")
    try:
        from speech import tts
        piper = tts.engine("piper")
        if piper is not None and getattr(controls, "IDLE_UNLOAD_KOKORO", True) and piper.unload():
            released.append("Piper")
    except Exception:
        pass
    if unload_ollama():
        released.append("Ollama")

    if not released:
        return ""
    message = f"Released {', '.join(released)} ({reason}). Memory is free until you speak again."
    for callback in list(_unload_listeners):
        try:
            callback(message)
        except Exception:
            pass
    return message


def _watchdog_loop():
    while True:
        interval = max(2, int(getattr(controls, "IDLE_CHECK_INTERVAL", 15)))
        time.sleep(interval)
        try:
            if not getattr(controls, "IDLE_UNLOAD_ENABLED", True):
                continue
            if is_busy():
                continue
            limit = float(getattr(controls, "IDLE_UNLOAD_SECONDS", 300))
            if idle_seconds() < limit:
                continue
            if not (whisper.loaded or kokoro.loaded or _ollama_warm):
                continue
            unload_all(f"idle for {int(idle_seconds())}s")
        except Exception as e:
            _log(f"watchdog error: {e}")


def start_idle_watchdog():
    global _watchdog
    if _watchdog is not None:
        return
    _watchdog = threading.Thread(target=_watchdog_loop, daemon=True, name="IdleWatchdog")
    _watchdog.start()
    _log(f"idle watchdog running (unload after {getattr(controls, 'IDLE_UNLOAD_SECONDS', 300)}s)")


def status() -> str:
    parts = [
        f"Whisper: {'loaded' if whisper.loaded else 'unloaded'}",
        f"Kokoro: {'loaded' if kokoro.loaded else 'unloaded'}",
        f"Ollama: {'warm' if _ollama_warm else 'cold'}",
        f"idle {int(idle_seconds())}s",
    ]
    return " | ".join(parts)
