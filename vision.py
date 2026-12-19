"""
================================================================
VISION - Local screen capture + OCR for the offline stack.
================================================================
Used by actions.py (get_screen_analysis) and assistant.py
(process_input's "what's on my screen" flow).

Pipeline for a screen question:
    1. capture the primary monitor                 -> _grab_raw()
    2. read every word of text on it               -> extract_text_from_image()
    3. describe it visually with the vision model  -> describe_image()
    4. hand BOTH results to the qwen text model    -> build_screen_context()

Step 2 is what lets the main talking model answer questions about
error messages, code, tables, chat logs and URLs on screen -- a vision
model alone gives a vague caption and hallucinates any text it "reads".
OCR text is the ground truth; the caption is layout context.

OCR backends are tried in order and the first one that imports wins:
    rapidocr_onnxruntime  (recommended: pip-only, no system install)
    pytesseract           (needs the Tesseract binary on PATH)
    easyocr               (heavy, but you may already have torch)
If none is installed, everything still works -- you just get the
vision model's caption plus a note explaining how to enable OCR.
"""
import os
import re
import base64
import tempfile
import threading

import mss
import mss.tools
from PIL import Image

import controls

# Keep captured screenshots small so the local vision model stays fast and
# doesn't choke on huge images. 1280 was chosen for moondream; qwen3.5 copes
# with more detail, so this can be raised if screen captions are missing small
# UI elements -- at a real cost in latency, since it is the same GPU running
# the conversation.
MAX_DIMENSION = 1280
JPEG_QUALITY = 80

# OCR wants MORE pixels than the vision model does. Downscaling to 1280
# is what makes small UI text unreadable, so OCR gets its own capture
# at (up to) this width.
OCR_MAX_DIMENSION = 2200

_ocr_engine = None
_ocr_backend_name = None
_ocr_lock = threading.Lock()

# A reasoning vision model wraps its working-out in these before answering.
# It reaches the conversation as part of the caption if it is not removed.
_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)


# ================================================================
# CAPTURE
# ================================================================
def _grab_raw() -> Image.Image:
    """Grabs the primary monitor at full native resolution."""
    with mss.mss() as sct:
        # monitors[0] is the "all monitors combined" virtual screen;
        # monitors[1] is the primary display. Prefer the primary display.
        monitor = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
        raw = sct.grab(monitor)
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _resize_to(img: Image.Image, max_dim: int) -> Image.Image:
    if max(img.size) > max_dim:
        ratio = max_dim / max(img.size)
        new_size = (int(img.size[0] * ratio), int(img.size[1] * ratio))
        img = img.resize(new_size, Image.LANCZOS)
    return img


def _grab_and_resize() -> Image.Image:
    """Grabs the primary monitor and downsizes it for local inference."""
    return _resize_to(_grab_raw(), MAX_DIMENSION)


def capture_screen_to_file(filename: str = "temp_screenshot.jpg") -> str:
    """
    Captures the primary screen and saves it as a JPEG in the system
    temp directory. Returns the absolute path to the saved file.
    """
    img = _grab_and_resize()
    path = os.path.join(tempfile.gettempdir(), filename)
    img.convert("RGB").save(path, "JPEG", quality=JPEG_QUALITY)
    return path


def capture_screen_base64() -> str:
    """
    Captures the primary screen and returns it as a base64-encoded
    JPEG string (no data URI prefix), suitable for passing directly
    to Ollama's `images` field.
    """
    img = _grab_and_resize()
    from io import BytesIO
    buf = BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=JPEG_QUALITY)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


# ================================================================
# OCR
# ================================================================
def _preprocess_for_ocr(img: Image.Image) -> Image.Image:
    """
    Upscale-then-grayscale. Screen text is thin and anti-aliased; giving
    the OCR engine a larger grayscale image measurably improves recall on
    small UI fonts without costing much time.
    """
    img = _resize_to(img, OCR_MAX_DIMENSION)
    if img.width < 1400:
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    return img.convert("L").convert("RGB")


