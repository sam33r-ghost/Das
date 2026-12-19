"""
================================================================
TOOLSMITH - turning one-off work into a permanent skill
================================================================
The assistant can already do a job once. This module is what keeps it.

Four doors in:

  DESCRIBE     There is no skill for this. The builder writes one from a
               description of what it should do.
  RECORD       You showed the assistant once. The builder turns the recording
               into a robust skill: values that change become fill-ins, fixed
               delays become waits for the thing being waited for, clicks by
               position become clicks by name, and a check is added at the end.
  FROM A TASK  A multi-step task worked. What worked becomes one skill, so next
               time it is a single call instead of a plan.
  FROM A SCRIPT  A script that just ran becomes a skill.

STEPS BY DEFAULT, SO EVERY SKILL CAN BE READ

Whatever door it came through, a skill is a list of STEPS -- the same format a
recording is saved in, opened in the same step editor, where every step can be
read, reordered, switched off, given retries, told what to do if it fails, or
turned into a fill-in. Where a job needs real computation (going through every
file in a folder, reshaping a spreadsheet) that part is a Code step inside the
list: still one step you can open and read, not an opaque program.

For logic that steps cannot express, the builder can write a Python skill
instead ("code" format). That becomes a plugin in plugins/skill-<name>/, and
every call it makes to other skills is still traced as steps when it runs.

Either way the result is a DRAFT you review, try, send back with notes, and
approve -- and what gets approved is exactly what was on screen.

The builder is a role, not a model (brains.ROLES). The pairing this exists for:
a strong, metered model writes the skill once; the skill is plain steps and
plain Python, and a free local brain runs it from then on, for nothing.
"""
import os
import re
import ast
import copy
import json
import time
import uuid
import threading

import controls
import guard
import registry

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DRAFTS_DIR = os.path.join(PROJECT_DIR, "cache", "drafts")
TOOLS_DIR = registry.TOOLS_DIR

_last = {"code": "", "goal": "", "result": ""}
_lock = threading.RLock()
_listeners = []


# ================================================================
# WATCHING FOR SCRIPTS WORTH KEEPING
# ================================================================
def notice(tool_name, args, result=None):
    """Remembers the most recent script the assistant ran. Called from call_tool."""
    if tool_name not in ("run_python_script", "gemini_run_script"):
        return
    code = (args or {}).get("code") or ""
    goal = (args or {}).get("goal") or ""
    if not code and not goal:
        return
    with _lock:
        if code:
            _last["code"] = code
        if goal:
            _last["goal"] = goal
        _last["result"] = str(result)[:600] if result is not None else ""


def last_script():
    with _lock:
        return dict(_last)


def on_draft(callback):
    """callback(draft) whenever a new draft is ready for review."""
    _listeners.append(callback)


def _announce(draft):
    for callback in list(_listeners):
        try:
            callback(draft)
        except Exception as e:
            print(f"[Toolsmith] a draft listener failed: {e}")


