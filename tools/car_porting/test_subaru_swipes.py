import json
import tempfile
import unittest
from pathlib import Path

import zstandard
from opendbc.can import CANPacker
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC
from openpilot.cereal import log
from tools.car_porting.subaru_swipes import MS, analyze, audit, segments


class TestSwipeAudit(unittest.TestCase):
  def setUp(self):
    self.packer = CANPacker(DBC[CAR.SUBARU_OUTBACK][Bus.pt])

  def frame(self, ms, *frames, kind="can"):
    event = log.Event.new_message(logMonoTime=ms * MS, valid=True)
    for frame, (address, data, bus) in zip(event.init(kind, len(frames)), frames, strict=True):
      frame.address, frame.dat, frame.src = address, data, bus
    return event

  def trace(self, stage, **fields):
    msg = dict(event="outback_swipe", request_id=980 * MS, stage=stage, **fields)
    return log.Event.new_message(logMonoTime=1080 * MS, valid=True, logMessage=json.dumps({"msg": msg}))

  def events(self, *, direction=1, metric=False, dash=65, status=65, echo=0x81, extra=False):
    event = log.Event.new_message(logMonoTime=980 * MS, valid=True)
    req = event.init("outbackCruiseRequest")
    req.requestId = req.emittedNs = 980 * MS
    req.startedNs = 850 * MS
    req.direction = direction
    yield event
    yield self.trace("accepted", direction=direction, queued=True)
    for ms, stage in ((1000, "assertion"), (1050, "release")):
      field = "Cruise_Resume" if direction == 1 else "Cruise_Set"
      addr, data, bus = self.packer.make_can_msg("ES_Distance", 1, {field: int(stage == "assertion")})
      yield self.frame(ms, (addr, data, bus), kind="sendcan")
      if echo:
        yield self.frame(ms + 5, (addr, data, echo))
      yield self.trace(stage, payload=data.hex(), counter=data[1] & 15, can_ns=(ms - 3) * MS, bus=bus)
    yield self.trace("cleanup_confirmed")
    for ms in range(950, 1751, 100):
      state = log.Event.new_message(logMonoTime=ms * MS, valid=True)
      cs = state.init("carState")
      cs.canValid = True
      cruise = cs.cruiseState
      cruise.enabled = True
      cruise.speedClusterMetric = metric
      yield state
      yield self.frame(ms,
                       self.packer.make_can_msg("Cruise_Status", 1, {"Cruise_Activated": 1, "Cruise_Set_Speed": 62 if ms < 1150 else status}),
                       self.packer.make_can_msg("ES_DashStatus", 2, {"Cruise_Set_Speed": 62 if ms < 1050 else 63 if extra and ms == 1050 else dash}))

  def test_compressed_segments(self):
    events = list(self.events())
    with tempfile.TemporaryDirectory() as root:
      for i in (0, 1):
        path = Path(root) / f"drive--{i}" / "rlog.zst"
        path.parent.mkdir()
        data = b"".join(e.to_bytes() for e in events if int(e.logMonoTime > 1020 * MS) == i)
        path.write_bytes(zstandard.ZstdCompressor().compress(data))
      row, = audit(segments([Path(root)]))
      self.assertEqual((row["outcome"], row["units"], row["initial"], row["expected"], row["latency_ms"]), ("MATCH", "mph", 62, 65, 150))
      self.assertEqual([f["panda"] for f in row["frames"]], ["returned", "returned"])
      (Path(root) / "drive--1").rename(Path(root) / "drive--2")
      self.assertNotIn("MATCH", [r["outcome"] for r in audit(segments([Path(root)]))])

  def test_outcomes(self):
    for args, outcome in (({"direction": -1, "metric": True, "dash": 60, "status": 60}, "MATCH"),
                          ({"dash": 62, "status": 62}, "NO_CHANGE"), ({"status": 62}, "MISMATCH"),
                          ({"extra": True}, "INCONCLUSIVE"), ({"echo": 0xC1}, "INCONCLUSIVE"),
                          ({"echo": None}, "INCONCLUSIVE")):
      with self.subTest(args=args):
        row, = analyze(self.events(**args))
        self.assertEqual(row["outcome"], outcome, row)

  def test_interruption_or_missing_trace(self):
    button = self.packer.make_can_msg("Cruise_Buttons", 1, {"Set": 1})
    row, = analyze([*self.events(), self.frame(1070, button)])
    self.assertIn("wheel_button", row["flags"])
    self.assertEqual(row["outcome"], "INCONCLUSIVE")
    rows = list(analyze(e for e in self.events() if e.which() != "logMessage"))
    self.assertEqual([r["outcome"] for r in rows], ["INCONCLUSIVE", "UNATTRIBUTED_ASSERTION"])

  def test_unexpected_frames_and_direction(self):
    events = list(self.events())
    extra = self.packer.make_can_msg("ES_Distance", 1, {"Cruise_Set": 1})
    rows = list(analyze([*events, self.frame(1300, extra, kind="sendcan")]))
    self.assertIn("unexpected_transmission_count", rows[0]["flags"])
    self.assertEqual(rows[1]["outcome"], "UNATTRIBUTED_ASSERTION")
    events[0].outbackCruiseRequest.direction = -1
    row, = analyze(events)
    self.assertIn("button_mismatch", row["flags"])
    self.assertEqual(row["outcome"], "INCONCLUSIVE")

  def test_incomplete_feedback(self):
    row, = analyze(e for e in self.events() if e.logMonoTime < 1400 * MS)
    self.assertIn("dash_incomplete", row["flags"])
    self.assertEqual(row["outcome"], "INCONCLUSIVE")

  def test_no_send(self):
    for stage, expected in (("rejected", "REJECTED"), ("discarded", "DISCARDED"), ("preview", "PREVIEW_ONLY")):
      row, = analyze([self.trace(stage, blocked=True)])
      self.assertEqual(row["outcome"], expected)
