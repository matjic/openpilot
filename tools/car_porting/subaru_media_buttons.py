"""Guided parked test for Outback steering wheel media and phone buttons. Receive only."""
import argparse
import json
import sys
from collections import Counter, defaultdict
from itertools import pairwise
from pathlib import Path

BUTTONS = ("volume-up", "volume-down", "next", "previous", "source", "pick-up", "hang-up", "voice")
NS = 1_000_000_000


def prompts(buttons):
  yield None, 5
  for order in (buttons, buttons[::-1], buttons[1:] + buttons[:1]):
    for name in order:
      yield name, 2
      yield None, 1


def receive():
  import openpilot.cereal.messaging as messaging

  sock = messaging.sub_sock("can", timeout=3000)
  while True:
    event = messaging.recv_one(sock)
    if event is None:
      raise ValueError("CAN timeout. Check ignition and sunnypilot logging.")
    yield event


def capture(events, buttons, announce):
  schedule = iter(prompts(buttons))
  last = {}
  buses = Counter()
  windows = []
  deadline = previous = None
  for event in events:
    if event.which() != "can" or not event.valid:
      continue
    now = event.logMonoTime
    if previous is not None and not 0 <= now - previous <= NS // 2:
      raise ValueError("CAN timing discontinuity. Repeat the test.")
    previous = now
    if deadline is None or now >= deadline:
      step = next(schedule, None)
      if step is None:
        if not buses:
          raise ValueError("No received frames on buses 0–2")
        return windows, buses
      name, duration = step
      deadline = (now if deadline is None else deadline) + duration * NS
      changes = defaultdict(int)
      seen = set()
      windows.append((now, name, changes, seen))
      announce(f"Tap {name} once" if name else "Hands off buttons")
    for frame in event.can:
      bus = frame.src
      if bus not in (0, 1, 2):
        continue
      buses[bus] += 1
      data = frame.dat
      key = bus, frame.address, len(data)
      seen.add(key)
      value = int.from_bytes(data, "little")
      if key in last and last[key] != value:
        changes[key] |= last[key] ^ value
      last[key] = value
  raise ValueError("Incomplete recording")


def report(windows, buses, buttons):
  # Preserve shared bits in encoded switch fields. Suppress changes seen during any quiet interval.
  quiet = defaultdict(int)
  active = defaultdict(list)
  for _, name, changes, seen in windows:
    if name is None:
      for key, mask in changes.items():
        quiet[key] |= mask
    else:
      active[name].append((changes, seen))
  candidates = {name: [] for name in buttons}
  for name, trials in active.items():
    for key in sorted(set.intersection(*(seen for _, seen in trials))):
      bus, address, size = key
      others = [trial for other, runs in active.items() if other != name for trial in runs]
      row = {"bus": bus, "address": hex(address), "bytes": size}
      if all(key not in seen for _, label, _, seen in windows if label is None):
        candidates[name].append(dict(row, kind="frame_presence", other_hits=sum(key in seen for _, seen in others)))
      a, b, c = (changes.get(key, 0) for changes, _ in trials)
      mask = ((a & b) | (b & c) | (a & c)) & ~quiet[key]
      while mask:
        bit = mask & -mask
        mask ^= bit
        candidates[name].append(dict(row, kind="edge", bit=bit.bit_length() - 1,
                                     hits=sum(bool(m & bit) for m in (a, b, c)),
                                     other_hits=sum(bool(changes.get(key, 0) & bit) for changes, _ in others)))
    candidates[name].sort(key=lambda r: (-r.get("hits", 3), r["other_hits"]))
  return {"frames_by_bus": buses, "windows_ns": [(t, label) for t, label, _, _ in windows], "candidates": candidates}


def offline(source, delay_ms):
  marks = sorted(e.logMonoTime for e in source() if e.which() == "userBookmark" and e.valid)
  duration = sum(seconds for _, seconds in prompts(BUTTONS)) * NS
  pairs = [(a, b) for a, b in pairwise(marks) if abs(b - a - duration) <= NS]
  if len(pairs) != 1:
    raise ValueError(f"Expected one bookmark pair about 77 seconds apart, found {len(pairs)}")
  first, second = pairs[0]
  start = first - delay_ms * 1_000_000
  events = (e for e in source() if e.which() == "can" and e.logMonoTime >= start)
  windows, buses = capture(events, BUTTONS, lambda _: None)
  if windows[0][0] - start > NS // 2:
    raise ValueError("Missing CAN coverage at start of test")
  return dict(report(windows, buses, BUTTONS), bookmarks_ns=[first, second], assumed_swipe_delay_ms=delay_ms)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  mode = parser.add_mutually_exclusive_group()
  mode.add_argument("--rlog", type=Path, nargs="+", help="Full-rate logs for the offline prompt video")
  parser.add_argument("--delay-ms", type=int, default=700, help="Estimated delay from video cue to bookmark release")
  mode.add_argument("--buttons", nargs="+", choices=BUTTONS, default=BUTTONS)
  args = parser.parse_args()
  if args.rlog:
    from tools.car_porting.subaru_acc import segments
    from tools.car_porting.subaru_brakes import brake_events

    try:
      files = segments(args.rlog)
      result = offline(lambda: (event for _, path in files for event in brake_events(path)), args.delay_ms)
    except (ValueError, OSError) as exc:
      parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return
  if len(set(args.buttons)) != len(args.buttons):
    parser.error("Choose each button once")

  def announce(message):
    print(message, file=sys.stderr, flush=True)

  announce("Stay parked. Tap and release promptly when cued. Waiting for CAN...")
  try:
    windows, buses = capture(receive(), args.buttons, announce)
  except ValueError as exc:
    parser.error(str(exc))
  announce("Done. Results are correlations only.")
  print(json.dumps(report(windows, buses, args.buttons), indent=2))


if __name__ == "__main__":
  main()
