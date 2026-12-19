"""
================================================================
BRAINS / GEMINI - Google's models over the REST API
================================================================
Gemini's free tier is the cheapest way to put a strong model behind the
builder, which is why it was the original cloud model here. Two things about
it are handled specially:

  THOUGHT SIGNATURES.  A function call from a thinking Gemini carries a
  signature that must come back attached to that call, or the request is
  rejected. So within a turn Gemini's own parts are replayed exactly, and
  earlier turns are sent as plain text, where there is no call to sign.

  THE KEY GOES IN A HEADER.  The old code put it in the URL, where it ends up
  in proxy logs and error messages. x-goog-api-key keeps it out of both.

Temperature is left at the model's default for Gemini 3 and the -latest
aliases, as Google recommends; lowering it is known to make those models loop.
"""
import re
import time
import json

import requests

import keystore
from brains.base import (Provider, ProviderError, ChatResult, new_call_id, raw_for,
                         current_turn_start, flatten_tool_history)

BASE = "https://generativelanguage.googleapis.com/v1beta"

# Documented by Google for function calls that did not come from Gemini 3 in
# the turn being validated. Only ever attached to calls this program built.
_UNSIGNED = "skip_thought_signature_validator"


def _explicit_temperature_ok(model: str) -> bool:
    name = (model or "").lower()
    return name.startswith(("gemini-1", "gemini-2")) and "latest" not in name


