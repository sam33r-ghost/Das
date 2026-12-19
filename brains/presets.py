"""
================================================================
BRAINS / PRESETS - one click from "what PC is this" to a working setup
================================================================
Four starting points, each a complete answer to "which brain, which ears,
which voice, how to see the screen" for a class of machine. Applying one only
writes settings -- every choice stays individually changeable afterwards, and
the builder is never touched, because which model writes your skills is a
question about your accounts, not your hardware.
"""
import hardware
import keystore
import prefs

PRESETS = [
    {
        "id": "light",
        "label": "Light",
        "fits": "Any PC, no graphics card needed",
        "summary": "A small local model, the fastest speech recognition, and the "
                   "voice built into Windows. Runs on almost anything.",
        "brain": ("ollama", "qwen3.5:2b"),
        "vision": {"mode": "ocr"},
        "stt": {"engine": "whisper", "whisper_model": "tiny.en", "device": "cpu"},
        "tts": {"engine": "windows"},
    },
    {
        "id": "balanced",
        "label": "Balanced",
        "fits": "NVIDIA GPU with 4-8 GB",
        "summary": "Qwen 3.5 4B as the brain and the eyes, Whisper base on the GPU, "
                   "and a natural neural voice.",
        "brain": ("ollama", "qwen3.5:4b"),
        "vision": {"mode": "auto", "provider": "ollama", "model": "qwen3.5:4b"},
        "stt": {"engine": "whisper", "whisper_model": "base.en", "device": "auto"},
        "tts": {"engine": "auto"},
    },
    {
        "id": "performance",
        "label": "Performance",
        "fits": "NVIDIA GPU with 12 GB or more",
        "summary": "Qwen 3.5 9B -- noticeably better at multi-step work -- with the "
                   "larger Whisper model for more accurate hearing.",
        "brain": ("ollama", "qwen3.5:9b"),
        "vision": {"mode": "auto", "provider": "ollama", "model": "qwen3.5:9b"},
        "stt": {"engine": "whisper", "whisper_model": "small.en", "device": "auto"},
        "tts": {"engine": "auto"},
    },
    {
        "id": "cloud",
        "label": "Cloud",
        "fits": "Any PC with internet and an API key",
        "summary": "A cloud model as the brain, so the PC does almost nothing. Uses "
                   "whichever provider you have a key for.",
        "brain": None,                      # picked from the keys you have
        "vision": {"mode": "auto"},
        "stt": {"engine": "whisper", "whisper_model": "tiny.en", "device": "cpu"},
        "tts": {"engine": "auto"},
    },
]

# Which cloud brain to use, by which key is present. The brain is called on
# every message, so free tiers and inexpensive fast models come first. Claude
# comes last on purpose: the usual reason to have an Anthropic key here is to
# make it the BUILDER, and a preset that quietly spent that key on every chat
# message would defeat the point. Pick Claude as the brain on the Models page
# if that is what you want.
_CLOUD_BRAINS = [
    ("gemini", "gemini-flash-latest"),
    ("groq", "llama-3.3-70b-versatile"),
    ("openai", "gpt-5-mini"),
    ("deepseek", "deepseek-chat"),
    ("openrouter", "openai/gpt-5-mini"),
    ("mistral", "mistral-medium-latest"),
    ("xai", "grok-3-mini"),
    ("together", "meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    ("anthropic", "claude-opus-5-5"),
]


def get(preset_id):
    return next((p for p in PRESETS if p["id"] == preset_id), None)


def cloud_brain():
    """(provider, model) for the best cloud brain you have a key for, or None."""
    for provider_id, model in _CLOUD_BRAINS:
        if keystore.has(provider_id):
            return provider_id, model
    return None


def recommend(info=None) -> str:
    info = info or hardware.detect()
    tier = hardware.tier(info)
    if tier == "gpu-large":
        return "performance"
    if tier == "gpu-small":
        return "balanced"
    return "cloud" if cloud_brain() else "light"


def apply(preset_id) -> tuple:
    """Writes a preset's choices. Returns (summary, [things still to do])."""
    preset = get(preset_id)
    if preset is None:
        return f"There is no preset called '{preset_id}'.", []
    todo = []

    brain = preset["brain"]
    if brain is None:
        brain = cloud_brain()
        if brain is None:
            return ("The cloud preset needs an API key. Add one under Accounts, then "
                    "apply it again.", ["Add an API key for any cloud provider"])
    provider_id, model = brain
    prefs.set("roles.brain", {"provider": provider_id, "model": model, "effort": "low"},
              save_now=False)
    prefs.set("roles.planner", {"provider": "same:brain"}, save_now=False)
    prefs.set("roles.auditor", {"provider": "same:planner"}, save_now=False)

    vision = dict(preset["vision"])
    if vision.get("mode") == "auto" and "provider" not in vision:
        vision.update({"provider": "same:brain"})
    prefs.set("roles.vision", vision, save_now=False)

    for key, value in preset["stt"].items():
        prefs.set(f"speech.stt.{key}", value, save_now=False)
    for key, value in preset["tts"].items():
        prefs.set(f"speech.tts.{key}", value, save_now=False)
    prefs.set("ui.preset", preset_id, save_now=False)
    prefs.save()

    if provider_id == "ollama":
        try:
            from brains.ollama_provider import OllamaProvider
            local = OllamaProvider()
            ok, why = local.available()
            if not ok:
                todo.append(why)
            elif model not in local.list_models():
                todo.append(f"Download {model} (about "
                            f"{_SIZES.get(model, 'a few')} GB) -- use the Download button "
                            f"next to the brain.")
        except Exception:
            pass
    return (f"Applied the {preset['label']} setup: the brain is now {model}.", todo)


_SIZES = {"qwen3.5:0.8b": "1.3", "qwen3.5:2b": "2.7", "qwen3.5:4b": "3.4",
          "qwen3.5:9b": "6.6", "qwen3.5:27b": "17"}
