"""
================================================================
BRAINS / ANTHROPIC - Claude, through the official SDK
================================================================
Three things about current Claude models shape this file, and each one is a
400 error if it is got wrong:

  THINKING IS ALWAYS ON for the current Opus and Sonnet.  There is no switch to
  turn it off and no temperature to set. How much the model thinks -- and so
  how long it takes and what it costs -- is controlled by one setting, effort.
  The brain runs at 'low' (it is answering you live), the builder at 'high'
  (it is writing code that will run for months). Both are on the Models page.

  THINKING IS BOUND TO THE CONVERSATION.  A thinking block carries a signature
  over everything before it, and replaying it after that prefix has changed is
  rejected. The agent changes the prefix between turns on purpose -- it picks a
  fresh set of tools for each request -- so earlier turns go back as plain text
  (brains.base.flatten_tool_history) and only the turn in progress is replayed
  block for block, exactly as Claude returned it.

  A REQUEST CAN BE DECLINED.  The safety classifiers answer some requests with
  stop_reason "refusal" and no content. That is checked before content is read,
  and server-side fallbacks ("fallbacks": "default") are switched on for the
  models that support them, so a false positive is answered by another model
  rather than becoming a dead end. It costs nothing when nothing is declined.
"""
import os
import time
import threading

import keystore
from brains.base import (Provider, ProviderError, ChatResult, raw_for,
                         current_turn_start, flatten_tool_history)

# The models server-side fallbacks apply to, and the beta that enables the
# "default" form (Anthropic picks the fallback per refusal category).
_FALLBACK_MODELS = ("claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
                    "claude-sonnet-5-5")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# Effort exists on these families and is rejected by Sonnet 4.5 and Haiku 4.5.
_EFFORT_FAMILIES = ("opus-4-6", "opus-4-7", "opus-4-8", "opus-5", "sonnet-4-6",
                    "sonnet-5", "haiku-5", "fable", "mythos")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Non-streaming requests above this many output tokens risk the SDK's
# long-request guard, so anything larger is streamed.
_STREAM_ABOVE = 16000


def _sdk():
    try:
        import anthropic
        return anthropic
    except ImportError:
        raise ProviderError("Claude needs the Anthropic SDK. Install it with: "
                            "pip install anthropic", kind="missing_sdk")


