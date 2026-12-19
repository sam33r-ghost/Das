"""
================================================================
BRAINS / OPENAI-COMPATIBLE - ChatGPT and everything shaped like it
================================================================
OpenAI's Chat Completions format became the lingua franca, so one adapter
reaches a long list of services by changing only the address and the key:
OpenAI itself, OpenRouter (hundreds of models behind one key), Groq, DeepSeek,
Mistral, xAI's Grok, Together, and anything running locally that speaks the
same protocol -- LM Studio, llama.cpp's server, vLLM, Jan, LocalAI.

The one thing that is not uniform is which parameters a given model accepts.
OpenAI's reasoning models refuse a temperature and want max_completion_tokens;
some servers have never heard of max_completion_tokens; some reject tool_choice.
Rather than keep a table that is out of date by next month, a 400 that names a
parameter is read, the parameter is dropped or renamed, the request is resent,
and the quirk is remembered for that model.
"""
import json
import time
import threading

import requests

import keystore
import prefs
from brains.base import Provider, ProviderError, ChatResult, new_call_id

PRESETS = {
    "openai": {
        "label": "OpenAI", "base_url": "https://api.openai.com/v1", "key": "openai",
        "kind": "cloud", "website": "https://platform.openai.com/api-keys",
        "description": "ChatGPT's models through the OpenAI API.",
        "models": ["gpt-5", "gpt-5-mini", "gpt-5-nano", "gpt-4.1", "gpt-4.1-mini",
                   "gpt-4o", "gpt-4o-mini", "o4-mini"],
    },
    "openrouter": {
        "label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
        "key": "openrouter", "kind": "cloud", "website": "https://openrouter.ai/keys",
        "description": "One key for hundreds of models from every major lab.",
        "models": ["openai/gpt-5-mini", "google/gemini-2.5-flash",
                   "meta-llama/llama-3.3-70b-instruct", "deepseek/deepseek-chat",
                   "qwen/qwen3-235b-a22b", "mistralai/mistral-large"],
    },
    "groq": {
        "label": "Groq", "base_url": "https://api.groq.com/openai/v1", "key": "groq",
        "kind": "cloud", "website": "https://console.groq.com/keys",
        "description": "Open models on very fast inference hardware, with a free tier.",
        "models": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "qwen/qwen3-32b",
                   "llama-3.1-8b-instant"],
    },
    "deepseek": {
        "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "key": "deepseek",
        "kind": "cloud", "website": "https://platform.deepseek.com/api_keys",
        "description": "DeepSeek's own API: strong and inexpensive.",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "mistral": {
        "label": "Mistral", "base_url": "https://api.mistral.ai/v1", "key": "mistral",
        "kind": "cloud", "website": "https://console.mistral.ai/api-keys",
        "description": "Mistral's models, hosted in Europe.",
        "models": ["mistral-large-latest", "mistral-medium-latest",
                   "mistral-small-latest", "codestral-latest"],
    },
    "xai": {
        "label": "xAI (Grok)", "base_url": "https://api.x.ai/v1", "key": "xai",
        "kind": "cloud", "website": "https://console.x.ai",
        "description": "Grok models from xAI.",
        "models": ["grok-4", "grok-3-mini"],
    },
    "together": {
        "label": "Together AI", "base_url": "https://api.together.xyz/v1",
        "key": "together", "kind": "cloud",
        "website": "https://api.together.ai/settings/api-keys",
        "description": "Open models hosted for you.",
        "models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo", "Qwen/Qwen2.5-72B-Instruct-Turbo",
                   "deepseek-ai/DeepSeek-V3"],
    },
    "lmstudio": {
        "label": "LM Studio", "base_url": None, "key": None, "kind": "local",
        "website": "https://lmstudio.ai",
        "description": "Models you run in LM Studio on this PC (start its local server).",
        "models": [],
    },
    "custom": {
        "label": "Custom server", "base_url": None, "key": "custom", "kind": "local",
        "website": "",
        "description": ("Any OpenAI-compatible endpoint: llama.cpp server, vLLM, Jan, "
                        "LocalAI, a company gateway."),
        "models": [],
    },
}

_VISION_HINTS = ("gpt-4o", "gpt-4.1", "gpt-5", "o3", "o4", "vision", "-vl", "vl-",
                 "llava", "gemini", "claude", "pixtral", "llama-4", "grok-4",
                 "gemma-3", "gemma3", "qwen2.5-vl", "qwen3-vl", "minicpm-v")
_NOT_CHAT = ("embedding", "whisper", "tts", "dall-e", "davinci", "babbage",
             "moderation", "audio", "realtime", "transcribe", "image", "search",
             "computer-use", "sora")


