import json
import unittest

from openpilot.cereal import custom
from openpilot.sunnypilot.selfdrive.car.outback_limits import limit_snapshot


class TestOutbackLimits(unittest.TestCase):
  def setUp(self):
    self.plan = custom.LongitudinalPlanSP.new_message()
    self.r = self.plan.speedLimit.resolver
    self.r.source = "map"
    self.r.speedLimitValid = True
    self.r.speedLimit = 15
    self.r.distToSpeedLimit = 80
    self.live = custom.LiveMapDataSP.new_message(speedLimitValid=True, speedLimit=20, speedLimitAheadValid=True,
                                                speedLimitAhead=15, speedLimitAheadDistance=82, speedLimitSourceUnixMillis=111)
    self.car = custom.CarStateSP.new_message(speedLimit=25)

  def snapshot(self, metric=False):
    row = limit_snapshot(self.plan.as_reader(), self.live.as_reader(), self.car.as_reader(), metric, True, True, True)
    json.dumps(row, allow_nan=False)
    return row

  def test_separate_sources(self):
    row = self.snapshot()
    self.assertEqual((row["limit_units"], row["limit_source"], row["limit_resolved"], row["limit_ahead_m"]), ("mph", "map", 34, 80))
    self.assertEqual((row["limit_car"], row["limit_map"], row["limit_map_ahead"], row["limit_map_ahead_m"]), (56, 45, 34, 82))
    self.assertEqual(row["limit_map_writer_ms"], 111)
    self.r.source = "car"
    self.r.speedLimit = 25
    self.r.distToSpeedLimit = 0
    row = self.snapshot(True)
    self.assertEqual((row["limit_units"], row["limit_source"], row["limit_resolved"], row["limit_ahead_m"]), ("km/h", "car", 90, 0))

  def test_empty_and_stale(self):
    self.assertEqual(limit_snapshot(None, None, None, False, True, True, True),
                     limit_snapshot(self.plan, self.live, self.car, False, False, False, False))
    self.r.source = "none"
    self.r.speedLimitLastValid = True
    self.r.speedLimitLast = 25
    self.live.speedLimitValid = False
    self.live.speedLimitAheadValid = False
    self.car.speedLimit = 0
    row = self.snapshot()
    self.assertEqual(row["limit_source"], "none")
    for key in ("limit_resolved", "limit_car", "limit_map", "limit_map_ahead", "limit_map_ahead_m"):
      self.assertIsNone(row[key])

  def test_malformed_values(self):
    for value in (-1, float("inf"), float("nan")):
      self.car.speedLimit = self.live.speedLimit = self.live.speedLimitAheadDistance = self.r.distToSpeedLimit = value
      row = self.snapshot()
      for key in ("limit_car", "limit_map", "limit_map_ahead", "limit_resolved"):
        self.assertIsNone(row[key])