def _load_ocr_engine():
    """
    Resolves an OCR backend exactly once and caches it. Model loading is
    the slow part (a second or two), so we never pay it twice.
    Returns (callable, backend_name) or (None, None).
    """
    global _ocr_engine, _ocr_backend_name

    with _ocr_lock:
        if _ocr_engine is not None or _ocr_backend_name == "unavailable":
            return _ocr_engine, _ocr_backend_name

        preferred = str(getattr(controls, "OCR_BACKEND", "auto")).lower()
        order = ["rapidocr", "tesseract", "easyocr"]
        if preferred in order:
            order = [preferred]

        for backend in order:
            try:
                if backend == "rapidocr":
                    from rapidocr_onnxruntime import RapidOCR
                    reader = RapidOCR()

                    def _run(pil_img, _reader=reader):
                        import numpy as np
                        result, _elapsed = _reader(np.array(pil_img))
                        if not result:
                            return []
                        # result rows: [box, text, confidence]
                        return [
                            (row[1], float(row[2]), row[0])
                            for row in result
                            if row[1] and float(row[2]) >= controls.OCR_MIN_CONFIDENCE
                        ]

                elif backend == "tesseract":
                    import pytesseract
                    if getattr(controls, "TESSERACT_PATH", None):
                        pytesseract.pytesseract.tesseract_cmd = controls.TESSERACT_PATH
                    pytesseract.get_tesseract_version()  # fails fast if binary missing

                    def _run(pil_img, _pt=pytesseract):
                        data = _pt.image_to_data(pil_img, output_type=_pt.Output.DICT)
                        out = []
                        for i, word in enumerate(data["text"]):
                            word = (word or "").strip()
                            if not word:
                                continue
                            try:
                                conf = float(data["conf"][i]) / 100.0
                            except (ValueError, TypeError):
                                conf = 0.0
                            if conf < controls.OCR_MIN_CONFIDENCE:
                                continue
                            left, top = data["left"][i], data["top"][i]
                            right = left + data["width"][i]
                            bottom = top + data["height"][i]
                            box = [[left, top], [right, top], [right, bottom], [left, bottom]]
                            out.append((word, conf, box))
                        return out

                elif backend == "easyocr":
                    import easyocr
                    reader = easyocr.Reader(["en"], gpu=controls.OCR_USE_GPU)

                    def _run(pil_img, _reader=reader):
                        import numpy as np
                        result = _reader.readtext(np.array(pil_img))
                        return [
                            (text, float(conf), box)
                            for box, text, conf in result
                            if text and float(conf) >= controls.OCR_MIN_CONFIDENCE
                        ]

                else:
                    continue

                _ocr_engine = _run
                _ocr_backend_name = backend
                print(f"[Vision] OCR backend ready: {backend}")
                return _ocr_engine, _ocr_backend_name

            except Exception as e:
                print(f"[Vision] OCR backend '{backend}' unavailable: {e}")
                continue

        _ocr_backend_name = "unavailable"
        return None, None


def _group_into_lines(items) -> str:
    """
    OCR engines return unordered word/phrase boxes. Reading order matters
    a lot to an LLM, so we bucket boxes into rows by vertical centre and
    sort each row left-to-right. Without this, on-screen text arrives
    scrambled and the model misreads tables, code and error dialogs.
    """
    if not items:
        return ""

    entries = []
    for text, _conf, box in items:
        try:
            ys = [float(p[1]) for p in box]
            xs = [float(p[0]) for p in box]
        except (TypeError, IndexError, ValueError):
            continue
        entries.append({
            "text": text.strip(),
            "cy": sum(ys) / len(ys),
            "x": min(xs),
            "h": (max(ys) - min(ys)) or 12.0,
        })

    if not entries:
        return ""

    entries.sort(key=lambda e: e["cy"])

    lines = []
    current = [entries[0]]
    for e in entries[1:]:
        ref = current[-1]
        tolerance = max(ref["h"], e["h"]) * 0.6
        if abs(e["cy"] - ref["cy"]) <= tolerance:
            current.append(e)
        else:
            lines.append(current)
            current = [e]
    lines.append(current)

    out = []
    for line in lines:
        line.sort(key=lambda e: e["x"])
        joined = " ".join(e["text"] for e in line if e["text"])
        if joined.strip():
            out.append(joined.strip())
    return "\n".join(out)


def extract_text_from_image(img: Image.Image = None, max_chars: int = None) -> str:
    """
    Runs OCR over a PIL image (or a fresh screen capture if none given)
    and returns the recognised text in natural reading order.
    Returns "" when no OCR backend is installed or nothing was found.
    """
    if max_chars is None:
        max_chars = controls.OCR_MAX_CHARS

    engine, backend = _load_ocr_engine()
    if engine is None:
        return ""

    if img is None:
        img = _grab_raw()

    try:
        items = engine(_preprocess_for_ocr(img))
    except Exception as e:
        print(f"[Vision] OCR failed ({backend}): {e}")
        return ""

    text = _group_into_lines(items)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... [screen text truncated]"
    return text


def extract_screen_text(max_chars: int = None) -> str:
    """Captures the primary screen and returns all readable text on it."""
    return extract_text_from_image(_grab_raw(), max_chars=max_chars)


