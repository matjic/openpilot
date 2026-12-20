import tempfile
import unittest
from collections import Counter
from pathlib import Path

import zstandard
from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.logreader import capnp_log
from opendbc.car.subaru.values import CAR, DBC
from tools.car_porting.subaru_acc import MS, analyze, changes, route_changes, segments


class TestSubaruACC(unittest.TestCase):
  def setUp(self):
    self.packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])
    self.counts = Counter()

  def event(self, ms, *messages, valid=True):
    event = capnp_log.Event.new_message(logMonoTime=ms * MS, valid=valid)
    frames = event.init("can", len(messages))
    for frame, (name, values) in zip(frames, messages, strict=True):
      bus = 2 if name == "ES_DashStatus" else 1
      frame.address, frame.dat, frame.src = self.packer.make_can_msg(name, bus, values)
    return event

  def records(self, events):
    return [r for r in analyze(changes(events, self.counts)) if r["kind"] != "signal"]

  def segment(self, root, number, events):
    path = root / f"drive--{number}" / "rlog.zst"
    path.parent.mkdir()
    path.write_bytes(zstandard.ZstdCompressor().compress(b"".join(e.to_bytes() for e in events)))
    return path

  def test_compressed_segments(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      self.segment(root, 9, [
        self.event(0, ("Cruise_Buttons", {}), ("ES_Distance", {}),
                   ("Cruise_Status", {"Cruise_Set_Speed": 100, "Cruise_Activated": 1}), ("ES_DashStatus", {"Cruise_Set_Speed": 50})),
        self.event(100, ("Cruise_Buttons", {"Resume": 1})),
      ])
      self.segment(root, 10, [
        self.event(110, ("ES_Distance", {"Cruise_Resume": 1})),
        self.event(130, ("Cruise_Status", {"Cruise_Set_Speed": 110, "Cruise_Activated": 1})),
        self.event(190, ("Cruise_Buttons", {})),
        self.event(200, ("ES_DashStatus", {"Cruise_Set_Speed": 55})),
      ])
      files = segments([root])
      self.assertEqual([n for n, _ in files], [9, 10])
      records = list(analyze(route_changes(files, self.counts)))
      press, = [r for r in records if r["kind"] == "press"]
      self.assertEqual((press["button"], press["type"], press["duration_ms"], press["distance_ms"]), ("Resume", "tap", 90, 10))
      self.assertEqual(press["first_change_ms"], {"Cruise_Status": 30, "ES_DashStatus": 100})
      self.assertEqual(press["status_per_dash_unit"], 2)
      self.assertEqual(press["engaged"], 1)

  def test_status_changes_between_request_and_switch(self):
    records = self.records([
      self.event(0, ("Cruise_Buttons", {}), ("ES_Distance", {}), ("Cruise_Status", {"Cruise_Set_Speed": 38}),
                 ("ES_DashStatus", {"Cruise_Set_Speed": 38, "Cruise_State": 2})),
      self.event(100, ("ES_Distance", {"Cruise_Set": 1})),
      self.event(130, ("Cruise_Status", {"Cruise_Set_Speed": 44, "Cruise_Activated": 1})),
      self.event(140, ("Cruise_Buttons", {"Set": 1})),
      self.event(200, ("Cruise_Buttons", {})),
      self.event(210, ("Cruise_Buttons", {"Set": 1})),
    ])
    first, second = [r for r in records if r["kind"] == "press"]
    self.assertEqual(first["distance_ms"], -40)
    self.assertEqual(first["pre_input"], {"time_ns": 100 * MS, "engaged": 0, "dash_state": 2,
                                         "speeds": {"Cruise_Status": 38, "ES_DashStatus": 38}})
    self.assertEqual((first["engaged"], first["before"]["Cruise_Status"]), (1, 44))
    self.assertNotIn("distance_ms", second)
    self.assertEqual(second["pre_input"]["time_ns"], second["time_ns"])

  def test_unpaired_request(self):
    for intervening, delay in (({}, 101), ({"Cruise_Set": 0}, 50), ({"Cruise_Resume": 1}, 50),
                               ({"Cruise_Cancel": 1, "Cruise_Set": 1}, 50)):
      with self.subTest(intervening=intervening, delay=delay):
        events = [self.event(0, ("Cruise_Buttons", {}), ("ES_Distance", {})),
                  self.event(100, ("ES_Distance", {"Cruise_Set": 1}))]
        if intervening:
          events.append(self.event(130, ("ES_Distance", intervening)))
        events.append(self.event(100 + delay, ("Cruise_Buttons", {"Set": 1})))
        press, = self.records(events)
        self.assertNotIn("distance_ms", press)
        self.assertEqual(press["pre_input"]["time_ns"], press["time_ns"])

  def test_hold_and_unmatched(self):
    records = self.records([
      self.event(0, ("Cruise_Buttons", {}), ("ES_DashStatus", {"Cruise_Set_Speed": 60})),
      self.event(100, ("ES_DashStatus", {"Cruise_Set_Speed": 59}), ("Cruise_Buttons", {"Set": 1})),
      self.event(600, ("ES_DashStatus", {"Cruise_Set_Speed": 58})),
      self.event(800, ("Cruise_Buttons", {})),
      self.event(1600, ("ES_DashStatus", {"Cruise_Set_Speed": 55})),
    ])
    press, unmatched = records
    self.assertEqual(press["type"], "hold")
    self.assertEqual(press["first_change_ms"], {"ES_DashStatus": 0})
    self.assertEqual(press["delta"], {"ES_DashStatus": -2})
    self.assertEqual(unmatched["kind"], "unmatched_speed")

  def test_gap_and_initial_press(self):
    for end in (self.event(200, valid=False), self.event(1300)):
      records = self.records([self.event(0, ("Cruise_Buttons", {"Set": 1})), self.event(50, ("Cruise_Buttons", {})),
                              self.event(100, ("Cruise_Buttons", {"Resume": 1})), end])
      self.assertEqual([r["kind"] for r in records], ["press", "gap"])
      self.assertEqual(records[0]["type"], "incomplete")

  def test_missing_segment_and_mixed_routes(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp)
      a = self.segment(root, 1, [self.event(0, ("Cruise_Buttons", {}))])
      b = self.segment(root, 3, [self.event(50, ("Cruise_Buttons", {"Set": 1}))])
      self.assertEqual([r["kind"] for r in analyze(route_changes(segments([b, a]), self.counts))], ["signal", "gap", "signal"])
      with self.assertRaises(ValueError):
        segments([a, a])
      b.parent.rename(root / "other--3")
      with self.assertRaises(ValueError):
        segments([root])
      qlog = root / "qlog.zst"
      qlog.touch()
      with self.assertRaises(ValueError):
        segments([qlog])

  def test_wrong_bus_and_short_frame(self):
    event = self.event(0, ("Cruise_Buttons", {}), ("ES_Distance", {}))
    event.can[0].src = 0
    event.can[1].dat = b""
    self.assertEqual(list(changes([event], self.counts)), [])
    self.assertEqual(self.counts["rejected"], 1)
