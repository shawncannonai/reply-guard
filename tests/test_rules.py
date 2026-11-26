import unittest

from reply_guard import DEFAULTS
from reply_guard import rules

R = DEFAULTS["content"]
AT = "@"   # handles are built at runtime so this file never contains one literally


class LinkRule(unittest.TestCase):
    def test_link_refused(self):
        self.assertTrue(rules.check_links("see https://example.org/x for more", R))
        self.assertTrue(rules.check_links("try example.io today", R))
        self.assertTrue(rules.check_links("go to www.example.net", R))

    def test_no_link_passes(self):
        self.assertEqual(rules.check_links("plain words, no address. version 1.2 ok", R), [])

    def test_lane_allows_links(self):
        self.assertEqual(rules.check_links("https://example.org", {**R, "allow_links": True}), [])

    def test_allowlist_prefix(self):
        r = {**R, "link_allowlist": ["https://example.org/docs"]}
        self.assertEqual(rules.check_links("read https://example.org/docs/a.", r), [])
        self.assertTrue(rules.check_links("read https://example.org/docs/a and https://other.example.com", r))


class HashtagRule(unittest.TestCase):
    def test_hashtag_refused(self):
        self.assertTrue(rules.check_hashtags("great point #growth", R))

    def test_non_hashtags_pass(self):
        self.assertEqual(rules.check_hashtags("issue #12 and C# and &#39;", R), [])

    def test_can_be_turned_off(self):
        self.assertEqual(rules.check_hashtags("#ok", {**R, "ban_hashtags": False}), [])


class MentionRule(unittest.TestCase):
    def test_one_mention_ok(self):
        self.assertEqual(rules.check_mentions(f"agree with {AT}alice here", R), [])

    def test_two_mentions_refused(self):
        why = rules.check_mentions(f"{AT}alice {AT}carol look", R)
        self.assertEqual(len(why), 1)
        self.assertIn("2 @-mentions", why[0])

    def test_email_is_not_a_mention(self):
        self.assertEqual(rules.check_mentions(f"mail you{AT}example.com and you{AT}example.com", R), [])


class SimilarityRule(unittest.TestCase):
    def test_near_duplicate_refused(self):
        prior = ["This is a really sharp take on the pricing problem."]
        self.assertTrue(rules.check_similarity("this is a really sharp take on the pricing problem!!", prior, R))

    def test_different_text_passes(self):
        prior = ["This is a really sharp take on the pricing problem."]
        self.assertEqual(rules.check_similarity("Counterpoint: churn hides inside annual plans.", prior, R), [])

    def test_window_limits_lookback(self):
        prior = ["the exact same sentence again"] + [f"filler number {i} about something else" for i in range(5)]
        r = {**R, "similarity_window": 3}
        self.assertEqual(rules.check_similarity("the exact same sentence again", prior, r), [])


class OpeningRule(unittest.TestCase):
    def test_reused_opening_refused(self):
        prior = ["Love this idea, especially the second half."]
        why = rules.check_opening("Love this idea. The cost side is underrated.", prior, R)
        self.assertTrue(why)
        self.assertIn("love this idea", why[0])

    def test_fresh_opening_passes(self):
        prior = ["Love this idea, especially the second half."]
        self.assertEqual(rules.check_opening("The cost side is underrated here.", prior, R), [])

    def test_short_text_skipped(self):
        self.assertEqual(rules.check_opening("Love this idea", ["Love this idea a lot"], R), [])


class LengthBandRule(unittest.TestCase):
    def test_streak_refused(self):
        prior = ["x" * n for n in (100, 105, 110, 98, 102, 108)]
        self.assertTrue(rules.check_length_band("y" * 104, prior, R))

    def test_varied_length_passes(self):
        prior = ["x" * n for n in (100, 105, 110, 98, 102, 108)]
        self.assertEqual(rules.check_length_band("y" * 40, prior, R), [])

    def test_needs_full_run(self):
        self.assertEqual(rules.check_length_band("y" * 100, ["x" * 100] * 5, R), [])


class Combined(unittest.TestCase):
    def test_clean_reply(self):
        self.assertEqual(rules.content("Fair, but the retention numbers say otherwise.", [], R), [])

    def test_collects_every_reason(self):
        why = rules.content(f"{AT}a {AT}b see https://example.org #tag", [], R)
        self.assertEqual(len(why), 3)


if __name__ == "__main__":
    unittest.main()
