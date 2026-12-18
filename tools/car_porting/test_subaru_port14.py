import unittest

import numpy as np

from tools.car_porting.subaru_port14 import screen, windows


class TestPort14(unittest.TestCase):
  @staticmethod
  def route(inverted=False, third_level=True, truncate=False, brief=False):
    t = np.arange(0, 4000, 10 if brief else 20, dtype="<u8")
    stamp = (t * 1_000_000).view("u1").reshape(-1, 8)
    main = (t >= 500) & (t < 700)
    if not truncate:
      main |= (t >= 2600) & (t < 2800)
    lane = (t == 1550) if brief else (t >= 1500) & (t < 1700)
    hud = (t >= 1560) & (t < 2660)
    data = np.where(main, 0, np.where(lane & third_level, 200, 400))
    if inverted:
      data = 400 - data
    frames = {}
    for key, values in [((1, 0x146, 8), main.astype(int) << 42), ((2, 0x322, 8), hud.astype(int) << 18), ((0, 0x100, 8), data << 5)]:
      frames[key] = np.column_stack([stamp, values.astype("<u8").view("u1").reshape(-1, 8)])
    if truncate:
      frames[0, 0x100, 8] = frames[0, 0x100, 8][t <= 1580]
    return windows(frames)

  def test_voltage_both_polarities(self):
    for inverted in (False, True):
      route = self.route(inverted)
      _, hits = screen(route, route)
      self.assertEqual(hits[(0, 0x100, 8), tuple(range(5, 14)), 1 if inverted else -1], (1, 1))

  def test_binary_indicator(self):
    route = self.route(third_level=False)
    _, hits = screen(route, route)
    self.assertEqual(hits[(0, 0x100, 8), tuple(range(5, 14)), -1], (0, 0))

  def test_single_sample_between_grid_points(self):
    route = self.route(brief=True)
    _, hits = screen(route, route)
    self.assertEqual(hits[(0, 0x100, 8), tuple(range(5, 14)), -1], (1, 1))

  def test_hud_targets_after_last_sample_are_invalid(self):
    route = self.route(truncate=True)
    _, valid = route[0, 0x100, 8][2:]
    self.assertEqual(valid.sum(axis=1).tolist(), [12, 0])  # 1360-1580 ms, then no coverage.
