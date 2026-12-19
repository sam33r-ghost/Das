"""
================================================================
FASTPATH - the commands that should never wait for a model
================================================================
Measured, on this machine, with the real tool payload: a warm model takes
850-1200ms to decide what to do, and then the tool it picks runs in under
300ms. Almost every command is therefore mostly spent watching a language
model rediscover that "open notepad" means open notepad.

Siri does not feel instant because it has a fast model. It feels instant
because most of what you say to it never reaches one.

So this is a table of the things people actually say, matched with regular
expressions, dispatched straight to a tool. No tokens, no GPU, no network:
about fifty milliseconds end to end. Anything that does not match falls
through to the model exactly as before, which means this can only ever make
the assistant faster, never less capable.

WHY REGULAR EXPRESSIONS AND NOT A SMALL MODEL

A classifier would catch phrasings this misses. It would also put a model back
on the hot path -- the exact cost being removed -- and make the fast path
non-deterministic, so the same sentence could route differently twice. A rule
either matches or it does not, you can read the table and know what is fast,
and when a rule is wrong you can see why.

THE RULES ARE DELIBERATELY NARROW

A rule that fires when it should not is much worse than one that never fires:
the miss costs a second, the false hit does the wrong thing. So patterns are
anchored, the verbs are listed rather than guessed at, and anything with a
hint of a second clause in it ("open notepad and then...") is left to the
model, which is better at those than a regex will ever be.
"""
import re
import time

import controls
import registry


# ================================================================
# THE TABLE
# ================================================================
# Each rule: a pattern, the tool to call, and how to turn the captured groups
# into that tool's arguments. Named groups keep the mapping readable.
#
# Order matters only where two rules could match the same sentence; the first
# match wins, so the more specific pattern is listed first.
# The core table is deliberately almost empty.
#
# It used to hold every rule in the assistant -- volume, media transport, app
# launching, settings pages, web search. All of those reach tools that are now
# PLUGINS, and a rule here pointing at a tool that may not be installed is a
# rule that mostly does not fire, listed somewhere that implies it does.
#
# So a rule now lives with the capability it routes to, contributed through
# app.add_fastpath_rule and matched by _plugin_rules() below. A music plugin
# knows what "put on" means far better than the core ever could, and when it is
# uninstalled its phrasings leave with it instead of lingering here as dead
# entries.
#
# What stays in this file is the MECHANISM: cleaning the sentence, refusing
# anything compound, checking a captured name is a name and not a sentence, and
# confirming the target tool would really run before dispatching to it. Those
# apply to every rule whoever wrote it.
#
# Rules for capabilities still parked in reference/ are not listed here either.
# They come back with their plugin.
#
# The exception is memory, which is part of the core rather than a plugin.
# "remember to call mom" is a reminder, not a fact, and "forget it" means
# never mind, so neither is caught here.
RULES = [
    (r"^(?:remember|don'?t forget)\s+(?!to\b)(?:that\s+)?(?P<fact>.+)$", "remember",
     {"fact": "fact"}),
    (r"^forget\s+(?!it$|about it$|that$)(?:that\s+|about\s+)?(?P<what>.+)$", "forget",
     {"what": "what"}),
    (r"^what\s+do\s+you\s+(?:remember|know)\s+about\s+me\??$", "recall", {}),
]

_COMPILED = [(re.compile(pattern, re.IGNORECASE), tool, mapping)
             for pattern, tool, mapping in RULES]

# Phrases that mean the sentence is doing more than one thing. A rule may
# still match the first half of it, which would carry out half an instruction
# and report success -- worse than being a second slower.
_COMPOUND = re.compile(
    r"\b(?:and|then|after|before|once|when|while|unless|followed by)\b|;",
    re.IGNORECASE)

# What a captured app or window name is allowed to look like.
#
# The launch rules capture 'everything after the verb', which is right for
# 'open notepad' and disastrous for 'open the pod bay doors and let me in' --
# that matched too, and dispatched the whole sentence as an application name.
# A real name is short and contains no sentence machinery, so anything longer
# or wordier is a sentence and belongs to the model.
_MAX_NAME_WORDS = int(getattr(controls, "FASTPATH_MAX_NAME_WORDS", 4))
_NOT_A_NAME = re.compile(
    r"\b(?:me|you|my|your|it|them|us|him|her|that|this|these|those|"
    r"if|so|but|because|for|from|into|about|please)\b", re.IGNORECASE)


def _looks_like_a_name(value: str, max_words: int = None) -> bool:
    """True when a captured group is plausibly a thing, not a sentence about one."""
    value = (value or "").strip()
    limit = _MAX_NAME_WORDS if max_words is None else max_words
    if not value or len(value.split()) > limit:
        return False
    return not _NOT_A_NAME.search(value)


class Match:
    """A resolved command: which tool, which arguments, and why."""

    def __init__(self, tool, args, pattern):
        self.tool = tool
        self.args = args
        self.pattern = pattern

    def __repr__(self):
        return f"<fastpath {self.tool}({self.args})>"


