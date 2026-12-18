import json
import os
import unittest
from bisect import bisect_right
from collections import Counter
from itertools import groupby
from pathlib import Path

from opendbc.car.structs import car
from opendbc.sunnypilot.car.subaru.icbm import SubaruICBMReplay
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.cruise_ext import CRUISE_BUTTON_TIMER
from tools.car_porting.subaru_icbm_shadow import MS, PLAN, Shadow, modeled_step, replay, segments


class TestShadow(unittest.TestCase):
  def setUp(self):
    self.shadow = Shadow()
    self.cs = car.CarState(canValid=True, vEgo=12)
    self.cs.cruiseState.enabled = self.cs.cruiseState.available = True
    self.cc = car.CarControl(enabled=True)
    self.plan = custom.LongitudinalPlanSP(vTarget=35 * CV.MPH_TO_MS)
    self.now = 0
    self.data = {"Cruise_Status": {"Cruise_Set_Speed": 30, "Cruise_Activated": 1},
                 "ES_DashStatus": {"Cruise_Set_Speed": 30, "Cruise_Activated_Dash": 1, "Conventional_Cruise": 0, "Cruise_State": 0},
                 "Dashlights": {"UNITS": 1}, "Cruise_Buttons": {"Resume": 0}, "ES_Distance": {"Cruise_Resume": 0},
                 "carControl": self.cc, PLAN: self.plan}

  def tick(self, count=1, speed=30, skip=()):
    self.cs.cruiseState.speedCluster = speed * CV.MPH_TO_MS
    for _ in range(count):
      self.now += 10 * MS
      for name, data in self.data.items():
        if name not in skip:
          self.shadow.receive(self.now, name, data.as_reader() if name in ("carControl", PLAN) else data)
      row = self.shadow.decide(self.now, self.cs.as_reader())
    return row

  def test_isolated_probe(self):
    timers = CRUISE_BUTTON_TIMER.copy()
    self.cs.cruiseState.speedCluster = 30 * CV.MPH_TO_MS
    inputs = [self.cs, self.cc, self.plan]
    before = [v.to_dict() for v in inputs]
    self.assertIn("startup", self.tick()["reasons"])
    row = self.tick(60)
    self.assertEqual(row["direction"], "increase")
    self.assertFalse(row["suppress"])
    self.assertEqual(before, [v.to_dict() for v in inputs])
    self.cs.buttonEvents = [car.CarState.ButtonEvent(type="resumeCruise", pressed=True)]
    self.tick()
    self.assertEqual(timers, CRUISE_BUTTON_TIMER)
    self.assertIsNot(self.shadow.probe.cruise_button_timers, CRUISE_BUTTON_TIMER)

  def test_driver_priority(self):
    self.tick(60)
    self.cs.buttonEvents = [car.CarState.ButtonEvent(type="resumeCruise", pressed=v) for v in (True, False)]
    for v in (1, 0):
      self.shadow.receive(self.now, "Cruise_Buttons", {"Resume": v})
    row = self.tick()
    self.assertEqual(row["direction"], "increase")
    self.assertIn("manual", row["reasons"])
    self.assertEqual([e[-1] for e in row["edges"]], [True, False, True, False])
    self.cs.buttonEvents = []
    self.assertIn("unchanged_goal", self.tick(speed=35)["reasons"])
    self.cs.buttonEvents = [car.CarState.ButtonEvent(type="lkas", pressed=True)]
    self.tick()
    self.cs.buttonEvents = []
    self.assertNotIn("manual", self.tick(55)["reasons"])

  def test_retention(self):
    self.tick(60)
    self.cs.cruiseState.enabled = False
    self.assertIn("inactive", self.tick()["reasons"])
    self.cs.cruiseState.enabled = True
    self.assertIn("reengagement", self.tick()["reasons"])
    self.cs.cruiseState.standstill = True
    self.assertIn("hold", self.tick(60)["reasons"])
    self.cs.cruiseState.standstill = False
    self.assertIn("hold_exit", self.tick()["reasons"])

  def test_feedback(self):
    self.assertIn("missing.Cruise_Status", self.tick(skip=("Cruise_Status",))["reasons"])
    self.tick()
    row = self.tick(26, skip=("Cruise_Status",))
    self.assertIn("stale.Cruise_Status", row["reasons"])
    self.assertEqual(row["age_ms"]["Cruise_Status"], 260)
    self.shadow.receive(self.now, PLAN, None, False)
    self.assertIn("invalid.longitudinalPlanSP", self.tick(skip=(PLAN,))["reasons"])
    self.data["Cruise_Status"]["Cruise_Set_Speed"] = 0
    reasons = self.tick()["reasons"]
    self.assertIn("zero_feedback", reasons)
    self.assertIn("feedback_disagreement", reasons)
    self.plan.vTarget = float("nan")
    row = self.tick()
    self.assertIsNone(row["direction"])
    json.dumps(row, allow_nan=False)

  def test_cancel_pulse_and_stale_plan(self):
    self.tick(60)
    self.shadow.receive(self.now, "carControl", car.CarControl(cruiseControl={"cancel": True}))
    self.assertIn("cancellation", self.tick()["reasons"])
    self.assertIn("stale.longitudinalPlanSP", self.tick(60, skip=(PLAN,))["reasons"])
    self.plan.vTarget = float("inf")
    self.assertIn("invalid_goal", self.tick()["reasons"])
    self.plan.vTarget = 35 * CV.MPH_TO_MS
    self.assertIn("unchanged_goal", self.tick(60)["reasons"])
    self.cc.enabled = False
    self.assertIn("disabled", self.tick()["reasons"])

  def test_transient_goal_cannot_bypass_manual_latch(self):
    self.tick(60)
    self.cs.buttonEvents = [car.CarState.ButtonEvent(type="setCruise", pressed=v) for v in (True, False)]
    self.tick()
    self.cs.buttonEvents = []
    self.tick(55)
    self.plan.vTarget = 15 * CV.MPH_TO_MS
    self.assertIn("unchanged_goal", self.tick()["reasons"])
    self.tick(26, skip=("Cruise_Status",))
    self.plan.vTarget = 40 * CV.MPH_TO_MS
    self.assertIn("unchanged_goal", self.tick(skip=("Cruise_Status",))["reasons"])
    self.data["Cruise_Status"]["Cruise_Set_Speed"] = 31
    self.assertIn("unchanged_goal", self.tick()["reasons"])
    self.data["Cruise_Status"]["Cruise_Set_Speed"] = 30
    self.plan.vTarget = 32 * CV.MPH_TO_MS
    row = self.tick()
    self.assertIn("unreachable_tap", row["reasons"])
    self.assertIn("unchanged_goal", row["reasons"])
    self.plan.vTarget = 35 * CV.MPH_TO_MS
    row = self.tick()
    self.assertEqual((row["direction"], row["decision"]), ("increase", "suppress"))
    self.assertIn("unchanged_goal", row["reasons"])
    self.plan.vTarget = 40 * CV.MPH_TO_MS
    self.assertEqual(self.tick()["decision"], "increase")

  def test_goal_change_during_manual_guard_cannot_clear_latch(self):
    self.tick(60)
    self.cs.buttonEvents = [car.CarState.ButtonEvent(type="setCruise", pressed=v) for v in (True, False)]
    self.tick()
    self.cs.buttonEvents = []
    self.plan.vTarget = 40 * CV.MPH_TO_MS
    self.assertIn("manual", self.tick()["reasons"])
    self.plan.vTarget = 35 * CV.MPH_TO_MS
    row = self.tick(55)
    self.assertNotIn("manual", row["reasons"])
    self.assertIn("unchanged_goal", row["reasons"])
    self.assertEqual(row["decision"], "suppress")
    self.plan.vTarget = 40 * CV.MPH_TO_MS
    self.assertEqual(self.tick()["decision"], "increase")

  def test_future_sample_is_not_fresh(self):
    self.tick(60)
    self.shadow.receive(self.now + 20 * MS, PLAN, self.plan.as_reader())
    row = self.tick(skip=(PLAN,))
    self.assertIn(f"future.{PLAN}", row["reasons"])
    self.assertEqual((row["direction"], row["decision"]), ("increase", "suppress"))
    self.assertEqual(self.tick(skip=(PLAN,))["decision"], "increase")

  def test_moving_adaptive_only(self):
    self.tick(60)
    for speed in (0, -1, float("nan")):
      self.cs.vEgo = speed
      row = self.tick()
      self.assertEqual((row["direction"], row["decision"]), ("increase", "suppress"))
      self.assertIn("invalid_speed", row["reasons"])
    self.cs.vEgo = 12
    for flag, reason in (("standstill", "standstill"), ("cruiseState.nonAdaptive", "conventional")):
      obj = self.cs.cruiseState if "." in flag else self.cs
      name = flag.split(".")[-1]
      setattr(obj, name, True)
      self.assertIn(reason, self.tick()["reasons"])
      setattr(obj, name, False)
    dash = self.data["ES_DashStatus"]
    for state, reason in ((1, "dash_hold"), (2, "ready"), (3, "dash_hold"), (4, "unknown_mode")):
      dash["Cruise_State"] = state
      self.assertIn(reason, self.tick()["reasons"])
    dash["Cruise_State"] = 0
    for mode, reason in ((1, "conventional"), (2, "unknown_mode")):
      dash["Conventional_Cruise"] = mode
      self.assertIn(reason, self.tick()["reasons"])

  def test_cached_goal(self):
    self.tick(60)
    for event in ("setCruise", "resumeCruise", "cancel", "hold_exit", "reengagement"):
      with self.subTest(event=event):
        self.cs.buttonEvents = [car.CarState.ButtonEvent(type=event, pressed=v) for v in (True, False)] if event.endswith("Cruise") else []
        self.cc.cruiseControl.cancel = event == "cancel"
        self.cs.cruiseState.standstill = event == "hold_exit"
        self.cs.cruiseState.enabled = event != "reengagement"
        row = self.tick()
        if event.endswith("Cruise"):
          self.assertIn("manual", row["risks"])
        if event == "hold_exit":
          self.assertIn("hold_release", row["risks"])
        if event == "reengagement":
          self.assertIn("resume", row["risks"])
        self.cs.buttonEvents = []
        self.cc.cruiseControl.cancel = self.cs.cruiseState.standstill = False
        self.cs.cruiseState.enabled = True
        row = self.tick(170)
        self.assertIn("unchanged_goal", row["reasons"])
        self.plan.vTarget += 5 * CV.MPH_TO_MS
        self.assertNotIn("unchanged_goal", self.tick()["reasons"])

  def test_target_lag(self):
    self.tick(60)
    self.data["ES_DashStatus"]["Cruise_Set_Speed"] = 31
    row = self.tick(3, speed=31, skip=("Cruise_Status",))
    self.assertIn("feedback_disagreement", row["reasons"])
    self.assertEqual(row["source_ns"]["Cruise_Status"], self.now - 30 * MS)
    self.assertTrue(row["source_valid"]["Cruise_Status"])
    self.data["Cruise_Status"]["Cruise_Set_Speed"] = 31
    self.assertEqual(self.tick(speed=31)["decision"], "increase")
    self.data["Cruise_Status"]["Cruise_Set_Speed"] = 32
    self.assertIn("feedback_disagreement", self.tick(speed=31)["reasons"])
    self.data["ES_DashStatus"]["Cruise_Set_Speed"] = 32
    self.assertEqual(self.tick(speed=32)["decision"], "increase")

  def test_reachability(self):
    for units, conversion in ((1, CV.MPH_TO_MS), (0, CV.KPH_TO_MS)):
      self.data["Dashlights"]["UNITS"] = units
      self.plan.vTarget = 32 * conversion
      row = self.tick(60, speed=30 * conversion / CV.MPH_TO_MS)
      self.assertEqual(row["target_error"], 2)
      self.assertIn("unreachable_tap", row["reasons"])
      self.assertEqual(row["models"]["tap"], {"reachable": False, "next": 35})
      self.assertEqual(row["models"]["one_unit"], {"reachable": True, "next": 31})
      self.assertEqual(modeled_step(35, 32, 5), 30)
      self.assertEqual(modeled_step(31, 32, 1), 32)

  def test_units_and_progress(self):
    self.plan.vTarget = 32 * CV.MPH_TO_MS
    self.assertIn("no_progress", self.tick(200)["reasons"])
    self.assertIn("reversal", self.tick(3, speed=35)["risks"])
    self.assertIn("reversal", self.tick(3, speed=30)["risks"])
    self.plan.vTarget = 19 * CV.MPH_TO_MS
    self.assertIn("goal_below_floor", self.tick()["reasons"])
    self.data["Dashlights"]["UNITS"] = 0
    self.plan.vTarget = 29 * CV.KPH_TO_MS
    row = self.tick()
    self.assertEqual(row["units"], "km/h")
    self.assertIn("units_changed", row["reasons"])
    self.assertIn("unit_mismatch", row["reasons"])
    self.assertIn("goal_below_floor", row["reasons"])

  def test_intervention(self):
    self.tick(60)
    self.cs.brakePressed = self.cs.gasPressed = True
    self.cs.canValid = False
    row = self.tick()
    self.assertEqual(row["direction"], "increase")
    self.assertTrue({"invalid_can", "brake", "gas"} <= set(row["reasons"]))
    for name in ("override", "cancel", "resume"):
      setattr(self.cc.cruiseControl, name, True)
      row = self.tick()
      self.assertEqual(row["direction"], "none")
      self.assertIn(name, row["reasons"])
      setattr(self.cc.cruiseControl, name, False)


