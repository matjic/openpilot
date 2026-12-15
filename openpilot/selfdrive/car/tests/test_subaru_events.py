import unittest

from opendbc.car import structs
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR
from openpilot.selfdrive.car.car_events import CarEvents, EventName


class TestOutbackEvents(unittest.TestCase):
  def setUp(self):
    self.cp = CarInterface.get_non_essential_params(CAR.SUBARU_OUTBACK)
    self.cs = structs.CarState(canValid=True, standstill=True, gearShifter="drive")
    self.cs.cruiseState.enabled = True
    self.cs.cruiseState.available = True
    self.cs.cruiseState.standstill = True
    self.cc = structs.CarControl(enabled=True)
    self.cc.cruiseControl.resume = True

  def prompt(self):
    return CarEvents(self.cp).update(self.cs, self.cs, self.cc).has(EventName.resumeRequired)

  def test_resume_required(self):
    self.assertTrue(self.prompt())
    for obj, fields in [(self.cs, ("standstill", "canValid", "brakePressed", "gasPressed", "parkingBrake", "accFaulted",
                                  "stockFcw", "stockAeb", "doorOpen")),
                        (self.cs.cruiseState, ("enabled", "standstill", "nonAdaptive")),
                        (self.cc, ("enabled",)), (self.cc.cruiseControl, ("resume", "cancel")),
                        (self.cp, ("openpilotLongitudinalControl",))]:
      for field in fields:
        with self.subTest(field=field):
          previous = getattr(obj, field)
          setattr(obj, field, not previous)
          self.assertFalse(self.prompt())
          setattr(obj, field, previous)

  def test_no_other_platforms(self):
    for model in CAR:
      if model != CAR.SUBARU_OUTBACK:
        self.cp = CarInterface.get_non_essential_params(model)
        self.assertFalse(self.prompt(), model)
