"""Compare Gen 2 Outback cruise signals offline in full-rate rlog segments."""
import argparse
import json
import sys
from collections import Counter
from itertools import groupby
from pathlib import Path

from opendbc.can import CANParser
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC, CanBus
from tools.car_porting.subaru_eyesight import recorded_events

MS = 1_000_000
MAX_GAP = 1000 * MS
REQUEST_LEAD = 100 * MS  # Offline association only, not a vehicle timeout.
MESSAGES = {
  (CanBus.alt, 0x146): ("Cruise_Buttons", ("Set", "Resume", "Main")),
  (CanBus.alt, 0x221): ("ES_Distance", ("Cruise_Set", "Cruise_Resume", "Cruise_Cancel")),
  (CanBus.alt, 0x241): ("Cruise_Status", ("Cruise_Set_Speed", "Cruise_Activated")),
  (CanBus.camera, 0x321): ("ES_DashStatus", ("Cruise_Set_Speed", "Cruise_Activated_Dash", "Conventional_Cruise", "Cruise_State")),
}
SPEEDS = ("Cruise_Status", "ES_DashStatus")


def segments(paths):
  files = []
  for path in paths:
    if path.is_dir():
      files.extend(p for p in path.rglob("rlog*") if p.name in ("rlog", "rlog.zst", "rlog.bz2"))
    elif path.is_file() and not path.name.startswith("qlog"):
      files.append(path)
    else:
      raise ValueError(f"Expected a local rlog or directory: {path}")
  if not files:
    raise ValueError("No full-rate rlogs found")
  indexed = {}
  for path in files:
    route, sep, number = path.parent.name.rpartition("--")
    if not sep or not number.isdecimal():
      if len(files) == 1:
        return [(0, path)]
      raise ValueError("Keep each rlog in its original ROUTE--NUMBER directory")
    key = (path.parent.parent.resolve(), route, int(number))
    if key in indexed:
      raise ValueError(f"Duplicate segment: {path.parent}")
    indexed[key] = path
  if len({key[:2] for key in indexed}) > 1:
    raise ValueError("Select segments from one route at a time")
  return [(key[2], indexed[key]) for key in sorted(indexed)]


def changes(events, counts):
  parsers = {bus: CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt],
                            [(name, float("nan")) for (b, _), (name, _) in MESSAGES.items() if b == bus], bus)
             for bus in (CanBus.alt, CanBus.camera)}
  previous = {}
  last_seen = {}
  last = None
  for event in events:
    now = event.logMonoTime
    if not event.valid or (last is not None and not 0 <= now - last <= MAX_GAP):
      yield now, "gap", {}
      previous.clear()
      last_seen.clear()
    last = now
    if not event.valid:
      continue
    if any(now - t > MAX_GAP for t in last_seen.values()):
      yield now, "gap", {}
      previous.clear()
      last_seen.clear()
    # Give a press and its feedback in the same batch zero latency even if
    # feedback was logged first. Keep the order within each message stream.
    frames = [f for f in event.can if (f.src, f.address) in MESSAGES]
    for frame in sorted(frames, key=lambda f: f.address):
      key = (frame.src, frame.address)
      name, signals = MESSAGES[key]
      parser = parsers[frame.src]
      if len(frame.dat) != 8 or not parser.update([(now, [(frame.address, frame.dat, frame.src)])]):
        counts["rejected"] += 1
        continue
      counts[name] += 1
      last_seen[name] = now
      values = {s: int(parser.vl[name][s]) for s in signals}
      if values != previous.get(name):
        yield now, name, values
        previous[name] = values


def summarize(press):
  delta = {s: press["after"][s] - press["before"][s] for s in SPEEDS
           if press["before"][s] is not None and press["after"][s] is not None}
  result = {**press, "delta": delta}
  if len(delta) == 2 and delta["ES_DashStatus"]:
    result["status_per_dash_unit"] = delta["Cruise_Status"] / delta["ES_DashStatus"]
  return result


def input_snapshot(now, state):
  return {"time_ns": now, "engaged": state.get("Cruise_Status", {}).get("Cruise_Activated"),
          "dash_state": state.get("ES_DashStatus", {}).get("Cruise_State"),
          "speeds": {s: state.get(s, {}).get("Cruise_Set_Speed") for s in SPEEDS}}