def _is_reasoning_model(model: str) -> bool:
    name = (model or "").lower().split("/")[-1]
    return name.startswith(("o1", "o3", "o4", "gpt-5"))


class OpenAICompatibleProvider(Provider):
    supports_effort = True

    def __init__(self, preset_id):
        preset = PRESETS[preset_id]
        self.id = preset_id
        self.label = preset["label"]
        self.kind = preset["kind"]
        self.key_name = preset["key"]
        self.description = preset["description"]
        self.website = preset["website"]
        self._preset = preset
        self.needs_guardrails = self.kind == "local"
        self._quirks = {}
        self._lock = threading.Lock()

    # ---- configuration ----------------------------------------------------
    def base_url(self) -> str:
        configured = prefs.get(f"providers.{self.id}.base_url")
        return str(configured or self._preset["base_url"] or "").rstrip("/")

    def _key(self):
        return keystore.get(self.key_name) if self.key_name else None

    def headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        key = self._key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if self.id == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/sam33r-ghost/Das"
            headers["X-Title"] = "Das Assistant"
        return headers

    def available(self):
        if not self.base_url():
            return False, "No server address is set for this provider."
        if self.kind == "cloud" and not self._key():
            return False, f"Add your {keystore.label(self.key_name)} key on the Models page."
        return True, ""

    def suggested_models(self):
        return list(self._preset["models"])

    def list_models(self):
        try:
            response = requests.get(f"{self.base_url()}/models", headers=self.headers(),
                                    timeout=8)
            response.raise_for_status()
            names = [m.get("id") for m in response.json().get("data", []) if m.get("id")]
        except Exception:
            return []
        if self.id == "openai":
            names = [n for n in names if not any(bad in n for bad in _NOT_CHAT)]
        return sorted(names)

    def supports_vision(self, model) -> bool:
        lowered = (model or "").lower()
        return any(hint in lowered for hint in _VISION_HINTS)

    # ---- messages -----------------------------------------------------------
    @staticmethod
    def _messages(system, messages):
        out = []
        if system:
            out.append({"role": "system", "content": system})
        for message in messages:
            role = message.get("role")
            if role == "user":
                images = message.get("images") or []
                if images:
                    parts = [{"type": "text", "text": message.get("content") or ""}]
                    parts += [{"type": "image_url",
                               "image_url": {"url": f"data:image/jpeg;base64,{image}"}}
                              for image in images]
                    out.append({"role": "user", "content": parts})
                else:
                    out.append({"role": "user", "content": message.get("content") or ""})
            elif role == "assistant":
                entry = {"role": "assistant", "content": message.get("content") or ""}
                if message.get("tool_calls"):
                    entry["tool_calls"] = [
                        {"id": call.get("id") or new_call_id(), "type": "function",
                         "function": {"name": call["name"],
                                      "arguments": json.dumps(call.get("arguments") or {})}}
                        for call in message["tool_calls"]]
                out.append(entry)
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": message.get("tool_call_id") or "",
                            "content": str(message.get("content") or "")})
            elif role == "system":
                out.append({"role": "system", "content": message.get("content") or ""})
        return out

    # ---- the call -------------------------------------------------------------
    def chat(self, model, system, messages, tools=None, options=None) -> ChatResult:
        from brains import schema

        available, why = self.available()
        if not available:
            raise ProviderError(why, kind="not_configured")

        options = dict(options or {})
        quirks_key = (self.base_url(), model)
        with self._lock:
            quirks = set(self._quirks.get(quirks_key, set()))

        is_openai = "api.openai.com" in self.base_url()
        if is_openai and _is_reasoning_model(model):
            quirks.add("no_temperature")

        for _attempt in range(5):
            body = {"model": model, "messages": self._messages(system, messages)}
            if tools:
                body["tools"] = [schema.openai_tool(spec) for spec in tools]
                if "no_tool_choice" not in quirks:
                    body["tool_choice"] = "auto"
            if options.get("temperature") is not None and "no_temperature" not in quirks:
                body["temperature"] = float(options["temperature"])
            limit = int(options.get("max_tokens") or 0)
            if limit:
                use_completion = (is_openai and "max_tokens_only" not in quirks) \
                    or "max_completion_tokens" in quirks
                body["max_completion_tokens" if use_completion else "max_tokens"] = limit
            if options.get("json") and "no_json_mode" not in quirks:
                body["response_format"] = {"type": "json_object"}
            effort = options.get("effort")
            if effort and is_openai and _is_reasoning_model(model) \
                    and "no_reasoning_effort" not in quirks:
                body["reasoning_effort"] = {"minimal": "minimal", "low": "low",
                                            "medium": "medium", "high": "high",
                                            "xhigh": "high", "max": "high"}.get(effort, "medium")

            timeout = float(options.get("timeout", 120))
            started = time.time()
            try:
                response = requests.post(f"{self.base_url()}/chat/completions",
                                         headers=self.headers(), json=body, timeout=timeout)
            except requests.exceptions.Timeout:
                raise ProviderError(f"{model} did not answer within {timeout:.0f}s.",
                                    kind="timeout", retryable=True)
            except requests.exceptions.ConnectionError as e:
                where = "the local server" if self.kind == "local" else self.label
                raise ProviderError(f"Could not reach {where} at {self.base_url()} ({e.__class__.__name__}).",
                                    kind="network", retryable=self.kind == "cloud")

            if response.status_code == 400:
                adjusted = self._adapt(_error_text(response), quirks, body)
                if adjusted:
                    with self._lock:
                        self._quirks[quirks_key] = set(quirks)
                    continue
            if not response.ok:
                raise self._error(response, model)

            data = response.json()
            return self._result(data, model, started)
        raise ProviderError(f"{self.label} kept rejecting the request's parameters.",
                            kind="bad_request")

    @staticmethod
    def _adapt(detail, quirks, body) -> bool:
        """Learns from a 400 that names a parameter. True when worth resending."""
        lowered = detail.lower()
        if "temperature" in lowered and "temperature" in body:
            quirks.add("no_temperature")
            return True
        if "max_tokens" in lowered and "max_tokens" in body:
            quirks.add("max_completion_tokens")
            return True
        if "max_completion_tokens" in lowered and "max_completion_tokens" in body:
            quirks.add("max_tokens_only")
            quirks.discard("max_completion_tokens")
            return True
        if "reasoning_effort" in lowered and "reasoning_effort" in body:
            quirks.add("no_reasoning_effort")
            return True
        if "response_format" in lowered and "response_format" in body:
            quirks.add("no_json_mode")
            return True
        if "tool_choice" in lowered and "tool_choice" in body:
            quirks.add("no_tool_choice")
            return True
        return False

    def _error(self, response, model) -> ProviderError:
        detail = _error_text(response)
        status = response.status_code
        if status in (401, 403):
            return ProviderError(f"{self.label} rejected the key ({detail}). Check it on "
                                 f"the Models page.", kind="auth", status=status)
        if status == 404:
            return ProviderError(f"{self.label} has no model called '{model}'. Refresh "
                                 f"the model list on the Models page.", kind="model",
                                 status=status)
        if status == 429:
            return ProviderError(f"{self.label} says the rate limit or quota is used up "
                                 f"({detail}).", kind="quota", retryable=True, status=status)
        if status >= 500:
            return ProviderError(f"{self.label} had a server error ({status}).",
                                 kind="server", retryable=True, status=status)
        return ProviderError(f"{self.label} refused the request: {detail}",
                             kind="bad_request", status=status)

    def _result(self, data, model, started) -> ChatResult:
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.label} returned no answer.", kind="server",
                                retryable=True)
        choice = choices[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content
                              if isinstance(part, dict))
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            calls.append({"id": call.get("id") or new_call_id(),
                          "name": function.get("name", ""),
                          "arguments": _parse_arguments(function.get("arguments"))})
        if not calls and message.get("function_call"):
            function = message["function_call"]
            calls.append({"id": new_call_id(), "name": function.get("name", ""),
                          "arguments": _parse_arguments(function.get("arguments"))})
        usage = data.get("usage") or {}
        finish = choice.get("finish_reason") or ""
        stop = "tool" if calls else {"length": "length", "content_filter": "refusal"}.get(finish, "end")
        return ChatResult(
            text=str(content).strip(), tool_calls=calls, raw=None,
            usage={"input": int(usage.get("prompt_tokens") or 0),
                   "output": int(usage.get("completion_tokens") or 0),
                   "seconds": round(time.time() - started, 2)},
            model=data.get("model") or model, stop=stop, provider=self.id)


def _parse_arguments(raw):
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except Exception:
        pass
    try:
        from agent import parse_tool_arguments
        return parse_tool_arguments(raw)
    except Exception:
        return {}


def _error_text(response) -> str:
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            return str(error.get("message") or error)[:400]
        if error:
            return str(error)[:400]
        return str(payload)[:400]
    except Exception:
        return (response.text or f"HTTP {response.status_code}")[:400]
