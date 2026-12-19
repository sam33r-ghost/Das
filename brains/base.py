"""
================================================================
BRAINS / BASE - one shape for every language model
================================================================
Every provider speaks its own dialect. OpenAI wants tool results as role 'tool'
messages with an id; Claude wants them as tool_result blocks inside a user
message; Gemini wants functionResponse parts and gives you no ids at all;
Ollama is OpenAI-shaped but with arguments as objects rather than strings.
None of that should leak past this package. Everything outside it -- the agent
loop, the planner, the builder -- deals in one neutral form, and each provider
module translates on the way in and on the way out.

THE NEUTRAL MESSAGE

    {"role": "system" | "user" | "assistant" | "tool",
     "content": "text",
     "images": ["<base64 jpeg>", ...],                       user only, optional
     "tool_calls": [{"id": "...", "name": "...", "arguments": {...}}],   assistant
     "tool_call_id": "...", "name": "...",                   tool results
     "_raw": {"provider": "anthropic", "data": ...}}         see below

_raw is the one concession to reality. Inside a single turn, a provider's own
reply has to go back to it exactly as it came: Claude's thinking blocks carry a
signature bound to the conversation, and Gemini's function calls carry thought
signatures it validates. So the reply rides along in _raw, and a provider
replays its own raw data when it sees it. At the end of a turn the agent strips
_raw and images, and what stays in history is plain, provider-neutral, and
safe to hand to any other model -- which is what makes switching brains between
messages possible at all.
"""
import uuid


class ProviderError(Exception):
    """
    A failure with a sentence a person can act on.

    kind is one of: auth, quota, network, timeout, model, bad_request,
    missing_sdk, not_configured, refused, server. retryable says whether the
    same request is worth sending to a different model.
    """

    def __init__(self, message, kind="server", retryable=False, status=None, retry_after=None):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.retryable = retryable
        self.status = status
        # Seconds the provider said to wait, when it said: a per-minute limit
        # is over in seconds, and resting the model for ten minutes sent every
        # later call of a long task to the backup.
        self.retry_after = retry_after

    def __str__(self):
        return self.message


class ChatResult:
    """What one call to a model produced."""

    __slots__ = ("text", "tool_calls", "raw", "usage", "model", "stop", "notice",
                 "provider")

    def __init__(self, text="", tool_calls=None, raw=None, usage=None, model="",
                 stop="end", notice="", provider=""):
        self.text = text or ""
        self.tool_calls = list(tool_calls or [])
        self.raw = raw
        self.usage = dict(usage or {})
        self.model = model
        self.stop = stop
        self.notice = notice
        self.provider = provider

    def as_message(self) -> dict:
        """The neutral assistant message for this result, raw data attached."""
        message = {"role": "assistant", "content": self.text}
        if self.tool_calls:
            message["tool_calls"] = [dict(call) for call in self.tool_calls]
        if self.raw is not None:
            message["_raw"] = {"provider": self.provider, "model": self.model,
                               "data": self.raw}
        return message

    def __repr__(self):
        return (f"<ChatResult {self.provider}/{self.model} stop={self.stop} "
                f"text={self.text[:40]!r} calls={[c['name'] for c in self.tool_calls]}>")


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:20]


def raw_for(message, provider_id):
    """The provider-native data on a message, if it came from this provider."""
    raw = message.get("_raw") if isinstance(message, dict) else None
    if isinstance(raw, dict) and raw.get("provider") == provider_id:
        return raw.get("data")
    return None


def current_turn_start(messages) -> int:
    """
    Index of the user message that opened the turn in progress.

    Everything from here on is this turn and may carry provider-native data;
    everything before it is settled history.
    """
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return index
    return 0


def flatten_tool_history(messages):
    """
    Rewrites earlier turns' tool traffic as plain text.

    Used for providers that bind tool calls to something history can no longer
    carry -- Claude's thinking signatures, Gemini's thought signatures. The
    model still sees what was done and what came back; it just sees it as
    notes rather than as calls it would have to have made itself.
    """
    start = current_turn_start(messages)
    out = []
    notes = []

    def flush(before=None):
        """Attaches pending notes to the assistant reply they led to, if any."""
        if not notes:
            return before
        text = "\n".join(notes)
        notes.clear()
        if before is not None and before.get("role") == "assistant" \
                and not before.get("tool_calls"):
            merged = dict(before)
            merged["content"] = text + "\n" + (before.get("content") or "")
            return merged
        out.append({"role": "assistant", "content": text})
        return before

    for index, message in enumerate(messages):
        role = message.get("role")
        if index < start and role == "assistant" and message.get("tool_calls"):
            calls = ", ".join(
                f"{call.get('name')}({_short_args(call.get('arguments'))})"
                for call in message["tool_calls"])
            text = (message.get("content") or "").strip()
            notes.append((text + "\n" if text else "") + f"[used: {calls}]")
            continue
        if index < start and role == "tool":
            result = str(message.get("content") or "")
            if len(result) > 600:
                result = result[:600] + " ..."
            notes.append(f"[{message.get('name', 'tool')} returned: {result}]")
            continue
        message = flush(message)
        out.append(message)
    flush()
    return out


def _short_args(arguments):
    if not isinstance(arguments, dict):
        return ""
    parts = []
    for key, value in arguments.items():
        text = repr(value)
        if len(text) > 60:
            text = f"<{len(str(value))} chars>"
        parts.append(f"{key}={text}")
    return ", ".join(parts)


class Provider:
    """
    One way of reaching language models. Subclasses fill in chat().

    A provider describes itself for the Models page -- label, whether it is
    local or cloud, which key it needs, where to get one -- so adding a
    provider is a new file and nothing in the UI changes.
    """

    id = "base"
    label = "Provider"
    kind = "cloud"              # "local" or "cloud"
    key_name = None             # keystore name, or None when no key is needed
    description = ""
    website = ""
    # Small local models need the agent's guardrails: recovering tool calls
    # written as prose, running code blocks they forgot to run, and correcting
    # them when they slip into telling the user to do it by hand. Frontier
    # models do not, and the guardrails can misfire on a good answer.
    needs_guardrails = False
    supports_effort = False

    def available(self):
        """(True, '') when this provider can be called, else (False, why not)."""
        return True, ""

    def suggested_models(self):
        """Sensible choices to offer before anyone has fetched the live list."""
        return []

    def list_models(self):
        """The models this account or server can actually use, fetched live."""
        return self.suggested_models()

    def supports_vision(self, model) -> bool:
        return False

    def chat(self, model, system, messages, tools=None, options=None) -> ChatResult:
        raise NotImplementedError

    def complete(self, model, prompt, system=None, images=None, json_mode=False,
                 options=None) -> ChatResult:
        """One question, one answer, no tools. Built on chat() by default."""
        message = {"role": "user", "content": prompt}
        if images:
            message["images"] = list(images)
        opts = dict(options or {})
        if json_mode:
            opts["json"] = True
        return self.chat(model, system, [message], tools=None, options=opts)

    def describe_model(self, model) -> str:
        return f"{self.label} · {model}" if model else self.label

    def backup_models(self, model):
        """
        Models of this provider to try when `model` is busy, out of quota or too
        slow, used only when the role names no fallbacks of its own. Lighter
        models first: when a provider is overloaded, its flagship goes first.
        """
        return []

    def __repr__(self):
        return f"<Provider {self.id}>"
