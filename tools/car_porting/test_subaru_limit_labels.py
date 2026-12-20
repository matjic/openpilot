import tempfile
import unittest
from pathlib import Path

from openpilot.cereal import log
from tools.car_porting.subaru_limit_labels import MS, SECOND, analyze, load_labels


class TestLimitLabels(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.path = Path(directory.name) / "limits.csv"
    self.path.write_text("time_s,limit_mph\n1,35\n4,45\n7,\n10,55\n")
    self.labels = load_labels(self.path)

  def events(self, gap=False):
    yield log.Event.new_message(valid=False, logMonoTime=0)
    yield log.Event.new_message(valid=True, logMonoTime=SECOND)
    for t, limit in self.labels:
      if gap and limit == 45:
        continue
      for step in range(5):
        event = log.Event.new_message(valid=True, logMonoTime=SECOND + t + (500 + 250 * step) * MS)
        frames = event.init("can", 6)
        value = limit or 0
        for frame, (bus, address, raw) in zip(frames, [(1, 0x100, value), (1, 0x101, round(value * 1.609344)),
                                                     (2, 0x102, value // 5), (1, 0x241, value), (129, 0x103, value),
                                                     (1, 0x104, value + (step == 2))], strict=True):
          frame.src, frame.address, frame.dat = bus, address, bytes([raw, step])
        yield event
      event = log.Event.new_message(valid=True, logMonoTime=2 * SECOND + t)
      m = event.init("liveMapDataSP")
      m.speedLimitValid, m.speedLimit = bool(limit), 35 * 0.44704
      yield event

  def test_stable_matches(self):
    result = analyze(self.events(), self.labels)
    self.assertEqual(result["origin_ns"], SECOND)
    self.assertEqual(result["eligible_streams"], 5)
    self.assertEqual({r["address"] for r in result["cruise_stream_matches"]}, {"0x241"})
    self.assertEqual({r["address"] for r in result["candidates"]}, {"0x100", "0x101", "0x102"})
    self.assertEqual({r["encoding"] for r in result["candidates"]}, {"mph", "kmh", "five_mph_units"})
    self.assertTrue(all(r["blank_raw"] == [0] for r in result["candidates"]))
    self.assertEqual(result["samples"][0]["map"][0]["current_mph"], 35)
    self.assertIsNone(result["samples"][2]["map"][0]["current_mph"])

  def test_gap(self):
    with self.assertRaisesRegex(ValueError, "continuous CAN"):
      analyze(self.events(gap=True), self.labels)

  def test_bad_labels(self):
    for rows in ("1,35\n4,45\n7,35", "1,35\n2,45\n7,55", "nan,35\n4,45\n7,55", "1,0\n4,45\n7,55"):
      with self.subTest(rows=rows), self.assertRaises(ValueError):
        self.path.write_text("time_s,limit_mph\n" + rows)
        load_labels(self.path)
