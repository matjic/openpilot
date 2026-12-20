import unittest
from types import SimpleNamespace

from openpilot.cereal import custom
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.sunnypilot.mici.onroad.speed_limit import LimitSign, limit_sign
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode


class Services(dict):
  def __init__(self):
    super().__init__(longitudinalPlanSP=custom.LongitudinalPlanSP.new_message())
    self.alive = {"longitudinalPlanSP": True, "carState": True}
    self.valid = self.alive.copy()


class TestMiciSpeedLimit(unittest.TestCase):
  def setUp(self):
    self.state = SimpleNamespace(sm=Services(), is_metric=False, speed_limit_mode=Mode.information,
                                 received_since_started=lambda service: True)
    self.r = self.state.sm["longitudinalPlanSP"].speedLimit.resolver
    self.r.source = "map"
    self.r.speedLimitValid = True
    self.r.speedLimit = 45 * CV.MPH_TO_MS
    self.r.speedLimitFinal = 50 * CV.MPH_TO_MS

  def test_information_and_warning(self):
    self.assertEqual(limit_sign(self.state, 55), LimitSign(45, False, False))
    self.state.speed_limit_mode = Mode.warning
    self.assertFalse(limit_sign(self.state, 50).warning)
    self.assertTrue(limit_sign(self.state, 51).warning)
    self.r.distToSpeedLimit = 45
    self.assertEqual(limit_sign(self.state, 51), LimitSign(45, True, False))
    self.state.is_metric = True
    self.assertEqual(limit_sign(self.state, 90), LimitSign(72, True, False))

  def test_invalid_or_old_data(self):
    self.r.speedLimitLastValid = True
    self.r.speedLimitLast = self.r.speedLimit
    self.r.speedLimitValid = False
    self.assertIsNone(limit_sign(self.state, 55))
    self.r.speedLimitValid = True
    for values in (self.state.sm.valid, self.state.sm.alive):
      for service in values:
        values[service] = False
        self.assertIsNone(limit_sign(self.state, 55))
        values[service] = True
    self.state.received_since_started = lambda service: False
    self.assertIsNone(limit_sign(self.state, 55))

  def test_no_display(self):
    for mode in (None, Mode.off, 9):
      self.state.speed_limit_mode = mode
      self.assertIsNone(limit_sign(self.state, 55))
    self.state.speed_limit_mode = Mode.information
    self.r.source = "none"
    self.assertIsNone(limit_sign(self.state, 55))
    self.r.source = "car"
    for value in (0, -1, 100, float("nan"), float("inf")):
      self.r.speedLimit = value
      self.assertIsNone(limit_sign(self.state, 55))
