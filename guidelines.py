"""
================================================================
GUIDELINES - how each kind of job is done, consulted at every decision
================================================================
Give a model forty skills and a sentence and it will pick something. A small
one picks plausibly and stops at the first thing that goes wrong. Asked to
play a song on a PC without Spotify, it tried Spotify, read "not installed",
and reported that as the answer. Nothing it had been told said that a song can
be played four ways, which to prefer, or that "not installed" means "take the
next one".

This is where that knowledge lives. Every kind of job has a guideline, a short
Markdown file in guidelines/ with up to five parts:

    Do it like this     the right skills, in order, with their arguments
    If it fails         the other routes to the same result, best first
    Done means          what is true when it really worked
    Never               the mistakes that look reasonable and are not
    Ask the user when   what only they can answer

Guidelines are not left for the model to look up, because a small model does
not look things up. They are chosen for the request in front of it and handed
over at every point where a decision is made:

    the brain           core.md, plus the guidelines for this request
    the planner         planning.md, plus the same, plus what already failed
    each task step      the guideline for that step
    the auditor         auditing.md, plus the guideline's "Done means"
    a failed skill      its guideline's "If it fails", attached to the result

The skills a chosen guideline names are added to the skills offered for the
turn, so the advice and the means to follow it arrive together.

WHERE THEY COME FROM

    guidelines/                  shipped with Das
    plugins/<id>/guidelines.md   a plugin's own (or plugins/<id>/guidelines/*.md),
                                 read while the plugin is running and covered by
                                 its approval, like its code
    config/guidelines/           yours; a file with the same id as a shipped
                                 one replaces it

A line naming a skill that is not installed is dropped before any model sees
it, and the list is numbered again, so a guideline only offers routes that
exist on this PC. Older plugin playbooks (app.add_playbook) are read as
guidelines too, and left out when a guideline already covers their skills.
"""
import os
import re
import threading

import controls
import prefs

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
CORE_DIR = os.path.join(PROJECT_DIR, "guidelines")
USER_DIR = os.path.join(prefs.CONFIG_DIR, "guidelines")

# Read by one kind of reader each, whatever the request: how to decide and
# recover (the brain), how to plan (the planner), how to judge (the auditor).
ALWAYS = ("core", "planning", "auditing")

# Section headings a guideline may use, and the key each is kept under.
_SECTIONS = {
    "do it like this": "steps",
    "if it fails": "fallbacks",
    "stop when": "stop",
    "done means": "done",
    "never": "never",
    "ask the user when": "ask",
}

# How each section is introduced when it is handed to a model.
_LEADS = {
    "steps": "Do it like this:",
    "fallbacks": "If that does not work, take the next of these, in order:",
    "stop": "Stop and tell the user when:",
    "done": "It is done when:",
    "never": "Never:",
    "ask": "Ask the user first when:",
}

# Used when guidelines/core.md is missing, so the brain still knows the two
# rules that matter most.
_FALLBACK_CORE = (
    "- One action that one skill can do: call that skill. Several actions, or an action "
    "that needs looking first: call run_task with the user's request word for word.\n"
    "- When a skill fails, read why and reach the same result another way. Never repeat a "
    "call that failed, and stop only after two or three different routes have failed.\n"
    "- Say something is done only when a skill said it worked.")

_lock = threading.RLock()
_cache = {"key": None, "items": []}


class Guideline:
    """One kind of job: when it applies, the skills it uses, and what to do."""

    __slots__ = ("id", "title", "when", "tools", "sections", "order", "source", "path",
                 "priority", "avoid", "sites")

    def __init__(self, ident, title, when=(), tools=(), sections=None, order=(),
                 source="core", path="", priority=0, avoid=(), sites=()):
        self.id = ident
        self.title = title
        self.when = list(when)
        self.tools = list(tools)
        self.sections = dict(sections or {})
        self.order = list(order) or list(self.sections)
        self.source = source
        self.path = path
        self.priority = priority
        self.avoid = list(avoid)            # skills a step doing this job is not offered
        self.sites = list(sites)            # web addresses this is the know-how for

    def as_dict(self):
        return {"id": self.id, "title": self.title, "when": list(self.when),
                "tools": list(self.tools), "avoid": list(self.avoid), "sites": list(self.sites),
                "source": self.source, "path": self.path}

    def __repr__(self):
        return f"<Guideline {self.id} ({self.source})>"


