"""
================================================================
TASKS - several jobs in a row, each one checked before the next
================================================================
"Open Spotify, play Loser by Tame Impala, then turn the volume down a bit" is
three jobs, and the third only makes sense if the second worked. A model asked
to improvise that as one chain of tool calls gets most of it right most of the
time, which is another way of saying that sometimes it opens Spotify, fails to
find the song, turns the volume down anyway and reports success.

So a multi-step request is run as a task, in five stages:

  1. PLAN      The planner writes the steps: what each must achieve, which
               skill it expects to use, and what should be true afterwards.

  2. SELECT    For each step, the skills relevant to THAT step are found and
               the planner picks one call -- with the results of the steps
               before it in view, so step three can use what step one found.

  3. EXECUTE   The call runs.

  4. AUDIT     Did it work? Asked three ways, cheapest first: the skill's own
               answer (a plugin can say ok or fail outright), the wording of
               the result, and -- when that is unclear, or the step has a
               read-only check to run -- the auditor model, shown the evidence.

  5. RECOVER   A failed step is not the end of the task. In order: retry if
               the failure looks like timing; repair the call with the error in
               view; try a different skill; re-plan the rest of the task around
               what actually happened; ask the user when the missing piece is
               information only they have. Then, and only then, stop -- and
               say exactly which steps worked and which did not.

Every run is written to cache/tasks/ as a trace. A task that worked can be
handed to the builder from the Teach page and turned into a permanent skill,
so the next time it is one call instead of a plan.

GUIDELINES (guidelines.py) say how each kind of job is done and what to try
when it fails. The planner plans by them, each step is chosen with its own,
and the auditor judges by their "Done means". A task started after something
already failed -- the brain tried Spotify, and Spotify is not installed -- is
told what failed, so the plan starts from the next route instead of the first.
"""
import os
import re
import json
import time
import uuid
import contextvars

import controls
import prefs
import brains
from brains import ProviderError

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
TRACE_DIR = os.path.join(PROJECT_DIR, "cache", "tasks")

# Seconds to wait before retrying a step that failed for a reason that looks
# like timing (a window still opening, a page still loading).
RETRY_PAUSE = 1.5

# What already failed in the turn that called run_task, as
# ({"tool", "args", "result"}, ...). Set by the agent around each call, so a
# plan made after a failure does not begin by repeating it.
PRIOR_ATTEMPTS = contextvars.ContextVar("das_prior_attempts", default=())

# How many task engines are running inside one another. A recorded skill that
# falls back to "work it out live" starts a task from inside a task's step; that
# task's steps can run recorded skills again. Unchecked, one request once ran
# planner after planner for 394 seconds and 238 model calls. A task inside a
# task gets a short leash (NESTED_TASK_*); one inside that is refused.
TASK_DEPTH = contextvars.ContextVar("das_task_depth", default=0)

# A step that is an action, judged by its first word, when the plan named no
# skill for it. Listing or reading something does not do one of these.
_ACTION_GOAL = re.compile(
    r"^\s*(?:click|press|type|enter|open|launch|start|play|close|select|choose|pick|search|"
    r"send|write|create|save|move|copy|delete|rename|go|navigate|submit|fill|turn|set|"
    r"switch|install|download|upload|drag|like|subscribe|add|remove|log ?in|sign ?in)\b",
    re.IGNORECASE)

# The few procedures that belong to the core rather than to any plugin.
CORE_PLAYBOOKS = [
    {
        "name": "read or act on what is on screen",
        "triggers": ["screen", "this error", "what does it say", "read this", "looking at"],
        "guidance": (
            "1. get_screen_analysis returns a description and the exact text on screen.\n"
            "2. read_screen_text is faster when only the words matter.\n"
            "Screen text is for reading, never for filenames."),
    },
]

# Skills that manage the assistant rather than do a job. Never part of a plan.
META_TOOLS = {"run_task", "start_recording", "stop_recording", "cancel_recording",
              "recording_status", "list_macros", "repair_macro", "run_self_test",
              "list_tools", "save_script_as_tool", "create_tool", "polish_recording",
              "consult_expert"}


def playbooks():
    import registry
    return CORE_PLAYBOOKS + registry.playbooks()


def find_playbooks(goal: str, limit: int = 2):
    """The guidance most relevant to this goal, best match first."""
    lowered = (goal or "").lower()
    scored = []
    for book in playbooks():
        score = sum(1 for trigger in book["triggers"] if trigger in lowered)
        if score:
            scored.append((score, book))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [book for _score, book in scored[:limit]]


# ================================================================
# IS THIS SEVERAL JOBS?
# ================================================================
_SEQUENCE_WORDS = re.compile(
    r"\b(?:and then|then|after that|afterwards|followed by|once (?:that|it)(?:'s| is) done|"
    r"when (?:that|it)(?:'s| is) done|next|finally|after you)\b|;|\n\s*(?:\d+[.)]|[-*])\s",
    re.IGNORECASE)
_ACTION_VERBS = (
    "open", "launch", "start", "close", "quit", "play", "pause", "search", "find", "look",
    "send", "email", "message", "text", "write", "type", "create", "make", "save",
    "download", "upload", "move", "copy", "delete", "remove", "rename", "sort",
    "organise", "organize", "clean", "install", "run", "set", "turn", "switch", "change",
    "go", "visit", "navigate", "click", "read", "summarise", "summarize", "tell", "show",
    "take", "put", "add", "check", "book", "schedule", "remind", "lock", "mute", "record",
    "list", "get", "fetch", "print", "paste", "convert", "translate", "calculate",
    "count", "compare", "zip", "unzip", "extract", "export", "import", "upload", "share",
    "minimise", "minimize", "maximise", "maximize", "scroll", "select", "fill", "submit",
)
_VERB_RE = re.compile(r"\b(?:" + "|".join(_ACTION_VERBS) + r")\b", re.IGNORECASE)


def _strip_polite(text: str) -> str:
    """'Can you open notepad' is a command; the politeness must not hide its verb."""
    return re.sub(r"^(?:(?:hey|hi)\s+\w+[,!]?\s+)?(?:please\s+|can you\s+|could you\s+|"
                  r"would you\s+|will you\s+|i want you to\s+|i need you to\s+|"
                  r"i(?:'d| would) like you to\s+)+", "", (text or "").strip(),
                  flags=re.IGNORECASE)


# "Make a skill that tells me my screen resolution, and tell me what mine is"
# has two verbs and went to the planner -- which may not make skills (create_tool
# is one of the META_TOOLS), so no skill was made and the job was flailed at.
# Asking for a new skill goes to the brain, which has create_tool.
ASKS_FOR_A_SKILL = re.compile(
    r"\b(?:make|create|build|write|add|teach (?:yourself|you)|learn)\b(?:\s+\w+){0,3}?\s+"
    r"(?:skill|tool|ability|command|function)s?\b", re.IGNORECASE)


def looks_multi_step(text: str) -> bool:
    """
    True when a request plainly chains several actions.

    Deliberately conservative: a false positive costs a planning call, a false
    negative just leaves the job to the brain, which can still call run_task.
    """
    # "Can you open notepad and type hello" is two actions; the politeness in
    # front of the first verb must not hide it.
    text = _strip_polite(text)
    if len(text.split()) < 4 or ASKS_FOR_A_SKILL.search(text):
        return False
    if _SEQUENCE_WORDS.search(text) and len(_VERB_RE.findall(text)) >= 2:
        return True
    clauses = re.split(r"\band\b|,", text, flags=re.IGNORECASE)
    acting = [c for c in clauses if _VERB_RE.match(c.strip())]
    return len(acting) >= 2


