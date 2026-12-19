"""
================================================================
SPEECH / TEXT PREP - what a reply sounds like, not what it looks like
================================================================
A reply is written for the chat window: markdown, maths in LaTeX, the odd code
block. Read aloud literally, that is asterisks and backslashes and "open brace".
This turns it into something worth hearing. Moved here from assistant.py so
every voice engine gets the same cleaned text.
"""
import re


def clean_text_for_speech(text: str) -> str:
    # 0. Never read code out loud. Even when a code block legitimately belongs
    # in the chat window, hearing it spoken character by character is useless.
    text = re.sub(r'```.*?```', ' (code shown above) ', text or "", flags=re.DOTALL)

    # Links: say the words, not the address.
    text = re.sub(r'\[([^\]]+)\]\((?:[^)]+)\)', r'\1', text)
    text = re.sub(r'https?://\S+', ' (link shown above) ', text)

    # 1. Remove LaTeX math delimiters completely ($$, $, \[, \], \(, \))
    text = re.sub(r'\$\$?', '', text)
    text = re.sub(r'\\\[|\\\]|\\\(|\\\)', '', text)

    # 2. Scientific Notation
    text = re.sub(r'(\d+(?:\.\d+)?)[eE]([+-]?\d+)', r'\1 times 10 to the power of \2', text)
    text = re.sub(r'(\d+(?:\.\d+)?)\s*(?:\\times|\*|x)\s*10\^\{?([+-]?\d+)\}?',
                  r'\1 times 10 to the power of \2', text)

    # 3. Fractions (e.g., \frac{1}{2} -> 1 over 2)
    text = re.sub(r'\\frac\{([^{}]+)\}\{([^{}]+)\}', r'\1 over \2', text)

    # 4. Roots
    text = re.sub(r'\\sqrt\[([^{}]+)\]\{([^{}]+)\}', r'\1 root of \2', text)
    text = re.sub(r'\\sqrt\{([^{}]+)\}', r'square root of \1', text)

    # 5. Exponents
    text = re.sub(r'(\w+)\^2(?![0-9])', r'\1 squared', text)
    text = re.sub(r'(\w+)\^3(?![0-9])', r'\1 cubed', text)
    text = re.sub(r'(\w+)\^\{([^{}]+)\}', r'\1 to the power of \2', text)
    text = re.sub(r'(\w+)\^([a-zA-Z0-9]+)', r'\1 to the power of \2', text)

    # 6. Math Symbols & Markdown Cleanup
    latex_symbols = {
        r'\\times': ' times ', r'\\cdot': ' times ', r'\\div': ' divided by ',
        r'\\pm': ' plus or minus ', r'\\mp': ' minus or plus ',
        r'\\leq?': ' less than or equal to ', r'\\geq?': ' greater than or equal to ',
        r'\\neq': ' not equal to ', r'\\approx': ' approximately ',
        r'\\infty': ' infinity ', r'\\pi': ' pi ', r'\\alpha': ' alpha ',
        r'\\beta': ' beta ', r'\\gamma': ' gamma ', r'\\theta': ' theta ',
        r'\\sum': ' sum ', r'\\int': ' integral ',
        r'[*_#`~]': ' ',
    }
    for pattern, replacement in latex_symbols.items():
        text = re.sub(pattern, replacement, text)

    # 7. Final fallback to strip any leftover braces or backslash commands
    text = text.replace('{', '(').replace('}', ')')
    text = re.sub(r'\\[a-zA-Z]+', ' ', text)
    text = text.replace('\\', '')

    return re.sub(r'\s+', ' ', text).strip()
