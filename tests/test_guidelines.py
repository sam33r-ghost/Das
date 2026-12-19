"""
The guidelines: reading the files, choosing them for a request, showing a model
only the routes this PC has, and what a failed skill is told to do next.

Run against small guideline files written into a scratch folder and a
stand-in registry, so what is checked is the mechanism, not today's wording.
The shipped files are checked separately, at the end: every skill they name as
a call must be one they declare.
"""
import os
import re
import unittest

from tests import helpers

registry = helpers.install_fake_registry()

import guidelines  # noqa: E402
from pluginapi import Outcome  # noqa: E402

MUSIC = """---
id: music
title: Music
when: play, song, put on
tools: play_music, browser_search_youtube, now_playing, media_play_pause, music_status
---

## Do it like this
1. A song: play_music(query='loser').
2. Pause: media_play_pause().

## If it fails
1. Not installed: play_music(query=..., service='youtube').
2. Still nothing: browser_search_youtube(query=...).
3. Unsure why: music_status().

## Stop when
- media_play_pause() finds nothing playing: say so.

## Done means
- now_playing() shows the song.

## Never
- Never say it plays unless now_playing() said so.
"""

APPS = """---
id: apps
title: Apps
when: open, launch, app
tools: open_app, browser_go_to
avoid: click_at, open_app
---

## Do it like this
1. open_app(name='Notepad').

## If it fails
1. A website: browser_go_to(url='youtube').
"""

CORE = """---
id: core
title: How you work
---

## Decide
1. One action: call it.
2. Several: run_task(goal=...).
"""


def _skill(name):
    def skill(**_kwargs):
        return Outcome("ok", ok=True)
    skill.__name__ = name
    skill.__doc__ = f"{name}."
    return skill


class GuidelineTestCase(unittest.TestCase):
    """A scratch guidelines folder, a user folder, and a registry with chosen skills."""

    files = {"music.md": MUSIC, "apps.md": APPS, "core.md": CORE}
    installed = ("play_music", "browser_search_youtube", "now_playing", "media_play_pause",
                 "open_app", "browser_go_to", "run_task")

    def setUp(self):
        self.core_dir = helpers.scratch(f"guidelines-{self.id()}")
        self.user_dir = helpers.scratch(f"guidelines-user-{self.id()}")
        for folder in (self.core_dir, self.user_dir):
            for name in os.listdir(folder):
                os.remove(os.path.join(folder, name))
        for name, text in self.files.items():
            self.write(self.core_dir, name, text)
        self.saved = (guidelines.CORE_DIR, guidelines.USER_DIR)
        guidelines.CORE_DIR, guidelines.USER_DIR = self.core_dir, self.user_dir
        guidelines._cache.update(key=None, items=[])
        registry.FUNCTIONS.clear()
        for name in self.installed:
            registry.FUNCTIONS[name] = _skill(name)

    def tearDown(self):
        guidelines.CORE_DIR, guidelines.USER_DIR = self.saved
        guidelines._cache.update(key=None, items=[])
        registry.FUNCTIONS.clear()

    @staticmethod
    def write(folder, name, text):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
            handle.write(text)


class ReadingTests(GuidelineTestCase):
    def test_a_file_becomes_sections(self):
        music = guidelines.get("music")
        self.assertEqual(music.title, "Music")
        self.assertEqual(music.when, ["play", "song", "put on"])
        self.assertEqual(music.tools[0], "play_music")
        self.assertEqual(set(music.sections), {"steps", "fallbacks", "stop", "done", "never"})
        self.assertIn("play_music(query='loser')", music.sections["steps"][0])

    def test_a_file_without_a_header_is_skipped(self):
        self.write(self.core_dir, "loose.md", "## Do it like this\n1. something\n")
        self.assertIsNone(guidelines.get("loose"))

    def test_an_edit_applies_without_a_restart(self):
        self.assertIsNone(guidelines.get("extra"))
        self.write(self.core_dir, "extra.md", "---\nid: extra\nwhen: zebra\n---\n## Do it like "
                                              "this\n1. open_app(name='Zoo').\n")
        self.assertIsNotNone(guidelines.get("extra"))

    def test_yours_replace_the_shipped_one(self):
        self.write(self.user_dir, "mine.md", MUSIC.replace("title: Music", "title: My music"))
        self.assertEqual(guidelines.get("music").title, "My music")
        self.assertEqual(guidelines.get("music").source, "yours")


class OnlyWhatIsInstalledTests(GuidelineTestCase):
    def test_a_line_naming_a_missing_skill_is_dropped_and_the_rest_renumbered(self):
        shown = guidelines.render(guidelines.get("music"))
        self.assertNotIn("music_status", shown)          # not installed
        self.assertIn("1. Not installed", shown)
        self.assertIn("2. Still nothing", shown)
        self.assertNotIn("3.", shown.split("If that does not work")[1].split("Stop")[0])

    def test_a_skill_waiting_for_approval_counts_as_missing(self):
        real = registry.runnable
        registry.runnable = lambda name: name != "browser_search_youtube"
        try:
            shown = guidelines.render(guidelines.get("music"))
        finally:
            registry.runnable = real
        self.assertNotIn("browser_search_youtube", shown)

    def test_a_guideline_with_none_of_its_steps_installed_is_not_offered(self):
        registry.FUNCTIONS.pop("open_app")
        self.assertEqual([g.id for g in guidelines.select("open notepad")], [])