# ================================================================
# READING THE FILES
# ================================================================
_FRONT_MATTER = re.compile(r"\A\ufeff?\s*---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)",
                           re.DOTALL)
_HEADING = re.compile(r"^#{2,4}\s+(.+?)\s*$")


def parse(text, source="core", path=""):
    """A Guideline from the text of one file, or None when it has no header."""
    text = str(text or "")
    match = _FRONT_MATTER.match(text)
    if not match:
        return None
    header = {}
    for line in match.group(1).splitlines():
        key, separator, value = line.partition(":")
        if separator:
            header[key.strip().lower()] = value.strip()

    stem = os.path.splitext(os.path.basename(path or ""))[0]
    ident = re.sub(r"[^a-z0-9_-]", "", (header.get("id") or stem).lower())
    if not ident:
        return None

    sections, order, current = {}, [], "intro"
    for raw in text[match.end():].splitlines():
        line = raw.rstrip()
        if line.startswith("# "):
            continue                    # the document's own title
        heading = _HEADING.match(line)
        if heading:
            name = heading.group(1).strip().rstrip(":").strip()
            current = _SECTIONS.get(name.lower(), name)
            if current not in order:
                order.append(current)
            continue
        sections.setdefault(current, []).append(line)

    for key in list(sections):
        lines = sections[key]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if not lines:
            del sections[key]
    if "intro" in sections:
        order.insert(0, "intro")
    order = [key for key in order if key in sections]

    when = [w.strip().lower() for w in header.get("when", "").split(",") if w.strip()]
    tools = [t for t in re.split(r"[,\s]+", header.get("tools", "")) if t]
    avoid = [t for t in re.split(r"[,\s]+", header.get("avoid", "")) if t]
    sites = [t.lower().removeprefix("www.") for t in re.split(r"[,\s]+", header.get("sites", "")) if t]
    try:
        priority = int(header.get("priority") or 0)
    except ValueError:
        priority = 0
    title = header.get("title") or ident.replace("-", " ").capitalize()
    return Guideline(ident, title, when, tools, sections, order, source, path, priority, avoid,
                     sites)


def _read(path, source):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            found = parse(handle.read(), source, path)
    except Exception as e:
        print(f"[Guidelines] could not read {path}: {e}")
        return None
    if found is None:
        print(f"[Guidelines] {os.path.basename(path)} has no '---' header, so it was skipped")
    return found


def _files(folder):
    try:
        return sorted(os.path.join(folder, name) for name in os.listdir(folder)
                      if name.lower().endswith(".md") and name.lower() != "readme.md")
    except OSError:
        return []


def plugin_files(folder):
    """The guideline files a plugin folder ships: guidelines.md, or guidelines/*.md."""
    found = []
    single = os.path.join(folder, "guidelines.md")
    if os.path.isfile(single):
        found.append(single)
    return found + _files(os.path.join(folder, "guidelines"))


def _registry():
    try:
        import registry
        return registry
    except Exception:
        return None


def _plugin_sources():
    """(plugin id, guideline files, playbooks) for every plugin that is running."""
    registry = _registry()
    plugins = dict(getattr(registry, "PLUGINS", None) or {}) if registry else {}
    found = []
    for plugin_id, app in sorted(plugins.items()):
        folder = getattr(app, "folder", "") or ""
        found.append((plugin_id, plugin_files(folder) if folder else [],
                      list(getattr(app, "_playbooks", None) or [])))
    return found


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-") or "playbook"


def _from_playbook(book, plugin_id):
    """A playbook (app.add_playbook) is a guideline with only its steps."""
    guidance = str(book.get("guidance") or "")
    registry = _registry()
    names = set(getattr(registry, "_TOOLS", None) or {}) | \
        set(getattr(registry, "FUNCTIONS", None) or {}) if registry is not None else set()
    # Skills, not every snake_case word: 'app_name' is an argument.
    tools = sorted(name for name in set(_SNAKE.findall(guidance)) | set(_CALL.findall(guidance))
                   if name in names)
    return Guideline(f"{plugin_id}-{_slug(book.get('name'))}",
                     str(book.get("name") or "playbook").capitalize(),
                     when=book.get("triggers") or [], tools=tools,
                     sections={"steps": guidance.splitlines()}, order=["steps"],
                     source=f"playbook:{plugin_id}")


