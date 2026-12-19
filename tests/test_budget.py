"""
What one request may spend: every model call it makes is counted
(brains/meter.py), and past a limit the request stops and says so instead of
running on. Also the two things that made requests slow and costly without
anyone choosing it: tasks started inside tasks, and a warm-up that loaded the
local model at a different context size from the one chat then asked for.
"""
import json
import os
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import StubBrain, call, FakeResponse

registry = helpers.install_fake_registry()

import agent  # noqa: E402
import brains  # noqa: E402
import controls  # noqa: E402
import tasks  # noqa: E402
from brains import meter  # noqa: E402
from brains.ollama_provider import OllamaProvider  # noqa: E402
from pluginapi import Outcome  # noqa: E402


def open_app(name: str):
    """Opens an app by name."""
    return Outcome(f"Could not find {name}.", ok=False)


class MeterTests(unittest.TestCase):
    def test_every_call_is_counted_by_role(self):
        with StubBrain(brain=lambda *a: "hi", planner=lambda *a: "{}"):
            gauge, token = meter.start()
            try:
                brains.complete("brain", "a")
                brains.complete("planner", "b")
                brains.complete("planner", "c")
            finally:
                meter.finish(token)
        summary = gauge.summary()
        self.assertEqual(summary["calls"], 3)
        self.assertEqual(summary["by_role"]["planner"]["calls"], 2)
        self.assertEqual((summary["input"], summary["output"]), (30, 15))
        self.assertIsNone(meter.current())

    def test_a_call_past_the_limit_is_refused_before_it_is_made(self):
        with StubBrain(brain=lambda *a: "hi") as stub:
            gauge, token = meter.start(max_calls=2)
            try:
                brains.complete("brain", "a")
                brains.complete("brain", "b")
                with self.assertRaises(brains.ProviderError) as caught:
                    brains.complete("brain", "c")
            finally:
                meter.finish(token)
        self.assertEqual(caught.exception.kind, "budget")
        self.assertEqual(len(stub.asked), 2)                 # the third never reached a model
        self.assertIn("2 times", gauge.stopped)

    def test_tokens_and_time_are_limits_too(self):
        with StubBrain(brain=lambda *a: "hi"):
            gauge, token = meter.start(max_tokens=20)
            try:
                brains.complete("brain", "a")                 # 15 tokens
                brains.complete("brain", "b")                 # 30: now over
                with self.assertRaises(brains.ProviderError):
                    brains.complete("brain", "c")
            finally:
                meter.finish(token)
            gauge, token = meter.start(max_seconds=5)
            gauge.began -= 6
            try:
                with self.assertRaises(brains.ProviderError):
                    brains.complete("brain", "d")
            finally:
                meter.finish(token)
        self.assertIn("seconds", gauge.stopped)

    def test_an_outer_meter_sees_the_calls_of_one_inside_it(self):
        with StubBrain(brain=lambda *a: "hi"):
            outer, outer_token = meter.start()
            inner, inner_token = meter.start(max_calls=5)
            brains.complete("brain", "a")
            meter.finish(inner_token)
            self.assertIs(meter.current(), outer)
            meter.finish(outer_token)
        self.assertEqual((len(inner.calls), len(outer.calls)), (1, 1))

    def test_a_cloud_setup_gets_tighter_limits_and_settings_override_them(self):
        with helpers.temp_prefs({}):
            local, cloud = meter.limits(False), meter.limits(True)
            self.assertLess(cloud["calls"], local["calls"])
            self.assertGreater(cloud["tokens"], 0)
        with helpers.temp_prefs({"budget.max_model_calls.cloud": 3}):
            self.assertEqual(meter.limits(True)["calls"], 3)


class TurnBudgetTests(unittest.TestCase):
    def setUp(self):
        registry.FUNCTIONS["open_app"] = open_app

    def test_a_brain_that_keeps_calling_is_stopped_and_says_why(self):
        """A brain that retries forever ends at the limit, with a reply that says so."""
        with mock.patch.object(controls, "SKILL_RESULT_IS_REPLY", False), \
                mock.patch.object(controls, "MAX_TOOL_HOPS", 50), \
                StubBrain(brain=lambda *a: call("open_app", name="paint")) as stub:
            # Inside the stub: it starts the settings afresh.
            import prefs
            prefs.set("budget.max_model_calls.local", 4, save_now=False)
            prefs.set("tasks.auto_recover", False, save_now=False)
            result = agent.run_turn("open paint for me please", [], "sys")
        self.assertEqual(len(stub.asked_of("brain")), 4)
        self.assertEqual(result.error, "budget")
        self.assertIn("I stopped", result.reply)
        self.assertEqual(result.meter["calls"], 4)

    def test_the_turn_log_says_where_the_model_calls_went(self):
        with StubBrain(brain=lambda *a: "Hello!"):
            agent.run_turn("hello", [], "sys")
        with open(agent.TURN_LOG, encoding="utf-8") as f:
            entry = json.loads(f.read().splitlines()[-1])
        self.assertEqual(entry["models"]["calls"], 1)
        self.assertEqual(entry["models"]["by_role"]["brain"]["input"], 10)
        self.assertEqual(entry["model_calls"][0]["role"], "brain")