# ================================================================
# DRAFTS
# ================================================================
class Draft:
    """A skill the builder (or a conversion) produced, waiting for you."""

    def __init__(self, name, description, fmt="steps", flow=None, code="",
                 origin="described", source="", builder="", problems=None, notes="",
                 draft_id=None, created=None, usage=None, history=None):
        self.id = draft_id or (time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        self.name = name
        self.description = description
        self.format = fmt                    # steps | code
        self.flow = flow                     # the step list, for "steps"
        self.code = code                     # the function, for "code"
        self.origin = origin                 # described | recording | task | script
        self.source = source                 # recording name or task id
        self.builder = builder
        self.problems = problems or []
        self.notes = notes
        self.created = created or time.time()
        self.usage = usage or {"input": 0, "output": 0}
        self.history = history or []

    @property
    def ready(self) -> bool:
        if self.format == "steps":
            return bool(self.flow and self.flow.get("steps")) and not self.problems
        return bool(self.code) and not self.problems

    def to_dict(self):
        return {"id": self.id, "name": self.name, "description": self.description,
                "format": self.format, "flow": self.flow, "code": self.code,
                "origin": self.origin, "source": self.source, "builder": self.builder,
                "problems": self.problems, "notes": self.notes, "created": self.created,
                "usage": self.usage, "history": self.history}

    @classmethod
    def from_dict(cls, data):
        return cls(data.get("name", "skill"), data.get("description", ""),
                   fmt=data.get("format", "code" if data.get("code") else "steps"),
                   flow=data.get("flow"), code=data.get("code", ""),
                   origin=data.get("origin", "described"), source=data.get("source", ""),
                   builder=data.get("builder", ""), problems=data.get("problems") or [],
                   notes=data.get("notes", ""), draft_id=data.get("id"),
                   created=data.get("created"), usage=data.get("usage"),
                   history=data.get("history") or [])

    def save(self):
        os.makedirs(DRAFTS_DIR, exist_ok=True)
        with open(os.path.join(DRAFTS_DIR, f"{self.id}.json"), "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2)
        return self


def drafts():
    """Every draft waiting for review, newest first."""
    if not os.path.isdir(DRAFTS_DIR):
        return []
    found = []
    for filename in sorted(os.listdir(DRAFTS_DIR), reverse=True):
        if filename.endswith(".json"):
            try:
                with open(os.path.join(DRAFTS_DIR, filename), "r", encoding="utf-8") as handle:
                    found.append(Draft.from_dict(json.load(handle)))
            except Exception:
                continue
    return found


def get_draft(draft_id):
    return next((d for d in drafts() if d.id == draft_id), None)


def discard(draft_id):
    path = os.path.join(DRAFTS_DIR, f"{draft_id}.json")
    if os.path.isfile(path):
        os.remove(path)


# ================================================================
# NAMES
# ================================================================
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
_RESERVED = {"run_skill", "has_skill", "ok", "fail", "surface", "register", "_app",
             "_Surface"}


def clean_name(name):
    slug = re.sub(r"[^a-z0-9_]+", "_", (name or "").lower()).strip("_")
    slug = re.sub(r"_+", "_", slug)
    if slug and slug[0].isdigit():
        slug = f"do_{slug}"
    return slug[:40]


_clean_name = clean_name


def suggest_name(description):
    words = [w for w in re.findall(r"[a-z]+", (description or "").lower())
             if w not in ("the", "a", "an", "my", "to", "and", "of", "in", "on", "for", "it",
                          "that", "this", "with", "from", "into", "please", "can", "you",
                          "then", "me", "i", "want")]
    return clean_name("_".join(words[:4])) or "new_skill"


def _unique_skill_name(name):
    """A name no other skill already uses."""
    base, candidate, counter = name, name, 2
    while registry.get(candidate) is not None:
        candidate = f"{base[:36]}_{counter}"
        counter += 1
    return candidate


# ================================================================
# CHECKING A SKILL MADE OF STEPS
# ================================================================
_SLOT_REF = re.compile(r"\{\{(\w+)(?:\|\w+)?\}\}")


def validate_flow(flow) -> list:
    """Everything wrong with a step list, in words. Empty when it can run."""
    import macros
    import tasks

    problems = []
    if not isinstance(flow, dict):
        return ["it is not a list of steps"]
    steps = flow.get("steps")
    if not isinstance(steps, list) or not steps:
        return ["it has no steps"]
    known = {s.get("name") for s in flow.get("slots") or [] if isinstance(s, dict)}
    for number, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            problems.append(f"step {number} is not a step")
            continue
        kind = step.get("kind", "act")
        if kind not in macros.STEP_KINDS:
            problems.append(f"step {number} is a '{kind}', which is not a kind of step")
            continue
        blob = json.dumps({k: v for k, v in step.items()
                           if k not in ("picture", "code")})
        for ref in _SLOT_REF.findall(blob):
            if ref not in known and not re.match(r"^step\d+$", ref):
                problems.append(f"step {number} uses {{{{{ref}}}}}, which is neither a "
                                f"fill-in nor an earlier step's result")
        if kind == "code":
            earlier = known | {f"step{n}" for n in range(1, number)}
            problems.extend(code_problems(str(step.get("code") or ""), earlier, number))
        if step.get("save_as"):
            known.add(str(step["save_as"]).strip())
        if kind == "act" and step.get("mode") != "ai":
            tool = step.get("tool")
            func = registry.FUNCTIONS.get(tool)
            if func is None:
                problems.append(f"step {number} uses '{tool}', which is not an installed skill")
                continue
            if tool in tasks.META_TOOLS and tool != "run_task":
                problems.append(f"step {number} uses '{tool}', which manages the assistant "
                                f"rather than doing a job")
            _signature, required = tasks._signature_of(func)
            args = step.get("args") or {}
            missing = [k for k in required if k not in args and not
                       (k == "index" and step.get("target"))]
            if missing:
                problems.append(f"step {number} calls {tool} without {', '.join(missing)}")
        elif kind == "code":
            code = str(step.get("code") or "")
            refusal = guard.scan_code(code)
            if refusal:
                problems.append(f"step {number}'s code was refused: {refusal}")
        elif kind == "check" and not (step.get("expect") or step.get("expect_absent")):
            problems.append(f"step {number} checks for nothing")
    return problems


_STRING = re.compile(r"""(?P<prefix>(?<![\w])[rRbBuUfF]{0,2})(?P<q>'{3}|"{3}|'|")"""
                     r"""(?P<body>.*?)(?<!\\)(?P=q)""", re.DOTALL)
_FILL_IN = re.compile(r"\{\{(\w+)\}\}")


def code_without_templates(code):
    """
    A code step with its {{fill-ins}} turned into the variables they already are.

    Code is not filled in: the values arrive as variables. Builders write the
    template anyway, every way it can be written, and each meant the variable:
        Path('{{folder}}')        -> Path(folder)
        source = {{folder}}       -> source = folder
        f"{{name}}.zip"           -> f"{name}.zip"   (in an f-string {{ is a brace)
        "{{folder}}/Screenshots"  -> f"{folder}/Screenshots"
    """
    out, position = [], 0
    for match in _STRING.finditer(code):
        out.append(_FILL_IN.sub(r"\1", code[position:match.start()]))
        prefix, quote, body = match.group("prefix"), match.group("q"), match.group("body")
        whole = _FILL_IN.fullmatch(body.strip())
        if "b" in prefix.lower() or not _FILL_IN.search(body):
            out.append(match.group(0))
        elif whole and "f" not in prefix.lower():
            out.append(whole.group(1))
        elif "f" in prefix.lower():
            out.append(prefix + quote + _FILL_IN.sub(r"{\1}", body) + quote)
        elif not re.search(r"[{}]", _FILL_IN.sub("", body)):
            out.append("f" + prefix + quote + _FILL_IN.sub(r"{\1}", body) + quote)
        else:
            out.append(match.group(0))
        position = match.end()
    out.append(_FILL_IN.sub(r"\1", code[position:]))
    return "".join(out)


def call_lonely_function(code, known=()):
    """
    Code that only defines a function, with a call to it added.

    "def count_words(path): ... print(...)" and nothing else runs nothing, and a
    9B builder twice failed to see why when told. The call is plain: parameters
    named like a fill-in or earlier result get it; what it returns is printed.
    Left alone when anything is called already, or a parameter has no value.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return code
    if any(not isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.Assign,
                                ast.AnnAssign, ast.ClassDef, ast.Expr)) for n in tree.body) \
            or any(isinstance(n, ast.Expr) and not isinstance(n.value, ast.Constant)
                   for n in tree.body):
        return code
    functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    if not functions:
        return code
    main = next((f for f in reversed(functions) if f.name in ("main", "run")), None) \
        or next((f for f in reversed(functions) if not f.name.startswith("_")), functions[-1])
    arguments = main.args
    required = arguments.args[:len(arguments.args) - len(arguments.defaults)]
    names = set(known) | {"DESKTOP", "DOWNLOADS", "DOCUMENTS", "HOME"}
    passed = []
    for parameter in required:
        if parameter.arg in names:
            passed.append(f"{parameter.arg}={parameter.arg}")
        elif len(required) == 1 and len([k for k in known if not k.startswith("step")]) == 1:
            only = next(k for k in known if not k.startswith("step"))
            passed.append(f"{parameter.arg}={only}")
        else:
            return code
    return (code.rstrip() + f"\n\n_result = {main.name}({', '.join(passed)})\n"
            f"if _result is not None:\n    print(_result)\n")


def code_problems(code, known=(), number=1):
    """What would stop a code step from doing anything, found before it runs."""
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"step {number}'s code does not parse ({e.msg}, line {e.lineno})"]
    left = sorted(set(re.findall(r"\{\{(\w+)\}\}", code)))
    if left and left[0] in set(known):
        problems.append(f"step {number}'s code writes {{{{{left[0]}}}}}, but code is not "
                        f"filled in: use the variable {left[0]} itself")
    elif left:
        problems.append(f"step {number}'s code writes {{{{{left[0]}}}}}, and there is no "
                        f"fill-in or earlier result called {left[0]}. Add it as a slot, or use "
                        f"DESKTOP, DOWNLOADS, DOCUMENTS or HOME for the user's folders")
    defined = set(dir(__builtins__) if not isinstance(__builtins__, dict) else __builtins__)
    defined |= {"sys", "os", "io", "shutil", "glob", "re", "json", "math", "time", "pathlib",
                "Path", "HOME", "DESKTOP", "DOWNLOADS", "DOCUMENTS", "__file__"} | set(known)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            defined.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                defined.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            defined.update(node.names)
    missing = sorted({node.id for node in ast.walk(tree)
                      if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                      and node.id not in defined})
    if missing:
        problems.append(f"step {number}'s code uses {', '.join(missing[:3])}, which "
                        f"{'is' if len(missing) == 1 else 'are'} never defined -- a code step "
                        f"runs on its own, with only its fill-ins, earlier results and the "
                        f"folder variables")
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) \
                and re.match(r"^step\d+$", node.value.id) \
                and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            problems.append(f"step {number}'s code reads {node.value.id}[{node.slice.value!r}], "
                            f"but {node.value.id} is the text that step returned, not a dict")
            break
    if re.search(r"\b(?:selenium|webbrowser|playwright)\b", code):
        problems.append(f"step {number}'s code drives a browser; a code step cannot. Read "
                        f"pages with a read_webpage step, or use the browser_ skills")
    calls_print = any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"
                      for n in ast.walk(tree))
    if not calls_print:
        problems.append(f"step {number}'s code prints nothing, so it has no result -- "
                        f"print() what it found or did")
    else:
        top_level_runs = any(not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef,
                                                ast.ClassDef, ast.Import, ast.ImportFrom))
                             for n in tree.body)
        if not top_level_runs:
            problems.append(f"step {number}'s code only defines functions and never calls "
                            f"them, so nothing runs")
    return problems


# Words that describe what a check hopes for rather than text it will see: a
# check expecting "File content found" can never pass, whatever the file says.
_DESCRIBING = {"found", "exists", "exist", "present", "created", "successfully", "success",
               "succeeded", "visible", "shown", "appears", "appear", "is", "was", "are",
               "file", "files", "content", "contents", "confirmed", "verified", "correct",
               "correctly", "the", "a", "an", "now", "should", "be", "has", "been",
               "non-empty", "nonempty", "not-empty", "valid", "ok", "done", "complete",
               "completed", "updated", "changed", "saved", "renamed", "moved", "deleted",
               "folder", "folders", "empty", "exist", "there", "all", "any", "no"}


_FOLDER_WORDS = re.compile(r"folder|path|dir|directory|location|destination|where", re.I)
_PATH_ARGS = ("filename", "path", "source", "destination")


def _folder_slots(flow):
    """The fill-ins that name a folder: by name, or by the value the request gave."""
    given = dict(flow.get("try_now") or {})
    found = []
    for slot in flow.get("slots") or []:
        if not isinstance(slot, dict) or not slot.get("name"):
            continue
        value = str(given.get(slot["name"]) or slot.get("example") or slot.get("default") or "")
        named_folder = bool(_FOLDER_WORDS.search(slot["name"])) and "file" not in slot["name"].lower()
        looks_like_folder = (os.path.isabs(value) and not os.path.splitext(value)[1]) or (
            named_folder and not os.path.splitext(value)[1])
        if looks_like_folder:
            found.append(slot["name"])
    return found


def _pin_to_folder(step, flow):
    """
    "shopping.txt" -> "{{folder}}\\shopping.txt" when the request named one folder.

    A bare file name means the Desktop to the file skills. Asked to make a file
    in a named folder, a builder wrote the bare name -- and the file landed on
    the real Desktop. With exactly one folder in the request, that folder is
    what was meant.
    """
    folders = _folder_slots(flow)
    files = _file_slots(flow)
    args = step.setdefault("args", {})
    for key in _PATH_ARGS:
        value = args.get(key)
        if not isinstance(value, str) or not value.strip() or "{{" in value:
            continue
        text = value.strip().strip('"')
        if os.path.isabs(text) or text.lower().strip("\\/") in ("desktop", "downloads",
                                                                "documents", "home"):
            continue
        if text.lower() in files:
            # "report.txt" when the request gave C:\x\report.txt: that file, not
            # one of the same name on the Desktop.
            args[key] = "{{" + files[text.lower()] + "}}"
        elif len(folders) == 1:
            args[key] = "{{" + folders[0] + "}}\\" + text


def _file_slots(flow):
    """{file name: fill-in} for fill-ins whose value is a full path to a file."""
    given = dict(flow.get("try_now") or {})
    found = {}
    for slot in flow.get("slots") or []:
        if not isinstance(slot, dict) or not slot.get("name"):
            continue
        value = str(given.get(slot["name"]) or slot.get("example") or slot.get("default") or "")
        if os.path.isabs(value) and os.path.splitext(value)[1]:
            found[os.path.basename(value).lower()] = slot["name"]
    return found


def literal_expectation(expect):
    """What a check can really look for: "backup_x found" -> "backup_x"."""
    words = str(expect or "").strip().split()
    while words and words[0].lower().strip(".,:;!") in _DESCRIBING:
        words.pop(0)
    while words and words[-1].lower().strip(".,:;!") in _DESCRIBING:
        words.pop()
    return " ".join(words)


def _idle_check(step, previous, slot_names=()):
    """
    True for a check that cannot tell whether the skill worked.

    Builders add them out of habit: one that expects nothing; one that expects
    "Lines: [number]" (a placeholder never on screen); and one that reads the
    screen right after a code step, whose printed result is the evidence.
    """
    expect = str(step.get("expect") or step.get("expect_absent") or "")
    if not expect.strip() or expect.strip().lower() in ("false", "true", "none"):
        return True
    if re.search(r"\[[a-z _]+\]|<[a-z _]+>|placeholder|\{\{step\d+\}\}", expect, re.IGNORECASE):
        return True
    # Expecting its own input back: read_file(filename={{f}}) expecting {{f}} looks
    # for the file's name inside the file, and failed a backup that was fine.
    if any(expect.strip() == str(value).strip()
           for value in (step.get("args") or {}).values()):
        return True
    # "folder_path.zip": a fill-in's NAME, which never appears in any result.
    if any(re.search(rf"(?<![A-Za-z0-9_]){re.escape(n)}(?![A-Za-z0-9_])", expect)
           for n in slot_names if n and "{{" not in expect):
        return True
    return not step.get("tool") and bool(previous) and previous.get("kind") == "code"


def _normalise_flow(flow, name, description):
    """Fills in what the builder left out, so a valid flow is a complete one."""
    flow = copy.deepcopy(flow or {})
    flow["version"] = 2
    flow["name"] = name
    flow["description"] = str(flow.get("description") or description or name).strip()
    flow.setdefault("slots", [])
    steps = []
    for step in flow.get("steps") or []:
        if not isinstance(step, dict):
            continue
        step.setdefault("kind", "act")
        step.setdefault("note", step.get("tool") or step.get("kind"))
        if step.get("tool") == "run_python_script" and step["kind"] in ("act", "check"):
            # Fill-ins are pasted into a tool's arguments as plain text, so a path
            # landed in the code unquoted. A code step gets them as variables.
            code = str((step.get("args") or {}).get("code") or "")
            if step["kind"] == "check" and (not code or (steps and steps[-1].get("kind") == "code")):
                continue
            step = {"kind": "code", "code": code, "note": step.get("note"),
                    "on_failure": step.get("on_failure", "stop")}
        if step["kind"] == "act":
            step.setdefault("args", {})
            step.setdefault("mode", "fixed")
        if step["kind"] == "code":
            step["code"] = call_lonely_function(
                code_without_templates(str(step.get("code") or "")),
                {s.get("name") for s in flow.get("slots") or [] if isinstance(s, dict)}
                | {str(x.get("save_as")) for x in steps if x.get("save_as")}
                | {f"step{n}" for n in range(1, len(steps) + 1)})
        if step["kind"] == "check":
            for key in ("expect", "expect_absent"):
                if step.get(key):
                    step[key] = literal_expectation(step[key])
        if step.get("tool") in FILE_TOOLS | {"read_file", "list_directory"}:
            _pin_to_folder(step, flow)
        if step["kind"] == "check" and _idle_check(
                step, steps[-1] if steps else None,
                [x.get("name") for x in flow.get("slots") or [] if isinstance(x, dict)]):
            continue        # dropped, not a reason to refuse the skill
        steps.append(step)
    flow["steps"] = _checks_after_the_work(steps)
    flow["triggers"] = sorted({w for w in re.findall(r"[a-z]{4,}", name.lower())})
    return flow


def _checks_after_the_work(steps):
    """
    A check written before anything was done is moved to after it.

    "Check that shopping.txt exists", put first, failed every time -- the file
    was about to be made -- and the skill was mended over and over for a step
    that could never pass. At the end it checks the work, which is what it was
    for. Left alone when steps refer to each other by number.
    """
    first = next((i for i, st in enumerate(steps) if _step_changes_things(st)), None)
    if first is None or "{{step" in json.dumps(steps):
        return steps
    early = [i for i in range(first) if steps[i].get("kind") == "check" and steps[i].get("expect")]
    if not early:
        return steps
    return [st for i, st in enumerate(steps) if i not in early] + [steps[i] for i in early]


# ================================================================
# CHECKING A SKILL WRITTEN AS PYTHON
# ================================================================
def validate(code, expected_name):
    """None when the builder's code is a skill, or what is wrong with it."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return f"it is not valid Python ({e.msg} on line {e.lineno})"

    public = [node for node in tree.body
              if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
              and not node.name.startswith("_")]
    if not public:
        return "it does not define any function"
    names = [f.name for f in public]
    if expected_name not in names:
        return f"the function is called {', '.join(names)}, not {expected_name}"
    # Before the one-public-function rule: a skill that redefines ok() should be
    # told ok() is provided, not to rename it _ok.
    clash = [node.name for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in _RESERVED]
    if clash:
        return (f"it defines {', '.join(clash)}, which the skill template already provides "
                f"-- use them, do not redefine them")
    extra = [n for n in names if n != expected_name]
    if extra:
        return (f"it defines more than one public function ({', '.join(names)}); helpers "
                f"must start with an underscore")
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef):
            return "it uses async def; write an ordinary function"
        if not isinstance(node, (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.Assign,
                                 ast.AnnAssign, ast.ClassDef, ast.Expr)):
            return (f"it runs code at import time ({type(node).__name__}), which would "
                    f"execute the moment the skill is loaded rather than when it is called")
        if isinstance(node, ast.Expr) and not isinstance(node.value, ast.Constant):
            return "it runs code at import time rather than only inside the function"
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            if value is not None and any(isinstance(n, ast.Call) for n in ast.walk(value)):
                return "a module-level constant calls a function; move that into the function"
    target = next(f for f in public if f.name == expected_name)
    if not ast.get_docstring(target):
        return "the function has no docstring, so the brain would not know when to use it"
    refusal = guard.scan_code(code)
    if refusal:
        return refusal.replace("Refused: ", "")
    return None


_PERMISSION_HINTS = (
    ("network", r"\bimport\s+(?:requests|urllib|http|socket)|\bfrom\s+(?:requests|urllib|http)\b|"
                r"['\"](?:web_search|browser_\w+|read_webpage|play_music)['\"]"),
    ("filesystem", r"\bopen\s*\(|\bos\.(?:remove|rename|makedirs|listdir|walk|path)|\bshutil\.|"
                   r"\bpathlib\b|['\"](?:create_file|move_file|copy_file|delete_file|"
                   r"read_file|list_directory|organise_folder)['\"]"),
    ("subprocess", r"\bsubprocess\b|\bos\.system\b|\bos\.startfile\b|"
                   r"['\"](?:run_shell_command|run_python_script)['\"]|\"kind\":\s*\"code\""),
    ("input", r"\bpyautogui\b|\bkeyboard\b|\bpynput\b|['\"](?:press_key|press_hotkey|"
              r"type_text_into_active_window|click_at|double_click_at|right_click_at|"
              r"desktop_click_item_by_index|desktop_type_item_by_index|desktop_find_and_click)['\"]"),
    ("screen", r"\bsurface\.|\bmss\b|\bImageGrab\b|['\"](?:get_screen_analysis|"
               r"read_screen_text|desktop_map_active_window|desktop_read_window)['\"]|"
               r"\"kind\":\s*\"(?:choose|wait_for)\""),
    ("skills", r"\brun_skill\(|\"kind\":\s*\"act\""),
)


def permissions_for(code_or_flow):
    """What a skill reaches for, read from its source, for the review screen."""
    text = code_or_flow if isinstance(code_or_flow, str) else json.dumps(code_or_flow or {})
    return [permission for permission, pattern in _PERMISSION_HINTS
            if re.search(pattern, text or "")]


# ================================================================
# WHAT THE BUILDER IS TOLD
# ================================================================
_FLOW_SHAPE = """\
Reply with JSON only, in exactly this shape:
{"description": "<what it does, then when to use it -- the assistant reads this>",
 "slots": [{"name": "<snake_case>", "label": "<the question, e.g. Which song?>",
            "default": "", "example": "<an example value>"}],
 "steps": [<step>, ...],
 "try_now": {"<slot>": "<the value the request itself gave, if it gave one>"}}

Each <step> is one of these, and every one has a short plain-English "note":
 {"kind": "act", "tool": "<skill>", "args": {...}, "note": "...",
  "retries": 0, "on_failure": "stop", "save_as": ""}
     calls one of the skills listed below. on_failure is "stop", "continue" or
     "ai" (let the assistant work it out if this step fails).
 {"kind": "wait_for", "text": "<words that will appear on screen>", "timeout": 10, "note": "..."}
 {"kind": "choose", "looking_for": "<what to pick, may use {{slot}}>", "then": "click", "note": "..."}
     looks at the numbered items on screen and clicks the one matching the description.
 {"kind": "check", "tool": "<a read-only skill, or empty to read the screen>", "args": {},
  "expect": "<a few words that will appear WORD FOR WORD in what the tool returns, such as
  the file's name -- never a description like 'file found' or 'created successfully'>",
  "note": "..."}
 {"kind": "code", "code": "<python>", "note": "..."}
     for work over files, data, the web or the screen. It runs as a plain Python script
     in a process of its own: it cannot call skills or drive the browser, and a function
     it defines does nothing unless the script calls it. It may use requests, bs4, PIL
     (PIL.ImageGrab.grab() takes a screenshot) and pyautogui. Never fake a result:
     no placeholders. It must print() the
     answer -- what it prints is the step's result. Every fill-in and every earlier
     result (step1, step2, a save_as name) is already a Python variable: write folder,
     never '{{folder}}'. An earlier result is the TEXT that step returned (a str), never
     a dict or a list. When a job needs computing, one code step that reads the files
     or the web itself beats parsing another step's text. DESKTOP, DOWNLOADS, DOCUMENTS and HOME hold the user's folders,
     and os, re, json, glob, shutil, time and Path are imported.
 {"kind": "wait", "seconds": 1, "note": "..."}

Write {{slot_name}} inside any value to fill it in when the skill runs, and {{stepN}}
or a save_as name to use what an earlier step returned."""

_FLOW_RULES = """\
Rules:
- Use only the skills listed, by their exact names, with every required argument.
- Anything that would differ next time (a song, a name, a file, a time) is a slot. What
  the request leaves general -- "a folder", "a city", "a file" -- is a slot too, never a
  guess like the Desktop. What never changes (a website's address, a format) is written
  into the step, not made a slot.
- A folder or file the request names is already its full path: use it as it is, in every
  step that touches it ({{folder}}\\name.txt). Never get_user_folders to "find" it, and
  never a bare file name -- a bare name lands on the Desktop.
- To find something out from the web, read it: read_webpage on a page that states it
  (wttr.in/<city>?format=3 for weather, api.ipify.org for the public IP) or web_search.
  Never open a browser just to read, and never wait_for words you have not seen.
- The last step's result is what the user is told, so the skill ends with the answer
  (or a check that it was done), not with a notification about it.
- Prefer skills that find things by name (open_app, desktop_find_and_click, choose)
  over positions, and wait_for what you are waiting for instead of fixed waits.
- End with a check step whenever there is a way to see that it worked.
- Keep it short: the fewest steps that do the job reliably."""

_SKILL_API = """\
Inside your function you may use these, which the skill template provides:
- run_skill(name, **arguments) -> str   calls one of the assistant's skills listed
  below and returns its answer. Read the answer: it says when something failed.
- has_skill(name) -> bool               whether a skill is installed right now.
- ok(text) / fail(text)                 what to RETURN: a sentence that also says
  whether the job worked.
- surface.read() -> {"kind", "listing", "items": [(number, type, label), ...]}
  surface.choose(wanted, items) -> (number, label, why)
  surface.click(number, kind) -> str
  surface.wait_for(text, timeout=15) -> str
- The standard library, plus pyautogui, requests, bs4 and PIL if the job needs them.
  Import inside the function."""

_CODE_RULES = """\
Rules for the code:
- Write ONE public function named exactly {name}. Helpers must start with "_".
- Every parameter is a str, int, float or bool, with a default where sensible.
- Return ok("...") or fail("...") with a plain sentence saying what happened.
- Catch your own errors and return fail("...") with the problem as a sentence.
- The docstring is what the brain reads to decide when to call it: first line what it
  does, then when to use it, addressed to the assistant.
- No code outside the function except imports and constants. Do not redefine
  run_skill, has_skill, ok, fail or surface. Never read keys.txt or config files.
- Output the code only, in one ```python block."""


# The building blocks most skills are made of, shown whatever the description
# says. Ranking by the description's words alone gave "weather for a city" a list
# of browser clicks and no way to read a web page, so the builder invented one.
BUILDER_STAPLES = ["read_webpage", "web_search", "list_directory", "read_file", "create_file",
                   "get_user_folders", "open_app", "desktop_find_and_click", "press_key",
                   "type_text_into_active_window", "browser_go_to", "browser_get_page_text",
                   "set_clipboard", "send_notification"]


def _catalogue(text, budget=6000):
    import tasks
    functions = registry.working_set(text, keep=BUILDER_STAPLES, budget_tokens=budget,
                                     core=False, exclude=tasks.META_TOOLS)
    lines = []
    for func in functions:
        signature, _required = tasks._signature_of(func)
        doc = (func.__doc__ or "").strip().split("\n")[0]
        lines.append(f"- {func.__name__}({signature}): {doc[:150]}")
    return "\n".join(lines) or "(no relevant skills are installed)"


def _builder_label():
    try:
        import brains
        return brains.describe("builder")
    except Exception:
        return "the builder"


def _builder_call(prompt, images=None, json_mode=False):
    """(text, usage) from the builder. Raises ProviderError."""
    import brains
    from brains import ProviderError
    result = brains.complete("builder", prompt, images=images, json_mode=json_mode,
                             temperature=0.1)
    if result.stop == "refusal":
        raise ProviderError(result.text or "The builder declined.", kind="refused")
    return result.text, {"input": int(result.usage.get("input") or 0),
                         "output": int(result.usage.get("output") or 0)}


def _add_usage(total, extra):
    total["input"] += extra.get("input", 0)
    total["output"] += extra.get("output", 0)


def _parse_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    outermost = re.search(r"\{.*\}", text, re.DOTALL)
    for candidate in (text, outermost.group(0) if outermost else None):
        if not candidate:
            continue
        try:
            value = json.loads(candidate)
            if isinstance(value, dict):
                return value
        except Exception:
            continue
    return None


def _ask_for_flow(prompt, name, description, images=None, attempts=2):
    """(flow, problems, usage) -- the builder fixes its own mistakes, not us."""
    from brains import ProviderError
    used = {"input": 0, "output": 0}
    try:
        text, extra = _builder_call(prompt, images=images, json_mode=True)
        _add_usage(used, extra)
    except ProviderError as e:
        return None, [f"The builder could not be reached: {e.message}"], used
    flow = _parse_json(text)
    for _attempt in range(attempts):
        problems = (validate_flow(_normalise_flow(flow, name, description))
                    if flow else ["the builder's answer was not valid JSON"])
        if not problems:
            return _normalise_flow(flow, name, description), [], used
        try:
            text, extra = _builder_call(
                "This skill was rejected:\n- " + "\n- ".join(problems)
                + f"\n\nFix it and return the corrected JSON only.\n\n{_FLOW_SHAPE}\n\n"
                + f"{_FLOW_RULES}\n\nTHE SKILL TO FIX:\n{json.dumps(flow or {})[:6000]}",
                json_mode=True)
            _add_usage(used, extra)
        except ProviderError as e:
            return _normalise_flow(flow, name, description) if flow else None, \
                problems + [f"(and the builder could not fix it: {e.message})"], used
        repaired = _parse_json(text)
        if not repaired or repaired == flow:
            break
        flow = repaired
    flow = _normalise_flow(flow, name, description) if flow else None
    return flow, (validate_flow(flow) if flow else ["no usable answer"]), used


def _ask_for_code(prompt, name, images=None, attempts=2):
    """(code, problems, usage) for the Python format."""
    import cloud
    from brains import ProviderError
    used = {"input": 0, "output": 0}
    try:
        text, extra = _builder_call(prompt, images=images)
        _add_usage(used, extra)
    except ProviderError as e:
        return "", [f"The builder could not be reached: {e.message}"], used
    code = cloud.strip_fences(text)
    for _attempt in range(attempts):
        problem = validate(code, name)
        if problem is None:
            return code, [], used
        try:
            text, extra = _builder_call(
                f"This skill was rejected because {problem}. Fix it and return the corrected "
                f"code only.\n\n{_CODE_RULES.format(name=name)}\n\n```python\n{code}\n```")
            _add_usage(used, extra)
        except ProviderError as e:
            return code, [problem, f"(and the builder could not fix it: {e.message})"], used
        repaired = cloud.strip_fences(text)
        if not repaired or repaired == code:
            break
        code = repaired
    problem = validate(code, name)
    return code, ([problem] if problem else []), used


def default_format():
    import prefs
    return prefs.get("teach.format", "steps") or "steps"


# ================================================================
# THE FOUR DOORS
# ================================================================
def generate(description, name="", feedback="", previous=None, fmt=None) -> Draft:
    """A draft written from a description of what the skill should do."""
    fmt = fmt or (previous.format if previous is not None else default_format())
    name = clean_name(name) or (previous.name if previous is not None else suggest_name(description))
    revision = ""
    if previous is not None and feedback:
        shown = json.dumps(previous.flow, indent=1)[:6000] if previous.format == "steps" \
            else previous.code
        revision = (f"\n\nThis is a revision. The previous version:\n{shown}\n\n"
                    f"What needs to change:\n{feedback}")
    catalogue = _catalogue(description)
    if fmt == "code":
        code, problems, used = _ask_for_code(
            "Write a skill (one Python function) for a Windows desktop assistant.\n\n"
            f"WHAT IT SHOULD DO:\n{description}\n\nSKILLS IT CAN CALL WITH run_skill:\n"
            f"{catalogue}\n\n{_SKILL_API}\n\n{_CODE_RULES.format(name=name)}{revision}", name)
        flow = None
    else:
        flow, problems, used = _ask_for_flow(
            "Build a skill for a Windows desktop assistant, as a list of steps.\n\n"
            f"WHAT IT SHOULD DO:\n{description}\n\nSKILLS THE STEPS CAN USE:\n{catalogue}\n\n"
            f"{_FLOW_SHAPE}\n\n{_FLOW_RULES}{revision}", name, description)
        code = ""
    draft = Draft(name, description, fmt=fmt, flow=flow, code=code,
                  origin=getattr(previous, "origin", "described"),
                  source=getattr(previous, "source", ""), builder=_builder_label(),
                  problems=problems, usage=used, draft_id=getattr(previous, "id", None),
                  history=(previous.history + [feedback]) if previous is not None else [])
    return draft.save()


def describe_recording(macro) -> str:
    """A recording, written out for the builder to read."""
    lines = []
    for number, step in enumerate(macro.get("steps", []), start=1):
        if step.get("skip"):
            continue
        kind = step.get("kind", "act")
        if kind != "act":
            details = {k: step[k] for k in ("seconds", "text", "looking_for", "then", "timeout",
                                            "expect", "code") if k in step}
            lines.append(f"{number}. [{kind}] {json.dumps(details)}")
            continue
        entry = {"skill": step.get("tool"), "arguments": step.get("args") or {}}
        target = step.get("target") or {}
        clicked = {k: v for k, v in target.items()
                   if k in ("type", "name", "automation_id", "window") and v}
        if clicked:
            entry["clicked_control"] = clicked
        if step.get("mode") == "ai":
            entry["work_out"] = step.get("goal") or step.get("note")
        lines.append(f"{number}. {step.get('note', '')} -> {json.dumps(entry)}")
    slots = macro.get("slots") or []
    if slots:
        lines.append("\nValues that change each time (keep these as slots):")
        for slot in slots:
            lines.append(f"- {slot['name']}: {slot.get('label', '')} "
                         f"(this time it was {slot.get('example', slot.get('default', ''))!r})")
    return "\n".join(lines)


def _step_pictures(macro, limit=6):
    """A few of the recording's step pictures, for a builder that can see."""
    import base64
    import io
    import macros
    try:
        import brains
        if not brains.supports_vision("builder"):
            return None
    except Exception:
        return None
    folder = macros.shots_dir(macro.get("name", ""))
    pictures = []
    for step in macro.get("steps", []):
        picture = step.get("picture")
        path = os.path.join(folder, picture) if picture else ""
        if path and os.path.isfile(path):
            try:
                from PIL import Image
                image = Image.open(path).convert("RGB")
                image.thumbnail((720, 720))
                buffer = io.BytesIO()
                image.save(buffer, "JPEG", quality=75)
                pictures.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
            except Exception:
                continue
        if len(pictures) >= limit:
            break
    return pictures or None


def draft_from_recording(recording, description="", name="", fmt=None) -> Draft:
    """A recording, polished by the builder into a robust skill."""
    import macros
    macro = macros.load(macros.path_for(recording)) if isinstance(recording, str) else recording
    fmt = fmt or default_format()
    name = clean_name(name or macro.get("name", "")) or "recorded_skill"
    description = description or macro.get("description") or f"Does the '{name}' job."
    images = _step_pictures(macro)
    tools_used = " ".join(s.get("tool", "") for s in macro.get("steps", []))
    briefing = (
        "A user showed a Windows desktop assistant how to do a job once, and it was "
        "recorded step by step. Turn the recording into one reliable skill.\n\n"
        f"WHAT THE JOB IS:\n{description}\n\nTHE RECORDING:\n{describe_recording(macro)}\n\n"
        + ("Pictures of the screen at some of the steps are attached, in order.\n\n"
           if images else "")
        + "Make it robust, not a literal replay: open apps by name, find controls by their "
          "names, wait for things to appear rather than sleeping, and check that it worked "
          "at the end.\n\n"
        f"SKILLS AVAILABLE:\n{_catalogue(description + ' ' + tools_used)}\n\n")
    if fmt == "code":
        code, problems, used = _ask_for_code(
            briefing + f"{_SKILL_API}\n\n{_CODE_RULES.format(name=name)}", name, images=images)
        flow = None
    else:
        flow, problems, used = _ask_for_flow(briefing + f"{_FLOW_SHAPE}\n\n{_FLOW_RULES}",
                                             name, description, images=images)
        code = ""
    return Draft(name, description, fmt=fmt, flow=flow, code=code, origin="recording",
                 source=macro.get("name", ""), builder=_builder_label(), problems=problems,
                 usage=used).save()


def flow_from_trace(trace, name="", description=""):
    """
    A finished task's successful calls, as a step list -- no model needed.

    Built with the same machinery a recording uses, so values worth opening up
    are proposed as fill-ins the same way, and each step keeps the goal the
    planner gave it as its note.
    """
    import macros
    raw, notes = [], []
    for step in trace.get("steps", []):
        good = [a for a in step.get("attempts", []) if a.get("verdict") == "done"]
        if not good:
            continue
        attempt = good[-1]
        raw.append({"tool": attempt.get("tool"), "args": dict(attempt.get("args") or {}),
                    "descriptor": None, "result": attempt.get("result", "")})
        notes.append(step.get("goal") or attempt.get("tool"))
    name = clean_name(name) or suggest_name(trace.get("goal", ""))
    flow = macros.build(name, raw, description or trace.get("goal", ""))
    for step, note in zip(flow["steps"], notes):
        step["note"] = note
        step["on_failure"] = "stop"
    return flow


def draft_from_task(trace, description="", name="", polish=False) -> Draft:
    """A finished multi-step task, made into one skill."""
    if isinstance(trace, str):
        import tasks
        trace = next((t for t in tasks.recent_traces(200) if t.get("id") == trace), None)
        if trace is None:
            return Draft(name or "skill", description, problems=["that task could not be found"])
    flow = flow_from_trace(trace, name, description)
    name = flow["name"]
    draft = Draft(name, description or trace.get("goal", ""), fmt="steps", flow=flow,
                  origin="task", source=trace.get("id", ""), builder="",
                  problems=validate_flow(flow))
    if polish:
        draft = polish_flow(draft, "Make it reliable for next time: add waits and a final "
                                   "check where they would help.")
    return draft.save()


def draft_from_script(name, description="") -> Draft:
    """The script that just ran, kept as a one-step skill you can read and edit."""
    remembered = last_script()
    name = clean_name(name) or suggest_name(description or remembered["goal"])
    if not remembered["code"]:
        return Draft(name, description, problems=["no script has been run in this session"])
    flow = _normalise_flow({
        "description": description or remembered["goal"] or f"Runs the {name} script.",
        "slots": [],
        "steps": [{"kind": "code", "code": remembered["code"],
                   "note": description or remembered["goal"] or "Run the script",
                   "on_failure": "stop"}]}, name, description)
    return Draft(name, description or remembered["goal"], fmt="steps", flow=flow,
                 origin="script", problems=validate_flow(flow)).save()


def _mend_flow(draft, notes) -> Draft:
    """
    Has the builder fix a skill that was tried and failed, from what happened.

    Not polish_flow: that asks to turn values into slots, and a skill that had
    made a website's address a slot was "mended" into more slots.
    """
    flow, problems, used = _ask_for_flow(
        "A skill for a Windows desktop assistant was tried on a real request and did not "
        "work. Fix it.\n\n"
        f"THE REQUEST IT WAS TRIED ON:\n{draft.description}\n\n"
        f"WHAT HAPPENED:\n{notes}\n\n"
        f"THE SKILL:\n{json.dumps(draft.flow, indent=1)[:8000]}\n\n"
        "Read the error and change what caused it: a wrong value, a wrong address, a wrong "
        "skill, or code that is wrong. Keep the steps that worked. Give try_now the values "
        "for the request above.\n\n"
        f"SKILLS AVAILABLE:\n{_catalogue(draft.description)}\n\n{_FLOW_SHAPE}\n\n{_FLOW_RULES}",
        draft.name, draft.description)
    if flow is None:
        draft.problems = problems
        return draft.save()
    mended = Draft(draft.name, draft.description, fmt="steps", flow=flow,
                   origin=draft.origin, source=draft.source, builder=_builder_label(),
                   problems=problems, usage=used, draft_id=draft.id,
                   history=draft.history + ["mended after a try"])
    return mended.save()


def polish_flow(draft, instructions="") -> Draft:
    """Has the builder improve a step list that already exists."""
    flow, problems, used = _ask_for_flow(
        "Improve this skill for a Windows desktop assistant. Keep what it does; make it "
        "more reliable and turn values that would change next time into slots.\n\n"
        + (f"WHAT TO CHANGE:\n{instructions}\n\n" if instructions else "")
        + f"THE SKILL NOW:\n{json.dumps(draft.flow, indent=1)[:8000]}\n\n"
        f"SKILLS AVAILABLE:\n{_catalogue(draft.description)}\n\n{_FLOW_SHAPE}\n\n{_FLOW_RULES}",
        draft.name, draft.description)
    if flow is None:
        draft.problems = problems
        return draft.save()
    polished = Draft(draft.name, draft.description, fmt="steps", flow=flow,
                     origin=draft.origin, source=draft.source, builder=_builder_label(),
                     problems=problems, usage=used, draft_id=draft.id,
                     history=draft.history + [instructions or "polish"])
    return polished.save()


def revise(draft, feedback, test_output="") -> Draft:
    """Sends a draft back to the builder with your notes (and what a test run said)."""
    notes = feedback.strip()
    if test_output:
        notes += f"\n\nWhen it was tried, it returned:\n{str(test_output)[:2500]}"
    if draft.format == "steps" and draft.flow and test_output:
        return _mend_flow(draft, notes)
    if draft.format == "steps" and draft.flow:
        return polish_flow(draft, notes)
    return generate(draft.description, draft.name, feedback=notes, previous=draft)


# ================================================================
# TRYING A DRAFT, AND INSTALLING IT
# ================================================================
_TEMPLATE = '''"""
{title}

{description}

Written by Das's builder ({builder}) on {date}, {origin}.
Nothing in this file runs until it has been reviewed and approved in Das.
"""
_app = None


def run_skill(name, /, **arguments):
    """Calls another of the assistant's skills by name and returns its answer."""
    if _app is None:
        return "The skill system is not ready."
    return _app.call(name, **arguments)


def has_skill(name):
    return bool(_app is not None and _app.has(name))


def ok(text):
    return _app.ok(text) if _app is not None else str(text)


def fail(text):
    return _app.fail(text) if _app is not None else str(text)


class _Surface:
    """Reading and choosing from whatever is on screen (see surface.py)."""

    def __getattr__(self, item):
        return getattr(_app.surface, item)


surface = _Surface()


# ---- written by the builder -------------------------------------------------
{code}
# ------------------------------------------------------------------------------


def register(app):
    global _app
    _app = app
    app.add_function({name}, changes_screen={changes_screen})
'''

_ORIGIN_WORDS = {"described": "from a description", "recording": "from a recording",
                 "task": "from a task that worked", "script": "from a script that worked"}


def plugin_source(draft, code=None) -> str:
    code = (code if code is not None else draft.code).strip()
    origin = _ORIGIN_WORDS.get(draft.origin, draft.origin)
    if draft.source:
        origin += f" ({draft.source})"
    title = draft.name.replace("_", " ").capitalize()
    touches_screen = any(p in permissions_for(code) for p in ("input", "screen"))
    # The description lands inside a docstring; a stray triple quote would end it.
    description = draft.description.strip().replace('"""', "'''").replace("\\", "/")
    return _TEMPLATE.format(title=title, description=description,
                            builder=draft.builder or "the builder",
                            date=time.strftime("%Y-%m-%d"), origin=origin,
                            code=code, name=draft.name,
                            changes_screen="True" if touches_screen else "False")


# Code that writes, moves, deletes, sends or presses something. Reading is safe to
# repeat; these are not -- a skill tried a second time renamed nothing, because
# the first try already had, and was then judged a failure for it.
_CODE_CHANGES = re.compile(
    r"open\([^)]*['\"][wax]\+?['\"]|\.write(?:_text|_bytes)?\(|\.writelines\("
    r"|\b(?:os|shutil)\.(?:remove|unlink|rename|renames|replace|move|copy\w*|mkdir|makedirs"
    r"|rmdir|removedirs|rmtree|chmod|utime|system|startfile|make_archive)\b"
    r"|\.(?:unlink|rename|mkdir|rmdir|touch|save|extractall|symlink_to)\("
    r"|\bsubprocess\b|\brequests\.(?:post|put|patch|delete)\b"
    r"|\bpyautogui\.(?:click|doubleClick|press|write|typewrite|hotkey|moveTo|drag\w*)\b"
    r"|ZipFile\([^)]*['\"][wax]['\"]|\bwinreg\.(?:Set|Delete|Create)|\bsend2trash\b"
    r"|\bctypes\b|\bkeyboard\.")


def code_changes_things(code):
    """True unless the code plainly only reads and prints."""
    return bool(_CODE_CHANGES.search(str(code or "")))


def _step_changes_things(step):
    kind = step.get("kind", "act")
    if kind == "code":
        return code_changes_things(step.get("code"))
    if kind == "act":
        try:
            import registry
            return not registry.is_read_only(str(step.get("tool") or ""))
        except Exception:
            return True
    return False


# ================================================================
# REHEARSING ON A SCRATCH COPY
# ================================================================
# A skill that changes things gets one real try: a second would do it twice. So
# a file job that went wrong once could not be mended and tried again. When
# everything such a skill changes is inside the folders and files the request
# names, it is rehearsed on a copy of them instead -- mended and retried there
# as often as it needs -- and run for real once, when it has worked.
FILE_TOOLS = {"create_file", "append_to_file", "create_folder", "move_file", "copy_file",
              "delete_file", "organise_folder"}
SCRATCH_MOST_BYTES = 200 * 1024 * 1024
SCRATCH_MOST_FILES = 5000
# Code that reaches past the request's own paths: the user's folders, the
# working folder, or a path it builds from the environment.
_CODE_REACHES_OUT = re.compile(
    r"\b(?:DESKTOP|DOWNLOADS|DOCUMENTS|HOME|expanduser|USERPROFILE|environ|getenv|getcwd"
    r"|chdir|home\(\)|cwd\(\))\b")
_ABSOLUTE_PATH = re.compile(r"(?i)\b[a-z]:[\\/][^'\"\n]*")


class _Scratch:
    def __init__(self, root, flow, values, mapping):
        self.root, self.flow, self.values, self.mapping = root, flow, values, mapping

    def close(self):
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)


