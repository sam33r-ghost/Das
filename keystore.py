"""
================================================================
KEYSTORE - API keys, kept out of the source and out of the chat
================================================================
Every cloud provider needs a key, and there are three reasonable places for one
to live. They are tried in this order, and the first that has the key wins:

    1. the environment (OPENAI_API_KEY, ANTHROPIC_API_KEY, ...)
       -- what people who already use these APIs expect, and the only place a
          key never touches the disk of this project at all.
    2. Windows Credential Manager, through the keyring package
       -- where keys typed into the app are saved. Encrypted per user by
          Windows, invisible to anything that just reads files.
    3. keys.txt in the project root, as "name = value" lines
       -- the original format, still read so nothing that worked stops
          working. Without keyring installed, keys typed into the app are
          written here, and it is gitignored.

One rule the old Gemini code broke and this does not: a key is only ever
handed to the provider it is named for. The previous loader tried every long
string in keys.txt against Google -- which included the Spotify client secret
-- because it could not tell keys apart. Here every line has a name, and a bare
unnamed line is assumed to be the Gemini key (the one format the README always
documented), never anything else's.
"""
import os
import re
import threading

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
KEYS_FILE = os.path.join(PROJECT_DIR, "keys.txt")
# The project was called Nova when keys were first saved under this name. Changing
# it would leave every saved key behind in Windows Credential Manager, so it stays.
SERVICE = "Nova Assistant"

_lock = threading.RLock()

# What each provider's key is called, everywhere it might be found.
KEYS = {
    "openai":     {"label": "OpenAI", "env": ["OPENAI_API_KEY"],
                   "aliases": ["openai", "chatgpt"],
                   "get": "https://platform.openai.com/api-keys"},
    "anthropic":  {"label": "Anthropic (Claude)", "env": ["ANTHROPIC_API_KEY"],
                   "aliases": ["anthropic", "claude"],
                   "get": "https://platform.claude.com/settings/keys"},
    "gemini":     {"label": "Google Gemini", "env": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
                   "aliases": ["gemini", "google", "googleai"],
                   "get": "https://aistudio.google.com/apikey"},
    "openrouter": {"label": "OpenRouter", "env": ["OPENROUTER_API_KEY"],
                   "aliases": ["openrouter"], "get": "https://openrouter.ai/keys"},
    "groq":       {"label": "Groq", "env": ["GROQ_API_KEY"], "aliases": ["groq"],
                   "get": "https://console.groq.com/keys"},
    "deepseek":   {"label": "DeepSeek", "env": ["DEEPSEEK_API_KEY"], "aliases": ["deepseek"],
                   "get": "https://platform.deepseek.com/api_keys"},
    "mistral":    {"label": "Mistral", "env": ["MISTRAL_API_KEY"], "aliases": ["mistral"],
                   "get": "https://console.mistral.ai/api-keys"},
    "xai":        {"label": "xAI (Grok)", "env": ["XAI_API_KEY"], "aliases": ["xai", "grok"],
                   "get": "https://console.x.ai"},
    "together":   {"label": "Together AI", "env": ["TOGETHER_API_KEY"],
                   "aliases": ["together", "togetherai"],
                   "get": "https://api.together.ai/settings/api-keys"},
    "custom":     {"label": "Custom server", "env": ["CUSTOM_LLM_API_KEY"],
                   "aliases": ["custom", "customllm"], "get": ""},
}