class ChoosingTests(GuidelineTestCase):
    def test_chosen_by_what_the_request_says(self):
        self.assertEqual([g.id for g in guidelines.select("play loser by tame impala")],
                         ["music"])
        self.assertEqual([g.id for g in guidelines.select("open notepad")], ["apps"])
        self.assertEqual(guidelines.select("what is the capital of france"), [])

    def test_a_phrase_matches_only_as_a_phrase(self):
        self.assertEqual([g.id for g in guidelines.select("put on the radio")], ["music"])
        self.assertEqual(guidelines.select("put the cup on the table"), [])

    def test_a_short_follow_up_keeps_the_last_job(self):
        self.assertEqual(guidelines.select("no, the other one"), [])
        self.assertEqual([g.id for g in guidelines.select("no, the other one",
                                                          used_tools=["play_music"])],
                         ["music"])
        self.assertEqual([g.id for g in guidelines.select("try that again", keep=["apps"])],
                         ["apps"])

    def test_the_skills_a_guideline_relies_on_are_offered_with_it(self):
        tools = guidelines.tools_for(guidelines.select("play loser"))
        self.assertEqual(tools[:2], ["play_music", "browser_search_youtube"])

    def test_the_brain_gets_the_core_and_the_job(self):
        text, shown = guidelines.for_brain("play loser")
        self.assertEqual([g.id for g in shown], ["music"])
        self.assertIn("HOW YOU WORK", text)
        self.assertIn("run_task(goal=...)", text)
        self.assertIn("## Music", text)
        self.assertNotIn("now_playing() shows the song", text)   # "Done means" is the auditor's

    def test_a_step_is_not_offered_what_its_guideline_avoids(self):
        apps = guidelines.select("open notepad")
        # open_app is the guideline's own skill, so listing it under avoid changes nothing.
        self.assertEqual(guidelines.avoided(apps), {"click_at"})
        self.assertEqual(guidelines.avoided([]), set())

    def test_the_auditor_gets_done_means(self):
        self.assertIn("now_playing() shows the song", guidelines.for_audit("play loser",
                                                                           "play_music"))

    def test_playbooks_step_aside_for_a_guideline_that_covers_them(self):
        app = type("App", (), {"folder": "", "_playbooks": [
            {"name": "old music", "triggers": ["play", "song", "track"],
             "guidance": "1. play_music(query=...), then now_playing()."},
            {"name": "notes", "triggers": ["jot"], "guidance": "1. add_note(text=...)."}]})()
        registry.FUNCTIONS["add_note"] = _skill("add_note")
        registry.PLUGINS = {"old": app}
        try:
            guidelines._cache.update(key=None, items=[])
            self.assertEqual([g.id for g in guidelines.select("play a song track")], ["music"])
            self.assertEqual([g.id for g in guidelines.select("jot this down")], ["old-notes"])
        finally:
            del registry.PLUGINS


class RecoveryTests(GuidelineTestCase):
    def test_a_failure_is_followed_by_the_next_routes(self):
        note = guidelines.recovery_note("play_music", Outcome("Spotify isn't installed",
                                                              ok=False), "play loser")
        self.assertIn("service='youtube'", note)
        self.assertIn("run_task", note)
        self.assertTrue(note.startswith(guidelines.NOTE_MARK))

    def test_a_refusal_gets_no_routes(self):
        self.assertEqual(guidelines.recovery_note(
            "play_music", "Refused: that would read keys.txt", "play"), "")
        self.assertFalse(guidelines.worth_escalating("open_app", "Refused: no", "open x"))

    def test_stop_when_is_the_answer(self):
        note = guidelines.recovery_note("media_play_pause", Outcome("Nothing is playing.",
                                                                    ok=False))
        self.assertIn("where to stop", note)
        self.assertNotIn("youtube", note)
        self.assertFalse(guidelines.worth_escalating("media_play_pause", "Nothing playing"))
        self.assertTrue(guidelines.worth_escalating("play_music", "Spotify isn't installed"))

    def test_the_note_is_for_one_turn_only(self):
        noted = "Spotify isn't installed." + guidelines.recovery_note(
            "play_music", "Spotify isn't installed.", "play loser")
        self.assertEqual(guidelines.strip_note(noted), "Spotify isn't installed.")


class ShippedGuidelinesTests(unittest.TestCase):
    """The real files in guidelines/: they parse, and they say what they use."""

    def test_every_shipped_file_parses_and_declares_its_skills(self):
        folder = os.path.join(helpers.PROJECT_DIR, "guidelines")
        names = [n for n in os.listdir(folder) if n.endswith(".md") and n != "README.md"]
        self.assertGreater(len(names), 10)
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                text = handle.read()
            found = guidelines.parse(text, path=name)
            self.assertIsNotNone(found, name)
            if found.id in guidelines.ALWAYS:
                continue
            self.assertTrue(found.when or found.sites, f"{name} has no 'when' words or 'sites'")
            self.assertIn("steps", found.sections, f"{name} has no 'Do it like this'")
            body = text.split("---", 2)[2]
            called = set(re.findall(r"\b([a-z][a-z0-9]*(?:_[a-z0-9]+)*)\(", body))
            # print() is Python inside a script, not a skill.
            undeclared = sorted(called - set(found.tools) - {"print"}
                                - set(guidelines.known_tools([])))
            self.assertEqual(undeclared, [], f"{name} calls skills it does not declare")


if __name__ == "__main__":
    unittest.main()