# ================================================================
# POSITIONED OCR - text with screen coordinates you can click
# ================================================================
def _grab_region(left: int, top: int, right: int, bottom: int) -> Image.Image:
    width, height = max(1, right - left), max(1, bottom - top)
    with mss.mss() as sct:
        raw = sct.grab({"left": int(left), "top": int(top),
                        "width": int(width), "height": int(height)})
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _prep_with_scale(img: Image.Image):
    """
    Same preprocessing as _preprocess_for_ocr, but reports the scale factor so
    boxes can be mapped back to real screen pixels. Getting this wrong means
    every click lands in the wrong place, so the factor is tracked explicitly
    rather than assumed.
    """
    scale = 1.0
    if max(img.size) > OCR_MAX_DIMENSION:
        scale = OCR_MAX_DIMENSION / max(img.size)
        img = img.resize((max(1, int(img.width * scale)),
                          max(1, int(img.height * scale))), Image.LANCZOS)
    if img.width < 1400:
        img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        scale *= 2.0
    return img.convert("L").convert("RGB"), scale


def extract_text_items_in_region(left: int, top: int, right: int, bottom: int,
                                 min_chars: int = 1) -> list:
    """
    OCRs a rectangle of the screen and returns the text it found grouped into
    lines, each with absolute screen coordinates:

        [{"text": "Liked Songs", "center": (412, 733),
          "rect": (350, 725, 474, 741), "conf": 0.93}, ...]

    This is what lets the assistant drive applications that expose no
    accessibility tree at all -- it reads the labels off the pixels and clicks
    where they are.
    """
    engine, _backend = _load_ocr_engine()
    if engine is None:
        return []

    try:
        img = _grab_region(left, top, right, bottom)
        prepped, scale = _prep_with_scale(img)
        raw_items = engine(prepped)
    except Exception as e:
        print(f"[Vision] Region OCR failed: {e}")
        return []

    entries = []
    for text, conf, box in raw_items:
        text = (text or "").strip()
        if len(text) < min_chars:
            continue
        try:
            xs = [float(p[0]) / scale for p in box]
            ys = [float(p[1]) / scale for p in box]
        except (TypeError, IndexError, ValueError, ZeroDivisionError):
            continue
        entries.append({
            "text": text,
            "conf": float(conf),
            "l": min(xs), "t": min(ys), "r": max(xs), "b": max(ys),
        })

    if not entries:
        return []

    # Merge boxes that sit on the same visual row. A button's label is one
    # line, so a merged line box centres on the button itself.
    entries.sort(key=lambda e: (e["t"] + e["b"]) / 2)
    lines, current = [], [entries[0]]
    for e in entries[1:]:
        ref = current[-1]
        ref_cy, e_cy = (ref["t"] + ref["b"]) / 2, (e["t"] + e["b"]) / 2
        tolerance = max(ref["b"] - ref["t"], e["b"] - e["t"], 8) * 0.6
        if abs(e_cy - ref_cy) <= tolerance:
            current.append(e)
        else:
            lines.append(current)
            current = [e]
    lines.append(current)

    out = []
    for line in lines:
        line.sort(key=lambda e: e["l"])
        text = " ".join(e["text"] for e in line).strip()
        if not text:
            continue
        l = min(e["l"] for e in line) + left
        t = min(e["t"] for e in line) + top
        r = max(e["r"] for e in line) + left
        b = max(e["b"] for e in line) + top
        out.append({
            "text": text,
            "conf": min(e["conf"] for e in line),
            "rect": (int(l), int(t), int(r), int(b)),
            "center": (int((l + r) / 2), int((t + b) / 2)),
        })
    return out


def ocr_status() -> str:
    """Human-readable note about which OCR backend is active."""
    _, backend = _load_ocr_engine()
    if backend and backend != "unavailable":
        return f"OCR backend: {backend}"
    return (
        "OCR is not installed, so on-screen text could not be read. "
        "Install one with: pip install rapidocr_onnxruntime"
    )


