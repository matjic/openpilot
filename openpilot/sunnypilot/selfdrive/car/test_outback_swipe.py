import unittest
from types import SimpleNamespace

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.outback_swipe import SwipePreview, preview_label, tap_preview


def touch(t, x, y, action="move", slot=0):
  return SimpleNamespace(t=t, pos=(x, y), slot=slot, left_pressed=action == "start",
                         left_down=action != "release", left_released=action == "release")


class TestSwipePreview(unittest.TestCase):
  def setUp(self):
    self.swipe = SwipePreview()

  def drag(self, x, y, t=0., duration=0.15):
    self.assertEqual(self.swipe.update(touch(t, 200, 160, "start")), 0)
    self.assertEqual(self.swipe.update(touch(t + duration / 2, x, y)), 0)
    return self.swipe.update(touch(t + duration, 0, 0, "release"))

  def test_directions_and_debounce(self):
    self.assertEqual(self.drag(210, 20), 1)
    self.assertEqual(self.swipe.update(touch(.16, 0, 0, "release")), 0)
    self.assertEqual(self.drag(205, 300, .2), 0)
    self.assertEqual(self.drag(205, 300, 1.), -1)

  def test_ignore_taps_horizontal_diagonal_and_holds(self):
    for x, y in ((200, 160), (200, 63), (400, 170), (20, 155), (285, 20)):
      self.assertEqual(self.drag(x, y), 0)
    self.assertEqual(self.drag(200, 20, duration=1.), 0)
    self.assertEqual(self.drag(200, 20, duration=.01), 0)

  def test_cancelled_path(self):
    for slot in (0, 1):
      self.swipe.update(touch(0, 200, 160, "start"))
      self.swipe.update(touch(.05, 280, 150, slot=slot))
      self.swipe.update(touch(.1, 200, 20))
      self.assertEqual(self.swipe.update(touch(.15, 200, 20, "release")), 0)

  def test_labels(self):
    cruise = SimpleNamespace(enabled=True, available=True, standstill=False, nonAdaptive=False, speedCluster=30 * CV.MPH_TO_MS)
    cs = SimpleNamespace(cruiseState=cruise, canValid=True, canTimeout=False, standstill=False, vEgo=12., buttonEvents=[], brakeHoldActive=False,
                         parkingBrake=False, brakePressed=False, gasPressed=False, accFaulted=False)
    self.assertIn("30 to 35 mph", preview_label(1, cs, False))
    self.assertIn("48 to 45 km/h", preview_label(-1, cs, True))
    self.assertEqual(cruise.speedCluster, 30 * CV.MPH_TO_MS)
    for value in (0., -1., float("nan"), float("inf")):
      cs.vEgo = value
      self.assertIn("blocked", preview_label(1, cs, False))
    cs.vEgo = 12.
    cs.buttonEvents = [object()]
    self.assertIn("blocked", preview_label(1, cs, False))
    cs.buttonEvents = []
    cruise.speedCluster = 20 * CV.MPH_TO_MS
    self.assertIn("blocked", preview_label(-1, cs, False))
    cruise.standstill = True
    self.assertIn("blocked", preview_label(1, cs, False))
    cruise.enabled = False
    self.assertIn("cruise off", preview_label(1, cs, False))
    self.assertIn("no data", preview_label(1, None, False))

  def test_recorded_moving_taps(self):
    # December 20 Outback, active dashboard state 0. Excludes activation, HOLD and sustained presses.
    targets = [(20, 25), (25, 30), (30, 35), (35, 40), (40, 35), (35, 30),
               (30, 35), (35, 30), (30, 25), (25, 20), (20, 20)]
    for i, (before, after) in enumerate(targets):
      direction = 1 if i in (0, 1, 2, 3, 6) else -1
      target = tap_preview(before, direction, False)
      self.assertEqual(before if target is None else target, after)
    self.assertIsNone(tap_preview(20, -1, False))
    self.assertIsNone(tap_preview(30, -1, True))
    self.assertEqual(tap_preview(32, 1, False), 35)
    self.assertEqual(tap_preview(32, -1, False), 30)