def _normalise(name: str) -> str:
    """'GEMINI_API_KEY', 'gemini key' and 'Gemini' all mean the same entry."""
    cleaned = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    for suffix in ("apikey", "key", "token"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
            cleaned = cleaned[: -len(suffix)]
    return cleaned


def _entry(name):
    return KEYS.get(name) or {"label": name, "env": [], "aliases": [name], "get": ""}


# ================================================================
# keys.txt
# ================================================================
def _read_lines():
    """keys.txt as lines, tolerating the UTF-16 that PowerShell's >> writes."""
    if not os.path.isfile(KEYS_FILE):
        return []
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            with open(KEYS_FILE, "r", encoding=encoding) as handle:
                text = handle.read()
            if "\x00" in text:
                continue
            return text.splitlines()
        except UnicodeError:
            continue
        except Exception:
            return []
    return []


def _from_file(name):
    wanted = {_normalise(alias) for alias in _entry(name)["aliases"] + [name]}
    wanted.update(_normalise(variable) for variable in _entry(name)["env"])
    bare = []
    for raw in _read_lines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        # A Gemini key can itself contain '=' only at the end (padding), and the
        # newer ones start with AQ., so a line that starts with the key is bare.
        if "=" in line and not line.startswith(("AQ.", "AIza")):
            label, _, value = line.partition("=")
            if _normalise(label) in wanted and value.strip():
                return value.strip().strip('"').strip("'")
            continue
        bare.append(line)
    if name == "gemini" and bare:
        return bare[0]
    return None


def _write_file(name, value):
    lines = _read_lines()
    target = _normalise(name)
    out, written = [], False
    for raw in lines:
        line = raw.strip()
        named = "=" in line and not line.startswith(("AQ.", "AIza"))
        is_ours = (named and _normalise(line.partition("=")[0]) == target) or (
            # The old bare-line Gemini key is replaced by the named one.
            not named and name == "gemini" and line and not line.startswith("#"))
        if is_ours:
            if value and not written:
                out.append(f"{name} = {value}")
                written = True
            continue
        out.append(raw)
    if value and not written:
        out.append(f"{name} = {value}")
    with open(KEYS_FILE, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out).rstrip() + "\n")


# ================================================================
# WINDOWS CREDENTIAL MANAGER
# ================================================================
def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        return None


def credential_manager_available() -> bool:
    return _keyring() is not None


# ================================================================
# PUBLIC API
# ================================================================
def get(name):
    """The key for a provider, or None. Never raises."""
    entry = _entry(name)
    for variable in entry["env"]:
        value = os.environ.get(variable, "").strip()
        if value:
            return value
    ring = _keyring()
    if ring is not None:
        try:
            value = ring.get_password(SERVICE, name)
            if value:
                return value
        except Exception:
            pass
    with _lock:
        return _from_file(name)


def where(name):
    """Where the key currently comes from, in words, or None if there is none."""
    entry = _entry(name)
    for variable in entry["env"]:
        if os.environ.get(variable, "").strip():
            return f"environment variable {variable}"
    ring = _keyring()
    if ring is not None:
        try:
            if ring.get_password(SERVICE, name):
                return "Windows Credential Manager"
        except Exception:
            pass
    if _from_file(name):
        return "keys.txt"
    return None


def set(name, value) -> str:  # noqa: A001 - the obvious name
    """Saves a key typed into the app. Returns where it went."""
    value = (value or "").strip()
    ring = _keyring()
    if ring is not None:
        try:
            if value:
                ring.set_password(SERVICE, name, value)
            else:
                try:
                    ring.delete_password(SERVICE, name)
                except Exception:
                    pass
            return "Windows Credential Manager"
        except Exception as e:
            print(f"[Keys] Credential Manager refused the key ({e}); using keys.txt")
    with _lock:
        _write_file(name, value)
    return "keys.txt"


def delete(name) -> str:
    return set(name, "")


def has(name) -> bool:
    return bool(get(name))


def mask(value) -> str:
    """'AQ.Ab8R...3f9a' -- enough to recognise a key, never enough to use it."""
    value = str(value or "")
    if len(value) <= 10:
        return "•" * len(value)
    return f"{value[:4]}{'•' * 6}{value[-4:]}"


def label(name) -> str:
    return _entry(name)["label"]


def signup_url(name) -> str:
    return _entry(name).get("get", "")