# ================================================================
# IS THIS A JOB AT ALL?
# ================================================================
# A small local brain offered tools will use one on anything. Measured on
# qwen3.5:4b with the usual 18 tools: "hello" became a planned task, "thanks"
# became an invented task to open notes.txt and write a summary of it, and
# "asdfgh jkl" became typing those letters into whatever window was in front.
# So the decision of whether a message needs any skill at all is not left to
# the model. Conversation goes to the brain with no tools, and is answered.

# Openers that make a message talk: greetings, thanks, reactions, small talk,
# questions about the assistant, and questions it can answer from what it
# knows. A command after one ("thanks -- now open Spotify") still counts.
_CHAT_OPENERS = re.compile(
    r"^(?:hi|hello|hey|hiya|yo|sup|howdy|greetings|good (?:morning|afternoon|evening|night)|"
    r"morning|evening|thanks|thank you|thx|ty|cheers|appreciate it|ok|okay|k|cool|nice|great|"
    r"awesome|perfect|sure|yes|yeah|yep|yup|no|nope|nah|alright|fine|got it|i see|makes sense|"
    r"right|true|exactly|bye|goodbye|see (?:you|ya)|later|good ?night|gn|take care|lol|lmao|"
    r"haha\w*|hehe\w*|hmm+|wow|oops|sorry|damn|ugh|omg|"
    r"how are you|how's it going|how is it going|how are things|what's up|whats up|wassup|"
    r"how was your day|how have you been|who are you|what are you|what's your name|"
    r"what is your name|are you there|you there|are you (?:real|an? ai|a robot|human)|"
    r"do you (?:like|love|have feelings|dream)|i love you|you(?:'re| are) (?:\w+ )?"
    r"(?:awesome|great|the best|funny|smart|clever|dumb|stupid|useless|amazing)|"
    r"tell me (?:a |an |another )?(?:joke|story|fun fact|fact|riddle|something (?:interesting|funny|"
    r"cool))|make me laugh|sing|"
    r"what is|what's|what are|what was|what were|who is|who's|who was|who were|why|how does|"
    r"how do|how did|how come|explain|define|tell me about|describe|what do you think|"
    r"what does .{1,40} mean|meaning of)\b",
    re.IGNORECASE)

# Things only a skill can know or reach: this PC, what is on it, and the live
# world. A question about any of them needs tools, verb or no verb.
_NEEDS_A_SKILL = re.compile(
    r"\b(?:screen|weather|forecast|news|headlines?|prices?|stocks?|scores?|playing|song|songs|"
    r"track|music|volume|battery|charging|cpu|ram|memory|disk|storage|wi-?fi|internet|network|"
    r"bluetooth|files?|folders?|downloads?|desktop|documents?|pictures?|photos?|screenshots?|"
    r"apps?|applications?|programs?|windows?|tabs?|browser|websites?|web ?page|url|links?|"
    r"clipboard|notifications?|reminders?|timers?|alarms?|calendar|emails?|inbox|settings|"
    r"updates?|spotify|youtube|chrome|brave|edge|notepad|calculator|explorer|excel|outlook|"
    r"teams|discord|whatsapp|telegram|steam|vs ?code|pycharm|gmail|google|netflix|"
    r"apple music|itunes|github|repo|repos|repository|reddit|amazon|flipkart|instagram|"
    r"facebook|twitter|linkedin|wikipedia|imdb|stack ?overflow|maps|videos?|playlists?|"
    r"channels?|cart)\b",
    re.IGNORECASE)

# Questions only something live can answer: about the user's own PC, accounts
# and things ("my public ip", "my downloads"), or about now ("the exchange rate
# right now", "today's date"). A list of topics alone sent "what's my public ip
# address" to plain chat, which has no tools and said it could not look.
_MINE_OR_NOW = re.compile(
    r"\b(?:my|mine|this (?:pc|computer|laptop|machine)|ip(?: address)?|right now|currently|"
    r"current|latest|live|at the moment|exchange rate|convert|how much is)\b",
    re.IGNORECASE)

# Requests that begin with what is to be done on a site or an account: "star
# the repo", "like this video", "subscribe to MKBHD". Only at the start, where
# they are orders -- "what does it feel like" is not a request to press Like.
_DOING_FIRST = re.compile(
    r"^(?:like|dislike|unlike|star|unstar|subscribe|unsubscribe|follow|unfollow|upvote|"
    r"downvote|comment|reply|share|bookmark|retweet|repost|post|tweet|buy|order|rate|review|"
    r"vote|pin|unpin|favou?rite|block|report|join|leave|accept|decline|archive|upload|book|"
    r"rsvp|message|dm|ping|call|text|watch|stream|listen|queue|shuffle|repeat|skip|"
    r"clone|fork|install|uninstall|update|restart|shut ?down|log ?in|sign ?in)\b",
    re.IGNORECASE)

# Short answers that are a go-ahead when the assistant has just asked something.
_CONFIRMATIONS = re.compile(
    r"^(?:yes|yeah|yep|yup|sure|ok|okay|alright|please|please do|do it|go ahead|yes please|"
    r"sure thing|of course|definitely|why not|sounds good|let's do it)\b", re.IGNORECASE)

# A whole message that is only a pleasantry. Right after the assistant did
# something, anything else -- "the second one", "try wikipedia instead",
# "louder" -- is about what it just did, and needs the same tools.
_PLEASANTRY = re.compile(
    r"^(?:hi|hello|hey|thanks|thank you|thx|ty|cheers|ok|okay|k|cool|nice|great|awesome|"
    r"perfect|good|alright|fine|got it|bye|goodbye|see you|good ?night|lol|lmao|haha\w*|"
    r"hehe\w*|wow|amazing|brilliant|love it|well done|good job|nice one)"
    r"(?:\s+(?:so much|a lot|very much|again|mate|man|dude|buddy|das|boss))*$", re.IGNORECASE)


# About memory, or about the person themselves. These go to the brain with
# remember() on offer: "my sister's name is Priya" is worth keeping, and in a
# turn with no tools it could only be replied to and lost.
_ABOUT_THEM = re.compile(
    r"\b(?:remember|forget|don'?t forget|keep in mind|"
    r"my name is|call me|i live in|i'?m from|i am from|i work (?:at|as|for|in)|i study|"
    r"my (?:wife|husband|girlfriend|boyfriend|partner|sister|brother|mom|mum|mother|dad|"
    r"father|son|daughter|kids?|children|friend|boss|birthday|favou?rite|email|phone|"
    r"address|pet|dog|cat|job|exam|college|school|team)\b|"
    r"i (?:prefer|like|love|hate|don'?t like)\s+(?!it\b|that\b|this\b|you\b))",
    re.IGNORECASE)


def mentions_memory(text: str) -> bool:
    """True when a message is about what to remember, or about the user themselves."""
    return bool(_ABOUT_THEM.search(text or ""))


def looks_conversational(text: str, last_reply: str = "", after_action: bool = False) -> bool:
    """
    True when a message is talk rather than a request to do something.

    Conservative in the direction that matters: anything with an action verb,
    or about something only a skill can reach, is a request. What is left --
    greetings, thanks, small talk, knowledge questions, and gibberish -- is
    answered without tools. last_reply is the assistant's previous message, so
    that "yes" after "Shall I open it?" goes ahead instead of just chatting.
    after_action says the assistant's last turn did something: a follow-up to
    it ("no, the 1857 one") is a correction, and goes back to the tools.
    """
    cleaned = re.sub(r"[\s.!?,;:]+$", "", _strip_polite(text))
    if not cleaned:
        return True
    if _CONFIRMATIONS.match(cleaned) and "?" in (last_reply or ""):
        return False
    if _ABOUT_THEM.search(cleaned):
        return False
    if after_action:
        return bool(_PLEASANTRY.match(cleaned))
    if _NEEDS_A_SKILL.search(cleaned) or _DOING_FIRST.match(cleaned) \
            or _MINE_OR_NOW.search(cleaned):
        return False
    opener = _CHAT_OPENERS.match(cleaned)
    if opener:
        return not _VERB_RE.search(cleaned[opener.end():])
    return not _VERB_RE.search(cleaned)


