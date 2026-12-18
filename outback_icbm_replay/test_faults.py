"""Regression checks for missing observations and interventions in the offline adaptive model."""
import unittest

from outback_icbm_replay.simulation import simulate


def adaptive(goal, events, **kwargs):
  return simulate(30, goal, model="adaptive", guarded=True, events=events, **kwargs)


def at(run, tick):
  return next(p for p in reversed(run["trace"]) if p["tick"] <= tick)


class TestAdaptiveFaults(unittest.TestCase):
  def test_tap_supersedes_delayed_sustained_dashboard(self):
    for lag in (17, 35):
      with self.subTest(lag=lag):
        # Sustained step at 60, tap at 77. The old dashboard report is due at or after the tap.
        run = simulate(45, 46, model="adaptive", guarded=True, first=10, hold_lag=lag,
                       events=[("drop_status", 59, 16)], retarget=(65, 50))
        self.assertEqual([(p["tick"], p["delivered"]) for p in run["trace"] if p["delivered"] is not None],
                         [(60, 46), (77, 50)])
        self.assertEqual(at(run, 77)["status"], 46)
        self.assertTrue(all(p["speed"] == 50 for p in run["trace"] if p["tick"] >= 77))
        self.assertTrue(run["settled"])

  def test_missing_at_startup(self):
    for fault, source in (("drop_dash", "ES_DashStatus"), ("drop_status", "Cruise_Status"), ("drop_plan", "longitudinalPlanSP")):
      with self.subTest(source=source):
        run = adaptive(35, [(fault, 0, 70)])
        self.assertIn(f"missing.{source}", at(run, 69)["reasons"])
        self.assertFalse(any(p["scheduled"] for p in run["trace"] if p["tick"] < 70))
        self.assertTrue(run["settled"])

  def test_stale_plan_is_a_snapshot(self):
    run = adaptive(35, [("drop_plan", 20, 70)], retarget=(55, 32))
    reason = "stale.longitudinalPlanSP"
    self.assertNotIn(reason, at(run, 44)["reasons"])  # Last message at tick 19, exactly 250 ms old.
    self.assertIn(reason, at(run, 45)["reasons"])
    cached = at(run, 89)
    self.assertEqual((cached["goal"], cached["received_goal"]), (32, 35))
    self.assertEqual(cached["strategy"], "suppress")
    self.assertEqual(at(run, 90)["received_goal"], 32)
    self.assertEqual([p["delivered"] for p in run["trace"] if p["delivered"] is not None], [31, 32])
    self.assertTrue(run["settled"])

  def test_frozen_feedback_is_not_acknowledgement(self):
    for faults, readings in ((["drop_dash"], (30, 35)), (["drop_status"], (35, 30)), (["drop_dash", "drop_status"], (30, 30))):
      with self.subTest(faults=faults):
        run = adaptive(40, [(fault, 59, 50) for fault in faults])
        waiting = at(run, 70)
        self.assertEqual(waiting["plant_target"], 35)
        self.assertEqual((waiting["speed"], waiting["status"]), readings)
        self.assertEqual(waiting["strategy"], "suppress")
        self.assertFalse(any(p["scheduled"] for p in run["trace"] if 59 <= p["tick"] < 109))
        self.assertTrue(any(r.startswith("stale.") for r in at(run, 108)["reasons"]))
        self.assertTrue(run["settled"])
        self.assertEqual(run["overshoots"], 0)

  def test_manual_edges_at_delivery(self):
    for button in ("set", "resume"):
      for abortable in (True, False):
        with self.subTest(button=button, abortable=abortable):
          run = adaptive(40, [(button, 60, 0)], abortable=abortable)
          point = at(run, 60)
          self.assertEqual(point["edges"], [(button, True), (button, False)])
          self.assertIn("manual", point["reasons"])
          self.assertEqual(point["strategy"], "suppress")
          self.assertEqual(run["after_intervention"], int(not abortable))
          self.assertEqual(run["aborted"], int(abortable))
          self.assertEqual(run["trace"][-1]["plant_target"], 30 if abortable else 35)
          self.assertIn("unchanged_goal", run["trace"][-1]["reasons"])
          self.assertFalse(run["settled"])

  def test_delayed_release_counts_each_step(self):
    run = adaptive(31, [("set", 59, 0)], abortable=False, first=10, repeat=8, release=25, ticks=100)
    self.assertEqual([p["tick"] for p in run["trace"] if p["new_press"]], [50])
    # The repeat due at 84 coincides with release, so it should never arrive.
    self.assertEqual([p["tick"] for p in run["trace"] if p["delivered"] is not None], [60, 68, 76])
    self.assertEqual(run["after_intervention"], 3)
