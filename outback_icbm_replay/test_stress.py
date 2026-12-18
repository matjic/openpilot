import unittest
from pathlib import Path

from outback_icbm_replay.simulation import simulate
from outback_icbm_replay.stress import PROFILES, cases, evaluate
from outback_icbm_replay.timing_check import check


class TestStress(unittest.TestCase):
  def test_paired_inputs(self):
    runs = list(cases(20261216, 8))
    self.assertEqual(runs, list(cases(20261216, 8)))
    for index in range(8):
      group = {name: args for i, name, args in runs if i == index}
      self.assertEqual(set(group), set(PROFILES))
      self.assertEqual(group["driver"], {**group["committed"], "abortable": True})
      self.assertEqual(group["combined"]["events"], group["loss"]["events"] + group["driver"]["events"])

  def test_blind_taps(self):
    args = {"start": 45, "goal": 50, "delay": 15, "tap_lag": 28,
            "events": [("drop_dash", 63, 55), ("drop_status", 63, 55)]}
    fixed, adaptive = [evaluate(args, strategy) for strategy in (False, True)]
    self.assertTrue(fixed["settled"])
    self.assertFalse(fixed["clean"])
    self.assertGreater(fixed["overshoots"], 0)
    self.assertTrue(adaptive["clean"])

  def test_switch_mode_on_goal_change(self):
    for goal, replacement in ((35, 32), (32, 35)):
      run = simulate(30, goal, model="adaptive", guarded=True, retarget=(90, replacement), ticks=600)
      self.assertTrue(run["settled"])
      self.assertEqual(run["new_during_driver"], 0)

  def test_long_outage_requires_recovery(self):
    run = simulate(30, 40, model="adaptive", guarded=True, events=[("drop_status", 20, 220)], ticks=300)
    self.assertIn("no_progress", run["trace"][-1]["reasons"])
    self.assertFalse(any(p["scheduled"] for p in run["trace"]))

  def test_release_boundary(self):
    for release, delivered in ((9, 0), (10, 0), (11, 1)):
      run = simulate(30, 31, model="adaptive", guarded=True, first=20, release=release,
                     events=[("resume", 60, 0)], abortable=False, ticks=90)
      self.assertEqual(run["after_intervention"], delivered)

  def test_cross_drive_variation(self):
    result = check(Path(__file__).with_name("december16.jsonl"))
    taps = list(result["taps_by_test_drive"].values())
    self.assertEqual([r["presses"] for r in taps], [14, 5])
    self.assertEqual([r["ecm_minus_dash"]["test_median_ms"] for r in taps], [30.14, 70.04])
    for fold in result["sustained_by_test_press"]:
      self.assertEqual(fold["predicted_steps"], fold["observed_steps"])