def load():
    """Every guideline in force: the shipped ones, the plugins', then yours."""
    core_files = _files(CORE_DIR)
    user_files = _files(USER_DIR)
    plugins = _plugin_sources()
    every_file = core_files + [p for _id, files, _books in plugins for p in files] + user_files
    stamps = []
    for path in every_file:
        try:
            stamps.append((path, os.path.getmtime(path)))
        except OSError:
            pass
    key = (tuple(stamps), tuple((plugin_id, tuple(b.get("name") for b in books))
                                for plugin_id, _files_, books in plugins))

    with _lock:
        if _cache["key"] == key:
            return list(_cache["items"])
        items = {}
        for path in core_files:
            found = _read(path, "core")
            if found is not None:
                items[found.id] = found
        for plugin_id, files, books in plugins:
            for path in files:
                found = _read(path, f"plugin:{plugin_id}")
                if found is None or found.id in ALWAYS:
                    # How Das decides, plans and judges is not a plugin's to
                    # rewrite, however well meant.
                    continue
                if found.id in items:
                    found.id = f"{plugin_id}-{found.id}"
                items.setdefault(found.id, found)
            for book in books:
                found = _from_playbook(book, plugin_id)
                items.setdefault(found.id, found)
        for path in user_files:
            found = _read(path, "yours")
            if found is not None:
                items[found.id] = found         # yours win, even over the shipped ones
        _cache.update(key=key, items=list(items.values()))
        return list(_cache["items"])


def get(ident):
    return next((g for g in load() if g.id == ident), None)


# ================================================================
# ONLY WHAT IS INSTALLED
# ================================================================
# A guideline names skills from several plugins. Any line that names one that
# is not installed, switched off or waiting for approval is left out, because
# a model told to call a skill that is not there either invents it or gives up.
_ITEM_START = re.compile(r"^\s{0,3}(?:[-*]|\d+[.)])\s+")
_NUMBERED = re.compile(r"^(\s{0,3})\d+([.)])\s+")
_CALL = re.compile(r"\b([a-z][a-z0-9_]*)\s*\(")
_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")


def known_tools(items=None):
    """Every skill name a guideline might mention, whether it is installed or not."""
    names = set()
    registry = _registry()
    if registry is not None:
        names |= set(getattr(registry, "_TOOLS", None) or {})
        names |= set(getattr(registry, "FUNCTIONS", None) or {})
    for guideline in (items if items is not None else load()):
        names |= set(guideline.tools)
    return names


def available(name) -> bool:
    """True when a skill is installed, switched on and approved."""
    registry = _registry()
    if registry is None or name not in (getattr(registry, "FUNCTIONS", None) or {}):
        return False
    try:
        return bool(registry.runnable(name))
    except Exception:
        return True


def mentioned(text, known):
    """The skills a piece of text names: name(...) calls and known snake_case names."""
    names = set(_CALL.findall(text or "")) | set(_SNAKE.findall(text or ""))
    return {name for name in names if name in known}


def _items(lines):
    """Lines grouped into items: a bullet or number with its indented continuation."""
    items = []
    for line in lines:
        continues = (items and line.strip() and not _ITEM_START.match(line)
                     and line[:1] in (" ", "\t"))
        if continues:
            items[-1].append(line)
        else:
            items.append([line])
    return items


def _filtered(lines, known):
    """The lines whose skills are all available, with the numbering made good."""
    kept = []
    for item in _items(lines):
        if any(not available(name) for name in mentioned(" ".join(item), known)):
            continue
        kept.extend(item)
    number, out = 0, []
    for line in kept:
        numbered = _NUMBERED.match(line)
        if numbered:
            number += 1
            line = f"{numbered.group(1)}{number}{numbered.group(2)} {line[numbered.end():]}"
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return out


def render(guideline, parts=None, heading=True, known=None) -> str:
    """The guideline as a model is shown it, with only the skills this PC has."""
    if guideline is None:
        return ""
    known = known if known is not None else known_tools()
    chunks = []
    for part in parts or guideline.order:
        lines = _filtered(guideline.sections.get(part) or [], known)
        if not any(line.strip() for line in lines):
            continue
        lead = _LEADS.get(part, "" if part == "intro" else f"{part}:")
        chunks.append((lead + "\n" if lead else "") + "\n".join(lines).strip())
    if not chunks:
        return ""
    body = "\n".join(chunks)
    return f"## {guideline.title}\n{body}" if heading else body