def analyze(stream, hold_ms=500, window_ms=750):
  """Associate changes with observed switch edges, without inferring causality."""
  state = {}
  press = None
  pending = None
  for now, name, values in stream:
    if press and (name == "gap" or (press["release_ns"] is not None and now > press["release_ns"] + window_ms * MS)):
      yield summarize(press)
      press = None
    if name == "gap":
      state.clear()
      pending = None
      yield {"kind": "gap", "time_ns": now}
      continue

    old = state.get(name)
    state[name] = values
    yield {"kind": "signal", "time_ns": now, "message": name, "values": values}
    if name == "Cruise_Buttons":
      if values["Main"] or (values["Set"] and values["Resume"]):
        pending = None
      if press and not values[press["button"]] and press["release_ns"] is None:
        press["release_ns"] = now
        press["duration_ms"] = (now - press["time_ns"]) / MS
        press["type"] = "hold" if press["duration_ms"] >= hold_ms else "tap"
      for button in ("Set", "Resume"):
        if old is None or old[button] or not values[button]:
          continue
        if press:
          yield summarize(press)
        # Keep the original button-time fields for replay consumers. Status can
        # change between the EyeSight request and the corresponding switch report.
        snapshot = input_snapshot(now, state)
        before = snapshot["speeds"]
        early = pending and pending[0] == button and 0 < now - pending[1]["time_ns"] <= REQUEST_LEAD
        pre_input = pending[1] if early else snapshot
        pending = None
        press = {"kind": "press", "time_ns": now, "button": button, "release_ns": None, "type": "incomplete",
                 "engaged": snapshot["engaged"], "pre_input": pre_input,
                 "before": before, "after": before.copy(), "first_change_ms": {}}
        if early:
          press["distance_ms"] = (pre_input["time_ns"] - now) / MS
    elif name == "ES_Distance":
      pending = None
      buttons = state.get("Cruise_Buttons", {})
      if old and not values["Cruise_Cancel"] and bool(values["Cruise_Set"]) != bool(values["Cruise_Resume"]):
        button = "Set" if values["Cruise_Set"] else "Resume"
        if not old["Cruise_" + button]:
          if press and press["button"] == button and press["release_ns"] is None:
            press.setdefault("distance_ms", (now - press["time_ns"]) / MS)
          elif buttons and not any(buttons.values()):
            pending = button, input_snapshot(now, state)
    elif name in SPEEDS:
      speed = values["Cruise_Set_Speed"]
      if press:
        press["after"][name] = speed
      if old and speed != old["Cruise_Set_Speed"]:
        if press:
          press["first_change_ms"].setdefault(name, (now - press["time_ns"]) / MS)
        else:
          yield {"kind": "unmatched_speed", "time_ns": now, "message": name,
                 "before": old["Cruise_Set_Speed"], "after": speed}
  if press:
    yield summarize(press)


def route_changes(files, counts):
  # Segment number minus ordinal stays constant across contiguous files.
  for offset, group in groupby(enumerate(files), key=lambda item: item[1][0] - item[0]):
    if offset != files[0][0]:
      yield None, "gap", {}
    events = (event for _, (_, path) in group for event in recorded_events(str(path)))
    yield from changes(events, counts)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--rlog", nargs="+", required=True, type=Path, help="One route directory or individual full-rate segments")
  parser.add_argument("--hold-ms", type=int, default=500, help="Minimum observed hold duration (default 500)")
  parser.add_argument("--window-ms", type=int, default=750, help="Time after release to associate changes (default 750)")
  args = parser.parse_args()
  if args.hold_ms <= 0 or args.window_ms < 0:
    parser.error("Use a positive hold threshold and nonnegative association window")
  counts = Counter()
  try:
    files = segments(args.rlog)
    for record in analyze(route_changes(files, counts), args.hold_ms, args.window_ms):
      counts[record.get("type", record["kind"])] += 1
      print(json.dumps(record))
  except (OSError, ValueError) as exc:
    parser.error(str(exc))
  print(f"{len(files)} segment(s), {dict(counts)}", file=sys.stderr)
  missing = [name for name, _ in MESSAGES.values() if not counts[name]]
  if missing:
    print("Missing signals: " + ", ".join(missing), file=sys.stderr)
  if len(missing) == len(MESSAGES):
    parser.error("No usable Outback CAN frames")


if __name__ == "__main__":
  main()
