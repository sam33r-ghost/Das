"""
================================================================
SPEECH / TTS - the voice, on any hardware
================================================================
Six ways to speak, chosen on the Models page, from no install at all to the
most natural voice money buys:

  Windows voice   Built into Windows. Nothing to install, works on every PC,
                  sounds like a computer. The safe default.
  Piper           Natural neural voices that run fast on any CPU. pip install
                  piper-tts, then one 60 MB voice download.
  Kokoro          The most natural local voice. Needs PyTorch, likes a GPU.
  Edge voices     Microsoft's neural voices, free, online. pip install edge-tts.
  OpenAI          OpenAI's voices; uses your key.
  Off             Replies are shown, not spoken.

"auto" picks the best one that actually works on this machine right now, which
matters more than it sounds: Kokoro installed without PyTorch imports with an
error, and the old code's answer to that was an assistant that silently never
spoke.

Every engine's speak() blocks until it has finished or stop_event is set, and
checks the flag every few milliseconds, so talking over it stops it at once.
"""
import os
import asyncio
import threading

import requests

import keystore
import prefs
from speech.audio import play_samples, play_pcm16, play_encoded

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICES_DIR = os.path.join(PROJECT_DIR, "cache", "voices")


def _voice_setting(engine_id, default=""):
    return (prefs.get(f"speech.tts.voices.{engine_id}") or default)


def _speed():
    try:
        return max(0.5, min(2.0, float(prefs.get("speech.tts.speed", 1.0))))
    except (TypeError, ValueError):
        return 1.0


class VoiceEngine:
    id = "base"
    label = "Voice"
    kind = "local"
    description = ""
    hardware = "any"

    def available(self):
        return True, ""

    def voices(self):
        return []

    @property
    def loaded(self):
        return True

    def preload(self):
        pass

    def unload(self):
        return False

    def speak(self, text, stop_event):
        raise NotImplementedError


# ================================================================
# WINDOWS (SAPI) - always there
# ================================================================
class WindowsVoice(VoiceEngine):
    id = "windows"
    label = "Windows voice"
    kind = "local"
    description = "Built into Windows. Nothing to install."

    def available(self):
        try:
            import win32com.client  # noqa: F401
            return True, ""
        except ImportError:
            return False, "Needs pywin32: pip install pywin32"

    def voices(self):
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            try:
                speaker = win32com.client.Dispatch("SAPI.SpVoice")
                return [(token.GetDescription(), token.GetDescription())
                        for token in speaker.GetVoices()]
            finally:
                pythoncom.CoUninitialize()
        except Exception:
            return []

    def speak(self, text, stop_event):
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            wanted = _voice_setting(self.id)
            if wanted:
                for token in speaker.GetVoices():
                    if token.GetDescription() == wanted:
                        speaker.Voice = token
                        break
            speaker.Rate = int(max(-10, min(10, round((_speed() - 1.0) * 10))))
            speaker.Speak(text, 1)                       # SVSFlagsAsync
            while not speaker.WaitUntilDone(40):
                if stop_event is not None and stop_event.is_set():
                    speaker.Speak("", 3)                 # async + purge what is queued
                    break
        finally:
            pythoncom.CoUninitialize()


# ================================================================
# KOKORO - the most natural local voice
# ================================================================
KOKORO_VOICES = [
    ("af_heart", "Heart (US, female)"), ("af_bella", "Bella (US, female)"),
    ("af_nicole", "Nicole (US, female)"), ("af_sarah", "Sarah (US, female)"),
    ("am_adam", "Adam (US, male)"), ("am_michael", "Michael (US, male)"),
    ("bf_emma", "Emma (UK, female)"), ("bf_isabella", "Isabella (UK, female)"),
    ("bm_george", "George (UK, male)"), ("bm_lewis", "Lewis (UK, male)"),
]


