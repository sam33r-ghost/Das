"""
The navigator: one look, one action, until the goal is met -- against a pretend
page and a model whose answers each test writes. What is checked is the loop's
judgement: when it may stop without another call, when it must keep going, and
what it must never do without asking.
"""
import json
import unittest

from tests import helpers
from tests.helpers import StubBrain

registry = helpers.install_fake_registry()

import navigator  # noqa: E402


def element(ref, role, name, *state):
    return {"ref": ref, "role": role, "name": name, "state": list(state), "region": "",
            "inView": True}


class FakeSurface:
    """A page that changes as it is acted on, and remembers what was done to it."""

    def __init__(self, *elements, url="https://www.youtube.com/watch?v=1", outcomes=None):
        self.elements = list(elements)
        self.url = url
        self.actions = []
        self.outcomes = dict(outcomes or {})

    def surface(self):
        return {"snapshot": self.snapshot, "act": self.act,
                "render": lambda snap: "\n".join(f"{e['ref']} {e['role']} \"{e['name']}\""
                                                 for e in snap["elements"])}

    def snapshot(self, focus="", limit=60):
        return {"url": self.url, "title": "A page", "elements": self.elements, "total": len(self.elements)}

    def act(self, action):
        self.actions.append(dict(action))
        message = self.outcomes.get(action.get("ref"), "Clicked it -- nothing visibly changed.")
        return {"ok": True, "message": message}


def model(*answers):
    """A planner that gives these answers in turn, as JSON."""
    queue = list(answers)
    asked = []

    def planner(system, messages, tools, options):
        asked.append(messages[-1]["content"])
        return json.dumps(queue.pop(0)) if queue else "{}"
    planner.asked = asked
    return planner


LIKE = element("e3", "button", "like this video along with 1,234 other people", "not pressed")