def _clean(text: str) -> str:
    """Strips the politeness and punctuation people speak but do not mean."""
    text = (text or "").strip()
    text = re.sub(r"^(?:hey\s+|ok\s+|okay\s+)?" + re.escape(controls.WAKE_WORD) + r"[,\s]+",
                  "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:please|can you|could you|would you|i want you to|"
                  r"i(?:'d| would)\s+like\s+you\s+to)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:please|for me|thanks|thank you)$", "", text, flags=re.IGNORECASE)
    return text.strip().strip(".!").strip()


def resolve(text: str):
    """
    The tool this sentence obviously means, or None to let the model decide.

    None is the safe answer and is returned freely: for anything compound, for
    anything whose tool is switched off or unapproved, and for everything the
    table does not cover. The cost of returning None is one second. The cost of
    returning the wrong thing is doing the wrong thing.
    """
    if not getattr(controls, "FASTPATH_ENABLED", True):
        return None

    cleaned = _clean(text)
    if not cleaned or _COMPOUND.search(cleaned):
        return None

    for pattern, tool_name, mapping in list(_COMPILED) + _plugin_rules():
        found = pattern.match(cleaned)
        if not found:
            continue

        # Only dispatch to something that would really run. A disabled or
        # unapproved tool must fall through, or the fast path would answer
        # with the approval message instead of doing the job. Falling through
        # means trying the next rule, not giving up: another plugin's rule for
        # the same sentence may point at something that is running.
        tool = registry.get(tool_name)
        if tool is None or not tool.runnable:
            continue

        args = {}
        rejected = False
        for argument, group in mapping.items():
            try:
                value = found.group(group)
            except (IndexError, re.error):
                value = None
            if not value:
                continue
            value = value.strip()
            # A URL or a search query may be as long as it likes; a name of a
            # thing to open, close or switch to may not.
            # A song title may be longer than an app name -- 'bohemian rhapsody
            # by queen' is five words -- but it is still a name, not a sentence.
            limit = 6 if argument == "query" else _MAX_NAME_WORDS
            if argument in ("target", "name", "app_name", "title_keyword", "query") \
                    and not _looks_like_a_name(value, limit):
                rejected = True
                break
            args[argument] = value

        if rejected:
            # This rule's capture is a sentence, not a name -- which says the
            # rule was wrong for it, not that every rule is. A more specific
            # rule from another plugin may still fit ("open the page for X"
            # after the launcher's "open X" turned it down).
            continue

        return Match(tool_name, args, pattern.pattern)

    return None



def run(text: str):
    """
    Carries out a command if the table knows it. Returns (reply, seconds) or None.

    The timing comes back with the result so the dashboard can show what the
    fast path actually saved, rather than everyone taking it on trust.
    """
    match = resolve(text)
    if match is None:
        return None

    from agent import call_tool

    function = registry.FUNCTIONS.get(match.tool)
    if function is None:
        return None

    started = time.time()
    # The result itself, not str() of it: an Outcome says whether it worked,
    # and a command that failed is handed on to be done another way.
    result = call_tool(match.tool, function, dict(match.args))
    return result, time.time() - started


def explain(text: str) -> str:
    """Says whether a sentence is on the fast path, for tuning the table."""
    match = resolve(text)
    if match is None:
        cleaned = _clean(text)
        if _COMPOUND.search(cleaned):
            return f"'{cleaned}' does more than one thing, so the model handles it."
        return f"'{cleaned}' is not in the fast path -- the model will handle it."
    return f"'{_clean(text)}' -> {match.tool}({match.args}) with no model call."


# ================================================================
# RULES CONTRIBUTED BY PLUGINS
# ================================================================
# The table above covers the core. A plugin knows its own phrasings far better
# than the core ever could -- a music plugin knows what "put on" means -- so it
# contributes rules through app.add_fastpath_rule and they are matched here,
# after the built-in table, with exactly the same safety checks applied.
#
# Compiled lazily and cached against the set of installed plugins, because
# plugins load after this module is imported and can be enabled or disabled
# while the assistant is running.
_plugin_cache_key = None
_plugin_compiled = []


def _plugin_rules():
    global _plugin_cache_key, _plugin_compiled
    try:
        import registry
        plugins = registry.PLUGINS
    except Exception:
        return []

    key = tuple(sorted(plugins))
    if key == _plugin_cache_key:
        return _plugin_compiled

    compiled = []
    for plugin_id, app in sorted(plugins.items()):
        for pattern, tool_name, argmap in getattr(app, "_fastpath_rules", []):
            try:
                compiled.append((re.compile(pattern, re.IGNORECASE), tool_name, argmap))
            except re.error as e:
                print(f"[Fastpath] {plugin_id} contributed an unusable pattern "
                      f"{pattern!r}: {e}")
    _plugin_cache_key, _plugin_compiled = key, compiled
    return compiled