# ================================================================
# THE SHAPE OF A RUN
# ================================================================
class Attempt:
    def __init__(self, tool, args, strategy):
        self.tool = tool
        self.args = dict(args or {})
        self.strategy = strategy            # planned | retry | repair | alternative
        self.result = ""
        self.verdict = "pending"            # done | failed | unclear
        self.reason = ""
        self.evidence = ""
        self.seconds = 0.0

    def as_dict(self):
        return {"tool": self.tool, "args": self.args, "strategy": self.strategy,
                "result": self.result[:600], "verdict": self.verdict,
                "reason": self.reason, "evidence": self.evidence[:300],
                "seconds": round(self.seconds, 2)}


class Step:
    def __init__(self, number, goal, tool=None, args=None, expect="", verify=None,
                 optional=False, depends_on=None):
        self.number = number
        self.goal = goal
        self.tool = tool
        self.args = dict(args or {})
        self.expect = expect
        self.verify = verify
        self.optional = bool(optional)
        self.depends_on = list(depends_on or [])
        self.status = "pending"             # pending running done failed skipped replaced
        self.attempts = []
        self.note = ""
        self.verified = False

    @property
    def last(self):
        return self.attempts[-1] if self.attempts else None

    def as_dict(self):
        return {"number": self.number, "goal": self.goal, "tool": self.tool,
                "args": self.args, "expect": self.expect, "status": self.status,
                "note": self.note, "verified": self.verified, "optional": self.optional,
                "attempts": [a.as_dict() for a in self.attempts]}


class TaskRun:
    def __init__(self, goal):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.goal = goal
        self.steps = []
        self.status = "planning"            # planning running done partial failed
        #                                     needs_input cancelled
        self.question = ""
        self.summary = ""
        self.replans = 0
        self.started = time.time()
        self.finished = None
        self.planner = ""
        self.guidelines = []                # titles of the guidelines it planned by
        self.tried = []                     # what had failed before it started
        self.log = []

    def as_dict(self):
        return {"id": self.id, "goal": self.goal, "status": self.status,
                "question": self.question, "summary": self.summary,
                "replans": self.replans, "planner": self.planner,
                "guidelines": list(self.guidelines), "tried": list(self.tried),
                "started": self.started, "finished": self.finished,
                "steps": [s.as_dict() for s in self.steps], "log": self.log[-40:]}

    def report(self) -> str:
        """What the brain is told, and what it turns into a sentence for you."""
        icons = {"done": "OK", "failed": "FAILED", "skipped": "skipped",
                 "pending": "not reached", "running": "interrupted",
                 "replaced": "failed, worked around"}
        lines = [f"Task: {self.goal}",
                 f"Result: {_STATUS_WORDS.get(self.status, self.status)}"]
        for step in self.steps:
            attempt = step.last
            detail = ""
            if attempt is not None:
                detail = f" -- {attempt.tool}: {_one_line(attempt.result, 220)}"
                if step.status == "failed" and len(step.attempts) > 1:
                    tried = ", ".join(sorted({a.tool for a in step.attempts}))
                    detail += f" (tried {len(step.attempts)} times with {tried})"
            if step.status == "done" and not step.verified:
                detail += " [not independently verified]"
            lines.append(f"{step.number}. [{icons.get(step.status, step.status)}] "
                         f"{step.goal}{detail}")
        if self.question:
            lines.append(f"Question for the user: {self.question}")
        if self.summary:
            lines.append(f"Audit: {self.summary}")
        lines.append("Report this to the user honestly in one or two sentences. Do not "
                     "claim a failed step worked.")
        return "\n".join(lines)


_STATUS_WORDS = {"done": "everything worked", "partial": "partly done",
                 "failed": "it did not work", "needs_input": "waiting for the user",
                 "cancelled": "stopped by the user"}


def _one_line(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "..."


# ================================================================
# JUDGING A RESULT WITHOUT A MODEL
# ================================================================
_FAILURE_PATTERNS = re.compile(
    r"^(?:refused|could not|couldn't|failed|unable|cannot|can't|there is no|there are no|"
    r"nothing (?:matching|was|is)|no (?:window|app|file|tool|results?|match|page)|"
    r"error|sorry)\b|"
    # Phrases that end in punctuation sit outside the word boundaries: there is
    # no boundary between ')' and ':', so wrapping them in \b never matched.
    r"traceback \(most recent call last\)|\b(?:failed|error):|"
    r"\b(?:not installed|does not exist|was not found|could not be found|not found|"
    r"timed out|was still running after|out of range|has not been approved|"
    r"is switched off|no tool called|permission denied|access is denied|syntax error)\b",
    re.IGNORECASE | re.MULTILINE)
_SUCCESS_PATTERNS = re.compile(
    r"^(?:opened|launched|started|closed|clicked|typed|pressed|entered|saved|created|"
    r"wrote|moved|copied|deleted|renamed|played|playing|now playing|paused|resumed|"
    r"searched|navigated|went to|switched|set|turned|muted|unmuted|sent|downloaded|loaded|"
    r"installed|done|ok|okay|success|focused|scrolled|found|listed|here is|here are)\b|"
    r"\bsuccessfully\b",
    re.IGNORECASE)
# "Could not find a window" is timing -- the app is still starting. "Could not
# find a search box on this page" is not, and retrying it as-is wasted a whole
# attempt before the step moved on to a route that worked.
_TRANSIENT = re.compile(
    r"\b(?:timed out|not (?:yet )?(?:ready|loaded|visible)|no window|"
    r"could not find (?:a |the |any )?(?:window|app)|"
    r"not on screen|is busy|try again|still loading|was still running|temporarily)\b",
    re.IGNORECASE)


def judge(result) -> str:
    """'done', 'failed' or 'unclear' from a tool's own answer."""
    ok = getattr(result, "ok", None)
    if ok is True:
        return "done"
    if ok is False:
        return "failed"
    text = str(result or "").strip()
    if not text:
        return "unclear"
    head = text[:400]
    if _FAILURE_PATTERNS.search(head):
        return "failed"
    if _SUCCESS_PATTERNS.search(head):
        return "done"
    return "unclear"


def _is_transient(text) -> bool:
    return bool(_TRANSIENT.search(str(text or "")))


# ================================================================
# TALKING TO THE PLANNER AND THE AUDITOR
# ================================================================
def _ask_json(role, prompt):
    """A JSON answer from a role, or None. Repairs the obvious formatting slips."""
    try:
        raw = brains.complete(role, prompt, json_mode=True).text
    except ProviderError as e:
        print(f"[Tasks] {role} unavailable: {e.message}")
        return None
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    for candidate in (raw, _outermost(raw)):
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
            if isinstance(value, (dict, list)):
                return value
        except Exception:
            continue
    return None


def _outermost(text):
    match = re.search(r"[\{\[].*[\}\]]", text or "", re.DOTALL)
    return match.group(0) if match else ""


def _signature_of(func):
    """The arguments a tool takes, as the planner must write them."""
    import inspect
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):
        return "", []
    shown, required = [], []
    for name, parameter in parameters.items():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        kind = getattr(parameter.annotation, "__name__", "str")
        if kind == "_empty":
            kind = "str"
        if parameter.default is parameter.empty:
            shown.append(f"{name}: {kind}")
            required.append(name)
        else:
            shown.append(f"{name}: {kind} = {parameter.default!r}")
    return ", ".join(shown), required


def _catalogue(functions):
    lines = []
    for func in functions:
        name = func.__name__
        doc = (func.__doc__ or "").strip().split("\n")[0]
        signature, _required = _signature_of(func)
        lines.append(f"- {name}({signature})\n    {doc[:160]}")
    return "\n".join(lines)