# ================================================================
# VISION MODEL CAPTION
# ================================================================
def describe_image(image_path: str, question: str = None) -> str:
    """
    Sends one image to the vision model and returns a short description.

    "The vision model" is the Vision role on the Models page -- a local model
    through Ollama, or any cloud model that can see. It runs as an isolated,
    single-shot call that does NOT touch the main conversation: this call
    carries no history and its answer comes back as plain text.
    """
    import brains
    from brains import ProviderError

    # Saying Windows is not padding. Left to guess, a model calls this desktop
    # "a Linux environment, likely GNOME" -- confidently -- and that claim then
    # travels into the answer the user reads.
    prompt = (
        (f"The user asked: {question}\n\n" if question else "")
        + "Describe what is displayed on this Windows PC screen in two or three "
        "sentences: the application or website in view, the layout, and any notable "
        "buttons, dialogs or controls. Do not transcribe the text -- that is read "
        "separately."
    )
    try:
        with open(image_path, "rb") as handle:
            encoded = base64.b64encode(handle.read()).decode("ascii")
        # The length cap lives with the role (brains._options): a local model
        # asked to "be concise" still writes 2,000 characters, which on a small
        # GPU is the difference between nine seconds and fifty.
        result = brains.complete("vision", prompt, images=[encoded], temperature=0.1)
        return _THINK_RE.sub("", result.text or "").strip()
    except ProviderError as e:
        return f"(vision model unavailable: {e.message})"
    except Exception as e:
        return f"(vision model unavailable: {e})"


def vision_mode() -> str:
    """auto | brain | model | ocr, from the Models page (and the old switch)."""
    import prefs
    if not getattr(controls, "SCREEN_USE_VISION_MODEL", True):
        return "ocr"
    mode = str(prefs.get("roles.vision.mode", "auto") or "auto").lower()
    return mode if mode in ("auto", "brain", "model", "ocr") else "auto"


# The old name, kept so nothing that imports it breaks. The vision model is no
# longer necessarily moondream, so new code should call describe_image.
describe_image_with_moondream = describe_image


def build_screen_context(question: str = None, include_caption: bool = None,
                         for_brain: bool = False) -> dict:
    """
    The full screen-understanding pipeline. Captures once, then runs OCR
    and -- depending on the Vision setting -- either attaches the picture for
    a brain that can see, or asks the vision model for a caption. Returns:
        image_path -- where the JPEG was saved
        image_b64  -- the picture itself, when the brain should look at it
        ocr        -- all text read off the screen
        caption    -- the vision model's visual description
        text       -- a single formatted block ready to hand to the brain

    Sending the picture to a brain that can see is both better and faster than
    a caption: one model call instead of two, and the model answering the
    question is the one that looked. A brain that cannot see gets the caption.
    """
    mode = vision_mode()
    if include_caption is None:
        include_caption = mode != "ocr"

    img = _grab_raw()

    small = _resize_to(img, MAX_DIMENSION)
    image_path = os.path.join(tempfile.gettempdir(), "temp_screenshot.jpg")
    small.convert("RGB").save(image_path, "JPEG", quality=JPEG_QUALITY)

    image_b64 = None
    if for_brain and mode in ("auto", "brain"):
        try:
            import brains
            if brains.supports_vision("brain"):
                with open(image_path, "rb") as handle:
                    image_b64 = base64.b64encode(handle.read()).decode("ascii")
                include_caption = False
        except Exception:
            image_b64 = None

    ocr_text = extract_text_from_image(img)
    caption = describe_image(image_path, question) if include_caption else ""

    parts = ["[SCREEN CAPTURE]"]
    if image_b64:
        parts.append("The screenshot itself is attached as an image.")
    if caption:
        parts.append(f"Visual description (from the vision model):\n{caption}")
    if ocr_text:
        parts.append(
            "Text read directly off the screen (this is exact -- trust it over "
            f"the visual description):\n---\n{ocr_text}\n---"
        )
    else:
        parts.append(f"No text could be read from the screen. {ocr_status()}")

    return {
        "image_path": image_path,
        "image_b64": image_b64,
        "ocr": ocr_text,
        "caption": caption,
        "text": "\n\n".join(parts),
    }


# ================================================================
# THE TOOLS THE MODEL CALLS
# ================================================================
# These two moved here from actions.py when the capability layer was pulled
# out into plugins. They stayed in core because reading the screen is one of
# the four things the core IS -- chat, vision, speech in, speech out -- rather
# than a capability somebody might swap out or uninstall. Everything above is
# the library; these are the two entry points the model is given.
def get_screen_analysis(question: str = None) -> str:
    """
    Takes a screenshot of the screen and returns what is on it: a visual
    description from the vision model PLUS every piece of text read off
    the screen by OCR. Use this to answer questions about what the user is
    looking at, to read error messages, code, articles or chat windows, and to
    check the result of an action.
    """
    try:
        return build_screen_context(question)["text"]
    except Exception as e:
        return f"Error reading screen: {e}"


def read_screen_text() -> str:
    """
    Returns only the text currently visible on screen, read by OCR, in reading
    order. Faster than get_screen_analysis when the visual layout does not
    matter and you just need to read what is written.
    """
    try:
        text = extract_screen_text()
        return text or "No readable text was found on screen."
    except Exception as e:
        return f"Error reading screen text: {e}"
