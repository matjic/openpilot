import unittest
from types import SimpleNamespace

from tools.car_porting.subaru_media_buttons import NS, capture, offline, prompts, report


def batch(t, frames):
  return SimpleNamespace(which=lambda: "can", valid=True, logMonoTime=t, can=frames)


def frame(src, address, value):
  return SimpleNamespace(src=src, address=address, dat=bytes([value]))


class TestMediaButtons(unittest.TestCase):
  def test_guided_capture(self):
    buttons = ("pick-up", "hang-up")

    def events():
      tick = taps = 0
      for name, duration in prompts(buttons):
        taps += name == "pick-up"
        for i in range(duration * 4):
          # Shared bit 0, active-low pickup bit 1, intermittent bit 2 and free-running bit 7.
          value = 2 | ((tick % 2) << 7)
          if name and i == 2:
            value ^= 1
            if name == "pick-up":
              value ^= 2 if taps == 3 else 6
          frames = [frame(1, 42, value), frame(128, 43, value), frame(192, 44, value)]
          if name == "hang-up" and i == 2:
            frames.append(frame(2, 99, 0))
          yield batch(tick * NS // 4, frames)
          tick += 1
      yield batch(tick * NS // 4, [])

    windows, buses = capture(events(), buttons, lambda _: None)
    self.assertEqual(set(buses), {1, 2})
    found = report(windows, buses, buttons)["candidates"]
    self.assertEqual([(r["bit"], r["hits"], r["other_hits"]) for r in found["pick-up"]], [(1, 3, 0), (0, 3, 3), (2, 2, 0)])
    self.assertEqual(found["hang-up"][0]["kind"], "frame_presence")
    self.assertEqual(found["hang-up"][0]["address"], "0x63")

  def test_incomplete(self):
    with self.assertRaisesRegex(ValueError, "Incomplete"):
      capture([], ("voice",), print)

  def test_gap(self):
    with self.assertRaisesRegex(ValueError, "discontinuity"):
      capture([batch(0, []), batch(NS, [])], ("voice",), lambda _: None)

  def test_video(self):
    def source():
      for t in range(320):
        yield batch(t * NS // 4, [frame(0, 42, 1)])
      for t in (1, 78):
        yield SimpleNamespace(which=lambda: "userBookmark", valid=True, logMonoTime=t * NS + 700_000_000)

    result = offline(source, 700)
    self.assertEqual(result["windows_ns"][1], (6 * NS, "volume-up"))
    self.assertEqual(result["windows_ns"][-1], (77 * NS, None))
    with self.assertRaisesRegex(ValueError, "bookmark pair"):
      offline(list, 700)
