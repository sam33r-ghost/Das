"""
================================================================
BRAINS - every language model, behind one door, swappable per job
================================================================
Nothing in the assistant is tied to a model. It is tied to a ROLE, and each
role is a choice you make on the Models page, changeable between any two
messages without a restart:

    brain     talks with you and picks the skill for each request
    planner   splits a multi-step request into steps
    auditor   checks whether each step really worked
    builder   writes and polishes new skills
    vision    describes the screen when the brain cannot see it

Any role can be any provider: a local model through Ollama or LM Studio,
ChatGPT, Claude, Gemini, or anything behind OpenRouter, Groq, DeepSeek,
Mistral, xAI or Together. A role can also point at another ("same:brain"),
which is the default for planner and auditor, so a one-model setup stays a
one-model setup.

The pairing this exists for: a strong, metered model as the builder and a free
local one as the brain. The builder writes a skill once; the skill is plain
Python, and the local brain calls it for free from then on.

Every call goes through chat() or complete() below. They resolve the role,
walk its fallback chain when a model is rate-limited or down, record the
tokens it cost, and raise ProviderError with a sentence a person can act on
when everything has failed.
"""
import threading
import time

import controls
import prefs
from brains.base import ProviderError, ChatResult, Provider  # noqa: F401 (re-exported)
from brains import usage
from brains import meter

# Must happen before requests opens its first HTTPS connection. Behind a
# TLS-inspecting proxy, certifi does not know the proxy's certificate and every
# cloud call fails as if the endpoint were down; the Windows store does know it.
_truststore_done = False


def _inject_truststore():
    global _truststore_done
    if _truststore_done:
        return
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass
    _truststore_done = True


_inject_truststore()


# ================================================================
# THE ROLES
# ================================================================
ROLES = {
    "brain": {
        "label": "Brain",
        "summary": "Talks with you and picks the skill for each request. Called on "
                   "every message, so speed matters more than brilliance.",
        "options": {"temperature": None, "max_tokens": None},
    },
    "planner": {
        "label": "Planner",
        "summary": "Breaks requests that need several steps into a plan, and picks a "
                   "skill for each step.",
        "options": {"temperature": 0.1, "max_tokens": 8000},
    },
    "auditor": {
        "label": "Auditor",
        "summary": "Checks whether each step really did what it was meant to, so a "
                   "failure is caught and retried instead of reported as success.",
        "options": {"temperature": 0.0, "max_tokens": 4000},
    },
    "builder": {
        "label": "Builder",
        "summary": "Writes and polishes new skills. Called rarely, so use your "
                   "strongest model here -- what it writes runs forever on any brain.",
        "options": {"temperature": 0.1, "max_tokens": 32000},
    },
    "vision": {
        "label": "Vision",
        "summary": "Describes what is on your screen when the brain cannot look at "
                   "images itself.",
        "options": {"temperature": 0.1, "max_tokens": 1024},
    },
}

EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"]


# ================================================================
# THE PROVIDERS
# ================================================================
_providers = {}
_plugin_providers = {}
_lock = threading.RLock()


def _builtin_providers():
    from brains.ollama_provider import OllamaProvider
    from brains.openai_provider import OpenAICompatibleProvider, PRESETS
    from brains.anthropic_provider import AnthropicProvider
    from brains.gemini_provider import GeminiProvider

    found = [OllamaProvider(), AnthropicProvider(), GeminiProvider()]
    for preset_id in PRESETS:
        found.append(OpenAICompatibleProvider(preset_id))
    return found


# The order the Models page lists them in: local first, then the big three,
# then the routers and the rest.
_ORDER = ["ollama", "lmstudio", "openai", "anthropic", "gemini", "openrouter", "groq",
          "deepseek", "mistral", "xai", "together", "custom"]


def providers():
    """Every provider, built-in and from plugins, in display order."""
    with _lock:
        if not _providers:
            for provider in _builtin_providers():
                _providers[provider.id] = provider
        combined = dict(_providers)
        combined.update(_plugin_providers)
    ranked = sorted(combined.values(),
                    key=lambda p: (_ORDER.index(p.id) if p.id in _ORDER else 99, p.label))
    return ranked


