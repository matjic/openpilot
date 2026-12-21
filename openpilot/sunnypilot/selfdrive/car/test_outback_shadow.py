import json
import unittest

from opendbc.car import structs
from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.outback_shadow import Shadow


class TestOutbackShadow(unittest.TestCase):
  def setUp(self):
    self.observer = Shadow()
    self.cs = structs.CarState(canValid=True, vEgo=15)
    self.cs.cruiseState.available = self.cs.cruiseState.enabled = True
    self.cs.cruiseState.speedCluster = 45 * CV.MPH_TO_MS
    self.cc = structs.CarControl(enabled=True)
    self.plan = custom.LongitudinalPlanSP.new_message(vTarget=45 * CV.MPH_TO_MS)
    self.limit = self.plan.speedLimit.resolver
    self.limit.source = "map"
    self.limit.speedLimitValid = True
    self.limit.speedLimit = self.limit.speedLimitFinal = 40 * CV.MPH_TO_MS
    self.now = 0

  def sample(self, count=1, metric=False, valid=True):
    for _ in range(count):
      self.now += 100_000_000
      row = self.observer.update(self.now, self.cs.as_reader(), self.cc.as_reader(), self.plan.as_reader(), metric, valid)
      json.dumps(row, allow_nan=False)
    return row

  def test_limit_is_hypothetical(self):
    self.assertEqual(self.sample()["decision"], "suppress")
    row = self.sample(6)
    self.assertEqual((row["cluster"], row["planner"], row["goal"], row["decision"]), (45, 45, 40, "decrease"))
    self.assertEqual(row["goal_source"], "hypothetical_map")
    self.limit.distToSpeedLimit = 20
    self.assertIsNone(self.sample()["goal"])
    self.plan.longitudinalPlanSource = "sccVision"
    self.plan.vTarget = 42 * CV.MPH_TO_MS
    row = self.sample()
    self.assertIn("unreachable_tap", row["reasons"])
    self.assertEqual((row["tap_model"], row["fine_model"]), (40, 44))
    self.plan.vTarget = float("nan")
    self.assertIsNone(self.sample()["goal"])

  def test_intervention(self):
    self.sample(6)
    self.cs.buttonEvents = [dict(type="resumeCruise", pressed=v) for v in (True, False)]
    self.assertIn("manual", self.sample()["reasons"])
    self.cs.buttonEvents = []
    self.assertIn("unchanged_goal", self.sample(8)["reasons"])
    self.limit.speedLimitFinal = 50 * CV.MPH_TO_MS
    self.assertEqual(self.sample()["decision"], "increase")

  def test_guards(self):
    for obj, attr, reason in ((self.cs, "brakePressed", "brake"), (self.cs, "gasPressed", "gas"),
                              (self.cs.cruiseState, "standstill", "hold"), (self.cc.cruiseControl, "cancel", "cancel")):
      setattr(obj, attr, True)
      self.assertIn(reason, self.sample()["reasons"])
      setattr(obj, attr, False)
    self.assertIn("invalid", self.sample(valid=False)["reasons"])
    self.now += 500_000_000
    self.assertIn("gap", self.sample()["reasons"])
    self.assertIn("units_changed", self.sample(metric=True)["reasons"])
