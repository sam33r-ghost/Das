"""Keys, settings and approvals: where things are kept, and that they stay put."""
import os
import json
import tempfile
import unittest
from unittest import mock

from tests import helpers

helpers.install_fake_registry()

import controls  # noqa: E402
import keystore  # noqa: E402
import prefs  # noqa: E402
import trust  # noqa: E402


class KeystoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="das-keys-")
        self.saved = (keystore.KEYS_FILE, keystore._keyring)
        keystore.KEYS_FILE = os.path.join(self.folder, "keys.txt")
        keystore._keyring = lambda: None          # never touch the real Credential Manager
        # Keys in the environment win over the file, so a developer's own
        # OPENAI_API_KEY would otherwise decide these results.
        variables = [v for entry in keystore.KEYS.values() for v in entry["env"]]
        self.environment = mock.patch.dict(os.environ, {}, clear=False)
        self.environment.start()
        for variable in variables:
            os.environ.pop(variable, None)

    def tearDown(self):
        self.environment.stop()
        keystore.KEYS_FILE, keystore._keyring = self.saved

    def write(self, text):
        with open(keystore.KEYS_FILE, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_named_lines_are_found_by_any_alias(self):
        self.write("claude = sk-ant-123456789012345678901234\nOPENAI_API_KEY=sk-openai-1\n")
        self.assertEqual(keystore.get("anthropic"), "sk-ant-123456789012345678901234")
        self.assertEqual(keystore.get("openai"), "sk-openai-1")

    def test_a_bare_line_is_only_ever_the_gemini_key(self):
        self.write("AQ.bare-gemini-key-value-here\nspotify_client_secret = s3cr3t-value\n")
        self.assertEqual(keystore.get("gemini"), "AQ.bare-gemini-key-value-here")
        # The old loader tried every long string against Google. A named secret
        # for something else must never come back as another provider's key.
        self.assertIsNone(keystore.get("openai"))
        self.assertNotEqual(keystore.get("gemini"), "s3cr3t-value")

    def test_setting_a_key_replaces_rather_than_duplicates(self):
        self.write("AQ.old-bare-key-xxxxxxxxxxxxxxxx\nspotify_client_id = abc\n")
        self.assertEqual(keystore.set("gemini", "AQ.new-key-yyyyyyyyyyyyyyyyyyyy"), "keys.txt")
        with open(keystore.KEYS_FILE, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text.count("AQ."), 1)
        self.assertIn("spotify_client_id = abc", text)
        self.assertEqual(keystore.get("gemini"), "AQ.new-key-yyyyyyyyyyyyyyyyyyyy")
        keystore.delete("gemini")
        self.assertIsNone(keystore.get("gemini"))

    def test_utf16_files_from_powershell_are_read(self):
        with open(keystore.KEYS_FILE, "w", encoding="utf-16") as handle:
            handle.write("openai = sk-from-powershell\n")
        self.assertEqual(keystore.get("openai"), "sk-from-powershell")

    def test_masking_never_shows_enough_to_use(self):
        masked = keystore.mask("sk-ant-api03-abcdefghijklmnop")
        self.assertTrue(masked.startswith("sk-a") and masked.endswith("mnop"))
        self.assertNotIn("abcdefgh", masked)


class PrefsTests(unittest.TestCase):
    def test_defaults_come_from_controls(self):
        with helpers.temp_prefs():
            self.assertEqual(prefs.get("roles.brain.provider"),
                             getattr(controls, "BRAIN_PROVIDER", "ollama"))
            self.assertEqual(prefs.get("roles.planner.provider"), "same:brain")

    def test_changes_are_saved_and_layered_over_defaults(self):
        with helpers.temp_prefs():
            prefs.set("roles.brain", {"provider": "anthropic", "model": "claude-opus-5-5"})
            self.assertEqual(prefs.get("roles.brain.model"), "claude-opus-5-5")
            self.assertEqual(prefs.get("roles.builder.provider"),
                             getattr(controls, "BUILDER_PROVIDER", "gemini"))
            with open(prefs.SETTINGS_FILE, encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["roles"]["brain"]["provider"], "anthropic")
            self.assertNotIn("builder", saved["roles"])         # only what changed is written
            prefs.reset("roles.brain")
            self.assertEqual(prefs.get("roles.brain.provider"),
                             getattr(controls, "BRAIN_PROVIDER", "ollama"))

    def test_control_overrides_reach_the_controls_module(self):
        before = controls.MAX_TOOL_HOPS
        try:
            with helpers.temp_prefs():
                prefs.set_control("MAX_TOOL_HOPS", 7)
                self.assertEqual(controls.MAX_TOOL_HOPS, 7)
                controls.MAX_TOOL_HOPS = 99
                prefs.apply_controls()
                self.assertEqual(controls.MAX_TOOL_HOPS, 7)
                with self.assertRaises(KeyError):
                    prefs.set_control("NOT_A_REAL_SETTING", 1)
        finally:
            controls.MAX_TOOL_HOPS = before


class TrustTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="das-trust-")
        self.write("plugin.py", "def f():\n    return 1\n")
        self.write("manifest.json", "{}")

    def write(self, name, text):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_any_code_change_changes_the_fingerprint(self):
        before = trust.fingerprint_folder(self.folder)
        self.write("helpers/extra.py", "x = 1\n")
        self.assertNotEqual(before, trust.fingerprint_folder(self.folder))

    def test_a_step_skill_is_part_of_the_fingerprint(self):
        before = trust.fingerprint_folder(self.folder)
        self.write("skill.flow.json", '{"steps": []}')
        self.assertNotEqual(before, trust.fingerprint_folder(self.folder))

    def test_runtime_data_does_not_revoke_approval(self):
        before = trust.fingerprint_folder(self.folder)
        self.write("data.json", '{"setting": 1}')
        self.write("apps-cache.json", '[]')
        self.write("__pycache__/plugin.cpython-313.pyc", "binary")
        self.assertEqual(before, trust.fingerprint_folder(self.folder))

    def test_states(self):
        store = trust.Store(os.path.join(self.folder, "trust.json"))
        self.assertEqual(store.state("plugins", "p", "abc"), "new")
        store.approve("plugins", "p", "abc")
        self.assertEqual(store.state("plugins", "p", "abc"), "trusted")
        self.assertEqual(store.state("plugins", "p", "def"), "changed")
        store.set_disabled("tool_x", True)
        store.save()
        reloaded = trust.Store(os.path.join(self.folder, "trust.json"))
        self.assertEqual(reloaded.state("plugins", "p", "abc"), "trusted")
        self.assertTrue(reloaded.is_disabled("tool_x"))


if __name__ == "__main__":
    unittest.main()