def provider(provider_id) -> Provider:
    for candidate in providers():
        if candidate.id == provider_id:
            return candidate
    raise ProviderError(f"There is no provider called '{provider_id}'. Pick one on the "
                        f"Models page.", kind="not_configured")


def register_provider(new_provider):
    """How a plugin adds a provider of its own (PluginAPI.add_brain_provider)."""
    if not isinstance(new_provider, Provider):
        raise TypeError("a brain provider must subclass brains.base.Provider")
    with _lock:
        _plugin_providers[new_provider.id] = new_provider


def unregister_provider(provider_id):
    with _lock:
        _plugin_providers.pop(provider_id, None)


# ================================================================
# RESOLVING A ROLE
# ================================================================
def role_config(role) -> dict:
    """The role as saved, before 'same:' references are followed."""
    return prefs.get(f"roles.{role}", {}) or {}


def resolve(role, _seen=None) -> dict:
    """
    {provider, model, effort, fallbacks} for a role, following "same:X".

    The referencing role keeps its own effort if it set one -- a planner that
    shares the brain's model can still be asked to think harder than the brain.
    """
    _seen = set(_seen or ())
    if role in _seen:
        raise ProviderError(f"The roles point at each other in a circle ({role}). "
                            f"Set one of them to a real provider.", kind="not_configured")
    _seen.add(role)
    config = role_config(role)
    source = str(config.get("provider") or "")
    if source.startswith("same:"):
        inherited = dict(resolve(source.split(":", 1)[1], _seen))
        if config.get("effort"):
            inherited["effort"] = config["effort"]
        inherited["inherited_from"] = source.split(":", 1)[1]
        return inherited
    if not source:
        raise ProviderError(f"No provider is chosen for the {ROLES.get(role, {}).get('label', role)}.",
                            kind="not_configured")
    return {"provider": source,
            "model": config.get("model") or "",
            "effort": config.get("effort") or "",
            "fallbacks": [m for m in (config.get("fallbacks") or []) if m]}


def set_role(role, provider_id, model=None, effort=None, fallbacks=None):
    """Points a role at a provider and model. Takes effect on the next call."""
    values = {"provider": provider_id}
    if model is not None:
        values["model"] = model
    if effort is not None:
        values["effort"] = effort
    if fallbacks is not None:
        values["fallbacks"] = list(fallbacks)
    current = role_config(role)
    if str(provider_id).startswith("same:"):
        current = {k: v for k, v in current.items() if k == "effort"}
    current.update(values)
    prefs.set(f"roles.{role}", current)


def describe(role) -> str:
    """'Claude · claude-opus-5-5', for the UI."""
    try:
        resolved = resolve(role)
        return provider(resolved["provider"]).describe_model(resolved["model"])
    except ProviderError as e:
        return e.message


def uses(provider_id) -> bool:
    """True when any role currently resolves to this provider."""
    for role in ROLES:
        try:
            if resolve(role)["provider"] == provider_id:
                return True
        except ProviderError:
            continue
    return False


def _options(role, resolved, overrides):
    options = dict(ROLES.get(role, {}).get("options", {}))
    if resolved.get("effort"):
        options["effort"] = resolved["effort"]
    # Local-model settings, which only Ollama reads.
    options.setdefault("num_ctx", int(getattr(controls, "OLLAMA_NUM_CTX", 12288)))
    options.setdefault("keep_alive", getattr(controls, "OLLAMA_KEEP_ALIVE", "30m"))
    think = getattr(controls, "OLLAMA_THINK", None)
    if think is not None:
        options.setdefault("think", think)
    if role == "brain" and options.get("temperature") is None:
        options["temperature"] = getattr(controls, "OLLAMA_TEMPERATURE", 0.15)
    if role == "vision" and resolved.get("provider") == "ollama":
        options["max_tokens"] = int(getattr(controls, "VISION_MAX_TOKENS", 160))
    options.update({k: v for k, v in (overrides or {}).items() if v is not None})
    return options