def _cloud_planner() -> bool:
    try:
        return brains.provider(brains.resolve("planner")["provider"]).kind == "cloud"
    except Exception:
        return False


def _planning_budget():
    """Tokens of skill definitions in a planning prompt: the brain's budget, local or cloud.

    A cloud planner used to get 10,000 -- on every plan, step choice and
    replan, which is where most of a task's calls go."""
    budget = int(getattr(controls, "TOOL_TOKEN_BUDGET", 3500))
    if _cloud_planner():
        return max(budget, int(getattr(controls, "CLOUD_TOOL_TOKEN_BUDGET", 3500)))
    return budget


def _relevant(text, budget, exclude=()):
    """The skills relevant to some text, minus the ones that manage the assistant."""
    import registry
    functions = registry.working_set(text, budget_tokens=budget,
                                     exclude=set(exclude) | META_TOOLS)
    return [f for f in functions if f.__name__ not in META_TOOLS]


def _with_tools(functions, names, exclude=()):
    """functions, plus the named skills a guideline relies on, if they are installed."""
    import registry
    have = {f.__name__ for f in functions}
    added = [registry.FUNCTIONS[n] for n in names
             if n in registry.FUNCTIONS and n not in have and n not in META_TOOLS
             and n not in set(exclude)]
    return added + list(functions)


def _all_on_the_web(steps) -> bool:
    """True when every step of a plan is a browser call (and there is more than one)."""
    tools = [s.tool for s in steps]
    return len(tools) >= 2 and all(t and (t.startswith("browser_") or t == "open_search_result")
                                   and t != "browser_do" for t in tools)


def _attempt_line(attempt):
    """One failed call, as the planner is shown it."""
    return (f"{attempt.get('tool')}({_args_text(attempt.get('args'))}) -> "
            f"{_one_line(attempt.get('result'), 220)}")


def _next_routes(tool, text):
    """What the guidelines say to do after this skill failed, for the next attempt."""
    import guidelines
    stops = guidelines.stops_for(tool)
    if stops:
        return "The guidelines say this is where to stop:\n" + "\n".join(stops[:2])
    routes = guidelines.fallbacks_for(tool, text)
    if routes:
        return "The guidelines' next routes for this, in order:\n" + "\n".join(routes[:3])
    return "Fix the arguments, or choose a different tool."


_PLAN_SHAPE = (
    'Reply with JSON only, in exactly this shape:\n'
    '{"steps": [{"goal": "<what this step must achieve>", "tool": "<skill name>", '
    '"args": {"<arg>": "<value>"}, "expect": "<what is true when it worked>", '
    '"verify": {"tool": "<read-only skill>", "args": {}} or null, "optional": false}], '
    '"question": null}\n'
    'If something only the user can answer is missing (which file? which contact?), '
    'return no steps and put the question in "question".'
)