class AnthropicProvider(Provider):
    id = "anthropic"
    label = "Anthropic (Claude)"
    kind = "cloud"
    key_name = "anthropic"
    description = "Claude models. Strong at careful tool use and at writing code."
    website = "https://platform.claude.com/settings/keys"
    supports_effort = True

    def __init__(self):
        self._lock = threading.Lock()
        self._client = None
        self._client_key = None
        self._no_fallback = set()
        self._no_effort = set()

    # ---- the client ---------------------------------------------------------
    def client(self):
        anthropic = _sdk()
        key = keystore.get("anthropic")
        with self._lock:
            if self._client is None or key != self._client_key:
                try:
                    # Without a stored key the SDK resolves credentials itself:
                    # ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or a profile from
                    # `ant auth login`.
                    self._client = (anthropic.Anthropic(api_key=key, max_retries=2)
                                    if key else anthropic.Anthropic(max_retries=2))
                except Exception as e:
                    raise ProviderError(f"Claude is not set up: {e}. Add your Anthropic "
                                        f"key on the Models page.", kind="not_configured")
                self._client_key = key
            return self._client

    def available(self):
        try:
            _sdk()
        except ProviderError as e:
            return False, e.message
        if keystore.get("anthropic") or os.environ.get("ANTHROPIC_AUTH_TOKEN") \
                or os.path.isdir(os.path.expanduser("~/.config/anthropic")):
            return True, ""
        return False, "Add your Anthropic key on the Models page."

    def suggested_models(self):
        return ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5",
                "claude-fable-5-1", "claude-opus-5", "claude-sonnet-5"]

    def list_models(self):
        try:
            return sorted(model.id for model in self.client().models.list())
        except Exception:
            return []

    def supports_vision(self, model) -> bool:
        return True

    def _supports_effort(self, model) -> bool:
        return model not in self._no_effort and any(f in model for f in _EFFORT_FAMILIES)

    # ---- messages --------------------------------------------------------------
    def _messages(self, messages):
        """Neutral history to Messages API content, replaying this turn verbatim."""
        messages = flatten_tool_history(messages)
        start = current_turn_start(messages)
        out = []
        pending_results = []

        def push(role, content):
            if not content:
                return
            out.append({"role": role, "content": content})

        def flush_results():
            if pending_results:
                push("user", list(pending_results))
                pending_results.clear()

        for index, message in enumerate(messages):
            role = message.get("role")
            if role == "tool":
                pending_results.append({
                    "type": "tool_result",
                    "tool_use_id": message.get("tool_call_id") or "",
                    "content": str(message.get("content") or "(no output)"),
                })
                continue
            flush_results()
            if role == "user":
                blocks = []
                for image in message.get("images") or []:
                    blocks.append({"type": "image", "source": {
                        "type": "base64", "media_type": "image/jpeg", "data": image}})
                text = message.get("content") or ""
                if text.strip() or not blocks:
                    blocks.append({"type": "text", "text": text or "(empty)"})
                push("user", blocks)
            elif role == "assistant":
                raw = raw_for(message, self.id) if index >= start else None
                if raw is not None:
                    push("assistant", _replayable(raw))
                    continue
                blocks = []
                if (message.get("content") or "").strip():
                    blocks.append({"type": "text", "text": message["content"]})
                for call in message.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": call.get("id"),
                                   "name": call["name"],
                                   "input": call.get("arguments") or {}})
                push("assistant", blocks)
        flush_results()

        if out and out[0]["role"] != "user":
            out.insert(0, {"role": "user", "content": [
                {"type": "text", "text": "(continuing our conversation)"}]})
        return out

    # ---- the call -------------------------------------------------------------
    def chat(self, model, system, messages, tools=None, options=None) -> ChatResult:
        from brains import schema

        anthropic = _sdk()
        options = dict(options or {})
        max_tokens = int(options.get("max_tokens") or 16000)
        params = {"model": model, "max_tokens": max_tokens,
                  "messages": self._messages(messages)}
        if system:
            params["system"] = system
        if tools:
            params["tools"] = [schema.anthropic_tool(spec) for spec in tools]
        effort = options.get("effort")
        if effort in _EFFORTS and self._supports_effort(model):
            params["output_config"] = {"effort": effort}
        if options.get("json"):
            # No JSON mode is needed: the prompts ask for JSON and the callers
            # parse leniently. Structured outputs would 400 alongside tools.
            pass

        client = self.client()
        timeout = float(options.get("timeout", 600 if max_tokens > _STREAM_ABOVE else 180))
        started = time.time()
        for _attempt in range(3):
            use_fallbacks = model.startswith(_FALLBACK_MODELS) and model not in self._no_fallback
            try:
                response = self._send(client, params, use_fallbacks, timeout,
                                      stream=max_tokens > _STREAM_ABOVE)
                break
            except anthropic.BadRequestError as e:
                detail = str(getattr(e, "message", e)).lower()
                if use_fallbacks and ("fallback" in detail or "beta" in detail):
                    self._no_fallback.add(model)
                    continue
                if "effort" in detail and "output_config" in params:
                    self._no_effort.add(model)
                    params.pop("output_config", None)
                    continue
                raise ProviderError(f"Claude refused the request: {getattr(e, 'message', e)}",
                                    kind="bad_request", status=400)
            except anthropic.AuthenticationError:
                raise ProviderError("Anthropic rejected the key. Check it on the Models page.",
                                    kind="auth", status=401)
            except anthropic.PermissionDeniedError as e:
                raise ProviderError(f"This Anthropic key cannot use {model}: "
                                    f"{getattr(e, 'message', e)}", kind="auth", status=403)
            except anthropic.NotFoundError:
                raise ProviderError(f"Anthropic has no model called '{model}'.",
                                    kind="model", status=404)
            except anthropic.RateLimitError:
                raise ProviderError("Claude's rate limit was reached. Try again shortly.",
                                    kind="quota", retryable=True, status=429)
            except anthropic.APITimeoutError:
                raise ProviderError(f"{model} did not answer in time.", kind="timeout",
                                    retryable=True)
            except anthropic.APIConnectionError:
                raise ProviderError("Could not reach Anthropic -- check the connection.",
                                    kind="network", retryable=True)
            except anthropic.APIStatusError as e:
                status = getattr(e, "status_code", 500) or 500
                raise ProviderError(f"Anthropic returned an error ({status}).",
                                    kind="server", retryable=status >= 500, status=status)
        else:
            raise ProviderError("Claude kept refusing the request's parameters.",
                                kind="bad_request")

        return self._result(response, model, started)

    def _send(self, client, params, use_fallbacks, timeout, stream):
        target = client.with_options(timeout=timeout)
        if use_fallbacks:
            extra = {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
            if stream:
                with target.beta.messages.stream(**params, **extra) as running:
                    return running.get_final_message()
            return target.beta.messages.create(**params, **extra)
        if stream:
            with target.messages.stream(**params) as running:
                return running.get_final_message()
        return target.messages.create(**params)

    def _result(self, response, model, started) -> ChatResult:
        usage = getattr(response, "usage", None)
        used = {"input": int(getattr(usage, "input_tokens", 0) or 0),
                "output": int(getattr(usage, "output_tokens", 0) or 0),
                "seconds": round(time.time() - started, 2)}
        served_by = getattr(response, "model", None) or model
        stop_reason = getattr(response, "stop_reason", "") or ""

        # A decline arrives as HTTP 200 with no usable content. Checked first.
        if stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            why = f" ({category})" if category else ""
            return ChatResult(text=f"Claude declined this request{why}.", tool_calls=[],
                              raw=None, usage=used, model=served_by, stop="refusal",
                              provider=self.id)

        text_parts, calls, notice = [], [], ""
        for block in response.content:
            kind = getattr(block, "type", "")
            if kind == "text":
                text_parts.append(block.text)
            elif kind == "tool_use":
                arguments = block.input if isinstance(block.input, dict) else {}
                calls.append({"id": block.id, "name": block.name, "arguments": arguments})
            elif kind == "fallback":
                target = getattr(getattr(block, "to", None), "model", None)
                if target:
                    notice = f"answered by {target} after a decline"
        if not notice:
            # A fallback block only marks a hand-over mid-response. Whether a
            # fallback model served the turn at all is recorded in the usage.
            for iteration in getattr(usage, "iterations", None) or []:
                if getattr(iteration, "type", "") == "fallback_message":
                    notice = f"answered by {getattr(iteration, 'model', 'a fallback model')} " \
                             f"after a decline"

        stop ={"tool_use": "tool", "max_tokens": "length",
                "end_turn": "end", "pause_turn": "pause"}.get(stop_reason, "end")
        return ChatResult(text="".join(text_parts).strip(), tool_calls=calls,
                          raw=list(response.content), usage=used, model=served_by,
                          stop=stop, notice=notice, provider=self.id)


def _replayable(blocks):
    """
    A turn's own content, ready to send back.

    After a mid-response fallback, everything before the last fallback marker
    belongs to the model that declined and must not be echoed; the marker
    itself is only an audit note.
    """
    blocks = list(blocks or [])
    last = None
    for index, block in enumerate(blocks):
        if getattr(block, "type", None) == "fallback" or \
                (isinstance(block, dict) and block.get("type") == "fallback"):
            last = index
    if last is not None:
        blocks = blocks[last + 1:]
    return blocks