def _norm(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _inside(path, folder):
    path, folder = _norm(path), _norm(folder)
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _swap(value, mapping):
    """Every original path in a value (text, list or dict), pointed at its copy."""
    if isinstance(value, dict):
        return {k: _swap(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [_swap(v, mapping) for v in value]
    if not isinstance(value, str):
        return value
    for original, copy_ in sorted(mapping.items(), key=lambda kv: -len(kv[0])):
        # As written: plainly, with forward slashes, or doubled inside Python code.
        for before, after in ((original.replace("\\", "\\\\"), copy_.replace("\\", "\\\\")),
                              (original, copy_),
                              (original.replace("\\", "/"), copy_.replace("\\", "/"))):
            value = value.replace(before, after)
    return value


def _tree(root):
    """Every file and folder under root, folders marked with a trailing slash."""
    found = set()
    for folder, dirs, files in os.walk(root):
        for name in dirs:
            relative = os.path.relpath(os.path.join(folder, name), root)
            if not re.fullmatch(r"\d+", relative):          # the copy's own numbered holder
                found.add(relative + os.sep)
        for name in files:
            found.add(os.path.relpath(os.path.join(folder, name), root))
    return found


def _disk_change(before, after, root, most=25):
    """What a rehearsal did to the copy, in words, as real paths."""
    def shown(paths):
        paths = sorted(paths)
        text = ", ".join(p.split(os.sep, 1)[-1] or p for p in paths[:most])
        return text + (f" and {len(paths) - most} more" if len(paths) > most else "")
    empty = sorted(p for p in after if p.endswith(os.sep) and not any(
        q != p and q.startswith(p) for q in after))
    lines = ["ON DISK (checked, not what the skill said):"]
    lines.append(f"  removed: {shown(before - after) or 'nothing'}")
    lines.append(f"  added: {shown(after - before) or 'nothing'}")
    lines.append(f"  now there: {shown(after) or 'nothing'}")
    if empty:
        lines.append(f"  empty folders now: {shown(empty)}")
    return "\n".join(lines)


def scratch_copy(flow, values):
    """
    A copy of what the skill would change, with the flow and values pointed at it
    -- or None when a rehearsal could not be kept to the copy.
    """
    import shutil
    import tempfile
    steps = flow.get("steps") or []
    changing = [step for step in steps if _step_changes_things(step)]
    if not changing:
        return None
    paths = {k: str(v) for k, v in (values or {}).items()
             if isinstance(v, str) and os.path.isabs(v.strip().strip('"'))}
    existing = [p for p in paths.values() if os.path.exists(p)]
    if not existing:
        return None
    # The outermost existing paths are copied; the rest map inside them.
    roots = []
    for path in sorted(existing, key=lambda p: len(_norm(p))):
        if not any(_inside(path, root) for root in roots):
            roots.append(path)
    size = count = 0
    for root in roots:
        if os.path.isfile(root):
            size, count = size + os.path.getsize(root), count + 1
            continue
        for folder, _dirs, files in os.walk(root):
            for name in files:
                count += 1
                try:
                    size += os.path.getsize(os.path.join(folder, name))
                except OSError:
                    pass
            if size > SCRATCH_MOST_BYTES or count > SCRATCH_MOST_FILES:
                return None
    if size > SCRATCH_MOST_BYTES or count > SCRATCH_MOST_FILES:
        return None
    for path in paths.values():                 # a new path must sit inside a copied one
        if not any(_inside(path, root) for root in roots) and \
                not any(_inside(os.path.dirname(_norm(path)), r) for r in roots if os.path.isdir(r)):
            return None
    for step in changing:
        if step.get("kind") == "code":
            code = str(step.get("code") or "")
            if _CODE_REACHES_OUT.search(code):
                return None
            for literal in _ABSOLUTE_PATH.findall(code):
                if not any(_inside(literal.strip(), root) for root in roots):
                    return None
        elif step.get("tool") not in FILE_TOOLS:
            return None                         # a notification, a key press: not copyable
        else:
            for key, value in (step.get("args") or {}).items():
                if key not in _PATH_ARGS:
                    continue                    # content, not a place
                text = str(value)
                if "{{step" in text:
                    return None
                filled = re.sub(r"\{\{(\w+)\}\}", lambda m: paths.get(m.group(1), m.group(0)), text)
                # Anything not plainly inside the request's own paths -- a bare
                # "pdfs" is the Desktop's -- would change something real.
                if "{{" in filled or not os.path.isabs(filled) or \
                        not any(_inside(filled, root) for root in roots):
                    return None
    box = tempfile.mkdtemp(prefix="das-rehearsal-")
    places = {}
    for number, root in enumerate(roots, 1):
        place = os.path.join(box, str(number), os.path.basename(_norm(root)) or "root")
        os.makedirs(os.path.dirname(place), exist_ok=True)
        if os.path.isdir(root):
            shutil.copytree(root, place)
        else:
            shutil.copy2(root, place)
        places[root] = place
    mapping = {}
    for path in set(paths.values()) | set(roots):
        clean = path.strip().strip('"')
        root = next(r for r in roots if _inside(clean, r)
                    or _inside(os.path.dirname(_norm(clean)), r))
        relative = os.path.relpath(_norm(clean), _norm(root))
        mapping[clean.rstrip("\\/")] = os.path.normpath(os.path.join(places[root], relative))
    return _Scratch(box, _swap(copy.deepcopy(flow), mapping),
                    {k: _swap(v, mapping) for k, v in (values or {}).items()}, mapping)


def _try_steps(draft, values=None, flow=None, progress=None):
    """(report, changed): a step list's try, and whether it changed anything."""
    import macros
    flow = flow if flow is not None else draft.flow
    problems = validate_flow(flow)
    if problems:
        return f"It cannot be tried yet: {problems[0]}.", False
    results, _filled = macros.run_flow(flow, values, progress=progress)
    steps = flow.get("steps") or []
    changed = []
    for r in results:
        step = steps[r.number - 1] if 0 < r.number <= len(steps) else {}
        # A code step that failed may have done half its work before it did.
        ran = r.status == "done" or (r.status == "failed" and step.get("kind") == "code")
        if ran and _step_changes_things(step):
            changed.append(r.note)
    failures = sum(1 for r in results if r.status == "failed")
    # The step editor's lines are cut short for display. Here the last answer
    # and every failure are read -- by the user, the builder and the auditor --
    # so they are given whole: a cut answer read as a wrong one.
    lines = []
    for position, r in enumerate(results):
        if r.status == "failed":
            lines.append(f"{r.number}. {r.note} -- FAILED: {str(r.result)[:1200]}")
        elif r.status == "done":
            lines.append(f"{r.number}. {r.note} -> "
                         f"{str(r.result)[:2000 if position == len(results) - 1 else 400]}")
        else:
            lines.append(r.line())
    return "\n".join(lines) + (
        "\nEverything worked." if not failures else f"\n{failures} step(s) did not work."), changed


def try_out(draft, values=None, code=None, flow=None, progress=None) -> str:
    """
    Runs a draft once, before it is installed, with the values you give it.

    This executes the draft -- which is exactly what pressing "Try it" on the
    review screen means. A step list runs through the same runner as any
    installed skill, reporting each step as it goes; a Python draft runs in a
    throwaway module with its own plugin context, so nothing is registered.
    """
    if draft.format == "steps":
        return _try_steps(draft, values, flow, progress)[0]

    import types
    import tempfile
    import pluginapi
    from agent import call_tool

    source = plugin_source(draft, code)
    problem = validate(code if code is not None else draft.code, draft.name)
    if problem:
        return f"It cannot be tried yet: {problem}."
    folder = tempfile.mkdtemp(prefix="das-skill-try-")
    manifest = pluginapi.Manifest({"id": "skill-trial", "name": draft.name,
                                   "version": "0.0.1", "description": draft.description},
                                  os.path.join(folder, "manifest.json"))
    app = pluginapi.PluginAPI(manifest, folder)
    module = types.ModuleType(f"skill_trial_{draft.name}")
    try:
        exec(compile(source, f"<draft {draft.name}>", "exec"), module.__dict__)  # noqa: S102
        module.register(app)
    except Exception as e:
        return f"It did not load: {type(e).__name__}: {e}"
    func = dict(app._functions).get(draft.name)
    if func is None:
        return "It loaded but did not register its function."
    return str(call_tool(draft.name, func, dict(values or {})))


def install(draft, code=None, flow=None) -> tuple:
    """
    Installs an approved draft and starts it. Returns (skill name or plugin id, message).

    What is installed is what was passed in -- the exact steps or code that were
    on the review screen when you pressed Approve, including your edits.
    """
    if draft.format == "steps":
        return _install_flow(draft, flow if flow is not None else draft.flow)
    return _install_code(draft, code if code is not None else draft.code)


def _install_flow(draft, flow):
    import macros
    problems = validate_flow(flow)
    if problems:
        return None, f"It was not installed: {problems[0]}."
    flow = copy.deepcopy(flow)
    flow.pop("try_now", None)
    name = _unique_skill_name(macros.slug(flow.get("name") or draft.name))
    flow["name"] = name
    flow["version"] = 2
    flow["made_by"] = {"builder": draft.builder, "origin": draft.origin,
                       "source": draft.source, "date": time.strftime("%Y-%m-%d")}
    path = macros.save(flow)
    registry.reload_macros()
    message = registry.trust_macro(name)
    discard(draft.id)
    return name, f"Installed '{name}' as a skill made of {len(flow['steps'])} steps. {message}"


def _install_code(draft, code):
    import pluginapi
    import prefs

    problem = validate(code, draft.name)
    if problem:
        return None, f"It was not installed: {problem}."
    base_id = f"skill-{draft.name.replace('_', '-')}"[:36].rstrip("-")
    plugin_id, counter = base_id, 2
    while os.path.exists(os.path.join(registry.PLUGINS_DIR, plugin_id)):
        plugin_id = f"{base_id[:33]}-{counter}"
        counter += 1
    folder = os.path.join(registry.PLUGINS_DIR, plugin_id)
    refusal = guard.check(folder, action="write a skill to")
    if refusal:
        return None, refusal
    os.makedirs(folder, exist_ok=True)

    author = prefs.get("ui.user_name") or getattr(controls, "USER_NAME", "") or "you"
    manifest = {
        "id": plugin_id, "name": draft.name.replace("_", " ").capitalize(),
        "version": "1.0.0", "minAppVersion": pluginapi.API_VERSION,
        "description": draft.description.strip()[:300] or f"The {draft.name} skill.",
        "author": f"{author} (made with Das)", "permissions": permissions_for(code),
        "entry": "plugin.py", "tags": ["skill", draft.origin],
        "generatedBy": draft.builder, "origin": draft.origin,
    }
    with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
    with open(os.path.join(folder, "plugin.py"), "w", encoding="utf-8") as handle:
        handle.write(plugin_source(draft, code))
    with open(os.path.join(folder, "README.md"), "w", encoding="utf-8") as handle:
        handle.write(f"# {manifest['name']}\n\n{manifest['description']}\n\nMade with Das's "
                     f"builder ({draft.builder}), {_ORIGIN_WORDS.get(draft.origin, draft.origin)}.\n")

    info = registry.add_plugin_folder(folder)
    message = registry.approve_plugin(plugin_id, info.fingerprint)
    discard(draft.id)
    return plugin_id, message


# ================================================================
# TOOLS THE ASSISTANT CAN CALL
# ================================================================
def _draft_reply(draft) -> str:
    if draft.problems and not draft.ready:
        return (f"I tried to make '{draft.name}', but it was not usable yet: "
                f"{draft.problems[0]}. It is saved in Teach > Drafts, where it can be fixed "
                f"or sent back with notes.")
    _announce(draft)
    kind = "a skill made of steps" if draft.format == "steps" else "a Python skill"
    by = f" ({draft.builder})" if draft.builder else ""
    return (f"Drafted {kind}, '{draft.name}'{by}. It is in Teach > Drafts for the user to "
            f"read step by step, try and approve -- it will not run until they do.")


# ================================================================
# MAKE IT, TRY IT ON THE REQUEST, MEND IT
# ================================================================
# A draft used to be written and parked: "it is in Teach > Drafts". The request
# that needed it was left undone, and nothing ever ran the draft, so a skill
# that printed nothing or waited for words that never come was found out only
# by the user. Of six skills a 9B builder wrote for jobs Das had no skill for,
# none worked first time.
#
# A skill made of steps only calls skills that are already approved, so trying
# it is no more than calling those skills directly -- which the assistant does
# on every turn. So it is tried on the request at once, and when a step fails,
# the builder sees what happened and mends it. Keeping it as a skill is still
# the user's choice in Teach. A Python skill is new code: it is never run
# before it has been approved.
MAX_MENDS = 2


def _missing_values(flow, values):
    return [slot.get("name") for slot in (flow or {}).get("slots") or []
            if isinstance(slot, dict) and slot.get("name")
            and not str(values.get(slot["name"], "") or slot.get("default", "") or "").strip()]


_PATH_RE = re.compile(r"""(?:[A-Za-z]:\\|\\\\)[^\s"'<>|?*]+|(?:https?://)[^\s"'<>]+""")


def _values_for(flow, description):
    """
    The fill-ins for trying a skill on the request it was made for.

    The builder is asked to say them (try_now); a small model often leaves them
    out even when the request spelled them out. Then: a slot whose example
    appears in the request, a path or address in the request for a slot about
    one, and last, one short question to the planner.
    """
    values = {k: v for k, v in ((flow or {}).get("try_now") or {}).items()
              if str(v or "").strip()}
    missing = _missing_values(flow, values)
    if not missing:
        return values
    slots = {s["name"]: s for s in (flow or {}).get("slots") or []
             if isinstance(s, dict) and s.get("name")}
    paths = [p.rstrip(".,;:)") for p in _PATH_RE.findall(description or "")]
    for name in missing:
        slot = slots.get(name, {})
        example = str(slot.get("example") or "").strip()
        about = f"{name} {slot.get('label', '')}".lower()
        # A path the request spells out wins over the builder's example: the example
        # "...\\Temp\\trial" sat inside "...\\Temp\\trial\\tozip", and the parent got zipped.
        if paths and re.search(r"path|folder|file|dir|url|link|address|location", about):
            values[name] = paths.pop(0)
        elif example and re.search(r"(?<![\w\\/:.-])" + re.escape(example) + r"(?![\w\\/:-])",
                                   description or "", flags=re.IGNORECASE):
            values[name] = example
    missing = _missing_values(flow, values)
    if missing:
        try:
            import brains
            asked = brains.complete(
                "planner",
                f"REQUEST: {description}\n\nA skill needs these values to do this request:\n"
                + "\n".join(f"- {n}: {slots.get(n, {}).get('label', n)}" for n in missing)
                + "\n\nReply with JSON only: {\"<name>\": \"<the value the request gives, "
                  "or an empty string when it gives none>\"}", json_mode=True,
                temperature=0)
            found = _parse_json(asked.text) or {}
            values.update({k: str(v) for k, v in found.items()
                           if k in missing and str(v or "").strip()})
        except Exception as e:
            print(f"[Toolsmith] could not read the values from the request: {e}")
    return values


def _can_try(draft):
    """None when the draft may be tried before approval, else why not."""
    import prefs
    if draft.format != "steps":
        return "it is a Python skill, which never runs before it is approved"
    if not prefs.get("teach.try_new_skills", True):
        return "trying new skills straight away is switched off (Settings > Teach)"
    for step in (draft.flow or {}).get("steps") or []:
        tool = step.get("tool") if step.get("kind", "act") == "act" else None
        if step.get("kind") == "code":
            tool = "run_python_script"
        if tool and not registry.runnable(tool):
            return f"it uses {tool}, which is not approved yet"
    return None


def _time_left():
    """Seconds this request may still spend, or None when it has no limit."""
    try:
        from brains import meter
        current = meter.current()
        if current is None or not current.max_seconds:
            return None
        return current.max_seconds - (time.time() - current.began)
    except Exception:
        return None


def _answers_request(description, output):
    """
    (True, '') when what a skill returned is what was asked for, else (False, why).

    Every step can succeed and the request still go unanswered: asked for the
    weather, a skill searched the Desktop for a weather widget and reported,
    successfully, that there was none. One short question to the auditor tells
    the two apart. When it cannot be asked, the steps' own word stands.
    """
    try:
        import brains
        # Every step, not just the last: "confirmed: buy milk" alone read as a skill
        # that never made the file its step 2 had made.
        ran = re.sub(r"\nEverything worked\.\s*$", "", str(output).strip())
        if len(ran) > 3000:
            ran = ran[:1000] + "\n...\n" + ran[-2000:]
        asked = brains.complete(
            "auditor",
            f"REQUEST: {description}\n\nWHAT THE NEW SKILL DID, STEP BY STEP (step -> what "
            f"it returned):\n{ran}"
            "\n\nEach result is the real output of running that step; ON DISK, when "
            "present, is what was checked on disk afterwards and outranks what the skill "
            "said. Is this clearly NOT "
            "what was asked for? Say false only when the answer is an "
            "error, an excuse, a search for the answer instead of the answer, a placeholder, "
            "cut off, or about something else (another city, another file). When the request "
            "is to change something (make, write, move, rename, copy, delete, set), a step "
            "that did that and reported success answers it. A result you cannot check "
            "yourself, but that answers the request, is answered: true. "
            'Reply with JSON only: {"answered": true or false, "why": "<one sentence>"}',
            json_mode=True, temperature=0)
        verdict = _parse_json(asked.text) or {}
    except Exception as e:
        print(f"[Toolsmith] could not check the answer: {e}")
        return True, ""
    if verdict.get("answered") is False or str(verdict.get("answered")).lower() == "false":
        return False, str(verdict.get("why") or "it did not give what was asked for")
    return True, ""


def build_and_try(description, name="", report=None):
    """
    (draft, worked, output): the builder's skill, tried on this request and mended.

    worked is None when it was not tried (and output says why).
    report(text) hears each stage, for a progress line.

    Each round ends in one of: it could not be tried (a fill-in the request does
    not give), a step failed, or every step worked but the request went
    unanswered. Each is sent back to the builder in words, up to MAX_MENDS times.
    """
    import stopper
    say = report or (lambda text: None)
    began = time.time()
    draft = generate(description, name)
    if not draft.ready:
        return draft, None, (draft.problems or ["the builder gave nothing usable"])[0]
    why_not = _can_try(draft)
    if why_not:
        return draft, None, why_not
    values = _values_for(draft.flow, description)
    output, worked, tried, rehearsed, box = "", False, False, 0, None
    for attempt in range(MAX_MENDS + 1):
        missing = _missing_values(draft.flow, values)
        if missing:
            output = f"the request did not say {', '.join(missing)}"
            note = (f"It could not be tried: the request gives no value for "
                    f"{', '.join(missing)}. A slot is only for something the user says. Remove "
                    f"it, write a fixed value into the step, or give it a default -- and if it "
                    f"is the answer itself, the skill must find it, not ask for it.")
            worked, box = None, None
        else:
            box = scratch_copy(draft.flow, values)
            say(f"Trying '{draft.name}'" + (f" (mended {attempt}x)" if attempt else "")
                + (" on a scratch copy" if box else ""))
            if box is not None:
                try:
                    before = _tree(box.root)
                    output, _changed = _try_steps(draft, box.values, flow=box.flow)
                    # What really changed on disk, for the answer check to judge by:
                    # a script that deleted one empty folder of two said only
                    # "deleting empty folder" -- and was believed.
                    output += "\n" + _disk_change(before, _tree(box.root), box.root)
                finally:
                    box.close()
                # Said in the real paths: read with the copy's, the answer check
                # judged a right result "done in a different folder".
                output = _swap(output, {copy_: real for real, copy_ in box.mapping.items()})
                changed = []                  # only the copy changed: free to mend and retry
                rehearsed += 1
            else:
                output, changed = _try_steps(draft, values)
            tried = True
            worked = bool(re.search(r"(?m)^Everything worked\.$", output))
            note = ("It was tried on the request it was made for and did not work. Fix the "
                    "steps that failed; keep the ones that worked.")
            if worked:
                answered, why = _answers_request(description, output)
                if not answered:
                    worked = False
                    output += f"\nBut it did not answer the request: {why}"
                    note = (f"Every step ran, but it did not do what was asked: {why}. Change "
                            f"the steps so the result is the answer itself.")
            if not worked and changed:
                # Trying again would do it twice: the alarm set twice, the message
                # sent twice -- or, as measured, files renamed by the first try and
                # "nothing to rename" on the second. What it did stands, said plainly.
                output += (f"\nIt was not run again: this try already changed things "
                           f"({'; '.join(changed[:3])}), and running it again would do them "
                           f"twice. Check what it did.")
            draft.notes = f"Tried on the request it was made for:\n{output}"[:3000]
            draft.save()
            if not worked and changed:
                break
        if worked and box is not None:
            # It worked on the copy: now once, for real.
            say(f"'{draft.name}' worked on the copy; doing it for real")
            output, _changed = _try_steps(draft, values)
            worked = bool(re.search(r"(?m)^Everything worked\.$", output))
            output += (f"\n(Rehearsed on a scratch copy first: {rehearsed} tr"
                       f"{'y' if rehearsed == 1 else 'ies'}, then run once for real.)")
            if not worked:
                output += ("\nIt worked on the copy but not for real, and was not run again. "
                           "Check what it did.")
            draft.notes = f"Tried on the request it was made for:\n{output}"[:3000]
            draft.save()
            break
        if worked or stopper.requested() or attempt == MAX_MENDS:
            break
        left = _time_left()
        if left is not None and left < (time.time() - began) / (attempt + 1):
            break                     # another round would run past this request's limit
        say(f"'{draft.name}' did not work yet; the builder is mending it")
        mended = revise(draft, note, output)
        if not mended.ready or mended.flow == draft.flow:
            break
        # The mended skill's own values first: carrying the old ones over kept the
        # bad value ("api.ipify.org" with no https://) that the builder had fixed.
        # An old value only fills a slot the mended skill left with no value and no
        # default of its own.
        fresh = _values_for(mended.flow, description)
        still_open = set(_missing_values(mended.flow, fresh))
        values = dict({k: v for k, v in values.items() if k in still_open}, **fresh)
        draft = mended
    if not tried:
        worked = None
    return draft, worked, output


def _result_of(output):
    """The last step's answer, from a try's report ("3. note -> answer...")."""
    lines = [line for line in str(output).splitlines()
             if not re.match(r"^(?:Everything worked\.|\d+ step\(s\) did not work\.)$", line)]
    # A step's line is "N. note -> result" (or "-- FAILED"); a numbered list the
    # skill itself printed is not one, and taking it for one cut the answer to its
    # last item.
    starts = [i for i, line in enumerate(lines) if re.match(r"^\d+\. .*?(?: -> | -- )", line)]
    last = "\n".join(lines[starts[-1]:] if starts else lines)
    answer = re.split(r" -> | -- ", last, maxsplit=1)
    return (answer[1] if len(answer) > 1 else last).strip()[:1500]


def create_tool(what_it_should_do: str, name: str = "") -> str:
    """Has the builder model make a brand new skill for something you cannot currently
    do, then runs it once on this request. Use this when a capability is genuinely missing
    rather than just switched off. Describe the job in full, INCLUDING this request's own
    details (the city, the folder, the time), so it can be tried on them straight away.
    Keeping it as a skill needs the user's approval in Teach."""
    import cloud
    from pluginapi import Outcome
    if not cloud.available():
        return f"I cannot make a new skill right now. {cloud.status()}"
    try:
        from brains import meter
        current = meter.current()
        if current is not None:
            current.allow_more_time(getattr(controls, "BUILDER_EXTRA_SECONDS", 300))
    except Exception:
        pass
    draft, worked, output = build_and_try(what_it_should_do, name)
    if worked is None:
        if not draft.ready:
            return Outcome(_draft_reply(draft), ok=False)
        return Outcome(_draft_reply(draft) + f" It was not tried yet: {output}.", ok=None)
    _announce(draft)
    if worked:
        return Outcome(f"Made a new skill, '{draft.name}', and ran it for this request. "
                       f"Its answer:\n{_result_of(output)}\n\nTo keep it, the user approves "
                       f"it in Teach > Drafts.", ok=True)
    return Outcome(f"Made a skill, '{draft.name}', but it did not work when tried on this "
                   f"request, even after mending:\n{output[-900:]}\n\nIt is in Teach > Drafts "
                   f"to fix, send back with notes, or record instead.", ok=False)


def save_script_as_tool(name: str, description: str = "") -> str:
    """Keeps the script that just ran as a permanent reusable skill. Call this when the
    user says to save, keep or remember something you just did with a script -- "save
    that", "make that a tool", "remember how to do this". It waits for their approval."""
    if not last_script()["code"]:
        return ("There is no script to save -- nothing has been run yet in this session. "
                "Do the job once, then ask me to save it.")
    return _draft_reply(draft_from_script(name, description))


def polish_recording(recording_name: str, what_it_does: str = "") -> str:
    """Has the builder model turn a recorded task into a robust, reusable skill --
    values that change become fill-ins, fixed delays become waits, clicks by position
    become clicks by name. Use this when the user wants a recording made more reliable."""
    import macros
    if not os.path.isfile(macros.path_for(recording_name)):
        return f"There is no recording called '{recording_name}'. {macros.list_macros()}"
    return _draft_reply(draft_from_recording(recording_name, what_it_does))


def list_tools(about: str = "") -> str:
    """Says what you are currently able to do. Pass a few words to narrow it down --
    'files', 'browser', 'screen'. Use this before telling the user something is
    impossible: the skill may exist but be switched off, waiting for review, or be
    named differently than you expect."""
    if about:
        found = registry.find(about)[:20]
        waiting = registry.find_in_review(about)
        if not found and not waiting:
            return (f"Nothing matches '{about}'. If that ability is genuinely missing, "
                    f"offer to have the builder make it with create_tool, or to learn it "
                    f"by recording the user once with start_recording.")
        lines = [f"- {t.name}: {t.summary}"
                 + ("" if t.runnable else "  [switched off]" if t.trusted else "  [needs approval]")
                 for t in found if not t.shadowed]
        for info in waiting:
            lines.append(f"- plugin '{info.name}' (waiting for the user to review it in Skills): "
                         + ", ".join(f["name"] for f in info.functions))
        return f"Skills matching '{about}':\n" + "\n".join(lines)
    return registry.catalogue()


def suggest(goal: str, missing_name: str = "") -> str:
    """What to say when a capability is genuinely absent."""
    near = registry.find(goal)[:3]
    lines = []
    if missing_name:
        lines.append(f"There is no skill called '{missing_name}'.")
    if near:
        lines.append("The closest things that do exist: "
                     + ", ".join(f"{t.name} ({t.summary[:60]})" for t in near))
    lines.append("Three ways to gain it: have the builder make it, show me once and I will "
                 "record it, or look for a plugin on the Community page.")
    return "\n".join(lines)