class NestedTaskTests(unittest.TestCase):
    def test_a_task_inside_a_task_is_kept_short(self):
        token = tasks.TASK_DEPTH.set(1)
        try:
            engine = tasks.TaskEngine("open paint and draw a cat")
        finally:
            tasks.TASK_DEPTH.reset(token)
        self.assertLessEqual(engine.max_steps, controls.NESTED_TASK_STEPS)
        self.assertEqual(engine.max_replans, 0)
        self.assertEqual(engine.audit_level, "fast")

    def test_a_third_level_is_refused_without_a_model_call(self):
        token = tasks.TASK_DEPTH.set(2)
        try:
            with StubBrain() as stub:                         # any model call would fail
                outcome = tasks.run_task("open paint")
        finally:
            tasks.TASK_DEPTH.reset(token)
        self.assertFalse(outcome.ok)
        self.assertEqual(stub.asked, [])

    def test_running_an_engine_raises_the_depth_only_while_it_runs(self):
        seen = []
        engine = tasks.TaskEngine("open paint")
        engine._plan = lambda: (seen.append(tasks.TASK_DEPTH.get()), ([], ""))[1]
        engine.run()
        self.assertEqual(seen, [1])
        self.assertEqual(tasks.TASK_DEPTH.get(), 0)


class WarmUpTests(unittest.TestCase):
    def test_warming_loads_at_the_context_chat_will_ask_for(self):
        """Ollama reloads a model when the context changes: 13s on every message."""
        sent = []

        def post(url, json=None, timeout=None):
            sent.append(json)
            return FakeResponse({})

        with mock.patch("brains.ollama_provider.requests.post", post):
            OllamaProvider().warm("qwen3.5:4b")
        self.assertEqual(sent[0]["options"]["num_ctx"], controls.OLLAMA_NUM_CTX)
        self.assertEqual(brains._options("brain", {"provider": "ollama"}, {})["num_ctx"],
                         controls.OLLAMA_NUM_CTX)


class GeminiThinkingTests(unittest.TestCase):
    def test_only_high_effort_leaves_thinking_at_its_default(self):
        from brains.gemini_provider import _thinking_config
        self.assertEqual(_thinking_config("gemini-3.8-flash", "medium"), {"thinkingLevel": "low"})
        self.assertEqual(_thinking_config("gemini-3.8-flash", "low"), {"thinkingLevel": "low"})
        self.assertIsNone(_thinking_config("gemini-3.8-flash", "high"))
        self.assertEqual(_thinking_config("gemini-2.5-flash", "low"), {"thinkingBudget": 0})
        self.assertEqual(_thinking_config("gemini-2.5-pro", "low"), {"thinkingBudget": 128})


class CloudPromptTests(unittest.TestCase):
    def test_a_cloud_brain_is_not_sent_more_skills_than_a_local_one(self):
        with mock.patch.object(agent, "_cloud_brain", lambda: True):
            self.assertEqual(agent._tool_budget(), controls.TOOL_TOKEN_BUDGET)
        with mock.patch.object(tasks, "_cloud_planner", lambda: True):
            self.assertEqual(tasks._planning_budget(), controls.TOOL_TOKEN_BUDGET)


