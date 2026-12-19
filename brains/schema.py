"""
================================================================
BRAINS / SCHEMA - a Python function, described for any model
================================================================
A tool is an ordinary function with a docstring and a signature. Every provider
wants that described as JSON Schema, and each wraps the schema differently:

    OpenAI / Ollama / OpenAI-compatible   {"type": "function", "function": spec}
    Claude                                {"name", "description", "input_schema"}
    Gemini                                {"name", "description", "parameters"}
                                          with a stricter subset of JSON Schema

So the description is built once, from the function, and each provider only
re-wraps it. Building it from the signature rather than asking plugin authors
to write schemas by hand is what keeps a plugin a plain Python file.
"""
import re
import inspect
import typing
import threading

_cache = {}
_lock = threading.Lock()

# Characters of a docstring sent as a tool's description. Every one of them is
# read by the model on every message, and how to go about each kind of job now
# comes with the request from guidelines/ -- so what is sent here is what the
# tool is and when to reach for it: the opening sentences, cut where one ends.
MAX_DESCRIPTION = 420

_PRIMITIVES = {str: "string", int: "integer", float: "number", bool: "boolean",
               list: "array", tuple: "array", dict: "object"}


def _json_type(annotation):
    """(json type, items type or None, nullable) for a Python annotation."""
    if annotation is inspect.Parameter.empty or annotation is None:
        return "string", None, False
    if isinstance(annotation, str):
        lowered = annotation.lower()
        for python_type, json_type in _PRIMITIVES.items():
            if python_type.__name__ in lowered:
                return json_type, None, "none" in lowered or "optional" in lowered
        return "string", None, False

    origin = typing.get_origin(annotation)
    arguments = typing.get_args(annotation)
    if origin is typing.Union or (origin is not None and type(annotation).__name__ == "UnionType"):
        others = [a for a in arguments if a is not type(None)]
        json_type, items, _ = _json_type(others[0] if others else str)
        return json_type, items, True
    if origin in (list, tuple, typing.List, typing.Tuple):
        item_type = _json_type(arguments[0])[0] if arguments else "string"
        return "array", item_type, False
    if origin in (dict, typing.Dict):
        return "object", None, False
    if type(annotation).__name__ == "UnionType":
        others = [a for a in arguments if a is not type(None)]
        json_type, items, _ = _json_type(others[0] if others else str)
        return json_type, items, True
    return _PRIMITIVES.get(annotation, "string"), None, False


_ARGS_SECTION = re.compile(r"^\s*(?:Args|Arguments|Parameters)\s*:\s*$", re.IGNORECASE)
_ARG_LINE = re.compile(r"^\s{2,}(\w+)\s*(?:\([^)]*\))?\s*:\s*(.+)$")


def _parameter_notes(doc: str) -> dict:
    """Google-style 'Args:' descriptions, when an author wrote them."""
    notes, inside, current = {}, False, None
    for line in (doc or "").splitlines():
        if _ARGS_SECTION.match(line):
            inside = True
            continue
        if not inside:
            continue
        if line.strip() and not line.startswith((" ", "\t")):
            break
        match = _ARG_LINE.match(line)
        if match:
            current = match.group(1)
            notes[current] = match.group(2).strip()
        elif current and line.strip():
            notes[current] += " " + line.strip()
    return notes


def spec_for(func, name=None) -> dict:
    """{name, description, parameters} for one function. Cached."""
    name = name or getattr(func, "__name__", "tool")
    key = (id(func), name)
    with _lock:
        cached = _cache.get(key)
        if cached is not None:
            return cached

    doc = inspect.getdoc(func) or ""
    description = " ".join((doc.strip() or f"Runs {name.replace('_', ' ')}.").split())
    if len(description) > MAX_DESCRIPTION:
        cut = description[:MAX_DESCRIPTION]
        end = max(cut.rfind(". "), cut.rfind(".) "), cut.rfind("? "))
        description = (cut[:end + 1] if end > MAX_DESCRIPTION // 3
                       else cut.rsplit(" ", 1)[0] + " ...")

    properties, required = {}, []
    notes = _parameter_notes(doc)
    try:
        signature = inspect.signature(func)
        hints = {}
        try:
            hints = typing.get_type_hints(func)
        except Exception:
            pass
        for parameter in signature.parameters.values():
            if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                continue
            if parameter.name in ("self", "cls"):
                continue
            annotation = hints.get(parameter.name, parameter.annotation)
            json_type, items, nullable = _json_type(annotation)
            entry = {"type": json_type}
            if items:
                entry["items"] = {"type": items}
            note = notes.get(parameter.name)
            if parameter.default is not parameter.empty and parameter.default is not None \
                    and isinstance(parameter.default, (str, int, float, bool)):
                default_text = repr(parameter.default)
                note = f"{note} " if note else ""
                entry["description"] = f"{note}(default {default_text})".strip()
            elif note:
                entry["description"] = note
            properties[parameter.name] = entry
            if parameter.default is parameter.empty and not nullable:
                required.append(parameter.name)
    except (TypeError, ValueError):
        pass

    spec = {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required}}
    with _lock:
        _cache[key] = spec
    return spec


def clear_cache():
    with _lock:
        _cache.clear()


# ================================================================
# PER-PROVIDER WRAPPERS
# ================================================================
def openai_tool(spec) -> dict:
    return {"type": "function",
            "function": {"name": spec["name"], "description": spec["description"],
                         "parameters": spec["parameters"]}}


def anthropic_tool(spec) -> dict:
    return {"name": spec["name"], "description": spec["description"],
            "input_schema": spec["parameters"]}


_GEMINI_KEYS = {"type", "description", "enum", "properties", "required", "items",
                "nullable", "format"}


def _gemini_schema(schema):
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key not in _GEMINI_KEYS:
            continue
        if key == "properties":
            out[key] = {name: _gemini_schema(sub) for name, sub in value.items()}
        elif key == "items":
            out[key] = _gemini_schema(value)
        else:
            out[key] = value
    if out.get("required") == []:
        out.pop("required")
    return out


def gemini_declaration(spec) -> dict:
    declaration = {"name": spec["name"], "description": spec["description"]}
    parameters = spec.get("parameters") or {}
    if parameters.get("properties"):
        declaration["parameters"] = _gemini_schema(parameters)
    return declaration


def specs_for(functions) -> list:
    """Specs for a list of callables, in order, skipping duplicates by name."""
    seen, out = set(), []
    for func in functions:
        spec = spec_for(func)
        if spec["name"] in seen:
            continue
        seen.add(spec["name"])
        out.append(spec)
    return out