class NavigatorTests(unittest.TestCase):
    def run_goal(self, goal, page, planner, allow=""):
        with StubBrain(planner=planner):
            return navigator.Navigator(goal, page.surface(), allow=allow).run()

    def test_the_action_that_visibly_finishes_the_job_ends_it_with_no_extra_call(self):
        page = FakeSurface(LIKE, outcomes={"e3": "Clicked button \"like...\" -- it is now pressed."})
        planner = model({"do": "click", "ref": "e3", "last": True, "say": "Liked the video."})
        outcome = self.run_goal("like this video", page, planner)
        self.assertTrue(outcome.ok)
        self.assertIn("Liked the video.", outcome)
        self.assertEqual(len(planner.asked), 1)
        self.assertEqual(page.actions, [{"do": "click", "ref": "e3", "last": True,
                                         "say": "Liked the video."}])

    def test_opening_the_video_is_not_liking_it(self):
        """'last' on a click that only navigated: the loop looks again instead of stopping."""
        page = FakeSurface(element("e5", "link", "Loser (Official Video)"), LIKE,
                           outcomes={"e5": "Clicked link -- now at \"Loser\".",
                                     "e3": "Clicked button -- it is now pressed."})
        planner = model({"do": "click", "ref": "e5", "last": True, "say": "Opened it."},
                        {"do": "click", "ref": "e3", "last": True, "say": "Liked it."})
        outcome = self.run_goal("like the video loser on youtube", page, planner)
        self.assertTrue(outcome.ok)
        self.assertIn("Liked it.", outcome)
        self.assertEqual([a["ref"] for a in page.actions], ["e5", "e3"])
        self.assertIn("not shown as met yet", planner.asked[1])

    def test_spending_money_waits_for_a_yes(self):
        order = element("e9", "button", "Place your order")
        page = FakeSurface(order, url="https://www.amazon.in/checkout")
        outcome = self.run_goal("buy the usb cable",
                                page, model({"do": "click", "ref": "e9"}))
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.data.get("ask"))
        self.assertIn("Place your order", outcome)
        self.assertEqual(page.actions, [])

        page = FakeSurface(order, url="https://www.amazon.in/checkout",
                           outcomes={"e9": "Clicked -- now at \"Thank you\"."})
        outcome = self.run_goal("buy the usb cable", page,
                                model({"do": "click", "ref": "e9", "last": True,
                                       "say": "Ordered."}), allow="Place your order")
        self.assertTrue(outcome.ok)
        self.assertEqual(len(page.actions), 1)

    def test_done_before_doing_anything_is_sent_back_once(self):
        """Asked to search and open something, the model once looked and said it was open."""
        page = FakeSurface(element("e2", "searchbox", "Search"))
        planner = model({"do": "done", "say": "It is open."},
                        {"do": "type", "ref": "e2", "text": "let down", "enter": True},
                        {"do": "done", "say": "Searched."})
        outcome = self.run_goal("search the site for let down", page, planner)
        self.assertTrue(outcome.ok)
        self.assertEqual(len(page.actions), 1)                  # it acted after being sent back
        self.assertIn("nothing has been done yet", planner.asked[1])

    def test_fail_right_after_a_step_that_worked_is_sent_back_once(self):
        """Asked to open the second result, the model opened it, then said there was no list."""
        page = FakeSurface(element("e5", "link", "Let Down (Live)"),
                           outcomes={"e5": "Clicked link -- now at \"Let Down (Live)\"."})
        planner = model({"do": "click", "ref": "e5"},
                        {"do": "fail", "say": "This is a video page, not a list of results."},
                        {"do": "done", "say": "Opened the second result."})
        outcome = self.run_goal("open the second result", page, planner)
        self.assertTrue(outcome.ok)
        self.assertIn("Opened the second result.", outcome)
        self.assertEqual(len(page.actions), 1)
        self.assertIn("the step above worked", planner.asked[2])

    def test_a_second_fail_is_taken_at_its_word(self):
        page = FakeSurface(element("e5", "link", "Some page"))
        planner = model({"do": "click", "ref": "e5"},
                        {"do": "fail", "say": "The site has no such option."},
                        {"do": "fail", "say": "The site has no such option."})
        outcome = self.run_goal("turn on dark mode on this site", page, planner)
        self.assertFalse(outcome.ok)
        self.assertIn("no such option", outcome)
        self.assertEqual(len(planner.asked), 3)

    def test_a_yes_covers_one_press(self):
        """Allowed to post, a model posted the comment and then posted it again."""
        page = FakeSurface(element("e4", "textbox", "Add a comment..."), element("e6", "button", "Comment"),
                           outcomes={"e6": "Clicked button \"Comment\" -- new text on the page: \"nice\"."})
        planner = model({"do": "click", "ref": "e6"}, {"do": "type", "ref": "e4", "text": "nice"},
                        {"do": "click", "ref": "e6"})
        outcome = self.run_goal("comment 'nice' on this video", page, planner, allow="comment")
        self.assertTrue(outcome.ok)
        self.assertEqual([a["ref"] for a in page.actions], ["e6"])

    def test_opening_a_comment_box_goes_ahead_but_posting_asks(self):
        """One comment, one question: the click that publishes, not the one that opens the box."""
        page = FakeSurface(element("e4", "textbox", "Add a comment..."), element("e6", "button", "Comment"))
        outcome = self.run_goal("comment 'great song' on this video", page,
                                model({"do": "click", "ref": "e4"},
                                      {"do": "type", "ref": "e4", "text": "great song"},
                                      {"do": "click", "ref": "e6"}))
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.data.get("ask"))
        self.assertIn("Comment", outcome)
        self.assertEqual([a["ref"] for a in page.actions], ["e4", "e4"])   # opened and typed, not posted

        # A box found by name rather than ref -- not loaded yet when the page was read.
        page = FakeSurface()
        self.run_goal("comment 'great song' on this video", page,
                      model({"do": "type", "target": "Add a comment", "text": "great song"},
                            {"do": "done", "say": "Typed it."}))
        self.assertEqual(page.actions[0].get("target"), "Add a comment")

    def test_nothing_is_liked_that_was_not_asked_for(self):
        """Asked to play a video, a small model once played it and liked it too."""
        page = FakeSurface(LIKE)
        planner = model({"do": "click", "ref": "e3"}, {"do": "done", "say": "It is playing."})
        self.run_goal("play the first video", page, planner)
        self.assertEqual(page.actions, [])                       # the like was never pressed
        self.assertIn("does not ask to like", planner.asked[1])

    def test_signing_in_is_left_to_the_user(self):
        """A 4B model once typed an invented 'user@example.com' into Google's sign-in."""
        page = FakeSurface(element("e2", "textbox", "Email or phone", "empty"),
                           url="https://accounts.google.com/signin")
        outcome = self.run_goal("like the video", page,
                                model({"do": "type", "ref": "e2", "text": "user@example.com",
                                       "enter": True}))
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.data.get("ask"))
        self.assertIn("sign in", outcome.lower())
        self.assertEqual(page.actions, [])
        page = FakeSurface(element("e9", "link", "Sign in"))
        outcome = self.run_goal("like the video", page, model({"do": "click", "ref": "e9"}))
        self.assertFalse(outcome.ok)
        self.assertEqual(page.actions, [])
        # Text the user gave is theirs to have typed.
        page = FakeSurface(element("e2", "textbox", "Email", "empty"),
                           outcomes={"e2": "Typed it."})
        outcome = self.run_goal("subscribe to the newsletter with sam@site.com", page,
                                model({"do": "type", "ref": "e2", "text": "sam@site.com",
                                       "last": True, "say": "Subscribed."}))
        self.assertEqual(len(page.actions), 1)

    def test_payment_details_are_never_typed(self):
        page = FakeSurface(element("e4", "textbox", "Card number", "empty"))
        outcome = self.run_goal("pay for it", page,
                                model({"do": "type", "ref": "e4", "text": "4111 1111"}))
        self.assertFalse(outcome.ok)
        self.assertEqual(page.actions, [])
        self.assertIn("never typed", outcome)

    def test_a_loop_that_gets_nowhere_is_stopped(self):
        page = FakeSurface(LIKE)
        same = {"do": "click", "ref": "e3"}
        outcome = self.run_goal("like this video", page, model(same, same, same, same))
        self.assertFalse(outcome.ok)
        self.assertEqual(len(page.actions), 2)
        self.assertIn("same thing", outcome)

    def test_done_and_ask_come_back_as_said(self):
        # Done with nothing done is believed when the page shows it: the like is pressed.
        liked = FakeSurface(element("e3", "button", "like this video along with 1,235 other people", "pressed"))
        outcome = self.run_goal("like this video", liked,
                                model({"do": "done", "say": "It was already liked."}))
        self.assertTrue(outcome.ok)
        self.assertEqual(str(outcome), "It was already liked.")
        # ...and not when it doesn't: sent back twice, then reported as not done.
        page = FakeSurface(LIKE)
        outcome = self.run_goal("like this video", page,
                                model(*[{"do": "done", "say": "It was already liked."}] * 3))
        self.assertFalse(outcome.ok)
        outcome = self.run_goal("like this video", page,
                                model({"do": "ask", "say": "Please sign in first."}))
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.data.get("ask"))

    def test_the_models_slips_are_forgiven(self):
        self.assertEqual(navigator._parse('```json\n{"action": "open", "url": "x"}\n```')["do"],
                         "go")
        self.assertEqual(navigator._parse('[{"do": "press", "key": "Enter"}]')["do"], "key")
        self.assertIsNone(navigator._parse("I would click the button"))
        page = FakeSurface(LIKE)
        outcome = self.run_goal("like this video", page,
                                model({"do": "dance"}, {"nonsense": 1}))
        self.assertFalse(outcome.ok)
        self.assertEqual(page.actions, [])

    def test_the_site_notes_reach_the_model(self):
        planner = model({"do": "done", "say": "ok"})
        page = FakeSurface(LIKE)
        self.run_goal("like this video", page, planner)
        self.assertIn("GOAL: like this video", planner.asked[0])
        self.assertIn("e3 button", planner.asked[0])


if __name__ == "__main__":
    unittest.main()