# ================================================================
# CALLING A ROLE
# ================================================================
# Models that just failed in a way that will not have mended in seconds -- a
# timeout, a 503 "high demand", a 429 out of quota -- rest here for a while, so
# the next message goes straight to the backup instead of waiting on them again.
# A model that fails again after its rest rests twice as long, up to half an
# hour: an overload that lasts all evening costs one wait, not one every few
# minutes. A success clears the count.
_resting = {}                    # (provider id, model) -> time it may be tried again
_strikes = {}                    # (provider id, model) -> failures in a row
_resting_lock = threading.Lock()


def _rest(provider_id, model, error):
    seconds = float(getattr(controls, "FAILED_MODEL_REST_SECONDS", 180))
    if error.kind == "quota":
        wait = getattr(error, "retry_after", None)
        if wait and "today" not in error.message:
            # A per-minute limit: back as soon as the provider says, so the
            # next calls of a long task go to the model that was chosen.
            with _resting_lock:
                _resting[(provider_id, model)] = time.time() + min(float(wait) + 1, 120.0)
            return
        seconds = max(seconds, 600.0)
    with _resting_lock:
        strikes = _strikes.get((provider_id, model), 0) + 1
        _strikes[(provider_id, model)] = strikes
        seconds = min(seconds * 2 ** (strikes - 1), 1800.0)
        _resting[(provider_id, model)] = time.time() + seconds


def _recovered(provider_id, model):
    with _resting_lock:
        _strikes.pop((provider_id, model), None)
        _resting.pop((provider_id, model), None)


def _is_resting(provider_id, model) -> bool:
    with _resting_lock:
        until = _resting.get((provider_id, model))
        if until and until <= time.time():
            _resting.pop((provider_id, model), None)
            return False
        return bool(until)


def _local_backup(role):
    """(provider, model) of a local model to answer when every cloud model failed, or None."""
    if not getattr(controls, "CLOUD_FALLS_BACK_TO_LOCAL", True):
        return None
    try:
        import models
        local = provider("ollama")
        names = [m for m in models.local_models() if m]
        if not names:
            names = [str(getattr(controls, "OLLAMA_MODEL_NAME", "") or "")]
        if names[0]:
            # Not checked for being up here: that costs a request on every
            # cloud call. A stopped Ollama refuses at once, and says so.
            return local, names[0]
    except Exception:
        pass
    return None


def _fallback_link(name, target):
    """
    (provider, model) for one named backup.

    "gemini:gemini-flash-latest" says its provider. A bare name is the role's
    own provider's model -- unless that provider has never heard of it and
    another one suggests it: the builder was switched from Gemini to Ollama and
    kept "gemini-flash-latest" as a backup, which Das then asked Ollama for.
    """
    source, sep, model = str(name).partition(":")
    if sep and model:
        for candidate in providers():
            if candidate.id == source:
                return candidate, model
    try:
        own = set(target.suggested_models() or ())
    except Exception:
        own = set()
    if name not in own:
        for candidate in providers():
            if candidate is target:
                continue
            try:
                if name in (candidate.suggested_models() or ()):
                    return candidate, name
            except Exception:
                continue
    return target, name


def _chain(role, resolved, target):
    """[(provider, model)] to try in order: the role's choice, its backups, then local."""
    model = resolved["model"]
    named = [_fallback_link(m, target) for m in resolved.get("fallbacks", []) if m and m != model]
    backups = named or [(target, m) for m in target.backup_models(model) if m != model]
    chain = [(target, model)] + [link for link in backups if link != (target, model)]
    if target.kind == "cloud" or any(source.kind == "cloud" for source, _m in chain[1:]):
        local = _local_backup(role)
        if local is not None and local not in chain:
            chain.append(local)
    # A model resting after a failure goes to the back, not out: if everything
    # is resting, it is still better to try than to refuse.
    fresh = [link for link in chain if not _is_resting(link[0].id, link[1])]
    return fresh + [link for link in chain if link not in fresh]


def reachable(role):
    """(True, '') when some model in the role's chain can be asked now, else (False, why).

    Asking only the role's own provider said "no" while its backups were fine."""
    try:
        resolved = resolve(role)
        target = provider(resolved["provider"])
    except ProviderError as e:
        return False, e.message
    available, why = target.available()
    if available:
        return True, ""
    for source, _model in _chain(role, resolved, target):
        if source is not target and source.available()[0]:
            return True, ""
    return False, why or f"{target.label} is not available."


