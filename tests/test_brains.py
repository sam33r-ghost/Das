"""
The model layer: one neutral conversation in, each provider's dialect out, and
each provider's reply back to one neutral shape. No request leaves the process;
the HTTP calls and the Claude client are stand-ins that record what they were
sent.
"""
import time
import types
import typing
import unittest
from unittest import mock

from tests import helpers

helpers.install_fake_registry()

import brains  # noqa: E402
from brains import schema  # noqa: E402
from brains.base import (ChatResult, Provider, ProviderError,  # noqa: E402
                         flatten_tool_history)
from brains.anthropic_provider import AnthropicProvider  # noqa: E402
from brains.gemini_provider import GeminiProvider, _UNSIGNED  # noqa: E402
from brains.ollama_provider import OllamaProvider  # noqa: E402
from brains.openai_provider import OpenAICompatibleProvider  # noqa: E402

FakeResponse = helpers.FakeResponse


def _sample_tool(path: str, count: int = 3, recursive: bool = False,
                 names: typing.Optional[typing.List[str]] = None):
    """
    Lists files in a folder.

    Args:
        path: The folder to look in.
        count: How many to show.
    """


class _Recorder:
    """Stands in for requests.post: answers from a queue and keeps every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers=None, json=None, timeout=None, **_):
        self.calls.append({"url": url, "headers": dict(headers or {}), "json": json})
        return self.responses.pop(0)


# A turn that already happened, with a tool call in it, then a new question.
HISTORY = [
    {"role": "user", "content": "what is on my desktop?"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "call_1", "name": "list_files", "arguments": {"path": "Desktop"}}]},
    {"role": "tool", "tool_call_id": "call_1", "name": "list_files", "content": "a.txt, b.txt"},
    {"role": "assistant", "content": "Two files: a.txt and b.txt."},
    {"role": "user", "content": "open the first one"},
]


class SchemaTests(unittest.TestCase):
    def setUp(self):
        schema.clear_cache()

    def test_signature_and_docstring_become_a_schema(self):
        spec = schema.spec_for(_sample_tool)
        properties = spec["parameters"]["properties"]
        self.assertEqual(spec["name"], "_sample_tool")
        self.assertTrue(spec["description"].startswith("Lists files in a folder."))
        self.assertEqual(properties["path"], {"type": "string",
                                              "description": "The folder to look in."})
        self.assertEqual(properties["count"]["type"], "integer")
        self.assertIn("(default 3)", properties["count"]["description"])
        self.assertEqual(properties["recursive"]["type"], "boolean")
        self.assertEqual(properties["names"], {"type": "array", "items": {"type": "string"}})
        self.assertEqual(spec["parameters"]["required"], ["path"])

    def test_each_provider_gets_its_own_wrapping(self):
        spec = schema.spec_for(_sample_tool)
        self.assertEqual(schema.openai_tool(spec)["function"]["parameters"], spec["parameters"])
        self.assertEqual(schema.anthropic_tool(spec)["input_schema"], spec["parameters"])
        declaration = schema.gemini_declaration(spec)
        self.assertEqual(set(declaration["parameters"]["properties"]),
                         {"path", "count", "recursive", "names"})

    def test_gemini_gets_only_the_schema_subset_it_accepts(self):
        def no_arguments():
            """Takes nothing."""
        self.assertNotIn("parameters", schema.gemini_declaration(schema.spec_for(no_arguments)))
        cleaned = schema._gemini_schema({"type": "object", "additionalProperties": False,
                                         "required": [], "properties": {
                                             "x": {"type": "string", "default": "a"}}})
        self.assertEqual(cleaned, {"type": "object", "properties": {"x": {"type": "string"}}})


class HistoryTests(unittest.TestCase):
    def test_earlier_tool_traffic_becomes_notes_and_this_turn_is_untouched(self):
        flattened = flatten_tool_history(HISTORY)
        self.assertEqual([m["role"] for m in flattened], ["user", "assistant", "user"])
        note = flattened[1]["content"]
        self.assertIn("[used: list_files(path='Desktop')]", note)
        self.assertIn("[list_files returned: a.txt, b.txt]", note)
        self.assertTrue(note.endswith("Two files: a.txt and b.txt."))
        self.assertIs(flattened[-1], HISTORY[-1])


class OpenAICompatibleTests(unittest.TestCase):
    def setUp(self):
        self.provider = OpenAICompatibleProvider("openai")
        self.keys = mock.patch("keystore.get", lambda name: "sk-test" if name == "openai" else None)
        self.keys.start()

    def tearDown(self):
        self.keys.stop()

    def answer(self, message, finish="stop"):
        return FakeResponse({"model": "gpt-5-mini", "choices": [
            {"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7}})

    def test_history_is_converted_to_chat_completions(self):
        messages = HISTORY[:3] + [{"role": "user", "content": "look", "images": ["QUJD"]}]
        out = self.provider._messages("be brief", messages)
        self.assertEqual(out[0], {"role": "system", "content": "be brief"})
        call = out[2]["tool_calls"][0]
        self.assertEqual(call["id"], "call_1")
        self.assertEqual(call["function"]["arguments"], '{"path": "Desktop"}')
        self.assertEqual(out[3], {"role": "tool", "tool_call_id": "call_1",
                                  "content": "a.txt, b.txt"})
        self.assertEqual(out[4]["content"][1]["image_url"]["url"], "data:image/jpeg;base64,QUJD")

    def test_tool_calls_come_back_neutral(self):
        recorder = _Recorder(self.answer({"content": None, "tool_calls": [
            {"id": "call_9", "type": "function",
             "function": {"name": "list_files", "arguments": '{"path": "Downloads"}'}}]},
            finish="tool_calls"))
        with mock.patch("brains.openai_provider.requests.post", recorder):
            result = self.provider.chat("gpt-5-mini", "sys", HISTORY,
                                        tools=[schema.spec_for(_sample_tool)])
        self.assertEqual(result.tool_calls, [{"id": "call_9", "name": "list_files",
                                              "arguments": {"path": "Downloads"}}])
        self.assertEqual(result.stop, "tool")
        self.assertEqual(result.usage["input"], 11)
        sent = recorder.calls[0]
        self.assertEqual(sent["headers"]["Authorization"], "Bearer sk-test")
        self.assertEqual(sent["json"]["tool_choice"], "auto")

    def test_a_rejected_parameter_is_dropped_resent_and_remembered(self):
        refusal = FakeResponse({"error": {"message": "Unsupported parameter: 'temperature'"}}, 400)
        recorder = _Recorder(refusal, self.answer({"content": "hi"}), self.answer({"content": "again"}))
        with mock.patch("brains.openai_provider.requests.post", recorder):
            self.assertEqual(self.provider.chat("gpt-4.1", None, [{"role": "user", "content": "x"}],
                                                options={"temperature": 0.2}).text, "hi")
            self.provider.chat("gpt-4.1", None, [{"role": "user", "content": "x"}],
                               options={"temperature": 0.2})
        self.assertIn("temperature", recorder.calls[0]["json"])
        self.assertNotIn("temperature", recorder.calls[1]["json"])
        self.assertNotIn("temperature", recorder.calls[2]["json"])   # remembered

    def test_reasoning_models_get_their_own_parameters(self):
        recorder = _Recorder(self.answer({"content": "ok"}))
        with mock.patch("brains.openai_provider.requests.post", recorder):
            self.provider.chat("gpt-5", None, [{"role": "user", "content": "x"}],
                               options={"temperature": 0.1, "max_tokens": 500, "effort": "xhigh"})
        body = recorder.calls[0]["json"]
        self.assertNotIn("temperature", body)
        self.assertEqual(body["max_completion_tokens"], 500)
        self.assertEqual(body["reasoning_effort"], "high")

    def test_errors_say_what_to_do_and_whether_to_try_another_model(self):
        cases = [(401, "auth", False), (404, "model", False), (429, "quota", True),
                 (503, "server", True)]
        for status, kind, retryable in cases:
            recorder = _Recorder(FakeResponse({"error": {"message": "nope"}}, status))
            with mock.patch("brains.openai_provider.requests.post", recorder):
                with self.assertRaises(ProviderError) as caught:
                    self.provider.chat("gpt-5-mini", None, [{"role": "user", "content": "x"}])
            self.assertEqual((caught.exception.kind, caught.exception.retryable),
                             (kind, retryable), status)

    def test_a_cloud_provider_without_a_key_is_not_available(self):
        groq = OpenAICompatibleProvider("groq")
        available, why = groq.available()
        self.assertFalse(available)
        self.assertIn("Groq", why)


class _Block(types.SimpleNamespace):
    pass


class _FakeClaude:
    """Enough of anthropic.Anthropic to see exactly what a request would have sent."""

    def __init__(self, response):
        self.response = response
        self.sent = []
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self._beta))
        self.messages = types.SimpleNamespace(create=self._plain)

    def with_options(self, **_):
        return self

    def _beta(self, **params):
        self.sent.append(("beta", params))
        return self.response

    def _plain(self, **params):
        self.sent.append(("plain", params))
        return self.response


def _claude_reply(content, stop_reason="end_turn", model="claude-opus-5-5", **extra):
    usage = types.SimpleNamespace(input_tokens=20, output_tokens=5,
                                  iterations=extra.pop("iterations", None))
    return types.SimpleNamespace(content=content, stop_reason=stop_reason, model=model,
                                 usage=usage, **extra)


class AnthropicTests(unittest.TestCase):
    def setUp(self):
        self.provider = AnthropicProvider()

    def test_earlier_turns_are_text_and_this_turn_replays_exactly(self):
        thinking = {"type": "thinking", "thinking": "...", "signature": "sig"}
        tool_use = {"type": "tool_use", "id": "toolu_1", "name": "open_file",
                    "input": {"path": "a.txt"}}
        messages = HISTORY + [
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "toolu_1", "name": "open_file", "arguments": {"path": "a.txt"}}],
             "_raw": {"provider": "anthropic", "data": [thinking, tool_use]}},
            {"role": "tool", "tool_call_id": "toolu_1", "name": "open_file", "content": "opened"},
        ]
        out = self.provider._messages(messages)
        self.assertEqual([m["role"] for m in out], ["user", "assistant", "user", "assistant", "user"])
        self.assertNotIn("tool_use", str(out[1]))              # settled history is plain text
        self.assertEqual(out[3]["content"], [thinking, tool_use])   # replayed block for block
        self.assertEqual(out[4]["content"], [{"type": "tool_result", "tool_use_id": "toolu_1",
                                              "content": "opened"}])

    def test_a_request_uses_effort_server_fallbacks_and_no_temperature(self):
        client = _FakeClaude(_claude_reply([_Block(type="text", text="Hello.")]))
        self.provider.client = lambda: client
        result = self.provider.chat("claude-opus-5-5", "sys", [{"role": "user", "content": "hi"}],
                                    options={"effort": "low", "temperature": 0.3,
                                             "max_tokens": 4000})
        kind, params = client.sent[0]
        self.assertEqual(kind, "beta")
        self.assertEqual(params["fallbacks"], "default")
        self.assertEqual(params["betas"], ["server-side-fallback-2026-07-01"])
        self.assertEqual(params["output_config"], {"effort": "low"})
        self.assertNotIn("temperature", params)
        self.assertNotIn("tool_choice", params)
        self.assertEqual(result.text, "Hello.")

    def test_older_models_get_neither_fallbacks_nor_effort(self):
        client = _FakeClaude(_claude_reply([_Block(type="text", text="ok")],
                                           model="claude-sonnet-4-5"))
        self.provider.client = lambda: client
        self.provider.chat("claude-sonnet-4-5", None, [{"role": "user", "content": "hi"}],
                           options={"effort": "high"})
        kind, params = client.sent[0]
        self.assertEqual(kind, "plain")
        self.assertNotIn("fallbacks", params)
        self.assertNotIn("output_config", params)

    def test_a_decline_is_read_before_the_content(self):
        reply = _claude_reply([], stop_reason="refusal",
                              stop_details=types.SimpleNamespace(category="cyber"))
        result = self.provider._result(reply, "claude-opus-5-5", 0)
        self.assertEqual(result.stop, "refusal")
        self.assertIn("(cyber)", result.text)

    def test_tool_calls_and_fallback_notices(self):
        reply = _claude_reply([
            _Block(type="fallback", to=types.SimpleNamespace(model="claude-opus-5")),
            _Block(type="tool_use", id="toolu_2", name="list_files", input={"path": "C:/"}),
        ], stop_reason="tool_use")
        result = self.provider._result(reply, "claude-opus-5-5", 0)
        self.assertEqual(result.tool_calls, [{"id": "toolu_2", "name": "list_files",
                                              "arguments": {"path": "C:/"}}])
        self.assertEqual(result.stop, "tool")
        self.assertIn("claude-opus-5", result.notice)

        served = _claude_reply([_Block(type="text", text="ok")], iterations=[
            types.SimpleNamespace(type="fallback_message", model="claude-sonnet-5-5")])
        self.assertIn("claude-sonnet-5-5", self.provider._result(served, "claude-opus-5-5", 0).notice)


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.provider = GeminiProvider()
        self.keys = mock.patch("keystore.get", lambda name: "AQ.test" if name == "gemini" else None)
        self.keys.start()

    def tearDown(self):
        self.keys.stop()

    def test_contents_sign_only_the_calls_this_program_built(self):
        own_parts = [{"functionCall": {"name": "open_file", "args": {"path": "a.txt"}},
                      "thoughtSignature": "real-signature"}]
        messages = HISTORY + [
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "x", "name": "open_file", "arguments": {"path": "a.txt"}}],
             "_raw": {"provider": "gemini", "data": own_parts}},
            {"role": "tool", "name": "open_file", "content": "opened"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "y", "name": "close_app", "arguments": {}}]},   # from another brain
        ]
        contents = self.provider._contents(messages)
        self.assertEqual([c["role"] for c in contents], ["user", "model", "user", "model", "user", "model"])
        self.assertEqual(contents[3]["parts"], own_parts)
        self.assertEqual(contents[4]["parts"][0]["functionResponse"],
                         {"name": "open_file", "response": {"result": "opened"}})
        self.assertEqual(contents[5]["parts"][0]["thoughtSignature"], _UNSIGNED)

    def test_the_key_travels_in_a_header_not_the_url(self):
        recorder = _Recorder(FakeResponse({"candidates": [{"content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": "Hi."}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2,
                              "thoughtsTokenCount": 4}}))
        with mock.patch("brains.gemini_provider.requests.post", recorder):
            result = self.provider.chat("gemini-flash-latest", "sys",
                                        [{"role": "user", "content": "hi"}],
                                        options={"temperature": 0.1})
        self.assertEqual(result.text, "Hi.")
        self.assertEqual(result.usage["output"], 6)
        sent = recorder.calls[0]
        self.assertEqual(sent["headers"]["x-goog-api-key"], "AQ.test")
        self.assertNotIn("AQ.test", sent["url"])
        self.assertNotIn("generationConfig", sent["json"])   # no temperature for -latest

    def test_a_blocked_prompt_is_a_refusal(self):
        result = self.provider._result({"promptFeedback": {"blockReason": "SAFETY"}}, "m", 0)
        self.assertEqual(result.stop, "refusal")


class OllamaTests(unittest.TestCase):
    def setUp(self):
        self.provider = OllamaProvider()

    def test_thinking_is_hidden_and_string_arguments_are_parsed(self):
        recorder = _Recorder(FakeResponse({"message": {
            "content": "<think>let me see</think>Opening it.",
            "tool_calls": [{"function": {"name": "open_file", "arguments": '{"path": "a.txt"}'}}]},
            "prompt_eval_count": 50, "eval_count": 9}))
        with mock.patch("brains.ollama_provider.requests.post", recorder):
            result = self.provider.chat("qwen3.5:4b", "sys", HISTORY,
                                        options={"think": False, "num_ctx": 4096})
        self.assertEqual(result.text, "Opening it.")
        self.assertEqual(result.tool_calls[0]["arguments"], {"path": "a.txt"})
        body = recorder.calls[0]["json"]
        self.assertFalse(body["think"])
        self.assertEqual(body["options"]["num_ctx"], 4096)
        self.assertEqual(body["messages"][3], {"role": "tool", "content": "a.txt, b.txt",
                                               "tool_name": "list_files"})

    def test_a_build_without_thinking_is_retried_without_it(self):
        recorder = _Recorder(FakeResponse({"error": "think value not supported"}, 400),
                             FakeResponse({"message": {"content": "ok"}}))
        with mock.patch("brains.ollama_provider.requests.post", recorder):
            self.assertEqual(self.provider.chat("old-model", None, [{"role": "user", "content": "x"}],
                                                options={"think": True}).text, "ok")
        self.assertNotIn("think", recorder.calls[1]["json"])

    def test_a_model_without_tools_cannot_be_the_brain(self):
        recorder = _Recorder(FakeResponse({"error": "registry.ollama.ai/library/gemma:2b "
                                                    "does not support tools"}, 400))
        with mock.patch("brains.ollama_provider.requests.post", recorder):
            with self.assertRaises(ProviderError) as caught:
                self.provider.chat("gemma:2b", None, [{"role": "user", "content": "x"}],
                                   tools=[schema.spec_for(_sample_tool)])
        self.assertEqual(caught.exception.kind, "model")


class _ScriptedProvider(Provider):
    """A provider whose models fail or answer as each test tells them to."""

    id = "scripted"
    label = "Scripted"

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.asked = []

    def chat(self, model, system, messages, tools=None, options=None):
        self.asked.append((model, dict(options or {})))
        outcome = self.behaviour.get(model)
        if isinstance(outcome, ProviderError):
            raise outcome
        return ChatResult(text=outcome or "fine", model=model, provider=self.id,
                          usage={"input": 1, "output": 1})


class QuotaTests(unittest.TestCase):
    """A per-minute limit rests a model for as long as Google says; a daily one for long."""

    def setUp(self):
        brains._resting.clear()
        brains._strikes.clear()

    def tearDown(self):
        brains._resting.clear()
        brains._strikes.clear()

    @staticmethod
    def response(quota_id, delay):
        body = {"error": {"code": 429, "message": "You exceeded your current quota.", "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
             "violations": [{"quotaId": quota_id}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay}]}}
        return types.SimpleNamespace(ok=False, status_code=429, json=lambda: body, text="")

    def failure(self, response):
        with mock.patch("brains.gemini_provider.requests.post", return_value=response), \
                mock.patch.object(GeminiProvider, "_headers", return_value={}):
            with self.assertRaises(ProviderError) as raised:
                GeminiProvider().request("gemini-flash-lite-latest", {})
        return raised.exception

    def test_a_per_minute_limit_is_waited_out_not_sat_out(self):
        error = self.failure(self.response("GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                                           "23s"))
        self.assertEqual((error.kind, error.retry_after), ("quota", 23.0))
        self.assertIn("per-minute", error.message)
        brains._rest("gemini", "lite", error)
        left = brains._resting[("gemini", "lite")] - time.time()
        self.assertTrue(20 < left <= 25, left)

    def test_the_daily_quota_rests_the_model_for_long(self):
        error = self.failure(self.response("GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                           "3000s"))
        self.assertIn("today", error.message)
        brains._rest("gemini", "lite", error)
        self.assertGreater(brains._resting[("gemini", "lite")] - time.time(), 590)


class RoleTests(unittest.TestCase):
    def setUp(self):
        brains._resting.clear()           # a model one test failed is not resting in the next
        brains._strikes.clear()
        self.provider = _ScriptedProvider({})
        brains.register_provider(self.provider)

    def tearDown(self):
        brains.unregister_provider("scripted")

    def test_same_references_follow_through_and_keep_their_own_effort(self):
        with helpers.temp_prefs({"roles.brain": {"provider": "scripted", "model": "small",
                                                 "effort": "low"},
                                 "roles.planner": {"provider": "same:brain", "effort": "high"},
                                 "roles.auditor": {"provider": "same:planner"}}):
            planner = brains.resolve("planner")
            auditor = brains.resolve("auditor")
        self.assertEqual((planner["provider"], planner["model"], planner["effort"]),
                         ("scripted", "small", "high"))
        self.assertEqual(auditor["effort"], "high")
        self.assertEqual(auditor["inherited_from"], "planner")

    def test_roles_that_point_at_each_other_are_reported(self):
        with helpers.temp_prefs({"roles.planner": {"provider": "same:auditor"},
                                 "roles.auditor": {"provider": "same:planner"}}):
            with self.assertRaises(ProviderError) as caught:
                brains.resolve("planner")
        self.assertEqual(caught.exception.kind, "not_configured")

    def test_switching_the_brain_takes_effect_on_the_next_call(self):
        with helpers.temp_prefs({"roles.brain": {"provider": "scripted", "model": "one"}}):
            self.assertEqual(brains.complete("brain", "hi").model, "one")
            brains.set_role("brain", "scripted", model="two")
            self.assertEqual(brains.complete("brain", "hi").model, "two")
            brains.set_role("planner", "same:brain")
            self.assertEqual(brains.complete("planner", "plan").model, "two")

    def test_a_busy_model_falls_through_to_the_next_in_the_chain(self):
        self.provider.behaviour = {
            "first": ProviderError("first is out of quota", kind="quota", retryable=True),
            "second": "answered"}
        with helpers.temp_prefs({"roles.builder": {"provider": "scripted", "model": "first",
                                                   "fallbacks": ["second"]}}):
            result = brains.complete("builder", "write a skill")
        self.assertEqual(result.text, "answered")
        self.assertIn("first is out of quota", result.notice)
        self.assertEqual([model for model, _ in self.provider.asked], ["first", "second"])
        self.assertEqual(self.provider.asked[0][1]["max_tokens"], 32000)   # the role's options

    def test_a_problem_another_model_cannot_fix_is_not_retried(self):
        self.provider.behaviour = {"first": ProviderError("bad key", kind="auth"),
                                   "second": "answered"}
        with helpers.temp_prefs({"roles.builder": {"provider": "scripted", "model": "first",
                                                   "fallbacks": ["second"]}}):
            with self.assertRaises(ProviderError):
                brains.complete("builder", "write a skill")
            self.assertTrue(brains.complete_text("builder", "x").startswith("(bad key"))
        self.assertEqual([model for model, _ in self.provider.asked], ["first", "first"])

    def test_plugins_can_only_add_real_providers(self):
        with self.assertRaises(TypeError):
            brains.register_provider(object())


if __name__ == "__main__":
    unittest.main()
