import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import zstandard
from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC
from openpilot.cereal import log
from tools.car_porting.subaru_brakes import BrakeMonitor, MS
from tools.car_porting.subaru_eyesight import live_events, main


class TestBrakeMonitor(unittest.TestCase):
  def setUp(self):
    self.monitor = BrakeMonitor()
    self.packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])

  def batch(self, ms, *frames, valid=True):
    event = log.Event.new_message(logMonoTime=ms * MS, valid=valid)
    for frame, (name, bus, values) in zip(event.init("can", len(frames)), frames, strict=True):
      frame.address, frame.dat, frame.src = self.packer.make_can_msg(name, bus, values)
    return event

  def bookmark(self, ms, valid=True):
    event = log.Event.new_message(logMonoTime=ms * MS, valid=valid)
    event.init("userBookmark")
    return event

  def epb(self, ms, value, bus=1):
    return self.batch(ms, ("ES_Distance", bus, {"Cruise_EPB": value}))

  def observe(self, *events):
    return [record for event in events for record in self.monitor.observe(event)]

  def test_independent_inputs_and_same_batch_context(self):
    batch = self.batch(100, ("ES_Distance", 1, {"Cruise_EPB": 1}),
                       ("ES_Status", 1, {"Cruise_Hold": 1}), ("CruiseControl", 1, {"Cruise_On": 1}),
                       ("Brake_Status", 1, {"Brake": 1}), ("Wheel_Speeds", 1, {"FL": 0.5}),
                       ("Transmission", 0, {"Gear": 4}), ("ES_DashStatus", 2, {"Cruise_State": 3}))
    records = self.observe(self.epb(10, 0), batch)
    edge, = [r for r in records if "edge" in r]
    self.assertEqual(edge["edge"], "Cruise_EPB")
    ctx = edge["context"]
    self.assertEqual(ctx["ES_Status"]["Cruise_Hold"], 1)
    self.assertEqual(ctx["Brake_Status"]["Brake"], 1)
    self.assertFalse(ctx["Wheel_Speeds"]["all_wheels_zero"])
    self.assertEqual(ctx["Transmission"]["Gear"], 4)
    self.assertEqual(ctx["ES_DashStatus"]["Cruise_State"], 3)
    self.assertEqual(self.monitor.counts["EPB_with_ACC_0"], 1)
    self.assertEqual(self.monitor.counts["EPB_with_Main_1"], 1)

  def test_bookmarks_both_sides(self):
    events = [self.epb(1, 0), self.bookmark(10), self.epb(20, 1), self.epb(30, 1),
              self.bookmark(40), self.bookmark(45, False), self.bookmark(3050)]
    records = self.observe(*events)
    self.assertEqual([r["offset_ms"] for r in records if r["event"] == "bookmark_match"], [10, -20])
    self.assertIsNone(records[-1]["context"]["ES_Distance"])
    self.assertEqual(self.monitor.counts["EPB_with_Hold_unknown"], 2)

  def test_gaps_and_malformed_samples(self):
    for bad, end in ((self.batch(20, valid=False), 30), (self.batch(500), 510), (self.epb(20, 1), 30)):
      if bad.can:
        bad.can[0].dat = b""
      self.monitor.reset()
      records = self.observe(self.epb(1, 0), self.bookmark(10), bad, self.epb(end, 1))
      self.assertFalse(any("edge" in r or "offset_ms" in r for r in records))
    self.assertEqual(self.observe(self.epb(40, 0, 0), self.epb(50, 0, 129)), [])
    self.assertEqual(self.monitor.counts["rejected"], 1)

  def test_raw_readings_and_timing(self):
    initial = self.batch(10, ("Brake_Pedal", 1, {}), ("Wheel_Speeds", 1, {"FR": 2}),
                         ("ES_Status", 1, {}), ("ES_Brake", 1, {}), ("ES_Distance", 1, {}))
    pedal = self.batch(60, ("Brake_Pedal", 1, {"Brake_Pedal": 256}), ("ES_Brake", 1, {"Brake_Pressure": 503}),
                       ("Brake_Pressure_L_R", 1, {"Brake_1": 5, "Brake_2": 17}), ("Throttle", 0, {"Throttle_Pedal": 11}))
    stopped = self.batch(110, ("Wheel_Speeds", 1, {}), ("Brake_Pedal", 1, {"Brake_Pedal": 257}))
    hold = self.batch(200, ("ES_Status", 1, {"Cruise_Hold": 1}))
    rows = self.observe(initial, pedal, stopped, hold, self.epb(300, 1))
    transitions = [r for r in rows if r["event"] == "brake_transition"]
    self.assertEqual(len(transitions), 5)
    times = transitions[-1]["preceding"]
    self.assertEqual(times["Brake_Pedal_nonzero"]["elapsed_ms"], 240)
    self.assertEqual(times["all_wheels_zero"]["elapsed_ms"], 190)
    self.assertEqual(times["Cruise_Hold"]["elapsed_ms"], 100)
    summary, = [r for r in self.monitor.summary() if r["from"] == "Cruise_Hold" and r["to"] == "Cruise_EPB"]
    self.assertEqual((summary["count"], summary["mean_ms"]), (1, 100))
    context = next(r["context"] for r in rows if r.get("edge") == "Cruise_EPB")
    self.assertEqual(context["Brake_Pedal"]["Brake_Pedal"], 257)
    self.assertTrue(context["Brake_Pedal"]["Brake_Pedal_nonzero"])
    self.assertEqual(context["ES_Brake"]["Brake_Pressure"], 503)
    self.assertEqual(context["Brake_Pressure_L_R"], {"Brake_1": 5, "Brake_2": 17})
    self.assertEqual(context["Throttle"]["Throttle_Pedal"], 11)

  def test_stale_input_excluded_from_timing(self):
    rows = self.observe(self.batch(10, ("Brake_Status", 1, {})), self.batch(20, ("Brake_Status", 1, {"Brake": 1})),
                        self.epb(200, 0), self.epb(400, 1))
    last = [r for r in rows if r["event"] == "brake_transition"][-1]
    self.assertNotIn("Brake", last["preceding"])

  def test_live_subscriptions(self):
    messaging = Mock()
    messaging.recv_one.return_value = self.epb(50, 1)
    messaging.drain_sock.return_value = [self.bookmark(40)]
    with patch("openpilot.cereal.messaging", messaging, create=True):
      events = live_events()
      self.assertEqual([next(events).which(), next(events).which()], ["userBookmark", "can"])
    self.assertEqual([call.args[0] for call in messaging.sub_sock.call_args_list], ["can", "userBookmark"])

  def test_cli_across_segments(self):
    with tempfile.TemporaryDirectory() as tmp:
      for i, events in enumerate([[self.batch(1, ("ES_Status", 1, {})), self.bookmark(20)],
                                  [self.batch(100, ("ES_Status", 1, {"Cruise_Hold": 1}))]]):
        path = Path(tmp) / f"route--{i}" / "rlog.zst"
        path.parent.mkdir()
        path.write_bytes(zstandard.ZstdCompressor().compress(b"".join(e.to_bytes() for e in events)))
      out = io.StringIO()
      with patch.object(sys, "argv", ["monitor", "--rlog", tmp]), redirect_stdout(out), redirect_stderr(io.StringIO()):
        main()
      match, = [r for r in map(json.loads, out.getvalue().splitlines()) if r.get("event") == "bookmark_match"]
      self.assertEqual((match["signal"], match["value"], match["offset_ms"]), ("Cruise_Hold", 1, 80))
