import unittest
from types import SimpleNamespace

from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC
from tools.car_porting.subaru_eyesight import EyeSightMonitor, MAX_FRAME_GAP_NS


class TestEyeSightMonitor(unittest.TestCase):
  def setUp(self):
    self.monitor = EyeSightMonitor()

  def feed(self, data, bus=2, addr=0x78f, now=0):
    frame = SimpleNamespace(src=bus, address=addr, dat=bytes.fromhex(data))
    return list(self.monitor.observe(SimpleNamespace(logMonoTime=now, can=[frame], valid=True)))

  def test_single_frame(self):
    self.assertEqual(self.feed("0462113002aaaaaa"), [{"time_ns": 0, "bus": 2, "did": "1130", "payload": "02"}])

  def test_candidate_voltages(self):
    for did, port, sample, voltage in (("41b1", 14, "14", 2.0), ("41b2", 16, "28", 4.0), ("41b1", 14, "00", 0.0)):
      request = self.feed("0322" + did, addr=0x787)[0]
      self.assertEqual(request["event"], "observed_read")
      self.assertEqual(request["did"], did)
      self.assertEqual(self.feed("0462" + did + sample + "aaaaaa"),
                       [{"time_ns": 0, "bus": 2, "did": did, "payload": sample, "candidate_port": port, "candidate_volts": voltage}])
    self.assertEqual(self.monitor.counts["41b1_replies"], 2)
    self.assertEqual(self.monitor.counts["button_replies"], 0)

  def test_ambiguous_payloads_remain_raw(self):
    for data in ("046241b1ff", "056241b10014"):
      self.assertNotIn("candidate_volts", self.feed(data)[0])
    self.feed("10086241b2010203")
    self.feed("30000a0000000000", addr=0x787)
    record = self.feed("210405")[0]
    self.assertEqual(record["payload"], "0102030405")
    self.assertEqual(record["candidate_port"], 16)
    self.assertNotIn("candidate_volts", record)

  def test_negative_and_pending(self):
    self.feed("032241b1", addr=0x787)
    self.assertEqual(self.feed("037f2278")[0]["event"], "response_pending")
    self.assertEqual(self.feed("037f2231")[0]["preceding_did"], "41b1")
    self.assertEqual(self.feed("037f2231"), [])
    self.feed("032241b2", addr=0x787)
    self.assertEqual(self.feed("037f2231", now=MAX_FRAME_GAP_NS + 1), [])
    self.feed("032241b2", addr=0x787)
    self.feed("0322f182", addr=0x787)
    self.assertEqual(self.feed("037f2231")[0]["event"], "ambiguous_response")

  def test_malformed_and_unrelated_replies_do_not_attribute_negative_response(self):
    for data, addr in (("", 0x787), ("30", 0x787), ("036241b1", 0x78f), ("0462f18201", 0x78f)):
      with self.subTest(data=data, addr=addr):
        self.monitor = EyeSightMonitor()
        self.feed("032241b1", addr=0x787)
        self.assertEqual(self.feed(data, addr=addr), [])
        record = self.feed("037f2231")[0]
        self.assertEqual(record["event"], "ambiguous_response")
        self.assertNotIn("preceding_did", record)
        self.assertEqual(self.monitor.missing_reads, 1)

  def test_positive_reply_resolves_one_of_two_reads(self):
    self.feed("032241b1", addr=0x787)
    self.feed("032241b2", addr=0x787)
    self.assertEqual(self.feed("046241b101")[0]["payload"], "01")
    self.assertEqual(self.feed("037f2231")[0]["preceding_did"], "41b2")
    self.assertEqual(self.monitor.missing_reads, 0)

  def test_pending_response_extends_read_window(self):
    self.feed("032241b1", addr=0x787)
    self.feed("037f2278", now=MAX_FRAME_GAP_NS)
    record = self.feed("037f2231", now=MAX_FRAME_GAP_NS * 2)
    self.assertEqual(record[0]["preceding_did"], "41b1")
    self.assertEqual(self.monitor.missing_reads, 0)

  def test_missing_reads_at_end_and_after_clock_discontinuity(self):
    self.feed("032241b1", addr=0x787, now=5)
    self.assertEqual(self.monitor.missing_reads, 1)
    self.assertEqual(self.feed("037f2231", now=4), [])
    self.feed("032241b2", addr=0x787, now=6)
    self.assertEqual(self.feed("037f2231", now=MAX_FRAME_GAP_NS + 7), [])
    self.assertEqual(self.monitor.missing_reads, 2)

  def test_display_changes_are_separate(self):
    packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])
    for state, expected in ((0, [0]), (1, [1]), (1, []), (2, [2]), (0, [0])):
      addr, data, bus = packer.make_can_msg("ES_LKAS_State", 2, {"LKAS_Dash_State": state})
      self.assertEqual([r["lkas_dash_state"] for r in self.feed(data.hex(), bus, addr)], expected)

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

  def test_multiframe_sequence_wrap_and_replacement(self):
    self.feed("1008621130010203")
    self.feed("1076621130010203")
    for sequence in range(1, 16):
      self.assertEqual(self.feed(f"2{sequence:x}" + "04" * 7), [])
    record = self.feed("2005060708090a0b")[0]
    self.assertEqual(record["payload"], "010203" + "04" * 105 + "05060708090a0b")
    self.assertEqual(self.monitor.counts["incomplete"], 1)

  def test_multiframe_activity_extends_read_window(self):
    self.feed("03221130", addr=0x787)
    self.feed("100f621130010203", now=MAX_FRAME_GAP_NS)
    self.feed("210405060708090a", now=MAX_FRAME_GAP_NS * 2)
    record = self.feed("220b0c", now=MAX_FRAME_GAP_NS * 3)[0]
    self.assertEqual(record["payload"], "0102030405060708090a0b0c")
    self.assertEqual(self.monitor.missing_reads, 0)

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
