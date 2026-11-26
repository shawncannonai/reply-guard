import copy
import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from reply_guard import DEFAULTS, PASS, REFUSE, WAIT, Guard
from reply_guard.cli import main as cli_main


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike "
         "november oscar papa quebec romeo sierra tango uniform victor whiskey yankee zulu").split()


def unique_text(i: int) -> str:
    """Distinct, dissimilar replies of varied length so content rules never fire in pace tests."""
    r = random.Random(i)
    return " ".join(r.sample(WORDS, 4 + i % 9)) + f" {i}"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = copy.deepcopy(DEFAULTS)
        self.cfg["content"]["length_run"] = 0          # pace tests send many similar-length strings
        self.clock = Clock()
        self.g = Guard(self.cfg, self.tmp.name, clock=self.clock, rng=random.Random(7))

    def send(self, i, lane="default", target="", rid=None):
        return self.g.record(unique_text(i), lane, target, rid or f"r{i}")


class Pace(Base):
    def test_first_reply_passes(self):
        self.assertEqual(self.g.check("hello there, good point").code, PASS)

    def test_gap_plus_jitter(self):
        row = self.send(0)
        gap = row["next_gap_s"]
        self.assertGreaterEqual(gap, 240)
        self.assertLessEqual(gap, 360)
        expected = 240 + random.Random(7).uniform(0, 120)
        self.assertAlmostEqual(gap, expected, places=1)
        d = self.g.check(unique_text(1))
        self.assertEqual(d.code, WAIT)
        self.assertAlmostEqual(d.wait, gap, places=0)
        self.clock.advance(gap + 1)
        self.assertEqual(self.g.check(unique_text(1)).code, PASS)

    def test_jitter_varies(self):
        gaps = set()
        for i in range(5):
            gaps.add(self.send(i)["next_gap_s"])
            self.clock.advance(400)
        self.assertGreater(len(gaps), 1)

    def test_hourly_cap(self):
        self.cfg["pace"].update(min_gap_s=1, jitter_s=0, hourly_cap=3)
        for i in range(3):
            self.send(i)
            self.clock.advance(60)
        d = self.g.check(unique_text(9))
        self.assertEqual(d.code, WAIT)
        self.assertIn("hourly cap 3", d.wait_why)
        self.assertAlmostEqual(d.wait, 3600 - 180, places=0)

    def test_per_target_daily_cap(self):
        self.cfg["pace"].update(min_gap_s=1, jitter_s=0)
        self.send(0, target="author-1")
        self.clock.advance(600)
        self.send(1, target="author-1")
        self.clock.advance(600)
        d = self.g.check(unique_text(2), target="author-1")
        self.assertEqual(d.code, WAIT)
        self.assertIn("author-1", d.wait_why)
        self.assertEqual(self.g.check(unique_text(2), target="author-2").code, PASS)

    def test_lane_override_target_cap(self):
        self.cfg["pace"].update(min_gap_s=1, jitter_s=0)
        for i in range(3):
            self.send(i, lane="mentions", target="t")
            self.clock.advance(600)
        self.assertEqual(self.g.check(unique_text(5), lane="mentions", target="t").code, PASS)
        self.assertEqual(self.g.check(unique_text(5), lane="default", target="t").code, WAIT)

    def test_content_beats_pace(self):
        self.send(0)
        d = self.g.check("see https://example.org now")
        self.assertEqual(d.code, REFUSE)
        self.assertGreater(d.wait, 0)

    def test_refusals_logged(self):
        self.g.check("#tag")
        self.assertEqual(len(self.g.status()["refusals"]), 1)


