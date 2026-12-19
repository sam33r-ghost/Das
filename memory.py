"""
================================================================
MEMORY - what the assistant knows about you, from one session to the next
================================================================
A conversation starts empty every time the app starts. What should not start
empty is what the assistant has learned about the person it works for: their
name, the people they mention, how they like things done. That is kept here,
as plain sentences, in config/memory.json.

HOW THINGS GET IN

  You ask: "remember that my sister's name is Priya". That goes straight to
  remember() with no model in between.

  You mention something lasting -- "I prefer Brave", "my exam is on the 3rd" --
  and the brain, which is offered remember() whenever a message is about you,
  can keep it.

HOW IT IS USED

  The facts that matter for the message at hand go into the brain's
  instructions for that message, so they are simply known, the way a person
  remembers who they are talking to. Few facts: all of them. Many: the ones
  that share words with the message, then the newest, within a small budget.

WHAT IT IS NOT

  Not a transcript. Conversations are not stored here, only facts someone chose
  to keep. Everything in it is listed on the Settings page and can be deleted
  there, one fact or all of them. With a cloud model as the brain, the facts
  sent with a message go to that provider like the message itself.

config/ is outside every folder the assistant's file tools may read or write,
so the only way in or out is through the functions below.
"""
import os
import re
import json
import time
import uuid
import threading

import prefs

MEMORY_FILE = os.path.join(prefs.CONFIG_DIR, "memory.json")
MAX_FACTS = 300
MAX_FACT_CHARS = 300
PROMPT_BUDGET_CHARS = 1500

_lock = threading.RLock()
_facts = None

_FILLER = frozenset(("the", "and", "that", "this", "with", "for", "are", "was", "his", "her",
                     "their", "its", "has", "have", "had", "who", "what", "from", "about",
                     "user", "users", "remember", "always", "really", "very"))


