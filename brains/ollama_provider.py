"""
================================================================
BRAINS / OLLAMA - models running on this machine
================================================================
Free, private, offline, and limited by the GPU. Spoken to over Ollama's own
REST API rather than through the ollama package's objects, so the request
that goes out is exactly the one written here, with a timeout that holds.
"""
import re
import json
import time
import threading

import requests

import prefs
from brains.base import Provider, ProviderError, ChatResult, new_call_id
from brains import schema

_THINK_RE = re.compile(r"<think>.*?(?:</think>|$)", re.DOTALL | re.IGNORECASE)


def host() -> str:
    return str(prefs.get("providers.ollama.host") or "http://127.0.0.1:11434").rstrip("/")


# ================================================================
# DOES THE MODEL FIT ON THE GRAPHICS CARD?
# ================================================================
# The largest single factor in how fast a local model answers. Measured on a
# 6 GB card: qwen3.5:9b holds 3.4 of its 6.5 GB on the GPU and writes about 8
# tokens a second, so a one-line tool call takes five seconds; a model that
# fits entirely writes several times faster. Ollama spills what does not fit
# onto the processor without a word, so this asks it.
def residency():
    """{model: (GB in memory, GB of it on the GPU)} for every model Ollama has loaded."""
    try:
        response = requests.get(f"{host()}/api/ps", timeout=2)
        models = response.json().get("models") or []
    except Exception:
        return {}
    return {m.get("name"): (float(m.get("size") or 0) / 1e9, float(m.get("size_vram") or 0) / 1e9)
            for m in models if m.get("name")}


def installed_sizes():
    """{model: GB on disk} for every model Ollama has, or {} when it cannot be asked."""
    try:
        response = requests.get(f"{host()}/api/tags", timeout=2)
        models = response.json().get("models") or []
    except Exception:
        return {}
    return {m.get("name"): float(m.get("size") or 0) / 1e9 for m in models if m.get("name")}


def fit_advice(model, vram_gb=None):
    """
    (sentence, a better model or None) when `model` is loaded but partly on the
    processor -- or ("", None) when it fits, or is not loaded to be measured.
    """
    loaded = residency()
    if model not in loaded:
        return "", None
    size, on_gpu = loaded[model]
    if size <= 0 or on_gpu >= size * 0.9:
        return "", None
    share = int(round(100 * on_gpu / size))
    if vram_gb is None:
        try:
            import hardware
            vram_gb = float(hardware.detect().get("vram_gb") or 0)
        except Exception:
            vram_gb = 0
    # The largest model already installed that would fit whole, with room left
    # for its working memory -- the same family first.
    family = model.split(":")[0]
    room = vram_gb * 0.8 if vram_gb else on_gpu
    fitting = sorted(((gb, name) for name, gb in installed_sizes().items()
                      if name != model and 0 < gb <= room and "embed" not in name),
                     key=lambda pair: (pair[1].split(":")[0] == family, pair[0]), reverse=True)
    better = fitting[0][1] if fitting else None
    sentence = (f"{model} is only {share}% on the graphics card ({on_gpu:.1f} of {size:.1f} GB); "
                f"the rest runs on the processor, which makes every reply several times slower.")
    if better:
        sentence += f" {better} is installed and fits entirely."
    return sentence, better