class Backoff(Base):
    def observe_many(self, lane, hidden, visible, start=0):
        for i in range(hidden + visible):
            rid = f"{lane}-{start + i}"
            self.g.record(unique_text(start + i), lane, "", rid)
            self.g.observe(rid, "hidden" if i < hidden else "visible")

    def test_min_sample_rule(self):
        self.observe_many("default", hidden=5, visible=0)          # 100% hidden but only 5 decisive (< 6)
        self.assertEqual(self.g.factor("")[0], 1.0)

    def test_tier_two(self):
        self.observe_many("default", hidden=2, visible=8)          # 20%
        self.assertEqual(self.g.factor("")[0], 2.0)

    def test_tier_three(self):
        self.observe_many("default", hidden=4, visible=6)          # 40%
        f, why = self.g.factor("")
        self.assertEqual(f, 3.0)
        self.assertIn("40.0%", why)

    def test_below_tier(self):
        self.observe_many("default", hidden=1, visible=9)          # 10%
        self.assertEqual(self.g.factor("")[0], 1.0)

    def test_unknown_and_gone_not_decisive(self):
        for i in range(10):
            self.g.record(unique_text(i), "default", "", f"u{i}")
            self.g.observe(f"u{i}", "unknown" if i % 2 else "gone")
        r = self.g.hidden_rate()["all"]
        self.assertEqual(r["decisive"], 0)
        self.assertIsNone(r["hidden_pct"])

    def test_newest_observation_wins(self):
        self.observe_many("default", hidden=6, visible=0)
        for i in range(6):
            self.g.observe(f"default-{i}", "visible")
        self.assertEqual(self.g.hidden_rate()["all"]["hidden"], 0)

    def test_window_expires(self):
        self.observe_many("default", hidden=6, visible=0)
        self.assertEqual(self.g.factor("")[0], 3.0)
        self.clock.advance(25 * 3600)
        self.assertEqual(self.g.factor("")[0], 1.0)

    def test_tightened_gap_and_cap(self):
        self.cfg["pace"].update(jitter_s=0)
        self.observe_many("default", hidden=4, visible=6)          # x3
        self.clock.advance(7200)                                   # clear the hour, keep the 24 h rate
        row = self.g.record(unique_text(99), "default", "", "x")
        self.assertAlmostEqual(row["next_gap_s"], 240 * 3)
        d = self.g.check(unique_text(100))
        self.assertIn("x3", d.wait_why)
        self.cfg["pace"].update(min_gap_s=1)
        self.clock.advance(800)
        for i in range(3):
            self.g.record(unique_text(200 + i), "default", "", f"y{i}")
            self.clock.advance(10)
        d = self.g.check(unique_text(300))
        self.assertIn("hourly cap 4", d.wait_why)                  # 12 / 3

    def test_per_lane_tighten(self):
        self.observe_many("default", hidden=0, visible=20)
        self.observe_many("outreach", hidden=2, visible=2, start=100)   # lane 50% on 4 decisive; overall 2/24
        self.assertEqual(self.g.factor("")[0], 1.0)
        self.assertEqual(self.g.factor("default")[0], 1.0)
        f, why = self.g.factor("outreach")
        self.assertEqual(f, 3.0)
        self.assertIn("outreach", why)

    def test_lane_min_sample(self):
        self.observe_many("outreach", hidden=3, visible=0)         # 3 < lane_min_decisive 4
        self.assertEqual(self.g.factor("outreach")[0], 1.0)

    def test_observe_unknown_id(self):
        with self.assertRaises(KeyError):
            self.g.observe("nope", "hidden")
        self.send(0)
        with self.assertRaises(ValueError):
            self.g.observe("r0", "shadowed")


class SimAndCli(Base):
    def test_sim_flags_repeats(self):
        self.g.record("Great breakdown of the onboarding funnel, thanks", reply_id="a")
        self.g.record("Great breakdown of the onboarding funnel, thanks!", reply_id="b")
        res = self.g.sim(10)
        self.assertEqual(res[0][1], [])
        self.assertTrue(res[1][1])

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["--state-dir", self.tmp.name, *args])
        return code, buf.getvalue()

    def test_cli_exit_codes(self):
        code, out = self.run_cli("check", "--text", "A thoughtful and original reply.")
        self.assertEqual((code, out.strip()), (PASS, "PASS"))
        self.assertEqual(self.run_cli("check", "--text", "buy now #deal")[0], REFUSE)
        self.run_cli("record", "--text", "A thoughtful and original reply.", "--id", "p1")
        code, out = self.run_cli("check", "--text", "Something else entirely different", "--json")
        self.assertEqual(code, WAIT)
        self.assertGreater(json.loads(out)["wait"], 200)
        self.assertEqual(self.run_cli("observe", "p1", "visible")[0], 0)
        code, out = self.run_cli("status")
        self.assertEqual(code, 0)
        self.assertIn("hidden 0.0%", out)

    def test_config_file(self):
        p = Path(self.tmp.name) / "cfg.json"
        p.write_text(json.dumps({"content": {"ban_hashtags": False}}))
        self.assertEqual(self.run_cli("--config", str(p), "check", "--text", "fine #tag here")[0], PASS)


if __name__ == "__main__":
    unittest.main()