# ================================================================
# STORAGE
# ================================================================
def _load():
    global _facts
    if _facts is None:
        try:
            with open(MEMORY_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            _facts = [f for f in data.get("facts", []) if isinstance(f, dict) and f.get("text")]
        except FileNotFoundError:
            _facts = []
        except Exception as e:
            # Kept beside the new one rather than overwritten: it may be months
            # of what was learned.
            print(f"[Memory] memory.json could not be read ({e}); starting empty")
            try:
                os.replace(MEMORY_FILE, MEMORY_FILE + ".broken")
            except Exception:
                pass
            _facts = []
    return _facts


def _save():
    os.makedirs(os.path.dirname(MEMORY_FILE), exist_ok=True)
    temporary = MEMORY_FILE + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump({"version": 1, "facts": _facts}, handle, indent=1, ensure_ascii=False)
    os.replace(temporary, MEMORY_FILE)


def _words(text):
    """The words that say what a fact is about. "sister's" counts as "sister", so
    "forget my sister" finds "My sister's name is Priya"."""
    found = set()
    for word in re.findall(r"[a-z0-9']+", str(text or "").lower()):
        word = re.sub(r"'s$", "", word).replace("'", "")
        if len(word) >= 3 and word not in _FILLER:
            found.add(word)
    return found


def _tidy(text) -> str:
    """One clean sentence: no 'remember that' in front, a capital, a full stop."""
    text = " ".join(str(text or "").split())
    text = re.sub(r"^(?:please\s+)?(?:remember|don'?t forget|note|keep in mind)\s+(?:that\s+)?",
                  "", text, flags=re.IGNORECASE)
    text = text.strip(" .")[:MAX_FACT_CHARS]
    if not text:
        return ""
    return text[0].upper() + text[1:] + ("" if text[-1] in "!?" else ".")


def enabled() -> bool:
    return bool(prefs.get("memory.enabled", True))


# ================================================================
# THE API
# ================================================================
def facts():
    """Every remembered fact, oldest first: [{id, text, added, source}]."""
    with _lock:
        return [dict(f) for f in _load()]


def add(text, source="assistant"):
    """(fact, message). A fact much like one already kept replaces it instead."""
    text = _tidy(text)
    if not text:
        return None, "There was nothing to remember."
    if not enabled():
        return None, "Memory is switched off in Settings, so I did not keep that."
    with _lock:
        known = _load()
        words = _words(text)
        for fact in known:
            # Mostly the same words: the newer wording wins ("my sister is Priya"
            # then "my sister is called Priya Sharma").
            theirs = _words(fact["text"])
            if words and theirs and len(words & theirs) / len(words | theirs) >= 0.6:
                fact.update(text=text, added=time.strftime("%Y-%m-%d %H:%M"), source=source)
                _save()
                return dict(fact), f"Updated what I remember: {text}"
        if len(known) >= MAX_FACTS:
            return None, (f"My memory is full ({MAX_FACTS} things). Forget some on the "
                          f"Settings page first.")
        fact = {"id": "m_" + uuid.uuid4().hex[:10], "text": text,
                "added": time.strftime("%Y-%m-%d %H:%M"), "source": source}
        known.append(fact)
        _save()
        return dict(fact), f"I'll remember that: {text}"


def remove(fact_id) -> bool:
    with _lock:
        known = _load()
        kept = [f for f in known if f.get("id") != fact_id]
        if len(kept) == len(known):
            return False
        known[:] = kept
        _save()
        return True


def forget_matching(what):
    """Removes the facts about something. Returns the texts removed."""
    words = _words(what)
    if not words:
        return []
    with _lock:
        known = _load()
        gone = [f for f in known if words <= _words(f["text"])] or \
               [f for f in known if len(words & _words(f["text"])) >= max(1, len(words) // 2 + 1)]
        if gone:
            ids = {f["id"] for f in gone}
            known[:] = [f for f in known if f["id"] not in ids]
            _save()
        return [f["text"] for f in gone]


def clear():
    with _lock:
        _load()[:] = []
        _save()


def relevant(query, budget_chars=PROMPT_BUDGET_CHARS):
    """The facts worth knowing for this message, within a character budget."""
    with _lock:
        known = [dict(f) for f in _load()]
    if not known:
        return []
    if sum(len(f["text"]) + 3 for f in known) <= budget_chars:
        return known
    words = _words(query)
    ranked = sorted(enumerate(known),
                    key=lambda item: (len(words & _words(item[1]["text"])), item[0]),
                    reverse=True)
    chosen, spent = [], 0
    for _position, fact in ranked:
        cost = len(fact["text"]) + 3
        if spent + cost > budget_chars:
            continue
        chosen.append(fact)
        spent += cost
    return chosen


def for_prompt(query, user_name="the user") -> str:
    """The block that goes into the brain's instructions, or ''."""
    if not enabled():
        return ""
    chosen = relevant(query)
    if not chosen:
        return ""
    lines = "\n".join(f"- {f['text']}" for f in chosen)
    return (f"\nWHAT YOU KNOW ABOUT {str(user_name).upper()}, remembered from earlier "
            f"conversations. Many are in their own words, so 'I' and 'my' in them mean "
            f"{user_name}, not you. Use it naturally; do not recite it unless asked. When it "
            f"answers a question, answer from it -- never search the web or call a tool for "
            f"something listed here:\n{lines}\n")


# ================================================================
# THE SKILLS THE BRAIN CALLS
# ================================================================
def remember(fact: str) -> str:
    """Keeps something about the user for future conversations, even after the app
    restarts. Use it when the user asks you to remember something, or tells you
    something lasting about themselves -- their name, the people in their life, their
    preferences, important dates. Write the fact as a short sentence about them, e.g.
    'Their sister is called Priya.'"""
    from pluginapi import Outcome
    saved, message = add(fact, source="assistant")
    return Outcome(message, ok=saved is not None)


def forget(what: str) -> str:
    """Forgets what you remembered about something, when the user asks you to forget
    it or says it is no longer true. Give a few words of what to forget."""
    from pluginapi import Outcome
    gone = forget_matching(what)
    if not gone:
        return Outcome(f"I don't remember anything about '{what}'.", ok=False)
    return Outcome("Forgotten: " + " ".join(gone), ok=True)


def recall(about: str = "") -> str:
    """Lists what you remember about the user, or about one subject. Use it when they
    ask what you know or remember about them."""
    from pluginapi import Outcome
    known = facts()
    if about.strip():
        words = _words(about)
        known = [f for f in known if words & _words(f["text"])] if words else known
    if not known:
        return Outcome("I don't remember anything about that yet." if about.strip()
                       else "I don't remember anything about you yet.", ok=True)
    return Outcome("What I remember:\n" + "\n".join(f"- {f['text']}" for f in known), ok=True)
