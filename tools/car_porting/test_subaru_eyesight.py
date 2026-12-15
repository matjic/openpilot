import unittest  # noqa: TID251 - keep these standalone monitor tests runnable without pytest
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC
from openpilot.tools.car_porting.subaru_eyesight import EyeSightMonitor, MAX_FRAME_GAP_NS


class TestEyeSightMonitor(unittest.TestCase):
  def setUp(self):
    self.monitor = EyeSightMonitor()

  def feed(self, data, bus=2, addr=0x78f, now=0):
    frame = SimpleNamespace(src=bus, address=addr, dat=bytes.fromhex(data))
    return list(self.monitor.observe(SimpleNamespace(logMonoTime=now, can=[frame], valid=True)))

  def test_single_frame(self):
    self.assertEqual(self.feed("0462113002aaaaaa"), [{"time_ns": 0, "bus": 2, "did": "1130", "payload": "02"}])

  def test_filter(self):
    for data in ("", "04621130", "037f2231", "0462113101", "03621130", "0422113001", "046211300100000000"):
      self.assertEqual(self.feed(data), [])
    for bus, addr in ((0, 0x78f), (2, 0x787), (130, 0x78f)):
      self.assertEqual(self.feed("0462113001", bus, addr), [])

  def test_invalid_batch_interrupts_reply(self):
    self.feed("1008621130010203")
    self.assertEqual(list(self.monitor.observe(SimpleNamespace(valid=False))), [])
    self.assertEqual(self.feed("210405"), [])

  def test_multiframe(self):
    self.assertEqual(self.feed("100f621130010203"), [])
    self.assertEqual(self.feed("210405060708090a"), [])
    self.assertEqual(self.feed("220b0c0000000000")[0]["payload"], "0102030405060708090a0b0c")

  def test_bad_sequence_or_timeout(self):
    for data, now in (("220405", 1), ("210405", MAX_FRAME_GAP_NS + 1), ("2104", 1)):
      self.feed("1008621130010203")
      self.assertEqual(self.feed(data, now=now), [])
      self.assertEqual(self.feed("210405"), [])

  def test_cruise_changes_without_diagnostics(self):
    packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])
    for value, expected in ((0, [[]]), (1, [["Set"]]), (1, []), (0, [[]])):
      addr, data, bus = packer.make_can_msg("Cruise_Buttons", 1, {"Set": value})
      self.assertEqual([r["pressed"] for r in self.feed(data.hex(), bus, addr)], expected)
    self.assertEqual(self.monitor.counts["button_replies"], 0)
