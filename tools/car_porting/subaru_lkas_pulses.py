"""Offline single-bit pulse screening for the two Outback obmon recordings."""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import zstandard

from openpilot.cereal import log
from tools.car_porting.subaru_acc import segments


def frames_for_route(files):
  raw = defaultdict(bytearray)
  for _, path in files:
    with zstandard.ZstdDecompressor().stream_reader(path.read_bytes()) as stream:
      data = stream.read()
    for event in log.Event.read_multiple_bytes(data):
      if event.valid and event.which() == "can":
        stamp = event.logMonoTime.to_bytes(8, "little")
        for frame in event.can:
          if frame.src in (0, 1, 2):
            payload = frame.dat
            raw[frame.src, frame.address, len(payload)] += stamp + payload
  return {k: np.frombuffer(buf, dtype="u1").reshape(-1, 8 + k[2]) for k, buf in raw.items()}


def decode(rows):
  times = rows[:, :8].copy().view("<u8").ravel()
  order = np.argsort(times, kind="stable")
  return times[order].astype(np.float64) / 1e6, rows[order, 8:]


def matches(onsets, targets):
  # Earliest eligible pulse per target, consumed once within this target group.
  cursor = hits = 0
  for i, end in zip(np.searchsorted(onsets, targets - 200), np.searchsorted(onsets, targets + 100, side="right"), strict=True):
    cursor = max(cursor, i)
    if cursor < end:
      hits += 1
      cursor += 1
  return hits


def scan(frames):
  t, x = decode(frames[1, 0x146, 8])
  main = (x[:, 5] >> 2) & 1
  rises = t[1:][main[1:] > main[:-1]]
  t, x = decode(frames[2, 0x322, 8])
  hud = (x[:, 2] >> 2) & 3
  edges = t[1:][(hud[1:] == 0) != (hud[:-1] == 0)]
  delay = edges[:, None] - rises
  near = np.any((delay >= 0) & (delay <= 100), axis=1)
  targets = [edges[~near], edges[near], rises]
  print(len(frames), "streams,", sum(map(len, frames.values())), "frames, target counts", list(map(len, targets)))
  counts = defaultdict(int)
  for key, rows in frames.items():
    t, x = decode(rows)
    gaps = np.r_[0, np.cumsum(np.diff(t) > 150)]
    for bit, values in enumerate(np.unpackbits(x, axis=1, bitorder="little").T):
      changes = np.flatnonzero(values[1:] != values[:-1]) + 1
      start, end = changes[:-1], changes[1:]
      duration = t[end] - t[start]
      valid = (duration > 0) & (duration <= 500) & (gaps[end] == gaps[start - 1])
      for level in (0, 1):
        onsets = t[start[valid & (values[start] == level)]]
        if len(onsets):
          counts[*key, bit, level] = np.array([len(onsets), *(matches(onsets, group) for group in targets)])
  return counts


def report(a, b):
  total = {k: a[k] + b[k] for k in a.keys() | b.keys()}
  print("bus, address, length, bit, level | pulses, outside Main window, near Main, Main rises")
  for label, column in (("Off boundary outside Main window", 1), ("Main control", 3)):
    print(label)
    eligible = [k for k in total if total[k][0] <= 200 and not (k[1] == 0x322 and (k[3] < 12 or k[3] in (18, 19)))]
    for k in sorted(eligible, key=lambda k: (-total[k][column], total[k][0], k))[:5]:
      print(k[0], hex(k[1]), *k[2:], a[k], b[k], total[k])


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path)
  root = parser.parse_args().root
  report(*(scan(frames_for_route(segments(root.glob(route + "--*")))) for route in ("00000000--14a0789a18", "00000001--d02f5932ef")))