class KokoroVoice(VoiceEngine):
    id = "kokoro"
    label = "Kokoro (natural, on this PC)"
    kind = "local"
    hardware = "gpu"
    description = "The most natural local voice. Needs PyTorch; best with a GPU."
    _checked = None

    # Everything Kokoro imports on the way to speaking English, by module name.
    # en_core_web_sm is the spaCy model misaki reads sentences with; without it
    # misaki tries to download it mid-reply.
    _NEEDS = ("kokoro", "torch", "transformers", "loguru", "misaki", "spacy",
              "num2words", "phonemizer", "espeakng_loader", "en_core_web_sm")

    def available(self):
        # Looked up, not imported. Importing kokoro means importing torch,
        # transformers and spaCy -- about twenty seconds -- and this is asked
        # on the window's own thread (the status bar, the Models page), which
        # would freeze while it waited. The real import happens in the
        # background preload, and if it fails there, replies fall back to the
        # Windows voice.
        if KokoroVoice._checked is None:
            import importlib.util
            missing = []
            for name in self._NEEDS:
                try:
                    if importlib.util.find_spec(name) is None:
                        missing.append(name)
                except (ImportError, ValueError):
                    missing.append(name)
            if missing:
                # Kokoro's and misaki's metadata both block a plain pip install
                # on Python 3.13, so the working commands live in one place,
                # the README, rather than in strings like this that go stale.
                KokoroVoice._checked = (False, (
                    f"Kokoro is not fully installed (missing {', '.join(missing)}). The "
                    "install commands are in README.md, step 4 (Pick a voice)."))
            else:
                KokoroVoice._checked = (True, "")
        return KokoroVoice._checked

    def voices(self):
        return list(KOKORO_VOICES)

    @property
    def loaded(self):
        import models
        return models.kokoro.loaded

    def preload(self):
        import models
        models.kokoro.preload_async()

    def unload(self):
        import models
        return models.kokoro.unload(force=True)

    def speak(self, text, stop_event):
        import models
        with models.busy():
            pipeline = models.kokoro.get()
            voice = _voice_setting(self.id, "af_heart")
            for _graphemes, _phonemes, audio in pipeline(text, voice=voice, speed=_speed()):
                if stop_event is not None and stop_event.is_set():
                    return
                samples = audio.numpy() if hasattr(audio, "numpy") else audio
                if not play_samples(samples, 24000, stop_event):
                    return


# ================================================================
# PIPER - natural and fast on any CPU
# ================================================================
PIPER_VOICES = [
    ("en_US-lessac-medium", "Lessac (US, female)"),
    ("en_US-ryan-medium", "Ryan (US, male)"),
    ("en_US-amy-medium", "Amy (US, female)"),
    ("en_GB-alba-medium", "Alba (UK, female)"),
    ("en_GB-northern_english_male-medium", "Northern English (UK, male)"),
]
_PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


class PiperVoice(VoiceEngine):
    id = "piper"
    label = "Piper (fast, on this PC)"
    kind = "local"
    description = "Natural voices that run quickly on any CPU. About 60 MB per voice."

    def __init__(self):
        self._voice = None
        self._voice_name = None
        self._lock = threading.Lock()

    def _model_path(self, name=None):
        name = name or _voice_setting(self.id, "en_US-lessac-medium")
        return os.path.join(VOICES_DIR, f"{name}.onnx")

    def available(self):
        try:
            import piper  # noqa: F401
        except ImportError:
            return False, "Install it with: pip install piper-tts"
        if not os.path.isfile(self._model_path()):
            return False, "Download a voice for it on the Models page."
        return True, ""

    def voices(self):
        return list(PIPER_VOICES)

    @property
    def loaded(self):
        return self._voice is not None

    def unload(self):
        with self._lock:
            had = self._voice is not None
            self._voice = None
            return had

    def download(self, name=None, progress=None):
        """Fetches a voice model (.onnx and its .json) from the Piper voice library."""
        name = name or _voice_setting(self.id, "en_US-lessac-medium")
        language, rest = name.split("-", 1)
        speaker, quality = rest.rsplit("-", 1)
        family = language.split("_")[0]
        base = f"{_PIPER_BASE}/{family}/{language}/{speaker}/{quality}/{name}"
        os.makedirs(VOICES_DIR, exist_ok=True)
        for suffix in (".onnx.json", ".onnx"):
            target = os.path.join(VOICES_DIR, name + suffix)
            with requests.get(base + suffix, stream=True, timeout=(10, 600)) as response:
                response.raise_for_status()
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with open(target + ".part", "wb") as handle:
                    for chunk in response.iter_content(1 << 16):
                        handle.write(chunk)
                        done += len(chunk)
                        if progress and total:
                            progress(done / total)
            os.replace(target + ".part", target)
        return f"Downloaded the {name} voice."

    def _load(self):
        name = _voice_setting(self.id, "en_US-lessac-medium")
        with self._lock:
            if self._voice is None or self._voice_name != name:
                from piper import PiperVoice as _Piper
                self._voice = _Piper.load(self._model_path(name))
                self._voice_name = name
            return self._voice

    def speak(self, text, stop_event):
        voice = self._load()
        synthesize = getattr(voice, "synthesize", None)
        if hasattr(voice, "synthesize_stream_raw"):
            # piper-tts 1.2: raw 16-bit chunks, one per sentence.
            rate = int(getattr(getattr(voice, "config", None), "sample_rate", 22050))
            for raw in voice.synthesize_stream_raw(text, length_scale=1.0 / _speed()):
                if stop_event is not None and stop_event.is_set():
                    return
                if not play_pcm16(raw, rate, stop_event):
                    return
            return
        # piper-tts 1.3+: AudioChunk objects.
        for chunk in synthesize(text):
            if stop_event is not None and stop_event.is_set():
                return
            samples = getattr(chunk, "audio_float_array", None)
            rate = int(getattr(chunk, "sample_rate", 22050))
            if samples is None:
                if not play_pcm16(chunk.audio_int16_bytes, rate, stop_event):
                    return
            elif not play_samples(samples, rate, stop_event):
                return