class CloudFallbackTests(unittest.TestCase):
    """A cloud model that is busy, slow or out of quota is not where a request ends."""

    def setUp(self):
        brains._resting.clear()
        brains._strikes.clear()
        self.asked = []
        test = self

        class Cloud(brains.Provider):
            id, label, kind = "fakecloud", "Fake cloud", "cloud"

            def __init__(self):
                self.down = set()

            def backup_models(self, model):
                return [] if model == "lite" else ["lite"]

            def suggested_models(self):
                return ["big", "lite"]

            def chat(self, model, system, messages, tools=None, options=None):
                test.asked.append((self.id, model, (options or {}).get("timeout")))
                if model in self.down:
                    raise brains.ProviderError(f"{model} is busy", kind="server", retryable=True)
                return brains.ChatResult(text=f"from {model}", model=model, provider=self.id)

        class Local(brains.Provider):
            id, label, kind = "ollama", "Local", "local"
            off = False

            def available(self):
                return (False, "Local is not running.") if self.off else (True, "")

            def chat(self, model, system, messages, tools=None, options=None):
                test.asked.append((self.id, model, (options or {}).get("timeout")))
                return brains.ChatResult(text="from local", model=model, provider=self.id)

        self.cloud, self.local = Cloud(), Local()
        brains.register_provider(self.cloud)
        brains.register_provider(self.local)
        self.prefs = helpers.temp_prefs({"roles.brain": {"provider": "fakecloud", "model": "big"},
                                         "roles.planner": {"provider": "ollama", "model": "small"}})
        self.prefs.__enter__()
        self.local_on = mock.patch.object(controls, "CLOUD_FALLS_BACK_TO_LOCAL", True)
        self.local_on.start()

    def tearDown(self):
        self.local_on.stop()
        self.prefs.__exit__(None, None, None)
        brains.unregister_provider("fakecloud")
        brains.unregister_provider("ollama")             # the built-in one is back
        brains._resting.clear()
        brains._strikes.clear()

    def test_a_busy_model_hands_over_to_its_lighter_one_and_says_so(self):
        self.cloud.down = {"big"}
        result = brains.complete("brain", "hi")
        self.assertEqual(result.text, "from lite")
        self.assertIn("big is busy", result.notice)
        self.assertEqual(self.asked[0][2], controls.CLOUD_TIMEOUT_SECONDS)   # not 120 s

    def test_when_every_cloud_model_fails_the_local_one_answers(self):
        self.cloud.down = {"big", "lite"}
        result = brains.complete("brain", "hi")
        self.assertEqual(result.text, "from local")
        self.assertIn("on this PC", result.notice)
        self.assertEqual(self.asked[-1][:2], ("ollama", "small"))

    def test_a_backup_from_another_provider_is_asked_of_that_provider(self):
        """The builder moved from Gemini to Ollama and kept a Gemini model as its
        backup; Das then asked Ollama for the Gemini model."""
        with helpers.temp_prefs({"roles.builder": {"provider": "ollama", "model": "small",
                                                   "fallbacks": ["big", "fakecloud:lite"]}}):
            chain = brains._chain("builder", brains.resolve("builder"), self.local)
        self.assertEqual([(p.id, m) for p, m in chain][:3],
                         [("ollama", "small"), ("fakecloud", "big"), ("fakecloud", "lite")])

    def test_a_provider_that_is_down_hands_over_to_its_backups(self):
        self.local.off = True
        with helpers.temp_prefs({"roles.builder": {"provider": "ollama", "model": "small",
                                                   "fallbacks": ["big"]}}):
            result = brains.complete("builder", "hi")
        self.assertEqual(result.text, "from big")
        self.assertIn("not running", result.notice)
        self.assertNotIn("ollama", [p for p, _m, _t in self.asked])

    def test_with_nothing_reachable_it_says_why(self):
        self.local.off = True
        with helpers.temp_prefs({"roles.builder": {"provider": "ollama", "model": "small",
                                                   "fallbacks": []}}):
            with self.assertRaises(brains.ProviderError) as caught:
                brains.complete("builder", "hi")
        self.assertIn("not running", caught.exception.message)

    def test_a_model_that_just_failed_is_not_waited_on_again(self):
        self.cloud.down = {"big"}
        brains.complete("brain", "first")
        self.asked.clear()
        brains.complete("brain", "second")
        self.assertEqual([m for _, m, _ in self.asked], ["lite"])

    def test_a_model_that_keeps_failing_rests_longer_each_time(self):
        error = brains.ProviderError("busy", kind="server", retryable=True)
        brains._rest("fakecloud", "big", error)
        first = brains._resting[("fakecloud", "big")]
        brains._rest("fakecloud", "big", error)
        self.assertGreater(brains._resting[("fakecloud", "big")] - first,
                           controls.FAILED_MODEL_REST_SECONDS * 0.9)
        brains._recovered("fakecloud", "big")
        self.assertNotIn(("fakecloud", "big"), brains._strikes)

    def test_fallbacks_named_in_the_settings_come_before_the_providers_own(self):
        import prefs
        prefs.set("roles.brain.fallbacks", ["chosen"], save_now=False)
        self.cloud.down = {"big"}
        self.assertEqual(brains.complete("brain", "hi").text, "from chosen")


if __name__ == "__main__":
    unittest.main()
