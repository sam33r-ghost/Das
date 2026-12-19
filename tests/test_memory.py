"""What the assistant remembers about you: keeping, updating, forgetting, and using it."""
import os
import unittest

from tests import helpers
from tests.helpers import StubBrain, call

registry = helpers.install_fake_registry()

import agent  # noqa: E402
import fastpath  # noqa: E402
import memory  # noqa: E402
import prefs  # noqa: E402
import tasks  # noqa: E402


class _Fresh(unittest.TestCase):
    def setUp(self):
        self.saved = (memory.MEMORY_FILE, memory._facts)
        memory.MEMORY_FILE = os.path.join(helpers.scratch(f"memory-{self._testMethodName}"),
                                          "memory.json")
        memory._facts = None
        registry.FUNCTIONS.clear()
        self.addCleanup(self._restore)

    def _restore(self):
        memory.MEMORY_FILE, memory._facts = self.saved


class StoreTests(_Fresh):
    def test_facts_are_kept_tidy_and_survive_a_restart(self):
        fact, message = memory.add("remember that my sister's name is Priya")
        self.assertEqual(fact["text"], "My sister's name is Priya.")
        self.assertIn("I'll remember", message)
        memory._facts = None                      # as if the app had restarted
        self.assertEqual([f["text"] for f in memory.facts()], ["My sister's name is Priya."])

    def test_a_new_wording_replaces_the_old_one(self):
        memory.add("My sister's name is Priya")
        _fact, message = memory.add("my sister's name is Priya Sharma")
        self.assertIn("Updated", message)
        self.assertEqual([f["text"] for f in memory.facts()], ["My sister's name is Priya Sharma."])
        memory.add("My brother's name is Rahul")
        self.assertEqual(len(memory.facts()), 2)

    def test_forgetting(self):
        memory.add("My sister's name is Priya")
        memory.add("I prefer Brave over Chrome")
        self.assertEqual(memory.forget_matching("my sister"), ["My sister's name is Priya."])
        self.assertEqual(memory.forget_matching("the weather"), [])
        self.assertEqual(len(memory.facts()), 1)
        memory.clear()
        self.assertEqual(memory.facts(), [])

    def test_switched_off_means_kept_but_not_used_and_nothing_added(self):
        memory.add("My exam is on the 3rd")
        with helpers.temp_prefs({"memory.enabled": False}):
            self.assertIsNone(memory.add("I like tea")[0])
            self.assertEqual(memory.for_prompt("anything"), "")
        self.assertIn("My exam is on the 3rd.", memory.for_prompt("anything"))

    def test_only_what_fits_and_matters_goes_with_a_message(self):
        for n in range(60):
            memory.add(f"Fact number {n} about gardening tools and the shed {n * 7919}")
        memory.add("My dog is called Biscuit")
        chosen = memory.relevant("how is my dog", budget_chars=300)
        self.assertIn("My dog is called Biscuit.", [f["text"] for f in chosen])
        self.assertLessEqual(sum(len(f["text"]) + 3 for f in chosen), 300)

    def test_the_skills(self):
        self.assertTrue(memory.remember("Their favourite colour is green").ok)
        self.assertIn("favourite colour is green", memory.recall())
        self.assertIn("favourite colour", memory.recall("colour"))
        self.assertTrue(memory.forget("favourite colour").ok)
        self.assertFalse(memory.forget("favourite colour").ok)


class RoutingTests(_Fresh):
    def test_remember_and_forget_go_straight_to_the_skill(self):
        for name in ("remember", "forget", "recall"):
            registry.FUNCTIONS[name] = getattr(memory, name)
        found = fastpath.resolve("Remember that my sister's name is Priya")
        self.assertEqual((found.tool, found.args), ("remember", {"fact": "my sister's name is Priya"}))
        self.assertEqual(fastpath.resolve("forget about my old address").tool, "forget")
        self.assertEqual(fastpath.resolve("what do you remember about me").tool, "recall")
        # A reminder is not a fact, and "forget it" means never mind.
        self.assertIsNone(fastpath.resolve("remember to call mom at 5"))
        self.assertIsNone(fastpath.resolve("forget it"))

    def test_talking_about_yourself_is_offered_the_memory(self):
        for text in ("my sister's name is Priya", "I prefer dark mode", "call me Sam",
                     "do you remember my birthday"):
            self.assertFalse(tasks.looks_conversational(text), text)
        for text in ("I love you", "I like it", "hello"):
            self.assertTrue(tasks.looks_conversational(text), text)

    def test_what_it_remembers_goes_with_every_message(self):
        memory.add("My sister's name is Priya")
        seen = {}

        def brain(system, messages, tools, options):
            seen["system"] = system
            return "Priya, of course."

        with StubBrain(brain=brain):
            agent.run_turn("what's my sister called", [], "system prompt")
        self.assertIn("My sister's name is Priya.", seen["system"])
        self.assertIn("'I' and 'my' in them mean", seen["system"])

    def test_the_brain_can_keep_what_it_is_told(self):
        registry.FUNCTIONS["remember"] = memory.remember
        offered = []

        def brain(system, messages, tools, options):
            offered.append([t["name"] for t in tools or []])
            if messages[-1]["role"] == "tool":
                return "Got it."
            return call("remember", fact="Their sister is called Priya.")

        with StubBrain(brain=brain):
            agent.run_turn("my sister is called Priya", [], "sys")
        self.assertIn("remember", offered[0])
        self.assertEqual([f["text"] for f in memory.facts()], ["Their sister is called Priya."])


if __name__ == "__main__":
    unittest.main()
