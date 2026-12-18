import json
import unittest
from itertools import groupby
from pathlib import Path

from outback_icbm_replay.simulation import simulate


def speeds(result):
  return [speed for speed, _ in groupby(row["speed"] for row in result["trace"])]


class TestSimulation(unittest.TestCase):
  def test_adaptive_december_goals(self):
    # Only the starting target and retrospective test goal enter the synthetic run.
    count = 0
    for line in Path(__file__).with_name("december16.jsonl").read_text().splitlines():
      window = json.loads(line)
      start = window["recorded"]["before"]["ES_DashStatus"]
      for experiment in window.get("experiments", {}).values():
        with self.subTest(start=start, goal=experiment["goal"]):
          run = simulate(start, experiment["goal"], model="adaptive", guarded=True, ticks=600)
          self.assertTrue(run["settled"])
          self.assertEqual((run["overshoots"], run["reversals"]), (0, 0))
          count += 1
    self.assertEqual(count, 35)

  def test_off_grid(self):
    for metric in (False, True):
      with self.subTest(metric=metric):
        taps = simulate(30, 32, metric=metric)
        self.assertEqual(speeds(taps)[:4], [30, 35, 30, 35])
        self.assertGreater(taps["reversals"], 1)
        self.assertGreater(taps["overshoots"], 1)
        self.assertFalse(taps["settled"])
        single = simulate(30, 32, metric=metric, model="one_unit")
        self.assertEqual(speeds(single), [30, 31, 32])
        self.assertTrue(single["settled"])
        self.assertEqual(single["reversals"], 0)
        guarded = simulate(30, 32, metric=metric, guarded=True)
        self.assertEqual(speeds(guarded), [30])
        self.assertEqual(guarded["error"], 2)
        self.assertTrue(any(p["proposal"] == "increase" and "unreachable_tap" in p["reasons"] for p in guarded["trace"]))

  def test_recovery(self):
    for guarded in (False, True):
      result = simulate(30, 32, guarded=guarded, retarget=(125, 40))
      self.assertTrue(result["settled"])
      self.assertEqual(speeds(result)[-2:], [35, 40])
      self.assertEqual(result["error"], 0)

  def test_delay_and_inflight_retarget(self):
    result = simulate(35, 45, delay=30, ticks=65, retarget=(60, 30))
    self.assertEqual(speeds(result), [35])
    self.assertEqual(result["pending"], (70, 40))
    self.assertFalse(result["settled"])
    result = simulate(35, 45, delay=30, retarget=(60, 30))
    self.assertEqual(speeds(result), [35, 40, 35, 30])
    self.assertTrue(result["settled"])

  def test_floor_and_equal_goal(self):
    for metric, floor in ((False, 20), (True, 30)):
      result = simulate(floor + 5, floor - 1, metric=metric)
      self.assertEqual(speeds(result), [floor + 5, floor])
      self.assertFalse(result["settled"])
      self.assertEqual(speeds(simulate(floor + 5, floor - 1, metric=metric, guarded=True)), [floor + 5])
      self.assertEqual(speeds(simulate(floor, floor, metric=metric)), [floor])

  def test_invalid_parameters(self):
    for kwargs in ({"delay": 0}, {"ticks": 0}, {"retarget": (300, 35)}):
      with self.assertRaises(ValueError):
        simulate(30, 35, **kwargs)

  def test_feedback_order(self):
    tap = simulate(30, 35)
    hold = simulate(35, 33, model="sustained")
    for result, expected in ((tap, [(50, 35, 30), (53, 35, 35)]),
                             (hold, [(116, 35, 34), (122, 34, 34), (191, 34, 33), (197, 33, 33)])):
      changes = []
      pair = None
      for row in result["trace"]:
        current = row["speed"], row["status"]
        if pair and current != pair:
          changes.append((row["tick"], *current))
        pair = current
        self.assertEqual("feedback_disagreement" in row["reasons"], row["speed"] != row["status"])
      self.assertEqual(changes, expected)
      self.assertTrue(result["settled"])
    self.assertFalse(simulate(30, 35, ticks=52)["settled"])

  def test_release_delay(self):
    fast = simulate(30, 31, model="sustained", first=10, repeat=10, release=2)
    self.assertEqual(speeds(fast), [30, 31])
    slow = simulate(30, 31, model="sustained", first=10, repeat=10, release=6, ticks=70)
    self.assertEqual(speeds(slow), [30, 31, 32])
    self.assertEqual(slow["reversals"], 1)
    self.assertEqual(slow["overshoots"], 1)
    self.assertFalse(slow["settled"])

  def test_driver_priority(self):
    for name, reason in (("set", "manual"), ("resume", "manual"), ("hold", "hold"), ("disengage", "inactive"),
                         ("cancel", "cancel"), ("brake", "brake"), ("gas", "gas")):
      with self.subTest(event=name):
        events = [(name, 55, 0 if reason == "manual" else 10)]
        guarded = simulate(30, 35, ticks=65, guarded=True, events=events)
        self.assertEqual(guarded["aborted"], 1)
        self.assertEqual(speeds(guarded), [30])
        point = next(p for p in guarded["trace"] if p["tick"] == 55)
        self.assertIn(reason, point["reasons"])
        if reason == "manual":
          self.assertEqual(point["edges"], [(name, True), (name, False)])
        generic = simulate(30, 35, ticks=65, delay=20, events=events)
        self.assertEqual(speeds(generic), [30, 35])
        if name in ("hold", "disengage"):
          self.assertIn("hold_release" if name == "hold" else "resume", generic["proposal_risks"])

  def test_intervention_recovery(self):
    for name in ("set", "resume", "hold", "disengage", "cancel"):
      result = simulate(30, 35, guarded=True, events=[(name, 60, 5)], retarget=(150, 40))
      self.assertTrue(result["settled"])
      self.assertTrue(all(p["speed"] == 30 for p in result["trace"] if p["tick"] < 150))
    result = simulate(30, 35, guarded=True, events=[("gas", 55, 10), ("brake", 55, 20)])
    self.assertTrue(result["settled"])
    self.assertTrue(any({"gas", "brake"} <= set(p["reasons"]) for p in result["trace"]))

  def test_guarded_sustained(self):
    for name in ("set", "resume", "brake", "gas", "hold", "disengage", "cancel"):
      result = simulate(30, 32, model="sustained", guarded=True, events=[(name, 126, 5)], ticks=140)
      self.assertEqual(result["aborted"], 1)
      self.assertEqual(speeds(result), [30])
    result = simulate(35, 32, model="sustained", guarded=True, ticks=600)
    self.assertEqual(speeds(result), [35, 34, 33, 32])
    self.assertTrue(result["settled"])
    self.assertTrue(all(p["strategy"] == "suppress" for p in result["trace"] if p["speed"] != p["status"]))
