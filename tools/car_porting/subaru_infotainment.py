"""Audit Outback 0x323 in a completed route. Panda echoes cannot establish what the driver saw."""
import argparse
import bz2
import json
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

import zstandard
from opendbc.car.subaru.subarucan import subaru_checksum
from opendbc.car.subaru.values import CAR, SubaruFlags
from openpilot.cereal import log
from tools.car_porting.subaru_acc import MS, segments

# Panda tags returned and rejected messages with offsets 0x80 and 0xc0.
SOURCES = {("can", 2): "camera", ("can", 0): "main", ("sendcan", 0): "host",
           ("can", 0x80): "echo", ("can", 0xc0): "rejection"}


def read_events(files):
  if files[0][0] != 0 or any(b != a + 1 for (a, _), (b, _) in pairwise(files)):
    raise ValueError("Expected consecutive segments from route start")
  for _, path in files:
    data = path.read_bytes()
    if data.startswith(b"BZh"):
      data = bz2.decompress(data)
    elif data.startswith(b"\x28\xb5\x2f\xfd"):
      with zstandard.ZstdDecompressor().stream_reader(data) as stream:
        data = stream.read()
    yield from log.Event.read_multiple_bytes(data)


def summarize(rows):
  # DBC covers bits 0–22 and 24. Alert state occupies bits 20–22.
  return {
    "frames": len(rows),
    "frames_in_invalid_batches": sum(not valid for _, _, valid in rows),
    "bad_checksum": sum(subaru_checksum(0x323, None, d) != d[0] for _, d, _ in rows),
    "unmodeled_nonzero": sum(bool(d[2] & 0x80 or d[3] & 0xfe or any(d[4:])) for _, d, _ in rows),
    "alert_states": Counter((d[2] >> 4) & 7 for _, d, _ in rows),
    "counter_breaks": sum((a[1][1] + 1) % 16 != b[1][1] % 16 for a, b in pairwise(rows)),
    "max_gap_ms": max(((b[0] - a[0]) / MS for a, b in pairwise(rows)), default=None),
  }


def audit(events):
  start = None
  streams = defaultdict(list)
  flags = set()
  for event in events:
    t, kind = event.logMonoTime, event.which()
    if kind == "carParams" and event.valid:
      if event.carParams.carFingerprint != CAR.SUBARU_OUTBACK:
        raise ValueError("Expected SUBARU_OUTBACK")
      flags.add(bool(event.carParams.flags & SubaruFlags.SEND_INFOTAINMENT))
    if kind == "can" and (start is None or t < start):
      start = t
    if kind in ("can", "sendcan"):
      for frame in getattr(event, kind):
        if frame.address == 0x323 and (kind, frame.src) in SOURCES:
          if len(frame.dat) != 8:
            raise ValueError("Unexpected 0x323 payload length")
          streams[SOURCES[kind, frame.src]].append((t, frame.dat, event.valid))
  if start is None:
    raise ValueError("No CAN observations")
  for rows in streams.values():
    rows.sort(key=lambda r: r[0])
  camera, main, host, echoes, rejects = (streams[key] for key in SOURCES.values())
  returns = sorted(echoes + rejects, key=lambda r: r[0])
  rejected = set(rejects)
  # Pair by order only if every payload and timestamp agrees. Repeated counters can alias across gaps.
  aligned = len(host) == len(returns) and all(a == b and 0 <= u - t <= 50 * MS
                                            for (t, a, _), (u, b, _) in zip(host, returns, strict=True))
  return {
    "send_infotainment_flags": sorted(flags),
    "first_camera_ms": (camera[0][0] - start) / MS if camera else None,
    "streams": {key: summarize(rows) for key, rows in streams.items()},
    "ordered_returns_within_50ms": aligned if host else None,
    "rejected_indices": [i for i, r in enumerate(returns) if r in rejected] if aligned else None,
    "last_main_to_first_echo_ms": (echoes[0][0] - main[-1][0]) / MS if main and echoes else None,
    "handover_counters": [main[-1][1][1] % 16, echoes[0][1][1] % 16] if main and echoes else None,
  }


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--rlog", nargs="+", type=Path, required=True)
  print(json.dumps(audit(read_events(segments(parser.parse_args().rlog))), indent=2))
