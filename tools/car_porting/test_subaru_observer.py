import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import zstandard
from openpilot.cereal import log
from tools.car_porting.subaru_observer import extract, read_events, segments


def sample(seq, **changes):
  row = {"type": "outback_observer", "version": 1, "time_ns": 1000 + seq, "seq": seq,
         "shadow": {"decision": "suppress", "reasons": "brake,manual"}, "signals": {}, "limits": {}}
  return log.Event.new_message(valid=True, customReservedRawData0=json.dumps({**row, **changes}).encode())


class TestObserverExtraction(unittest.TestCase):
  def test_route(self):
    stats = {}
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stderr(io.StringIO()) as err:
      root = Path(tmp)
      for i, samples in enumerate(([sample(0)], [sample(3), sample(0, shadow={"decision": "none"})])):
        folder = root / f"drive--{i}"
        folder.mkdir()
        (folder / "rlog.zst").write_bytes(zstandard.ZstdCompressor().compress(b"".join(e.to_bytes() for e in samples)))
      rows = list(extract(read_events(segments([root])), stats))
    self.assertEqual([r["seq"] for r in rows], [0, 3, 0])
    self.assertEqual((stats["missing"], stats["gaps"], stats["resets_or_repeats"]), (2, 1, 1))
    self.assertIn("expected 1, got 3", err.getvalue())
    self.assertEqual(stats["decisions"], {"suppress": 2, "none": 1})
    self.assertEqual(stats["reasons"], {"brake": 2, "manual": 2})

  def test_unrelated_and_bad_data(self):
    invalid = sample(0)
    invalid.valid = False
    events = [log.Event.new_message(valid=True, can=[]), sample(0, type="other"), sample(0, version=2),
              log.Event.new_message(valid=True, customReservedRawData0=b"\xff"), sample(0, limits={"x": float("nan")}),
              sample(0, signals=[]), sample(0, shadow={"decision": []}), invalid]
    stats = {}
    self.assertEqual(list(extract(events, stats)), [])
    self.assertEqual((stats["unsupported_version"], stats["unreadable"], stats["invalid"]), (1, 2, 3))
