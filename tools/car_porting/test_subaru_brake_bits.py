import unittest
from types import SimpleNamespace

from tools.car_porting.subaru_brake_bits import BrakeBitSearch
from tools.car_porting.subaru_brakes import MS


class TestBrakeBits(unittest.TestCase):
  def setUp(self):
    self.labels = [{"time_ns": t * MS, "state": s} for t, s in zip((2000, 6000, 10000, 14000), ("applied", "released") * 2, strict=True)]

  def scan(self, gap=False):
    search = BrakeBitSearch(self.labels)
    for label in self.labels:
      for dt in range(-1500, 1501, 100):
        active = (label["state"] == "applied") == (dt >= 100)
        noise = int(dt in (-900, 900)) << 4
        raw = bytes([0, int(active) | (int(not active) << 1) | noise])
        frames = [SimpleNamespace(src=bus, address=0x765, dat=raw) for bus in (1, 129)]
        if gap and -300 <= dt <= 300:
          continue
        search.observe(SimpleNamespace(valid=True, logMonoTime=label["time_ns"] + dt * MS, can=frames))
    return search.results()

  def test_unknown_both_polarities(self):
    report = self.scan()
    self.assertEqual(report["eligible_streams"], 1)
    self.assertEqual([(c["bit"], c["applied_value"]) for c in report["candidates"]], [(8, 1), (9, 0)])
    for c in report["candidates"]:
      self.assertEqual(c["offsets_ms"], [100] * 4)
      self.assertEqual(c["dbc_fields"], [])

  def test_missing_coverage(self):
    with self.assertRaisesRegex(ValueError, "continuous"):
      self.scan(gap=True)

  def test_mixed_case_counter_and_checksum_excluded(self):
    search = BrakeBitSearch(self.labels)
    for label in self.labels:
      for dt in range(-1500, 1501, 100):
        active = int((label["state"] == "applied") == (dt >= 0))
        frame = SimpleNamespace(src=0, address=372, dat=bytes([active, active, 0, 0, active << 7, 0, 0, 0]))
        search.observe(SimpleNamespace(valid=True, logMonoTime=label["time_ns"] + dt * MS, can=[frame]))
    self.assertEqual([c["dbc_fields"] for c in search.results()["candidates"]], [["STOP_START_STATE"]])

  def test_bad_labels_and_invalid_can(self):
    for labels in ([], self.labels[:3], self.labels[::-1], [self.labels[0]] * 4, [None] * 4):
      with self.assertRaises(ValueError):
        BrakeBitSearch(labels)
    with self.assertRaisesRegex(ValueError, "Invalid"):
      BrakeBitSearch(self.labels).observe(SimpleNamespace(valid=False, logMonoTime=2000 * MS))