def usable(guideline, known=None) -> bool:
    """A job guideline is only worth sending when some of its steps can be done here."""
    if guideline.id in ALWAYS:
        return True
    known = known if known is not None else known_tools()
    steps = guideline.sections.get("steps") or []
    return any(line.strip() for line in _filtered(steps, known))


# ================================================================
# WHICH GUIDELINES FOR THIS REQUEST
# ================================================================
def _words(text):
    words = set(re.findall(r"[a-z0-9]+", text))
    return words | {w[:-1] for w in words if len(w) > 3 and w.endswith("s")}


def _matches(trigger, lowered, words) -> bool:
    if re.fullmatch(r"[a-z0-9]+", trigger):
        return trigger in words or (len(trigger) > 3 and trigger.rstrip("s") in words)
    return re.search(r"(?<![a-z0-9])" + re.escape(trigger) + r"(?![a-z0-9])",
                     lowered) is not None


def _text_score(guideline, lowered, words) -> int:
    score = 0
    for trigger in guideline.when:
        if _matches(trigger, lowered, words):
            score += 3 if not re.fullmatch(r"[a-z0-9]+", trigger) else 2
    named = sum(1 for tool in guideline.tools
                if re.search(r"(?<![a-z0-9_])" + re.escape(tool) + r"(?![a-z0-9_])", lowered))
    score += 3 * min(named, 2)
    return score + guideline.priority if score else 0


def _covered(playbook, others) -> bool:
    """
    A playbook adds nothing when the guidelines already cover most of its skills.

    The official plugins' playbooks predate the guidelines and now say less,
    and sometimes the opposite ("app_search for a song" next to "play_music,
    then YouTube"). Two procedures for one job is worse than one.
    """
    own = set(playbook.tools)
    if not own:
        return False
    covered = set()
    for other in others:
        covered |= set(other.tools)
    return len(own & covered) * 2 > len(own)


def select(text, used_tools=(), keep=(), limit=2):
    """
    The job guidelines for a piece of text, best first.

    Chosen by what it says. A short follow-up that names nothing ("no, the
    other one", "try YouTube instead") also gets the guidelines of the turn
    before it -- keep is their ids, used_tools the skills that turn used --
    because it is about the same job.
    """
    lowered = " " + " ".join(str(text or "").lower().split()) + " "
    words = _words(lowered)
    known = known_tools()
    usable_now = [g for g in load() if g.id not in ALWAYS and usable(g, known)]
    # A playbook is used only for a job the guidelines do not cover.
    proper = [g for g in usable_now if not g.source.startswith("playbook:")]
    candidates = proper + [g for g in usable_now
                           if g.source.startswith("playbook:") and not _covered(g, proper)]

    scored = []
    for position, guideline in enumerate(candidates):
        score = _text_score(guideline, lowered, words)
        if score >= 2:
            scored.append((-score, -guideline.priority, position, guideline))
    scored.sort(key=lambda entry: entry[:3])

    # ...and only when it fits the request better than any guideline does.
    best = max((-entry[0] for entry in scored if entry[3] in proper), default=0)
    ranked = [entry[3] for entry in scored if entry[3] in proper or -entry[0] > best]
    chosen = ranked[:limit]

    short = len(lowered.split()) <= 8
    if len(chosen) < limit and (short or not chosen):
        used = set(used_tools or ())
        carried = [g for g in candidates if g.id in set(keep or ())]
        carried += [g for g in proper if used & set(g.tools[:4]) and g not in carried]
        for guideline in carried:
            if guideline not in chosen and len(chosen) < limit:
                chosen.append(guideline)
    return chosen


def governing(tool, text=""):
    """The guideline that owns a skill: the one listing it earliest, then the best match."""
    lowered = " " + " ".join(str(text or "").lower().split()) + " "
    words = _words(lowered)
    best, best_key = None, None
    for guideline in load():
        if guideline.id in ALWAYS or tool not in guideline.tools:
            continue
        key = (-_text_score(guideline, lowered, words), guideline.tools.index(tool))
        if best_key is None or key < best_key:
            best, best_key = guideline, key
    return best


def tools_for(chosen, first=6, others=4):
    """The skills the chosen guidelines rely on, to be offered alongside them."""
    names = []
    for position, guideline in enumerate(chosen):
        wanted = first if position == 0 else others
        for tool in guideline.tools:
            if wanted <= 0:
                break
            if tool not in names and available(tool):
                names.append(tool)
                wanted -= 1
    return names