class GeminiProvider(Provider):
    id = "gemini"
    label = "Google Gemini"
    kind = "cloud"
    key_name = "gemini"
    description = "Google's Gemini models. Has a generous free tier."
    website = "https://aistudio.google.com/apikey"
    supports_effort = True

    def _headers(self):
        key = keystore.get("gemini")
        if not key:
            raise ProviderError("Add your Gemini key on the Models page (it is free from "
                                "Google AI Studio).", kind="not_configured")
        return {"x-goog-api-key": key, "Content-Type": "application/json"}

    def available(self):
        if keystore.get("gemini"):
            return True, ""
        return False, "Add your Gemini key on the Models page."

    def suggested_models(self):
        return ["gemini-flash-latest", "gemini-pro-latest", "gemini-flash-lite-latest",
                "gemini-2.5-flash", "gemini-2.5-pro"]

    def list_models(self):
        try:
            response = requests.get(f"{BASE}/models", headers=self._headers(),
                                    params={"pageSize": 1000}, timeout=10)
            response.raise_for_status()
        except Exception:
            return []
        names = []
        for model in response.json().get("models", []):
            if "generateContent" in (model.get("supportedGenerationMethods") or []):
                names.append(str(model.get("name", "")).replace("models/", ""))
        return sorted(n for n in names if n)

    def supports_vision(self, model) -> bool:
        return True

    def backup_models(self, model):
        # Measured 2026-12-19: gemini-flash-latest and the 3.x Flash models hung
        # for a minute or returned 503 "high demand" while the Lite models
        # answered in 5-7 s. The -latest aliases follow Google's current models,
        # so these stay valid as versions change.
        model = str(model or "")
        if "lite" in model:
            return []
        return ["gemini-flash-lite-latest"]

    # ---- contents ----------------------------------------------------------------
    def _contents(self, messages):
        messages = flatten_tool_history(messages)
        start = current_turn_start(messages)
        contents = []

        def add(role, parts):
            if not parts:
                return
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": role, "parts": list(parts)})

        for index, message in enumerate(messages):
            role = message.get("role")
            if role == "user":
                parts = []
                text = message.get("content") or ""
                if text:
                    parts.append({"text": text})
                for image in message.get("images") or []:
                    parts.append({"inline_data": {"mime_type": "image/jpeg", "data": image}})
                add("user", parts or [{"text": "(empty)"}])
            elif role == "assistant":
                raw = raw_for(message, self.id) if index >= start else None
                if raw is not None:
                    add("model", raw)
                    continue
                parts = []
                if (message.get("content") or "").strip():
                    parts.append({"text": message["content"]})
                for call in message.get("tool_calls") or []:
                    part = {"functionCall": {"name": call["name"],
                                             "args": call.get("arguments") or {}}}
                    if index >= start:
                        part["thoughtSignature"] = _UNSIGNED
                    parts.append(part)
                add("model", parts)
            elif role == "tool":
                add("user", [{"functionResponse": {
                    "name": message.get("name") or "tool",
                    "response": {"result": str(message.get("content") or "")}}}])
        if contents and contents[0]["role"] != "user":
            contents.insert(0, {"role": "user", "parts": [{"text": "(continuing)"}]})
        return contents

    # ---- the call -------------------------------------------------------------
    def request(self, model, body, timeout=60.0):
        """POSTs a generateContent body and returns the parsed JSON, or raises."""
        try:
            response = requests.post(f"{BASE}/models/{model}:generateContent",
                                     headers=self._headers(), json=body, timeout=timeout)
        except requests.exceptions.Timeout:
            raise ProviderError(f"{model} did not answer within {timeout:.0f}s.",
                                kind="timeout", retryable=True)
        except requests.exceptions.SSLError:
            raise ProviderError("HTTPS to Google was rejected by this machine's proxy. "
                                "pip install truststore usually fixes it.", kind="network")
        except requests.exceptions.ConnectionError:
            raise ProviderError("Could not reach Google -- check the connection.",
                                kind="network", retryable=True)

        if response.ok:
            return response.json()
        detail = _error_text(response)
        status = response.status_code
        if status in (401, 403) or "api key not valid" in detail.lower():
            raise ProviderError(f"Google rejected the Gemini key ({detail}).",
                                kind="auth", status=status)
        if status == 404:
            raise ProviderError(f"Gemini has no model called '{model}'.", kind="model",
                                status=404)
        if status == 429:
            wait, daily = _quota_wait(response)
            if daily:
                raise ProviderError(f"{model} has used up today's free quota.", kind="quota",
                                    retryable=True, status=429, retry_after=wait)
            raise ProviderError(f"{model} is at its per-minute limit"
                                + (f" for {wait:.0f}s." if wait else " for now."),
                                kind="quota", retryable=True, status=429, retry_after=wait)
        if status >= 500:
            raise ProviderError(f"{model} is busy or failing (HTTP {status}).",
                                kind="server", retryable=True, status=status)
        raise ProviderError(f"Gemini refused the request: {detail}", kind="bad_request",
                            status=status)

    def chat(self, model, system, messages, tools=None, options=None) -> ChatResult:
        from brains import schema

        options = dict(options or {})
        body = {"contents": self._contents(messages), "generationConfig": {}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [{"functionDeclarations":
                              [schema.gemini_declaration(spec) for spec in tools]}]
        config = body["generationConfig"]
        if options.get("max_tokens"):
            config["maxOutputTokens"] = int(options["max_tokens"])
        if options.get("temperature") is not None and _explicit_temperature_ok(model):
            config["temperature"] = float(options["temperature"])
        if options.get("json") and not tools:
            config["responseMimeType"] = "application/json"
        thinking = _thinking_config(model, options.get("effort"))
        if thinking:
            config["thinkingConfig"] = thinking
        if not config:
            body.pop("generationConfig")

        started = time.time()
        data = self.request(model, body, timeout=float(options.get("timeout", 120)))
        return self._result(data, model, started)

    def _result(self, data, model, started) -> ChatResult:
        usage_meta = data.get("usageMetadata") or {}
        usage = {"input": int(usage_meta.get("promptTokenCount") or 0),
                 "output": int((usage_meta.get("candidatesTokenCount") or 0)
                               + (usage_meta.get("thoughtsTokenCount") or 0)),
                 "seconds": round(time.time() - started, 2)}
        blocked = (data.get("promptFeedback") or {}).get("blockReason")
        candidates = data.get("candidates") or []
        if blocked or not candidates:
            why = f" ({blocked.lower()})" if blocked else ""
            return ChatResult(text=f"Gemini declined this request{why}.", usage=usage,
                              model=model, stop="refusal", provider=self.id)

        candidate = candidates[0]
        parts = (candidate.get("content") or {}).get("parts") or []
        text, calls = [], []
        for part in parts:
            if "functionCall" in part:
                call = part["functionCall"] or {}
                arguments = call.get("args")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except Exception:
                        arguments = {}
                calls.append({"id": call.get("id") or new_call_id(),
                              "name": call.get("name", ""),
                              "arguments": arguments if isinstance(arguments, dict) else {}})
            elif "text" in part and not part.get("thought"):
                text.append(part["text"])
        finish = candidate.get("finishReason") or ""
        if not calls and not text and finish in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
            return ChatResult(text="Gemini declined this request.", usage=usage,
                              model=model, stop="refusal", provider=self.id)
        stop = "tool" if calls else ("length" if finish == "MAX_TOKENS" else "end")
        return ChatResult(text="".join(text).strip(), tool_calls=calls, raw=list(parts),
                          usage=usage, model=data.get("modelVersion") or model, stop=stop,
                          provider=self.id)


def _thinking_config(model, effort):
    """
    How hard Gemini may think, from the role's effort -- or None for its default.

    Thinking is billed as output tokens. Left alone, a Gemini 3 model thinks at
    its highest level on every call, choosing which skill to call included, and
    that is most of what a request costs. Only "high" keeps the default now:
    "low" and "medium" (the brain's usual setting) both think at the low level.
    A 2.5 model takes a token budget instead: none for Flash at low effort
    (Pro cannot switch thinking off, so it gets its minimum), and a small one
    at medium.
    """
    model = str(model or "").lower()
    effort = str(effort or "").lower()
    if effort not in ("low", "medium"):
        return None
    if "gemini-3" in model:
        return {"thinkingLevel": "low"}
    if "gemini-2.5" in model:
        if effort == "low":
            return {"thinkingBudget": 128 if "pro" in model else 0}
        return {"thinkingBudget": 1024}
    return None


def _quota_wait(response):
    """
    (seconds to wait or None, True when it is the daily quota) from a 429.

    Google says which limit was hit (a quotaId such as
    GenerateRequestsPerMinutePerProjectPerModel-FreeTier) and how long to
    wait (RetryInfo.retryDelay, "23s").
    """
    wait, daily = None, False
    try:
        for detail in (response.json().get("error") or {}).get("details") or []:
            kind = str(detail.get("@type", ""))
            if kind.endswith("RetryInfo"):
                found = re.match(r"([\d.]+)s", str(detail.get("retryDelay", "")))
                if found:
                    wait = float(found.group(1))
            elif kind.endswith("QuotaFailure"):
                for violation in detail.get("violations") or []:
                    if "PerDay" in str(violation.get("quotaId", "")):
                        daily = True
    except Exception:
        pass
    return wait, daily


def _error_text(response) -> str:
    try:
        error = response.json().get("error") or {}
        return str(error.get("message") or error)[:300]
    except Exception:
        return (response.text or f"HTTP {response.status_code}")[:300]