@unittest.skipUnless(os.getenv("OUTBACK_OBMON"), "Set OUTBACK_OBMON to the two December 16 drive directories' parent")
class TestRecordedShadow(unittest.TestCase):
  def test_factory_windows(self):
    root = Path(os.environ["OUTBACK_OBMON"])
    categories = Counter()
    risks, reasons, errors = Counter(), Counter(), Counter()
    zero = held_resume = 0
    for route, expected in (
      ("00000000--14a0789a18", {18: [35, 34, 33, 32], 19: [32, 35], 20: [35, 30], 21: [30, 31, 32]}),
      ("00000001--d02f5932ef", {6: [30], 7: [30], 8: [30, 35]}),
    ):
      times, states, presses = [], [], []
      policy = SubaruICBMReplay()
      for row in replay(segments(root.glob(f"{route}--*"))):
        times.append(row["time_ns"])
        dash = row["signals"]["ES_DashStatus"] or {}
        states.append((row["engaged"], row["hold"], dash.get("Cruise_Set_Speed")))
        zero += row["engaged"] and row["cluster_mps"] == 0
        if row["direction"] in ("increase", "decrease"):
          self.assertEqual(row["decision"], "suppress")
          status = (row["signals"]["Cruise_Status"] or {}).get("Cruise_Set_Speed")
          decision = policy.assess(proposal=row["direction"], goal=row["goal"], dash=dash.get("Cruise_Set_Speed"),
                                   status=status, metric=row["units"] == "km/h", reasons=tuple(row["reasons"]))
          self.assertEqual(decision.direction, "suppress")
          self.assertIn("manual", decision.reasons)
          risks.update(row["risks"])
          reasons.update(row["reasons"])
          errors[row["target_error"]] += 1
        for t, source, button, down in row["edges"]:
          if source == "Cruise_Buttons" and down and button in ("Set", "Resume"):
            presses.append((t, button))
            self.assertIn("manual", row["reasons"])

      for t, button in presses:
        # Match the review's pre-edge baseline, before the processed switch report.
        engaged, hold, before = states[bisect_right(times, t - 50 * MS) - 1]
        categories["inactive" if not engaged else "hold" if hold else "active"] += 1
        if hold and button == "Resume":
          held_resume += 1
          self.assertEqual(states[bisect_right(times, t + 500 * MS) - 1][1:], (False, before))
      for i, sequence in expected.items():
        start = presses[i][0]
        end = min(start + 3000 * MS, presses[i+1][0] if i+1 < len(presses) else times[-1])
        window = states[bisect_right(times, start):bisect_right(times, end-1)]
        self.assertEqual([speed for speed, _ in groupby(s[2] for s in window)], sequence)
    self.assertEqual(categories, {"active": 23, "hold": 6, "inactive": 10})
    self.assertEqual(risks, {"manual": 74})
    self.assertEqual(errors, {-5: 35, -3: 3, -1: 12, 1: 9, 5: 11, 15: 4})
    self.assertEqual(reasons["feedback_disagreement"], 43)
    self.assertEqual(reasons["unreachable_tap"], 17)
    self.assertEqual(reasons["invalid_speed"], 4)
    self.assertEqual((zero, held_resume), (51, 5))