# ================================================================
# THE ENGINE
# ================================================================
class TaskEngine:
    """Plans, runs, audits and recovers one multi-step goal."""

    def __init__(self, goal, events=None, max_steps=None, tried=None):
        self.goal = (goal or "").strip()
        self.events = events
        self.run_state = TaskRun(self.goal)
        self.max_steps = int(max_steps or prefs.get("tasks.max_steps", 8))
        self.max_attempts = max(1, int(prefs.get("tasks.max_attempts", 3)))
        self.max_replans = max(0, int(prefs.get("tasks.max_replans", 2)))
        self.audit_level = str(prefs.get("tasks.audit", "balanced"))
        self.depth = TASK_DEPTH.get()
        if self.depth >= 1:
            # Inside another task's step: that task already plans, retries and
            # replans around this one, so this one does not do all that again.
            self.max_steps = min(self.max_steps, int(getattr(controls, "NESTED_TASK_STEPS", 3)))
            self.max_attempts = min(self.max_attempts, 2)
            self.max_replans = 0
            self.audit_level = "fast"
        # [{"tool", "args", "result"}] that failed before this task began.
        self.tried = [dict(t) for t in (tried or []) if isinstance(t, dict) and t.get("tool")]
        self.run_state.tried = [_attempt_line(t) for t in self.tried]
        self.cloud = _cloud_planner()

    def _tried_block(self, extra=()):
        """What has failed already, for a prompt that is about to plan around it."""
        lines = [_attempt_line(t) for t in list(self.tried) + list(extra)]
        if not lines:
            return ""
        return ("ALREADY TRIED -- these failed. Do not plan them again; start from the next "
                "route:\n- " + "\n- ".join(lines[-6:]) + "\n\n")

    # ---- reporting --------------------------------------------------------
    def _emit(self, kind, payload=None):
        self.run_state.log.append(f"{time.strftime('%H:%M:%S')} {kind}")
        if self.events is not None:
            try:
                self.events.task_event(kind, payload if payload is not None
                                       else self.run_state.as_dict())
            except Exception as e:
                print(f"[Tasks] could not report {kind}: {e}")

    def _status(self, text):
        if self.events is not None:
            try:
                self.events.status(text)
            except Exception:
                pass

    def _cancelled(self):
        import stopper
        if stopper.requested():
            if not self.run_state.summary:
                self.run_state.summary = f"Stopped: {stopper.reason()}."
            return True
        from brains import meter
        gauge = meter.current()
        if gauge is not None and gauge.stopped:
            # Out of budget: every further model call would be refused, so the
            # run stops here and says why rather than failing step by step.
            if not self.run_state.summary:
                self.run_state.summary = f"Stopped early: {gauge.stopped}."
            return True
        try:
            return bool(self.events is not None and self.events.cancelled())
        except Exception:
            return False

    # ---- the whole run ------------------------------------------------------
    def run(self) -> TaskRun:
        import stopper
        token = TASK_DEPTH.set(self.depth + 1)
        try:
            with stopper.work(esc=True):        # Esc stops a task that is acting
                return self._run()
        finally:
            TASK_DEPTH.reset(token)

    def _run(self) -> TaskRun:
        run = self.run_state
        try:
            run.planner = brains.describe("planner")
        except Exception:
            run.planner = "planner"
        self._emit("started")

        steps, question = self._plan()
        if question:
            run.status, run.question = "needs_input", question
            return self._finish()
        if not steps:
            run.status = "failed"
            run.summary = "No usable plan could be made for this."
            return self._finish()

        run.steps = steps
        run.status = "running"
        self._emit("planned")

        index = 0
        continued = False                   # the plan ran out once and was carried on
        while True:
            stopped = False                 # a step failed and could not be worked around
            while index < len(run.steps):
                if self._cancelled():
                    run.status = "cancelled"
                    return self._finish()
                step = run.steps[index]
                blocked = [n for n in step.depends_on
                           if any(s.number == n and s.status != "done" for s in run.steps)]
                if blocked:
                    step.status = "skipped"
                    step.note = f"skipped because step {blocked[0]} did not work"
                    self._emit("step", step.as_dict())
                    index += 1
                    continue

                self._run_step(step)
                if run.status == "needs_input":
                    return self._finish()

                if step.status == "failed" and not step.optional:
                    if run.replans < self.max_replans:
                        replacement = self._replan(step)
                        if run.status == "needs_input":
                            # The planner found that only the user can unblock it.
                            return self._finish()
                        if replacement is not None:
                            run.replans += 1
                            # The failure stays in the record, but it no longer
                            # decides the outcome: the new steps do. A task that
                            # got there another way is not "partly done".
                            step.status = "replaced"
                            step.note = (step.note + "; " if step.note else "") + \
                                "worked around with a new plan"
                            run.steps = run.steps[:index + 1] + replacement
                            self._renumber()
                            self._emit("replanned")
                            index += 1
                            continue
                    stopped = True
                    break
                index += 1

            failed = [s for s in run.steps if s.status == "failed" and not s.optional]
            unfinished = [s for s in run.steps if s.status in ("pending", "skipped")]
            if not failed and not unfinished:
                run.status = "done"
            elif any(s.status == "done" for s in run.steps):
                run.status = "partial"
            else:
                run.status = "failed"

            achieved = None
            if self.audit_level == "strict" or (
                    self.audit_level == "balanced" and run.status == "done"
                    and (any(not s.verified for s in run.steps) or self._only_looked_at_all()
                         or continued)):
                achieved = self._final_audit()

            # Every step ran and the goal is still not reached: the plan only
            # looked ("check whether Spotify is installed") or stopped short.
            # That is where the next steps start, not where the task ends.
            if achieved is False and not stopped and run.replans < self.max_replans \
                    and not self._cancelled():
                more = self._continue_plan()
                if run.status == "needs_input":
                    return self._finish()
                if more:
                    run.replans += 1
                    index = len(run.steps)
                    run.steps = run.steps + more
                    self._renumber()
                    run.status = "running"
                    # The verdict on the first plan no longer applies; the
                    # whole run is judged again once the new steps have run.
                    run.summary = ""
                    continued = True
                    self._emit("replanned")
                    continue
            return self._finish()

    def _only_looked_at_all(self) -> bool:
        """True when no step did anything but look, for a goal that asks for action."""
        import registry
        attempts = [s.last for s in self.run_state.steps if s.last is not None]
        return bool(attempts) and all(registry.is_read_only(a.tool) for a in attempts) \
            and bool(_ACTION_GOAL.match(_strip_polite(self.goal)))

    def _finish(self) -> TaskRun:
        run = self.run_state
        run.finished = time.time()
        self._emit("finished")
        try:
            os.makedirs(TRACE_DIR, exist_ok=True)
            with open(os.path.join(TRACE_DIR, f"{run.id}.json"), "w", encoding="utf-8") as handle:
                json.dump(run.as_dict(), handle, indent=2, default=str)
        except Exception as e:
            print(f"[Tasks] could not save the trace: {e}")
        return run

    def _renumber(self):
        for number, step in enumerate(self.run_state.steps, start=1):
            step.number = number

    # ---- 1. PLAN ----------------------------------------------------------------
    def _plan(self):
        import registry
        import guidelines

        self._status("Planning the steps...")
        guide, shown = guidelines.for_planner(self.goal, cloud=self.cloud)
        self.run_state.guidelines = [g.title for g in shown]
        # The skills the guidelines plan with are offered even when the goal's
        # own words would not have found them.
        functions = _with_tools(_relevant(self.goal, _planning_budget()),
                                guidelines.tools_for(shown))
        available = {f.__name__: f for f in functions}

        prompt = (
            f"You control a Windows PC. Plan how to do this:\n\nGOAL: {self.goal}\n\n"
            f"{guide}\n\n"
            f"{self._tried_block()}"
            f"SKILLS YOU MAY USE (name(arguments) and what each does):\n"
            f"{_catalogue(functions)}\n\n"
            f"Rules:\n"
            f"- At most {self.max_steps} steps.\n"
            f"- Use only skill names from the list, with every required argument filled.\n"
            f"- 'expect' says what will be true when the step worked. 'verify' names a "
            f"read-only skill that would show it, or null.\n"
            f"- Do not add steps that only look at things unless a later step needs it.\n"
            + _PLAN_SHAPE)

        parsed = _ask_json("planner", prompt)
        if parsed is None:
            # The planner is down or produced nothing usable. One step that hands
            # the whole goal to selection is still better than refusing outright.
            return [Step(1, self.goal)], ""

        steps, question = self._parse_plan(parsed, registry)
        if question:
            return [], question
        if _all_on_the_web(steps) and registry.runnable("browser_do"):
            # A plan made only of browser calls is a job on a website. The
            # navigator does that in its own lean loop as ONE step, instead of a
            # model call and an audit for every click.
            print(f"[Tasks] {len(steps)} browser steps -> one browser_do")
            steps = [Step(1, self.goal, tool="browser_do", args={"goal": self.goal},
                          expect="the goal is met on the website")]
        problems = self._check(steps, available, self.tried, self.goal)
        if problems:
            print(f"[Tasks] plan needs repair: {problems}")
            repaired = _ask_json("planner", (
                f"This plan cannot run:\n{json.dumps([s.as_dict() for s in steps])[:3000]}\n\n"
                f"GOAL: {self.goal}\n\n{guide}\n\n{self._tried_block()}"
                f"What is wrong:\n- " + "\n- ".join(problems)
                + f"\n\nSKILLS AND THEIR EXACT ARGUMENTS:\n{_catalogue(functions)}\n\n"
                "Write the plan again with every argument filled in.\n" + _PLAN_SHAPE))
            if repaired is not None:
                fixed, question = self._parse_plan(repaired, registry)
                if question:
                    return [], question
                if fixed:
                    steps = fixed
            # Steps that still name a missing skill keep their goal; selection
            # will find a real skill for them when they are reached.
            for step in steps:
                if step.tool and (step.tool not in registry.FUNCTIONS or step.tool in META_TOOLS):
                    step.tool = None
                    step.args = {}
        return steps[:self.max_steps], ""

    def _parse_plan(self, parsed, registry):
        if isinstance(parsed, list):
            parsed = {"steps": parsed}
        question = parsed.get("question") if isinstance(parsed, dict) else None
        raw_steps = parsed.get("steps") if isinstance(parsed, dict) else None
        if question and not raw_steps:
            return [], str(question)
        steps = []
        for position, raw in enumerate(raw_steps or [], start=1):
            if isinstance(raw, str):
                steps.append(Step(position, raw))
                continue
            if not isinstance(raw, dict):
                continue
            tool = raw.get("tool") or raw.get("name") or None
            args = raw.get("args", raw.get("arguments", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except Exception:
                    args = {}
            verify = raw.get("verify")
            if isinstance(verify, dict) and verify.get("tool") and registry.is_read_only(verify["tool"]):
                verify = {"tool": verify["tool"], "args": verify.get("args") or {}}
            else:
                verify = None
            steps.append(Step(position,
                              str(raw.get("goal") or raw.get("description") or tool or "step"),
                              tool=str(tool).strip() if tool else None,
                              args=args if isinstance(args, dict) else {},
                              expect=str(raw.get("expect") or "")[:300],
                              verify=verify,
                              optional=bool(raw.get("optional")),
                              depends_on=[int(n) for n in (raw.get("depends_on") or [])
                                          if str(n).isdigit()]))
        return steps, ""

    @staticmethod
    def _check(steps, available, tried=(), goal=""):
        import registry
        problems = []
        failed = {(t.get("tool"), json.dumps(t.get("args") or {}, sort_keys=True, default=str))
                  for t in tried or ()}
        for step in steps:
            if not step.tool:
                continue
            func = registry.FUNCTIONS.get(step.tool)
            if func is None:
                problems.append(f"step {step.number} uses '{step.tool}', which is not a skill "
                                f"you may call")
                continue
            if step.tool in META_TOOLS:
                # "Check whether a timer skill exists" was planned as step 1 and the task
                # stopped there. Asking what skills exist is not a step of the job: the
                # list above IS what exists. When no skill does it, a script can.
                problems.append(f"step {step.number} uses {step.tool}, which manages the "
                                f"assistant instead of doing the job. The skills listed are "
                                f"all there is: plan with them, and when none does it, "
                                f"run_python_script or run_shell_command can")
                continue
            if (step.tool, json.dumps(step.args, sort_keys=True, default=str)) in failed:
                problems.append(f"step {step.number} repeats {step.tool}"
                                f"({_args_text(step.args)}), which has already failed -- "
                                f"take the next route instead")
            signature, required = _signature_of(func)
            missing = [key for key in required if key not in step.args]
            if missing:
                problems.append(f"step {step.number} calls {step.tool} without "
                                f"{', '.join(missing)} -- it must be {step.tool}({signature})")
            if "index" in step.args:
                try:
                    if int(step.args["index"]) < 1:
                        problems.append(f"step {step.number} uses index {step.args['index']}; "
                                        f"listings start at 1")
                except (TypeError, ValueError):
                    problems.append(f"step {step.number} passes a non-numeric index")
        # "Check whether Spotify is installed" is not "play the song". A plan of
        # nothing but looking, for a goal that asks for something done, ends
        # with the looking -- which is how this task used to stop.
        if goal and steps and all(s.tool and registry.is_read_only(s.tool) for s in steps) \
                and _ACTION_GOAL.match(_strip_polite(goal)):
            problems.append("no step does what was asked -- every step only looks. Plan the "
                            "steps that do it; when one skill does the whole job, that skill "
                            "is the whole plan")
        return problems

    # ---- 2-5. ONE STEP ------------------------------------------------------------
    def _run_step(self, step):
        import registry

        step.status = "running"
        self._emit("step", step.as_dict())
        self._status(f"Step {step.number}: {step.goal}")
        failed_tools = set()
        note = ""
        tries = looks = 0
        # A planned skill the step's own guideline rules out is not run as
        # planned: the step is chosen afresh, by that guideline.
        import guidelines
        ruled_out = guidelines.avoided(
            guidelines.for_step(f"{step.goal} {step.expect}", step.tool)[1])
        if step.tool in ruled_out:
            note = (f"The plan suggested {step.tool}, which is the wrong kind of skill for "
                    f"this job. Use the guideline's way instead.")

        while tries < self.max_attempts:
            if self._cancelled():
                step.status = "pending"
                return
            attempt_number = tries + 1

            # ---- SELECT -------------------------------------------------------------
            if not step.attempts and step.tool and step.tool in registry.FUNCTIONS \
                    and step.tool not in ruled_out and "{{" not in json.dumps(step.args):
                tool, args, strategy = step.tool, dict(step.args), "planned"
            elif attempt_number > 1 and step.last and step.last.verdict == "failed" \
                    and _is_transient(step.last.result) \
                    and step.last.strategy in ("planned", "selected", "repair") \
                    and not any(a.strategy == "retry" for a in step.attempts):
                time.sleep(RETRY_PAUSE)
                tool, args, strategy = step.last.tool, dict(step.last.args), "retry"
            else:
                strategy = "repair" if attempt_number > 1 else "selected"
                exclude = failed_tools if attempt_number > 2 else set()
                if attempt_number > 2:
                    strategy = "alternative"
                choice = self._select(step, note, exclude)
                if choice is None:
                    step.status = "failed"
                    step.note = step.note or "no skill could be found for this step"
                    self._emit("step", step.as_dict())
                    return
                tool, args = choice

            # ---- EXECUTE --------------------------------------------------------------
            attempt = Attempt(tool, args, strategy)
            step.attempts.append(attempt)
            self._emit("attempt", step.as_dict())
            began = time.time()
            result = self._execute(tool, args)
            attempt.seconds = time.time() - began
            attempt.result = str(result)

            # ---- AUDIT ----------------------------------------------------------------
            verdict, reason, advice = self._audit(step, attempt, result)
            attempt.verdict, attempt.reason = verdict, reason

            if verdict == "done" and self._only_looked(step, tool):
                # Mapping the window is not clicking the button. Counting it as
                # the step is how "type into the search bar" once ended with the
                # text typed into the Recycle Bin. What it saw is what the next
                # attempt acts on.
                step.verified = False
                attempt.verdict = "looked"
                attempt.reason = "it only looked; the step itself still has to be done"
                note = (f"THE LAST ATTEMPT ONLY LOOKED -- {tool} showed:\n"
                        f"{_one_line(attempt.result, 1500)}\n"
                        f"Now do the step itself with a skill that acts, using what it showed.")
                self._emit("attempt", step.as_dict())
                if looks < 2:
                    looks += 1
                    continue
                verdict, attempt.verdict = "failed", "failed"
            self._emit("attempt", step.as_dict())

            if verdict == "done":
                step.status = "done"
                self._emit("step", step.as_dict())
                return
            if advice.get("next") == "ask_user" and advice.get("question"):
                step.status = "failed"
                step.note = "needs information from the user"
                self.run_state.status = "needs_input"
                self.run_state.question = str(advice["question"])
                self._emit("step", step.as_dict())
                return
            if advice.get("next") == "give_up":
                break
            tries += 1
            failed_tools.add(tool)
            note = (f"THE LAST ATTEMPT AT THIS STEP FAILED:\n"
                    f"{tool}({_args_text(args)}) returned: {_one_line(attempt.result, 500)}")
            if reason:
                note += f"\nWhy it did not count: {reason}"
            note += "\n" + _next_routes(tool, f"{self.goal} {step.goal}")
            self._status(f"Step {step.number} did not work -- trying another way")

        step.status = "failed"
        step.note = step.note or (step.last.reason if step.last else "it did not work")
        self._emit("step", step.as_dict())

    @staticmethod
    def _only_looked(step, tool) -> bool:
        """True when a skill that only looks was used on a step that has to act."""
        import registry
        if not registry.is_read_only(tool):
            return False
        if _ACTION_GOAL.match(step.goal or ""):
            return True
        planned = step.tool if step.tool in registry.FUNCTIONS else None
        return planned is not None and not registry.is_read_only(planned)

    def _context(self, upto):
        """What the earlier steps did, for the step being chosen now."""
        lines = []
        for step in self.run_state.steps:
            if step.number >= upto:
                break
            attempt = step.last
            result = _one_line(attempt.result, 700) if attempt else ""
            lines.append(f"Step {step.number} ({step.status}): {step.goal}"
                         + (f"\n  {attempt.tool} -> {result}" if attempt else ""))
        return "\n".join(lines) or "(this is the first step)"

    def _select(self, step, note, exclude):
        """One tool call for a step, chosen by the planner from the step's own skills."""
        import registry
        from brains import schema
        import agent
        import guidelines

        query = f"{step.goal} {step.expect} {step.tool or ''}"
        guide, shown = guidelines.for_step(f"{step.goal} {step.expect}", step.tool)
        # What the step's guideline rules out is not offered at all: a desktop
        # click on a web page is not a choice the selector can get wrong.
        exclude = set(exclude) | guidelines.avoided(shown)
        functions = _with_tools(
            _relevant(query, max(2500, _planning_budget() // 2), exclude=exclude),
            guidelines.tools_for(shown, first=5), exclude=exclude)
        planned = registry.FUNCTIONS.get(step.tool) if step.tool else None
        if planned is not None and step.tool not in exclude \
                and planned not in functions:
            functions.insert(0, planned)
        if not functions:
            return None

        system = ("You are carrying out ONE step of a larger task on the user's Windows PC. "
                  "Call exactly one tool that accomplishes this step, with every argument "
                  "filled in from the step and the earlier results. Do not explain; call it. "
                  "If no tool can do the step, reply with one sentence saying why."
                  + (f"\n\nHOW THIS KIND OF STEP IS DONE:\n{guide}" if guide else ""))
        user = (f"OVERALL GOAL: {self.goal}\n\nTHIS STEP: {step.goal}\n"
                + (f"WHEN IT WORKED: {step.expect}\n" if step.expect else "")
                + (f"SUGGESTED SKILL: {step.tool}({_args_text(step.args)})\n" if step.tool else "")
                + f"\nWHAT HAS HAPPENED SO FAR:\n{self._context(step.number)}\n"
                + (f"\n{self._tried_block()}" if self.tried else "")
                + (f"\n{note}\n" if note else ""))
        try:
            result = brains.chat("planner", system, [{"role": "user", "content": user}],
                                 tools=schema.specs_for(functions))
        except ProviderError as e:
            step.note = f"the planner could not choose a skill: {e.message}"
            # Without a planner, the planned call is the only option left.
            if planned is not None and step.tool not in exclude:
                return step.tool, dict(step.args)
            return None
        calls = list(result.tool_calls)
        if not calls and brains.needs_guardrails("planner"):
            calls = agent.extract_tool_calls(result.text)
        for call in calls:
            name = call.get("name")
            if name in registry.FUNCTIONS and name not in META_TOOLS:
                return name, agent.parse_tool_arguments(call.get("arguments"))
        if result.text:
            step.note = _one_line(agent.strip_thinking(result.text), 200)
        return None

    def _execute(self, tool, args):
        import registry
        import agent
        from pluginapi import Outcome

        func = registry.FUNCTIONS.get(tool)
        if func is None:
            return Outcome(f"There is no skill called '{tool}' any more.", ok=False)
        if not registry.runnable(tool):
            return Outcome(f"'{tool}' is installed but has not been approved yet, so it "
                           f"did not run.", ok=False)
        return agent.call_tool(tool, func, args)

    # ---- AUDIT ---------------------------------------------------------------
    def _audit(self, step, attempt, result):
        """(verdict, reason, advice) for one attempt."""
        import registry

        verdict = judge(result)
        reason = ""
        advice = {}

        # A skill that only looks has nothing to verify beyond its own answer:
        # the listing IS the evidence. Asking a model to confirm it costs a call
        # and can only add doubt.
        if registry.is_read_only(attempt.tool) and verdict != "failed":
            step.verified = True
            return "done", "", advice

        # A read-only check, if the plan or the skill itself offers one.
        verifier = step.verify or _default_verifier(attempt.tool)
        if verifier and verdict != "failed" and registry.runnable(verifier["tool"]):
            evidence = self._execute(verifier["tool"], verifier.get("args") or {})
            attempt.evidence = f"{verifier['tool']}: {_one_line(evidence, 600)}"

        if getattr(result, "ok", None) is not None and not attempt.evidence:
            # The skill said outright whether it worked. Nothing to second-guess.
            step.verified = verdict == "done"
            return verdict, (str(result)[:200] if verdict == "failed" else ""), advice

        if getattr(result, "ok", None) is True and attempt.evidence \
                and self.audit_level != "strict" and _evidence_confirms(attempt):
            # The skill says it worked and the check run afterwards names what
            # it was asked for -- the song is what is playing. A model asked to
            # agree costs seconds and can only add doubt.
            step.verified = True
            return "done", "", advice

        ask_auditor = (
            self.audit_level == "strict"
            or (self.audit_level == "balanced"
                and (verdict == "unclear" or attempt.evidence or verdict == "failed")))
        if ask_auditor:
            judged = self._ask_auditor(step, attempt)
            if judged is not None:
                verdict = judged.get("verdict", verdict)
                reason = str(judged.get("reason") or "")
                advice = judged
                step.verified = verdict == "done"
                return verdict, reason, advice

        if verdict == "unclear":
            # Nothing says it failed, and nobody could check. Count it, and say
            # in the report that it was not independently verified.
            step.verified = False
            return "done", "no failure was reported, but it could not be checked", advice
        step.verified = verdict == "done" and bool(attempt.evidence)
        return verdict, reason, advice

    def _ask_auditor(self, step, attempt):
        import guidelines
        rules = guidelines.for_audit(f"{step.goal} {step.expect}", attempt.tool)
        judged = _ask_json("auditor", (
            "You check whether one step of a task on a Windows PC really worked.\n\n"
            + (f"HOW TO JUDGE:\n{rules}\n\n" if rules else "")
            + f"OVERALL GOAL: {self.goal}\nSTEP: {step.goal}\n"
            f"WHAT SHOULD BE TRUE AFTERWARDS: {step.expect or '(not stated)'}\n"
            f"SKILL CALLED: {attempt.tool}({_args_text(attempt.args)})\n"
            f"WHAT IT RETURNED:\n{_one_line(attempt.result, 1500)}\n"
            + (f"CHECK RUN AFTERWARDS:\n{attempt.evidence}\n" if attempt.evidence else "")
            + "\nJudge only from this evidence. Reply with JSON only:\n"
            '{"verdict": "done" | "failed" | "unclear", "reason": "<one sentence>", '
            '"next": "continue" | "retry" | "repair" | "other_tool" | "ask_user" | "give_up", '
            '"question": "<only when next is ask_user: what to ask the user>"}'))
        if not isinstance(judged, dict) or judged.get("verdict") not in ("done", "failed", "unclear"):
            return None
        if judged["verdict"] == "unclear":
            judged["verdict"] = "done" if judge(attempt.result) != "failed" else "failed"
            judged["reason"] = (judged.get("reason") or "") + " (unverified)"
        return judged

    def _final_audit(self):
        import guidelines
        rules = guidelines.for_audit(self.goal)
        judged = _ask_json("auditor", (
            "Did this sequence of steps achieve the user's goal?\n\n"
            + (f"HOW TO JUDGE:\n{rules}\n\n" if rules else "")
            + f"GOAL: {self.goal}\n\nWHAT HAPPENED:\n"
            + "\n".join(f"{s.number}. [{s.status}] {s.goal} -- "
                        f"{_one_line(s.last.result if s.last else '', 300)}"
                        for s in self.run_state.steps)
            + '\n\nReply with JSON only: {"achieved": true | false, "summary": "<one sentence>"}'))
        if not isinstance(judged, dict):
            return None
        self.run_state.summary = str(judged.get("summary") or "")
        if judged.get("achieved") is False and self.run_state.status == "done":
            self.run_state.status = "partial"
        return judged.get("achieved") if isinstance(judged.get("achieved"), bool) else None

    def _continue_plan(self):
        """The steps still needed when every planned step ran and the goal is not reached."""
        import registry
        import guidelines

        self._status("Not there yet -- planning the rest...")
        guide, _shown = guidelines.for_planner(self.goal, cloud=self.cloud)
        failed = [{"tool": a.tool, "args": a.args, "result": a.result}
                  for s in self.run_state.steps for a in s.attempts if a.verdict == "failed"]
        functions = _with_tools(_relevant(self.goal, _planning_budget()),
                                guidelines.tools_for(_shown))
        parsed = _ask_json("planner", (
            f"You control a Windows PC. Every planned step has run, and this goal is still "
            f"not reached:\n\nGOAL: {self.goal}\n\n{guide}\n\n"
            f"WHAT HAS BEEN DONE SO FAR:\n{self._context(len(self.run_state.steps) + 1)}\n\n"
            + (f"WHY IT IS NOT DONE: {self.run_state.summary}\n\n" if self.run_state.summary
               else "")
            + self._tried_block(failed)
            + f"SKILLS YOU MAY USE:\n{_catalogue(functions)}\n\n"
            "Write the steps still needed to reach the goal. Act on what the steps so far "
            "found -- if something is not installed, take the guideline's next route -- and "
            "do not repeat them. If the goal cannot be reached with these skills, reply "
            '{"steps": []}.\n' + _PLAN_SHAPE))
        if parsed is None:
            return None
        steps, question = self._parse_plan(parsed, registry)
        if question:
            self.run_state.status = "needs_input"
            self.run_state.question = question
            return None
        repeated = {(t["tool"], json.dumps(t.get("args") or {}, sort_keys=True, default=str))
                    for t in list(self.tried) + failed}
        done = {(s.last.tool, json.dumps(s.last.args, sort_keys=True, default=str))
                for s in self.run_state.steps if s.last is not None}
        for step in steps:
            if step.tool and step.tool not in registry.FUNCTIONS:
                step.tool, step.args = None, {}
            key = (step.tool, json.dumps(step.args, sort_keys=True, default=str))
            if key in repeated:
                step.tool, step.args = None, {}
            step.depends_on = []
        # A plan that only repeats what has already run is no plan.
        steps = [s for s in steps
                 if (s.tool, json.dumps(s.args, sort_keys=True, default=str)) not in done]
        return steps[: max(1, self.max_steps - len(self.run_state.steps))] if steps else None

    # ---- RE-PLAN ------------------------------------------------------------
    def _replan(self, failed_step):
        """New steps for the rest of the goal, written around what actually happened."""
        import registry
        import guidelines

        self._status("Re-planning around the step that failed...")
        about = f"{self.goal} {failed_step.goal}"
        guide, shown = guidelines.for_planner(about, cloud=self.cloud)
        # Not excluded outright: the next route is often the same skill asked
        # differently -- play_music on YouTube after play_music on Spotify.
        # What failed is listed instead, and repeating it exactly is refused.
        failed = [{"tool": a.tool, "args": a.args, "result": a.result}
                  for s in self.run_state.steps for a in s.attempts if a.verdict == "failed"]
        functions = _with_tools(_relevant(about, _planning_budget()), guidelines.tools_for(shown))
        remaining = [s.as_dict() for s in self.run_state.steps
                     if s.number > failed_step.number]
        parsed = _ask_json("planner", (
            f"You control a Windows PC and are part-way through this goal:\n\nGOAL: {self.goal}\n\n"
            f"{guide}\n\n"
            f"WHAT HAS HAPPENED SO FAR:\n{self._context(failed_step.number + 1)}\n\n"
            f"Step {failed_step.number} ('{failed_step.goal}') failed after "
            f"{len(failed_step.attempts)} attempt(s): {failed_step.note}\n"
            f"The rest of the old plan was: {json.dumps(remaining)[:2000]}\n\n"
            f"{self._tried_block(failed)}"
            f"SKILLS YOU MAY USE:\n{_catalogue(functions)}\n\n"
            "Write the steps to take from here, working around what failed -- a different "
            "route to the same result. If the goal is already achieved, or cannot be "
            'achieved with these skills, reply {"steps": []}.\n' + _PLAN_SHAPE))
        if parsed is None:
            return None
        steps, question = self._parse_plan(parsed, registry)
        if question:
            self.run_state.status = "needs_input"
            self.run_state.question = question
            return None
        if not steps:
            return None
        repeated = {(t["tool"], json.dumps(t.get("args") or {}, sort_keys=True, default=str))
                    for t in list(self.tried) + failed}
        for step in steps:
            if step.tool and step.tool not in registry.FUNCTIONS:
                step.tool, step.args = None, {}
            if (step.tool, json.dumps(step.args, sort_keys=True, default=str)) in repeated:
                # The exact call that failed: the step keeps its goal and a
                # skill is chosen for it afresh, with the failure in view.
                step.tool, step.args = None, {}
            # Numbers in a new plan count from its own first step and are
            # renumbered once it is spliced in, so they would point at the
            # wrong steps. The new steps simply run in order.
            step.depends_on = []
        return steps[: max(1, self.max_steps - failed_step.number)]


_NOT_SO = re.compile(r"\b(?:nothing|not|no|none|paused|stopped|failed|error|could not|"
                     r"couldn't|unable)\b", re.IGNORECASE)


def _evidence_confirms(attempt) -> bool:
    """
    True when the check run after a step plainly shows what the step asked for:
    most of the words it was given ("loser tame impala") appear in what the
    check reports, and nothing in it says otherwise ("paused", "nothing").
    """
    evidence = str(attempt.evidence or "").split(":", 1)[-1]
    if _NOT_SO.search(evidence):
        return False
    wanted = set()
    for value in (attempt.args or {}).values():
        if isinstance(value, str):
            wanted |= {w for w in re.findall(r"[a-z0-9]{3,}", value.lower())
                       if w not in ("the", "and", "auto", "with", "from")}
    if not wanted:
        return False
    seen = set(re.findall(r"[a-z0-9]{3,}", evidence.lower()))
    return len(wanted & seen) / len(wanted) >= 0.6


def plain_summary(run):
    """
    What a task that went to plan did, from its own steps' words -- or "" when
    it needs a model to say it well.

    A finished task whose steps each report in a short plain sentence ("Opened
    Notepad.", "Playing Loser by Tame Impala on YouTube.") already says what
    happened. Only when something failed, or a result is technical (an address,
    a quoted element name, a listing), is the brain asked to put it in words.
    """
    import registry
    if run.status != "done":
        return ""
    said = []
    for step in run.steps:
        attempt = step.last
        if step.status != "done" or attempt is None or registry.is_read_only(attempt.tool):
            continue
        text = " ".join(str(attempt.result or "").split())
        if not text or len(text) > 160 or '"' in text or "://" in text \
                or "\n" in str(attempt.result or "").strip():
            return ""
        said.append(text if text.endswith((".", "!")) else text + ".")
    if not said or len(said) > 3:
        return ""
    return " ".join(said)


def _default_verifier(tool):
    """The read-only skill a plugin named as the check for one of its skills."""
    import registry
    name = registry.verifier_for(tool)
    return {"tool": name, "args": {}} if name else None


def _args_text(args):
    parts = []
    for key, value in (args or {}).items():
        text = repr(value)
        if len(text) > 80:
            text = f"<{len(str(value))} chars>"
        parts.append(f"{key}={text}")
    return ", ".join(parts)


# ================================================================
# THE TOOL THE BRAIN CALLS
# ================================================================
def run_task(goal: str, max_steps: int = None) -> str:
    """Carries out a goal that needs several steps: plans them, runs each one, checks
    that it really worked, and retries or works around any step that fails. Use this
    when a request takes several actions -- finding something and then opening it,
    doing something inside an app, any 'do X then Y' request -- and when the direct
    way already failed and the job has to be done another way: it is told what
    failed. Pass the user's request exactly as they said it. Never use it for a
    greeting, for chat, or for a single action that one skill can do. It returns a
    report of what was actually done."""
    import agent
    from pluginapi import Outcome
    if TASK_DEPTH.get() >= 2:
        return Outcome("Not started: this is already a task inside a task. Report what is "
                       "done so far instead of planning again.", ok=False,
                       data={"status": "refused"})
    events = agent.current_events.get()
    try:
        ceiling = int(prefs.get("tasks.max_steps", 8))
        steps = ceiling if max_steps is None else max(3, min(int(max_steps), ceiling))
    except (TypeError, ValueError):
        steps = None
    run = TaskEngine(goal, events=events, max_steps=steps, tried=PRIOR_ATTEMPTS.get()).run()
    limit = int(getattr(controls, "MAX_TOOL_RESULT_CHARS", 4000))
    report = run.report()
    report = report if len(report) <= limit else report[:limit] + "\n... [truncated]"
    # The report, still a string, now also saying whether the goal was met and,
    # when the steps say it plainly, the reply -- so the brain need not be
    # asked to read the report back in its own words.
    return Outcome(report, ok=run.status == "done",
                   data={"status": run.status, "summary": plain_summary(run)})


def recent_traces(limit=20):
    """The latest task runs, newest first, for the Teach page."""
    if not os.path.isdir(TRACE_DIR):
        return []
    names = sorted((n for n in os.listdir(TRACE_DIR) if n.endswith(".json")), reverse=True)
    out = []
    for name in names[:limit]:
        try:
            with open(os.path.join(TRACE_DIR, name), "r", encoding="utf-8") as handle:
                out.append(json.load(handle))
        except Exception:
            continue
    return out
