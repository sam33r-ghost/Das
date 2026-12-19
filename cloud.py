"""
================================================================
CLOUD - the "stronger model" door, now whichever model you chose
================================================================
This module used to be Gemini, hard-wired: a key in keys.txt, a chain of
Gemini models, and the job of being the model the local one hands hard work
to. That job still exists -- writing real code, reading a dense screenshot,
answering something the local brain would guess at -- but which model does it
is now your choice. It is the BUILDER role (brains.ROLES), set on the Models
page, and it can be Claude, ChatGPT, Gemini, a big model on OpenRouter, or a
large local one.

What is left here is the old interface, kept so nothing that called it breaks,
and the one tool the brain is given for it: consult_expert.

THE OLD SENTINEL-STRING BUG, FIXED BY CONSTRUCTION

The old ask() returned either an answer or an error sentence, and callers told
them apart by checking whether the text started with "Gemini ". An error that
began "gemini-pro-latest returned HTTP 429" did not, so it was treated as code
and handed to the script runner. Providers now raise ProviderError, so an
error can never be mistaken for an answer; ask() keeps its old contract of
returning a sentence, and the callers that need to know use ask_or_raise().
"""
import re
import json

import controls
import brains
from brains import ProviderError

# Kept as names so callers can say which class of job they have.
MODEL_FAST = "fast"
MODEL_STRONG = "strong"
MODELS_FAST = getattr(controls, "GEMINI_MODELS_FAST", [])
MODELS_STRONG = getattr(controls, "GEMINI_MODELS_STRONG", [])

_TRUSTSTORE = True
try:
    import truststore  # noqa: F401  (brains injects it; this records that it exists)
except Exception:
    _TRUSTSTORE = False


def _role_for(model):
    # "fast" questions are the planner's kind of job; "strong" ones the builder's.
    return "planner" if model == MODEL_FAST else "builder"


def available() -> bool:
    return brains.reachable("builder")[0]


def status() -> str:
    """Says plainly whether the stronger model is reachable, and which it is."""
    try:
        resolved = brains.resolve("builder")
        target = brains.provider(resolved["provider"])
    except ProviderError as e:
        return f"No builder model is set up: {e.message}"
    ok, why = target.available()
    if ok:
        return f"The builder is {target.describe_model(resolved['model'])}."
    return f"The builder ({target.label}) is not available: {why}"


def ask_or_raise(prompt, model=None, system=None, images=None, json_mode=False,
                 temperature=0.2) -> str:
    """The answer, or ProviderError. For callers that must not mistake one for the other."""
    result = brains.complete(_role_for(model), prompt, system=system, images=images,
                             json_mode=json_mode, temperature=temperature)
    if result.stop == "refusal":
        raise ProviderError(result.text or "The model declined.", kind="refused")
    return result.text


def ask(prompt: str, model: str = None, system: str = None,
        images=None, json_mode: bool = False, temperature: float = 0.2) -> str:
    """One question to the stronger model. Returns its text, or a sentence saying why not."""
    try:
        return ask_or_raise(prompt, model=model, system=system, images=images,
                            json_mode=json_mode, temperature=temperature)
    except ProviderError as e:
        return f"Could not reach the builder model: {e.message}"


def ask_json(prompt: str, model: str = None, system: str = None):
    """ask(), parsed. Returns None rather than half-parsed rubbish."""
    try:
        raw = ask_or_raise(prompt, model=model, system=system, json_mode=True)
    except ProviderError:
        return None
    try:
        return json.loads(raw)
    except Exception:
        match = re.search(r"[\{\[].*[\}\]]", raw, re.DOTALL)
        if not match:
            return None
        try:
            return json.loads(match.group(0))
        except Exception:
            return None


_FENCE_RE = re.compile(r"```(?:python|py)?\s*(.*?)```", re.DOTALL)


def strip_fences(text: str) -> str:
    """Models fence code even when told not to. Take the fenced block if present."""
    blocks = _FENCE_RE.findall(text or "")
    if blocks:
        return max(blocks, key=len).strip()
    return (text or "").strip()


def write_script(goal: str, context: str = "") -> str:
    """Asks the builder for a self-contained Python script. Raises ProviderError."""
    prompt = (
        f"Write a single self-contained Python 3 script that does this:\n\n{goal}\n"
        + (f"\nContext you should rely on:\n{context}\n" if context else "")
        + "\nRules:\n"
        "- Standard library only unless the job genuinely needs pandas, requests, "
        "Pillow or beautifulsoup4.\n"
        "- Read real values from disk. Never invent filenames or data.\n"
        "- The variables DESKTOP, DOWNLOADS, DOCUMENTS and HOME already hold the "
        "user's real folders.\n"
        "- print() a short summary of what it did, including counts and output paths.\n"
        "- Handle the file-not-found and empty-input cases with a printed message "
        "rather than a traceback.\n"
        "- Output the code and nothing else."
    )
    return strip_fences(ask_or_raise(prompt, model=MODEL_STRONG, temperature=0.1))


# ================================================================
# THE TOOL THE BRAIN IS GIVEN
# ================================================================
def consult_expert(question: str, about_screen: bool = False) -> str:
    """Asks the stronger builder model something you cannot answer well yourself --
    hard reasoning, long documents, unfamiliar code, careful writing. Use this when you
    would otherwise be guessing, and say the answer came from the expert model. Set
    about_screen to true to send a picture of the current screen with the question."""
    images = None
    if about_screen:
        try:
            import vision
            images = [vision.capture_screen_base64()]
        except Exception:
            images = None
    try:
        answer = ask_or_raise(question, model=MODEL_STRONG, images=images)
    except ProviderError as e:
        return f"The expert model could not answer: {e.message}"
    limit = int(getattr(controls, "MAX_TOOL_RESULT_CHARS", 4000))
    return answer if len(answer) <= limit else answer[:limit] + "\n... [truncated]"


# The old name. Not offered to the model any more, but still callable.
ask_gemini = consult_expert


def gemini_run_script(goal: str, context: str = "") -> str:
    """Has the builder model write a Python script for a data job and runs it,
    repairing it once from the real error if it fails."""
    import registry

    if not registry.have("run_python_script"):
        return ("The builder can write the script, but nothing here can run it: no "
                "plugin currently provides run_python_script.")
    try:
        code = write_script(goal, context)
    except ProviderError as e:
        return f"The builder could not write the script: {e.message}"
    if not code.strip():
        return "The builder returned no code."

    result = registry.call("run_python_script", code=code)
    failed = getattr(result, "ok", None) is False or "Traceback" in str(result) \
        or "The script failed" in str(result)
    if failed:
        try:
            repaired = strip_fences(ask_or_raise(
                "This script failed. Fix it and return the corrected script only.\n\n"
                f"GOAL:\n{goal}\n\nSCRIPT:\n{code}\n\nWHAT HAPPENED:\n{str(result)[:1500]}",
                model=MODEL_STRONG, temperature=0.1))
        except ProviderError:
            return str(result)
        if repaired and repaired != code:
            second = registry.call("run_python_script", code=repaired)
            return f"The first attempt failed, so it was rewritten from the error.\n{second}"
    return str(result)


def gemini_status() -> str:
    """Reports whether the builder model is reachable and which it is."""
    return status()


def key():
    """The Gemini key, for anything that still asks for it directly."""
    import keystore
    return keystore.get("gemini")

