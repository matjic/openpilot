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

  def test_no_resume_prompt_without_parking_brake_status(self):
    # Subaru leaves parkingBrake at its default false even when the brake status is unknown.
    self.assertFalse(self.cs.parkingBrake)
    self.assertFalse(self.prompt())

  def test_no_other_platforms(self):
    for model in CAR:
      if model != CAR.SUBARU_OUTBACK:
        self.cp = CarInterface.get_non_essential_params(model)
        self.assertFalse(self.prompt(), model)
