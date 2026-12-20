"""Search a completed Outback route for stable fields matching independently observed cluster limits."""
import argparse
import csv
import json
import math
from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from tools.car_porting.subaru_acc import MS, segments
from tools.car_porting.subaru_infotainment import read_events

START = 500 * MS
END = 1500 * MS
MAX_GAP = 250 * MS
SECOND = 1000 * MS


def load_labels(path):
  labels = []
  with path.open(newline="", encoding="utf-8-sig") as f:
    rows = csv.reader(f)
    if next(rows, None) != ["time_s", "limit_mph"]:
      raise ValueError("Expected time_s,limit_mph header")
    for time_s, mph in rows:
      seconds = float(time_s)
      limit = int(mph) if mph.strip() else None
      if not 0 <= seconds < 1e9 or (limit is not None and not 0 < limit <= 100):
        raise ValueError("Use finite nonnegative seconds and integer mph from 1 to 100 or a confirmed blank")
      t = round(seconds * SECOND)
      if labels and t - labels[-1][0] <= END:
        raise ValueError("Use increasing samples more than 1.5 seconds apart")
      labels.append((t, limit))
  if len({v for _, v in labels if v is not None}) < 3:
    raise ValueError("Need at least three distinct numeric limits")
  return labels


def map_mph(valid, value):
  return round(value / 0.44704, 2) if valid and math.isfinite(value) and value > 0 else None


def collect(events, labels):
  starts = [t + START for t, _ in labels]
  windows = [defaultdict(list) for _ in labels]
  maps = [[] for _ in labels]
  origin = None
  for event in events:
    if origin is None:
      if not event.valid:
        continue
      origin = event.logMonoTime
    now = event.logMonoTime - origin
    i = bisect_right(starts, now) - 1
    if i < 0 or now > labels[i][0] + END:
      continue
    if event.which() == "can":
      if not event.valid:
        raise ValueError(f"Invalid CAN batch in sample {i + 1}")
      for frame in event.can:
        if frame.src in (0, 1, 2) and 0 < len(frame.dat) <= 8:
          windows[i][frame.src, frame.address, len(frame.dat)].append((now, frame.dat))
    elif event.which() == "liveMapDataSP":
      m = event.liveMapDataSP
      maps[i].append({"time_s": now / SECOND, "valid": event.valid,
                      "current_mph": map_mph(event.valid and m.speedLimitValid, m.speedLimit),
                      "ahead_mph": map_mph(event.valid and m.speedLimitAheadValid, m.speedLimitAhead)})
  return origin, windows, maps


def stable_bits(rows, t, order):
  times = [t + START, *(now for now, _ in rows), t + END]
  if any(not 0 <= b - a <= MAX_GAP for a, b in pairwise(times)):
    return None
  first = int.from_bytes(rows[0][1], order)
  changed = 0
  for _, data in rows[1:]:
    changed |= first ^ int.from_bytes(data, order)
  return first, changed


def analyze(events, labels):
  origin, windows, maps = collect(events, labels)
  numeric = [i for i, (_, v) in enumerate(labels) if v is not None]
  blank = [i for i, (_, v) in enumerate(labels) if v is None]
  limits = [labels[i][1] for i in numeric]
  encodings = {"mph": limits, "kmh": [round(v * 1.609344) for v in limits]}
  if all(v % 5 == 0 for v in limits):
    encodings["five_mph_units"] = [v // 5 for v in limits]
  candidates, cruise = [], []
  eligible = 0
  for key in sorted(set.intersection(*(set(windows[i]) for i in numeric))):
    bus, addr, size = key
    for order in ("little", "big"):
      bits = [stable_bits(window.get(key, []), t, order) for window, (t, _) in zip(windows, labels, strict=True)]
      if any(bits[i] is None for i in numeric):
        break
      eligible += int(order == "little")
      changed = 0
      for i in numeric:
        changed |= bits[i][1]
      for encoding, expected in encodings.items():
        # Report the shortest compatible slice at each offset. Wider zero padding is ambiguous.
        width = max(4, max(expected).bit_length())
        mask = (1 << width) - 1
        for offset in range(size * 8 - width + 1):
          if (changed >> offset) & mask or [(bits[i][0] >> offset) & mask for i in numeric] != expected:
            continue
          values = [None if bits[i] is None or (bits[i][1] >> offset) & mask else (bits[i][0] >> offset) & mask for i in blank]
          target = cruise if addr in (0x241, 0x321) else candidates
          target.append({"bus": bus, "address": hex(addr), "size": size, "order": order, "lsb_offset": offset,
                         "minimum_width": width, "encoding": encoding, "blank_raw": values})
  if not eligible:
    raise ValueError("No continuous CAN stream covers all numeric samples. Check labels and segment range")
  return {"origin_ns": origin, "eligible_streams": eligible, "candidates": candidates, "cruise_stream_matches": cruise,
          "samples": [{"time_s": t / SECOND, "limit_mph": v, "map": maps[i], "can_streams": len(windows[i])}
                      for i, (t, v) in enumerate(labels)]}


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--labels", required=True, type=Path)
  parser.add_argument("--rlog", required=True, nargs="+", type=Path)
  args = parser.parse_args()
  try:
    labels = load_labels(args.labels)
    print(json.dumps(analyze(read_events(segments(args.rlog)), labels), indent=2))
  except (ValueError, OSError, csv.Error) as exc:
    parser.error(str(exc))


if __name__ == "__main__":
  main()
