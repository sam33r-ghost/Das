"""
================================================================
UI / TEXT - what a reply looks like in the chat window
================================================================
Replies are Markdown with maths in LaTeX. Qt renders the Markdown; the maths is
turned into Unicode first, because nobody wants to read \\frac{1}{2}.
"""
import re


def clean_text_for_ui(text: str) -> str:
    """Converts raw LaTeX into clean Unicode, leaving the Markdown alone."""
    text = text or ""
    text = re.sub(r'\$\$?', '', text)
    text = re.sub(r'\\\[|\\\]|\\\(|\\\)', '', text)
    text = re.sub(r'\\frac\{([^{}]+)\}\{([^{}]+)\}', r'\1/\2', text)
    text = re.sub(r'\\sqrt\{([^{}]+)\}', r'√\1', text)
    text = text.replace('^2', '²').replace('^3', '³')
    text = re.sub(r'\^\{([^{}]+)\}', r'^(\1)', text)
    symbols = {
        r'\\times': '×', r'\\cdot': '·', r'\\div': '÷', r'\\pm': '±', r'\\mp': '∓',
        r'\\leq?': '≤', r'\\geq?': '≥', r'\\neq': '≠', r'\\approx': '≈',
        r'\\infty': '∞', r'\\pi': 'π', r'\\alpha': 'α', r'\\beta': 'β',
        r'\\theta': 'θ', r'\\sum': '∑', r'\\int': '∫',
    }
    for pattern, replacement in symbols.items():
        text = re.sub(pattern, replacement, text)
    # Lone backslashes from LaTeX that was not recognised, but not Windows paths
    # in code spans, which are the commonest backslash in a reply here.
    text = re.sub(r'\\(?=[a-zA-Z]{2,})(?![^`]*`)', '', text)
    return text.strip()


def args_summary(args, limit=60) -> str:
    parts = []
    for key, value in (args or {}).items():
        shown = repr(value)
        if len(shown) > limit:
            shown = f"<{len(str(value))} chars>"
        parts.append(f"{key}={shown}")
    return ", ".join(parts)


def pretty_name(name) -> str:
    """open_app -> Open app."""
    text = str(name or "").replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def short_result(text, limit=140) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[:limit].rstrip() + "…"