def _call(role, run, options_overrides=None):
    resolved = resolve(role)
    target = provider(resolved["provider"])
    available, why = target.available()
    if not resolved["model"]:
        raise ProviderError(f"No model is chosen for the {ROLES.get(role, {}).get('label', role)}.",
                            kind="not_configured")
    chain = _chain(role, resolved, target)
    # A provider that is down is skipped, not fatal: when Ollama did not answer
    # its two-second check, the builder refused although Gemini was its backup.
    up = {target.id: (available, why)}
    for source, _model in chain:
        if source.id not in up:
            up[source.id] = source.available()
    reachable = [link for link in chain if up[link[0].id][0]]
    if not reachable:
        raise ProviderError(why or f"{target.label} is not available.", kind="not_configured")
    skipped = None if reachable[0] == chain[0] else (why or f"{target.label} is not available")
    chain = reachable
    options = _options(role, resolved, options_overrides)
    # Counted per request, and refused once the request is over its budget
    # (brains/meter.py) -- before any time or tokens are spent on it.
    gate = meter.timed(role).__enter__()
    first_problem = skipped
    for position, (source, model) in enumerate(chain):
        attempt = dict(options)
        if source.kind == "cloud" and "timeout" not in (options_overrides or {}):
            # A cloud model answers in seconds or is overloaded; waiting the
            # old 120 s for one that hangs only delays the backup.
            attempt["timeout"] = float(getattr(controls, "CLOUD_TIMEOUT_SECONDS", 40))
        try:
            result = run(source, model, attempt)
        except ProviderError as e:
            if e.retryable or e.kind in ("timeout", "quota", "server", "model"):
                _rest(source.id, model, e)
            if (e.retryable or e.kind == "model") and position < len(chain) - 1:
                first_problem = first_problem or e.message
                following = chain[position + 1]
                print(f"[Brains] {role}: {e.message} -- trying {following[1]}")
                continue
            if first_problem and e.message != first_problem:
                e.message = f"{first_problem} Then: {e.message}"
            raise
        _recovered(source.id, model)
        usage.record(source.id, result.model or model, result.usage, role)
        gate.done(source.id, result.model or model, result.usage)
        if first_problem and not result.notice:
            where = " on this PC" if source.kind == "local" and target.kind == "cloud" else ""
            result.notice = f"answered by {model}{where} because {first_problem}"
        return result
    raise ProviderError("No model in the chain answered.", kind="server")


def chat(role, system, messages, tools=None, **options) -> ChatResult:
    """A conversation turn with tools, as whichever model the role uses."""
    return _call(role, lambda target, model, opts: target.chat(model, system, messages,
                                                                tools=tools, options=opts),
                 options)


def complete(role, prompt, system=None, images=None, json_mode=False, **options) -> ChatResult:
    """One question, one answer, no tools."""
    return _call(role, lambda target, model, opts: target.complete(
        model, prompt, system=system, images=images, json_mode=json_mode, options=opts),
        options)


def complete_text(role, prompt, **kwargs) -> str:
    """complete() that returns a sentence instead of raising, for callers mid-task."""
    try:
        return complete(role, prompt, **kwargs).text
    except ProviderError as e:
        return f"({e.message})"


def supports_vision(role="brain") -> bool:
    try:
        resolved = resolve(role)
        return provider(resolved["provider"]).supports_vision(resolved["model"])
    except Exception:
        return False


def needs_guardrails(role="brain") -> bool:
    try:
        return provider(resolve(role)["provider"]).needs_guardrails
    except Exception:
        return True


def test(role) -> tuple:
    """(ok, message, seconds) -- one tiny request, to prove a role is wired up."""
    import time
    started = time.time()
    try:
        result = complete(role, "Reply with exactly one word: OK", max_tokens=2000,
                          temperature=0.0)
    except ProviderError as e:
        return False, e.message, round(time.time() - started, 1)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}", round(time.time() - started, 1)
    seconds = round(time.time() - started, 1)
    reply = (result.text or "").strip()
    note = f" ({result.notice})" if result.notice else ""
    return True, f"{result.model or 'model'} replied '{reply[:40]}' in {seconds}s{note}", seconds