class OllamaProvider(Provider):
    id = "ollama"
    label = "Ollama"
    kind = "local"
    key_name = None
    description = ("Runs open models (Qwen, Llama, Gemma, Mistral, DeepSeek, ...) on "
                   "your own GPU or CPU. Free and private; speed depends on your PC.")
    website = "https://ollama.com/download"
    needs_guardrails = True

    def __init__(self):
        self._capabilities = {}
        self._lock = threading.Lock()
        # Some builds reject 'think' outright; remember rather than retry forever.
        self._no_think = set()

    # ---- discovery ------------------------------------------------------
    def available(self):
        try:
            requests.get(f"{host()}/api/version", timeout=2).raise_for_status()
            return True, ""
        except Exception:
            return False, ("Ollama is not running. Install it from ollama.com and "
                           "start it, or pick another provider.")

    def suggested_models(self):
        return ["qwen3.5:4b", "qwen3.5:2b", "qwen3.5:9b", "qwen3.5:0.8b",
                "qwen3.5:27b", "llama3.2:3b", "gemma3:4b", "mistral-nemo"]

    def list_models(self):
        try:
            response = requests.get(f"{host()}/api/tags", timeout=4)
            response.raise_for_status()
            return sorted(m.get("name") for m in response.json().get("models", [])
                          if m.get("name"))
        except Exception:
            return []

    def capabilities(self, model) -> list:
        with self._lock:
            if model in self._capabilities:
                return self._capabilities[model]
        found = []
        try:
            response = requests.post(f"{host()}/api/show", json={"model": model}, timeout=5)
            if response.ok:
                found = list(response.json().get("capabilities") or [])
        except Exception:
            pass
        with self._lock:
            self._capabilities[model] = found
        return found

    def supports_vision(self, model) -> bool:
        return "vision" in self.capabilities(model)

    # ---- the call -------------------------------------------------------
    def _messages(self, system, messages):
        out = []
        if system:
            out.append({"role": "system", "content": system})
        for message in messages:
            role = message.get("role")
            if role == "user":
                entry = {"role": "user", "content": message.get("content") or ""}
                if message.get("images"):
                    entry["images"] = list(message["images"])
                out.append(entry)
            elif role == "assistant":
                entry = {"role": "assistant", "content": message.get("content") or ""}
                if message.get("tool_calls"):
                    entry["tool_calls"] = [
                        {"function": {"name": call["name"],
                                      "arguments": call.get("arguments") or {}}}
                        for call in message["tool_calls"]]
                out.append(entry)
            elif role == "tool":
                out.append({"role": "tool", "content": str(message.get("content") or ""),
                            "tool_name": message.get("name", "")})
            elif role == "system":
                out.append({"role": "system", "content": message.get("content") or ""})
        return out

    def chat(self, model, system, messages, tools=None, options=None) -> ChatResult:
        options = dict(options or {})
        body = {
            "model": model,
            "messages": self._messages(system, messages),
            "stream": False,
            "keep_alive": options.get("keep_alive", "30m"),
            "options": {
                "num_ctx": int(options.get("num_ctx", 12288)),
            },
        }
        if options.get("temperature") is not None:
            body["options"]["temperature"] = float(options["temperature"])
        if options.get("max_tokens"):
            body["options"]["num_predict"] = int(options["max_tokens"])
        if tools:
            body["tools"] = [schema.openai_tool(spec) for spec in tools]
        if options.get("json"):
            body["format"] = "json"
        think = options.get("think")
        if think is not None and model not in self._no_think:
            body["think"] = bool(think)

        timeout = float(options.get("timeout", 300))
        started = time.time()
        data = self._post(body, timeout, model)

        message = data.get("message") or {}
        text = _THINK_RE.sub("", message.get("content") or "").strip()
        calls = []
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except Exception:
                    arguments = {}
            calls.append({"id": call.get("id") or new_call_id(),
                          "name": function.get("name", ""),
                          "arguments": arguments if isinstance(arguments, dict) else {}})
        usage = {"input": int(data.get("prompt_eval_count") or 0),
                 "output": int(data.get("eval_count") or 0),
                 "seconds": round(time.time() - started, 2)}
        stop = "tool" if calls else ("length" if data.get("done_reason") == "length" else "end")
        return ChatResult(text=text, tool_calls=calls, raw=None, usage=usage,
                          model=model, stop=stop, provider=self.id)

    def _post(self, body, timeout, model):
        for attempt in range(3):
            try:
                response = requests.post(f"{host()}/api/chat", json=body, timeout=timeout)
            except requests.exceptions.ConnectionError:
                raise ProviderError("Ollama is not running, so the local model cannot "
                                    "answer. Start Ollama, or switch the brain to a "
                                    "cloud provider.", kind="network", retryable=False)
            except requests.exceptions.Timeout:
                raise ProviderError(f"{model} did not answer within {timeout:.0f}s.",
                                    kind="timeout", retryable=True)

            if response.ok:
                return response.json()

            detail = _error_text(response)
            lowered = detail.lower()
            if "think" in lowered and "think" in body:
                # An older Ollama, or a model without a thinking mode.
                self._no_think.add(model)
                body.pop("think", None)
                continue
            if "does not support tools" in lowered and "tools" in body:
                raise ProviderError(f"{model} cannot call tools, so it cannot be the "
                                    f"brain. Pick a model with tool support (qwen3.5, "
                                    f"llama3.2 and mistral-nemo all have it).",
                                    kind="model", status=response.status_code)
            if response.status_code == 404 or "not found" in lowered:
                raise ProviderError(f"Ollama does not have '{model}'. Download it from "
                                    f"the Models page, or run: ollama pull {model}",
                                    kind="model", status=404)
            raise ProviderError(f"Ollama refused the request: {detail}",
                                kind="server", retryable=response.status_code >= 500,
                                status=response.status_code)
        raise ProviderError("Ollama kept refusing the request.", kind="server")

    # ---- model management ------------------------------------------------
    def pull(self, model, progress=None, cancelled=None) -> str:
        """Downloads a model. progress(fraction 0..1, status text)."""
        try:
            with requests.post(f"{host()}/api/pull", json={"model": model, "stream": True},
                               stream=True, timeout=(10, 3600)) as response:
                if not response.ok:
                    return f"Ollama could not download {model}: {_error_text(response)}"
                for line in response.iter_lines():
                    if cancelled is not None and cancelled():
                        return f"Stopped downloading {model}."
                    if not line:
                        continue
                    try:
                        event = json.loads(line)
                    except Exception:
                        continue
                    if event.get("error"):
                        return f"Ollama could not download {model}: {event['error']}"
                    total, done = event.get("total") or 0, event.get("completed") or 0
                    if progress:
                        progress(done / total if total else 0.0, event.get("status", ""))
                    if event.get("status") == "success":
                        return f"Downloaded {model}."
        except requests.exceptions.ConnectionError:
            return "Ollama is not running."
        except Exception as e:
            return f"Downloading {model} failed: {e}"
        return f"Downloaded {model}."

    def unload(self, model):
        try:
            requests.post(f"{host()}/api/generate",
                          json={"model": model, "prompt": "", "keep_alive": 0}, timeout=10)
            return True
        except Exception:
            return False

    def warm(self, model, keep_alive="30m", num_ctx=None):
        """
        Loads a model without generating anything -- at the context size chat
        will ask for. Ollama reloads a model whenever a request asks for a
        different context than it was loaded with, so a warm-up that left
        num_ctx out loaded it at Ollama's default (4096), and the next message,
        asking for 12288, paid the whole load again: measured 13.3s on the
        9B, on nearly every message, because Das warms on focus and on typing.
        """
        import controls
        num_ctx = int(num_ctx or getattr(controls, "OLLAMA_NUM_CTX", 12288))
        requests.post(f"{host()}/api/generate",
                      json={"model": model, "prompt": "", "keep_alive": keep_alive,
                            "options": {"num_ctx": num_ctx}},
                      timeout=120)


def _error_text(response) -> str:
    try:
        return str(response.json().get("error") or response.text)[:300]
    except Exception:
        return (response.text or f"HTTP {response.status_code}")[:300]
