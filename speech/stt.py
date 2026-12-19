"""
================================================================
SPEECH / STT - turning what you said into text, on any hardware
================================================================
Three ways to hear, chosen on the Models page:

  Whisper, on this PC   faster-whisper, five sizes from tiny (any laptop, CPU,
                        under a second) to large-v3-turbo (a real GPU). Private.
  Cloud transcription   OpenAI or Groq's hosted Whisper. For a PC that cannot
                        run Whisper well, or when you want the accuracy of the
                        largest model without the GPU. Groq has a free tier.
  Gemini                Google's model, using the key you may already have.

A plugin can add its own (app.add_speech_engine), and it appears in the same
list. An engine is anything with available(), transcribe(audio) and a label.
"""
import requests

import keystore
import prefs


class SpeechEngine:
    id = "base"
    label = "Speech engine"
    kind = "local"
    description = ""
    hardware = "any"

    def available(self):
        return True, ""

    def options(self):
        """[{key, label, choices: [(value, label)]}] the Models page offers."""
        return []

    @property
    def loaded(self):
        return True

    def preload(self):
        pass

    def unload(self):
        return False

    def transcribe(self, audio) -> str:
        raise NotImplementedError


# ================================================================
# WHISPER, LOCALLY
# ================================================================
WHISPER_SIZES = [
    ("tiny.en", "Tiny -- fastest, runs on any CPU (75 MB)"),
    ("base.en", "Base -- the balance most PCs want (145 MB)"),
    ("small.en", "Small -- more accurate, likes a GPU (480 MB)"),
    ("medium.en", "Medium -- very accurate English, needs a GPU (1.5 GB)"),
    ("large-v3-turbo", "Large v3 Turbo -- best, any language, needs a GPU (1.6 GB)"),
]
DEVICES = [("auto", "Automatic"), ("cuda", "NVIDIA GPU"), ("cpu", "CPU only")]


class WhisperEngine(SpeechEngine):
    id = "whisper"
    label = "Whisper (on this PC)"
    kind = "local"
    description = "Private and offline. Pick a size that suits your PC."

    def available(self):
        try:
            import faster_whisper  # noqa: F401
            return True, ""
        except ImportError:
            return False, "Install it with: pip install faster-whisper"

    def options(self):
        return [{"key": "whisper_model", "label": "Model size", "choices": WHISPER_SIZES},
                {"key": "device", "label": "Runs on", "choices": DEVICES}]

    @property
    def loaded(self):
        import models
        return models.whisper.loaded

    def preload(self):
        import models
        models.whisper.preload_async()

    def unload(self):
        import models
        return models.whisper.unload(force=True)

    def transcribe(self, audio) -> str:
        import models
        size = str(prefs.get("speech.stt.whisper_model", "base.en"))
        for attempt in (1, 2):
            with models.busy():
                model = models.whisper.get()
                try:
                    segments, _info = model.transcribe(
                        audio, beam_size=5, language="en" if size.endswith(".en") else None,
                        vad_filter=True)
                    return "".join(segment.text for segment in segments).strip()
                except RuntimeError as e:
                    # A GPU that loaded the model but cannot run it: the load
                    # checks for this, and this catches what the check missed.
                    # The retry runs on the CPU, so what you said is not lost.
                    if attempt == 2 or not models.is_gpu_library_error(e):
                        raise
                    models.whisper_gpu_failed(e)
        return ""

    def note(self) -> str:
        """Said under the engine on the Models page when it is not running as set."""
        import models
        if models.whisper_gpu_problem:
            return f"Running on the CPU, because {models.whisper_gpu_problem}."
        return ""


# ================================================================
# CLOUD TRANSCRIPTION
# ================================================================
class OpenAIStyleTranscriber(SpeechEngine):
    """OpenAI's /audio/transcriptions, which Groq also serves."""

    kind = "cloud"

    def __init__(self, engine_id, label, base_url, key_name, default_model, description):
        self.id = engine_id
        self.label = label
        self.base_url = base_url
        self.key_name = key_name
        self.default_model = default_model
        self.description = description

    def available(self):
        if keystore.get(self.key_name):
            return True, ""
        return False, f"Add your {keystore.label(self.key_name)} key on the Models page."

    def transcribe(self, audio) -> str:
        from speech.audio import to_wav
        key = keystore.get(self.key_name)
        if not key:
            raise RuntimeError(f"No {keystore.label(self.key_name)} key is set.")
        model = prefs.get("speech.stt.cloud_model") or self.default_model
        response = requests.post(
            f"{self.base_url}/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            files={"file": ("speech.wav", to_wav(audio), "audio/wav")},
            data={"model": model, "response_format": "json"}, timeout=60)
        if not response.ok:
            raise RuntimeError(f"{self.label} refused the audio "
                               f"(HTTP {response.status_code}): {response.text[:200]}")
        return str(response.json().get("text") or "").strip()


class GeminiTranscriber(SpeechEngine):
    id = "gemini"
    label = "Gemini (cloud)"
    kind = "cloud"
    description = "Google's model transcribes; uses your Gemini key."

    def available(self):
        if keystore.get("gemini"):
            return True, ""
        return False, "Add your Gemini key on the Models page."

    def transcribe(self, audio) -> str:
        import base64
        from speech.audio import to_wav
        from brains.gemini_provider import GeminiProvider
        model = prefs.get("speech.stt.cloud_model") or "gemini-flash-latest"
        body = {"contents": [{"role": "user", "parts": [
            {"text": "Transcribe exactly what is said in this audio. Reply with only the "
                     "words spoken, nothing else."},
            {"inline_data": {"mime_type": "audio/wav",
                             "data": base64.b64encode(to_wav(audio)).decode("ascii")}}]}]}
        data = GeminiProvider().request(model, body, timeout=60)
        parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()


_BUILT_IN = None


def _built_in():
    global _BUILT_IN
    if _BUILT_IN is None:
        _BUILT_IN = [
            WhisperEngine(),
            OpenAIStyleTranscriber(
                "openai", "OpenAI (cloud)", "https://api.openai.com/v1", "openai",
                "gpt-4o-mini-transcribe", "Very accurate; uses your OpenAI key."),
            OpenAIStyleTranscriber(
                "groq", "Groq Whisper (cloud)", "https://api.groq.com/openai/v1", "groq",
                "whisper-large-v3-turbo", "The large Whisper model, fast, with a free tier."),
            GeminiTranscriber(),
        ]
    return _BUILT_IN


def engines():
    found = list(_built_in())
    try:
        import registry
        found += [e for e in registry.engines("stt") if getattr(e, "id", None)]
    except Exception:
        pass
    return found


def engine(engine_id):
    return next((e for e in engines() if e.id == engine_id), None)


def current():
    """The engine chosen on the Models page, or the best one that works."""
    chosen = engine(prefs.get("speech.stt.engine", "whisper"))
    if chosen is not None and chosen.available()[0]:
        return chosen
    for candidate in engines():
        if candidate.available()[0]:
            return candidate
    return chosen or _built_in()[0]


def transcribe(audio) -> str:
    if audio is None or len(audio) < 1600:
        return ""
    return current().transcribe(audio)