# ================================================================
# WHAT EACH READER IS GIVEN
# ================================================================
def _budget(cloud=False):
    if cloud:
        return int(getattr(controls, "CLOUD_GUIDELINE_BUDGET_CHARS", 7200))
    return int(getattr(controls, "GUIDELINE_BUDGET_CHARS", 7200))


def _domain_block(chosen, parts, spent, budget, known):
    blocks, shown = [], []
    for guideline in chosen:
        text = render(guideline, parts, known=known)
        if spent + len(text) > budget and shown:
            text = render(guideline, ("steps", "fallbacks"), known=known)
            if spent + len(text) > budget:
                continue
        if text:
            blocks.append(text)
            shown.append(guideline)
            spent += len(text)
    return blocks, shown


_BRAIN_PARTS = ("intro", "steps", "fallbacks", "stop", "ask", "never")


def brain_blocks(prompt, used_tools=(), keep=(), cloud=False, chosen=None):
    """
    (standing rules, rules for this request, guidelines used) for the brain.

    Two blocks, because they belong in different places: the standing rules
    are the same on every message and go straight after the brain's identity,
    so a local model can keep that part of the prompt cached from one message
    to the next; the request's guidelines change, and go last.

    chosen is the result of select() when the caller already has it -- the
    turn picks its guidelines first so their skills can be offered with them.
    """
    known = known_tools()
    core = get("core")
    head = render(core, heading=False, known=known) if core else _FALLBACK_CORE
    if chosen is None:
        chosen = select(prompt, used_tools, keep, limit=3 if cloud else 2)
    blocks, shown = _domain_block(chosen, _BRAIN_PARTS, len(head), _budget(cloud), known)
    standing = "\n\nHOW YOU WORK -- your standing guidelines:\n" + head
    request = ("\n\nGUIDELINES FOR THIS REQUEST -- this is how this job is done here. "
               "Follow them:\n\n" + "\n\n".join(blocks)) if blocks else ""
    return standing, request, shown


def for_brain(prompt, used_tools=(), keep=(), cloud=False, chosen=None):
    """(instructions, guidelines used): both of brain_blocks' blocks, in order."""
    standing, request, shown = brain_blocks(prompt, used_tools, keep, cloud, chosen)
    return standing + request, shown


def for_planner(goal, cloud=False, limit=2):
    """(instructions, guidelines used) for writing or rewriting a plan."""
    known = known_tools()
    planning = render(get("planning"), heading=False, known=known)
    chosen = select(goal, limit=3 if cloud else limit)
    blocks, shown = _domain_block(chosen, _BRAIN_PARTS, len(planning), _budget(cloud), known)
    text = ("HOW TO PLAN:\n" + planning + "\n\n") if planning else ""
    if blocks:
        text += "GUIDELINES FOR THIS JOB -- plan by them:\n\n" + "\n\n".join(blocks)
    else:
        text += "No guideline covers this job. Keep the plan short and concrete."
    return text, shown


def for_step(text, tool=None):
    """(guidance, guidelines used) for carrying out one step of a task."""
    known = known_tools()
    chosen = select(f"{text} {tool or ''}", limit=1)
    if not chosen and tool:
        owner = governing(tool, text)
        chosen = [owner] if owner else []
    if not chosen:
        return "", []
    return render(chosen[0], ("steps", "never"), known=known), chosen


def for_site(url, goal="", limit=2) -> str:
    """
    What the guidelines know about a website, for the navigator working on it:
    the guidelines whose `sites` include the page's address, or a site the goal
    names ("... on YouTube" before the browser is even there).
    """
    from urllib.parse import urlparse
    try:
        host = (urlparse(str(url or "")).hostname or "").lower().removeprefix("www.")
    except ValueError:
        host = ""
    lowered = str(goal or "").lower()
    found = []
    for guideline in load():
        if not guideline.sites:
            continue
        on_it = any(host == site or host.endswith("." + site) for site in guideline.sites)
        named = any(re.search(r"\b" + re.escape(site.split(".")[0]) + r"\b", lowered)
                    for site in guideline.sites)
        if on_it or named:
            found.append((0 if on_it else 1, guideline))
    found.sort(key=lambda pair: pair[0])
    known = known_tools()
    return "\n".join(render(g, ("intro", "steps", "never"), heading=False, known=known)
                     for _rank, g in found[:limit]).strip()