# ================================================================
# EDGE - Microsoft's neural voices, online and free
# ================================================================
EDGE_VOICES = [
    ("en-US-AriaNeural", "Aria (US, female)"), ("en-US-JennyNeural", "Jenny (US, female)"),
    ("en-US-GuyNeural", "Guy (US, male)"), ("en-US-AndrewNeural", "Andrew (US, male)"),
    ("en-GB-SoniaNeural", "Sonia (UK, female)"), ("en-GB-RyanNeural", "Ryan (UK, male)"),
    ("en-IN-NeerjaNeural", "Neerja (India, female)"), ("en-IN-PrabhatNeural", "Prabhat (India, male)"),
    ("en-AU-NatashaNeural", "Natasha (Australia, female)"),
]


class EdgeVoice(VoiceEngine):
    id = "edge"
    label = "Edge neural voices (online)"
    kind = "cloud"
    description = "Free, very natural, needs the internet. pip install edge-tts"

    def available(self):
        try:
            import edge_tts  # noqa: F401
            return True, ""
        except ImportError:
            return False, "Install it with: pip install edge-tts"

    def voices(self):
        return list(EDGE_VOICES)

    def speak(self, text, stop_event):
        import edge_tts
        voice = _voice_setting(self.id, "en-US-AriaNeural")
        rate = f"{int(round((_speed() - 1.0) * 100)):+d}%"

        async def collect():
            data = bytearray()
            async for chunk in edge_tts.Communicate(text, voice, rate=rate).stream():
                if stop_event is not None and stop_event.is_set():
                    break
                if chunk.get("type") == "audio":
                    data.extend(chunk["data"])
            return bytes(data)

        audio = asyncio.run(collect())
        if audio and not (stop_event is not None and stop_event.is_set()):
            play_encoded(audio, stop_event)


# ================================================================
# OPENAI
# ================================================================
OPENAI_VOICES = [(v, v.capitalize()) for v in
                 ("alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx",
                  "sage", "shimmer")]


class OpenAIVoice(VoiceEngine):
    id = "openai"
    label = "OpenAI voices (cloud)"
    kind = "cloud"
    description = "Natural, expressive voices. Uses your OpenAI key."

    def available(self):
        if keystore.get("openai"):
            return True, ""
        return False, "Add your OpenAI key on the Models page."

    def voices(self):
        return list(OPENAI_VOICES)

    def speak(self, text, stop_event):
        key = keystore.get("openai")
        response = requests.post(
            "https://api.openai.com/v1/audio/speech",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": "gpt-4o-mini-tts", "voice": _voice_setting(self.id, "alloy"),
                  "input": text, "response_format": "pcm", "speed": _speed()},
            timeout=60)
        if not response.ok:
            raise RuntimeError(f"OpenAI refused the speech request (HTTP "
                               f"{response.status_code}): {response.text[:200]}")
        play_pcm16(response.content, 24000, stop_event)


class SilentVoice(VoiceEngine):
    id = "off"
    label = "Off (text only)"
    description = "Replies are shown in the chat and not spoken."

    def speak(self, text, stop_event):
        return


_BUILT_IN = None


def _built_in():
    global _BUILT_IN
    if _BUILT_IN is None:
        _BUILT_IN = [WindowsVoice(), PiperVoice(), KokoroVoice(), EdgeVoice(),
                     OpenAIVoice(), SilentVoice()]
    return _BUILT_IN


# Best first, for "auto".
_AUTO_ORDER = ("kokoro", "piper", "windows", "edge", "off")


def engines():
    found = list(_built_in())
    try:
        import registry
        found += [e for e in registry.engines("tts") if getattr(e, "id", None)]
    except Exception:
        pass
    return found


def engine(engine_id):
    return next((e for e in engines() if e.id == engine_id), None)


def current():
    chosen_id = prefs.get("speech.tts.engine", "auto")
    if chosen_id != "auto":
        chosen = engine(chosen_id)
        if chosen is not None and chosen.available()[0]:
            return chosen
    for candidate_id in _AUTO_ORDER:
        candidate = engine(candidate_id)
        if candidate is not None and candidate.available()[0]:
            return candidate
    return engine("off")


def speak(text, stop_event=None):
    """Speaks with the chosen engine, falling back to the Windows voice if it breaks."""
    if not (text or "").strip() or not prefs.get("speech.tts.enabled", True):
        return
    voice = current()
    try:
        voice.speak(text, stop_event)
    except Exception as e:
        print(f"[Voice] {voice.label} failed ({e}); using the Windows voice")
        fallback = engine("windows")
        if fallback is not None and fallback is not voice and fallback.available()[0]:
            fallback.speak(text, stop_event)