def avoided(chosen) -> set:
    """
    The skills a task step following this guideline is not offered at all.

    A "Never" line is advice, and a small model does not always take it: told
    never to use the desktop skills on a web page, it clicked GitHub's results
    with one anyway. For a single step, whose job is known, the skill is
    simply not there to choose. (Not for the brain's turn, which may be doing
    two jobs at once.)
    """
    if not chosen:
        return set()
    first = chosen[0]
    return set(first.avoid) - set(first.tools)


def for_audit(text, tool=None):
    """How to judge a step, and what 'done' means for this kind of job."""
    known = known_tools()
    rules = render(get("auditing"), heading=False, known=known)
    owner = governing(tool, text) if tool else None
    if owner is None:
        picked = select(text, limit=1)
        owner = picked[0] if picked else None
    done = render(owner, ("done",), heading=False, known=known) if owner else ""
    return "\n".join(part for part in (rules, done) if part)


def _section_items(guideline, part, known=None):
    lines = _filtered(guideline.sections.get(part) or [], known or known_tools())
    return [" ".join(piece.strip() for piece in item)
            for item in _items([line for line in lines if line.strip()])]


def fallbacks_for(tool, text=""):
    """The other routes, best first, when a skill has failed at its job."""
    owner = governing(tool, text)
    return _section_items(owner, "fallbacks") if owner is not None else []


def stops_for(tool):
    """
    The "Stop when" lines that name this skill: failures that are the answer.

    "Close Spotify" when Spotify is not running has nothing left to try, and
    the routes for opening an app are no help at all.
    """
    known = known_tools()
    found = []
    for guideline in load():
        for item in _section_items(guideline, "stop", known):
            if tool in mentioned(item, known) and item not in found:
                found.append(item)
    return found


def worth_escalating(tool, result, text="") -> bool:
    """
    True when a failure of this skill should be worked around rather than reported.

    Only when a guideline knows other routes for it, the failure is not one
    nothing can fix, and no guideline says that this failure is where to stop.
    """
    if is_final(result) or stops_for(tool):
        return False
    return bool(fallbacks_for(tool, text))


# Failures that no other route can fix: a refusal by the guard, a skill
# waiting for approval, something switched off, or the user saying stop.
_FINAL = re.compile(
    r"^\s*refused:|has not been approved|waiting for (?:approval|review)|is switched off|"
    r"cancelled|stopped by the user|permission denied|access is denied",
    re.IGNORECASE | re.MULTILINE)


def is_final(result) -> bool:
    """True when a failure is one that trying another way cannot fix."""
    return bool(_FINAL.search(str(result or "")))


NOTE_MARK = "\n\n[That did not work, so the job is not done."


def recovery_note(tool, result, text="") -> str:
    """
    What is added to a failed skill's result before the brain reads it.

    A small model reads "Spotify is not installed" as the answer to give. Put
    the next route right under the failure and it reads that as the next thing
    to do.
    """
    if is_final(result):
        return ""
    stops = stops_for(tool)
    if stops:
        return (NOTE_MARK + " The guidelines say this is where to stop:\n"
                + "\n".join(stops[:2]) + "]")
    routes = fallbacks_for(tool, text)
    note = NOTE_MARK + " Do not report this yet."
    if routes:
        note += " The guidelines' next routes, in order:\n" + "\n".join(routes[:3])
    note += ("\nIf the route you take needs more than one step, call run_task with the "
             "user's request.]")
    return note


def strip_note(text) -> str:
    """A skill's result without the note added for the turn it failed in."""
    text = str(text or "")
    cut = text.find(NOTE_MARK)
    return text if cut < 0 else text[:cut]


# ================================================================
# FOR PEOPLE
# ================================================================
def catalogue():
    """
    Every guideline in force, for the Settings page: the standing ones first,
    then the jobs. A playbook the guidelines already cover is left out -- it is
    never used, and listing it would say otherwise.
    """
    found = load()
    proper = [g for g in found if not g.source.startswith("playbook:")]
    used = [g for g in found if g in proper or not _covered(g, proper)]
    return [g.as_dict() for g in sorted(
        used, key=lambda g: (ALWAYS.index(g.id) if g.id in ALWAYS else len(ALWAYS),
                             g.source.startswith("playbook:"), g.title.lower()))]


def explain(text) -> str:
    """Which guidelines a request would be given, for tuning the triggers."""
    chosen = select(text)
    if not chosen:
        return f"'{text}' matches no guideline -- only the core rules apply."
    return f"'{text}' -> " + ", ".join(f"{g.title} ({g.id})" for g in chosen)
