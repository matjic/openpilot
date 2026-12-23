"""Audit Outback swipe requests in local full-rate rlogs copied from one route."""
import argparse
import json
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from itertools import groupby, pairwise
from operator import itemgetter
from pathlib import Path

from opendbc.can import CANParser
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC, CanBus
from opendbc.sunnypilot.car.subaru.icbm import SWIPE_FEEDBACK_FRESH_NS as FRESH
from openpilot.sunnypilot.selfdrive.car.outback_swipe import REQUEST_SERVICE, tap_preview
from openpilot.tools.lib.logreader import LogReader
from tools.car_porting.subaru_acc import MS, segments

WINDOW = 750 * MS  # Shorter than the controller's 800 ms assertion spacing.
SIGNALS = {(1, 0x241): "Cruise_Status", (2, 0x321): "ES_DashStatus", (1, 0x146): "Cruise_Buttons"}
FRAME_TYPES = {"assertion", "release", "cancel"}


def between(rows, start, end):
  return rows[bisect_left(rows, start, key=itemgetter(0)):bisect_right(rows, end, key=itemgetter(0))]


def collect(events):
  # Copy only small fields. Loggerd drains sockets independently, even across segment boundaries.
  requests = defaultdict(list)
  streams = defaultdict(list)
  dbc = DBC[CAR.SUBARU_OUTBACK][Bus.pt]
  parsers = {bus: CANParser(dbc, [(name, float("nan")) for (b, _), name in SIGNALS.items() if b == bus], bus)
             for bus in (CanBus.alt, CanBus.camera)}
  for event in events:
    kind, ts = event.which(), event.logMonoTime
    if kind == REQUEST_SERVICE:
      req = event.outbackCruiseRequest
      requests[req.requestId].append({"stage": "request", "direction": req.direction, "started_ns": req.startedNs,
                                      "emitted_ns": req.emittedNs, "valid": event.valid, "time_ns": ts})
    elif kind == "logMessage" and "outback_swipe" in event.logMessage:
      try:
        record = json.loads(event.logMessage)
      except ValueError:
        continue
      msg = record.get("msg") if isinstance(record, dict) else None
      if isinstance(msg, dict) and msg.get("event") == "outback_swipe" and isinstance(msg.get("request_id"), int):
        requests[msg["request_id"]].append({**msg, "time_ns": ts})
    elif kind == "carState":
      if not event.valid:
        streams["interrupt"].append((ts, "invalid_carState"))
        continue
      cs = event.carState
      streams["metric"].append((ts, cs.cruiseState.speedClusterMetric))
      if (not cs.canValid or cs.canTimeout or cs.outbackFactoryCancel or cs.brakePressed or cs.gasPressed or cs.gasPressedAny or cs.outbackSwipeInterrupted or
          not cs.cruiseState.enabled or cs.cruiseState.standstill or cs.standstill):
        streams["interrupt"].append((ts, "vehicle_state"))
    elif kind in ("can", "sendcan"):
      if not event.valid:
        streams["interrupt"].append((ts, "invalid_" + kind))
        continue
      for frame in getattr(event, kind):
        bus, addr = frame.src, frame.address
        if addr == 0x221 and bus in (1, 0x81, 0xC1) and len(frame.dat) == 8:
          if kind == "sendcan" and bus == 1:
            streams["tx"].append((ts, frame.dat.hex()))
          elif kind == "can" and bus != 1:
            streams["echo"].append((ts, frame.dat.hex(), "returned" if bus == 0x81 else "rejected"))
          elif kind == "can" and frame.dat[7] & 7:
            streams["interrupt"].append((ts, "factory_button"))
        name = SIGNALS.get((bus, addr))
        if kind != "can" or not name:
          continue
        parser = parsers[bus]
        if len(frame.dat) != 8 or not parser.update([(ts, [(addr, frame.dat, bus)])]):
          streams["interrupt"].append((ts, "invalid_" + name))
          continue
        values = parser.vl[name]
        if name == "Cruise_Buttons":
          if any(values[key] for key in ("Set", "Resume", "Main")):
            streams["interrupt"].append((ts, "wheel_button"))
        else:
          streams[name].append((ts, int(values["Cruise_Set_Speed"])))
          if name == "Cruise_Status" and not values["Cruise_Activated"]:
            streams["interrupt"].append((ts, "acc_off"))
          if name == "ES_DashStatus" and (values["Cruise_State"] in (1, 3) or values["Conventional_Cruise"]):
            streams["interrupt"].append((ts, "dash_mode"))
  for rows in streams.values():
    rows.sort(key=itemgetter(0))
  return requests, streams


def feedback(streams, start, direction):
  end = start + WINDOW
  flags = {reason for _, reason in between(streams["interrupt"], start, end)}
  units = between(streams["metric"], start - FRESH, end)
  metric = units[0][1] if units and units[0][0] <= start else None
  if metric is None or any(value != metric for _, value in units):
    flags.add("unknown_or_changed_units")
  if not units or end - units[-1][0] > FRESH or any(b[0] - a[0] > FRESH for a, b in pairwise(units)):
    flags.add("car_state_gap")
  if len(between(streams["tx"], start, end)) != 2:
    flags.add("unexpected_transmission_count")
  result = {"units": None if metric is None else "km/h" if metric else "mph"}
  for name, key in (("ES_DashStatus", "dash"), ("Cruise_Status", "status")):
    rows = streams[name]
    before = between(rows, start - FRESH, start)
    initial = before[-1][1] if before else None
    after = between(rows, start + 1, end)
    last_ts, last = before[-1] if before else (start, initial)
    changes = []
    for ts, value in after:
      if ts - last_ts > FRESH:
        flags.add(key + "_gap")
      if not 0 < value < 255:
        flags.add(key + "_invalid_target")
      if value != last:
        changes.append({"ms": (ts - start) / MS, "target": value})
      last_ts, last = ts, value
    if initial is None or not after or end - last_ts > FRESH:
      flags.add(key + "_incomplete")
    if len(changes) > 1:
      flags.add(key + "_multiple_changes")
    result[key] = {"initial": initial, "final": last if after else None, "changes": changes}
  initial = result["dash"]["initial"]
  if initial != result["status"]["initial"]:
    flags.add("baseline_disagreement")
  target = tap_preview(initial, direction, metric) if initial is not None and metric is not None else None
  if target is None or initial is None or initial >= 255:
    flags.add("invalid_baseline")
  reports = [result["dash"], result["status"]]
  if flags:
    outcome = "INCONCLUSIVE"
  elif all(r["final"] == target for r in reports):
    outcome = "MATCH"
    result["latency_ms"] = max(r["changes"][0]["ms"] for r in reports)
  elif all(r["final"] == initial for r in reports):
    outcome = "NO_CHANGE"
  else:
    outcome = "MISMATCH"
  return {**result, "initial": initial, "expected": target, "outcome": outcome, "flags": sorted(flags)}


def analyze(events):
  requests, streams = collect(events)
  used = set()
  for request_id, trace in sorted(requests.items()):
    trace.sort(key=itemgetter("time_ns"))
    stages = {m["stage"]: m for m in trace}
    direction = stages.get("request", stages.get("preview", stages.get("accepted", {}))).get("direction")
    row = {"request_id": request_id, "direction": direction, "queued": stages.get("accepted", {}).get("queued"),
           "trace": trace, "frames": [], "flags": [], "outcome": "INCONCLUSIVE"}
    for m in trace:
      if m["stage"] not in FRAME_TYPES:
        continue
      ref, payload = m["can_ns"], m["payload"]
      tx = next((t for t in between(streams["tx"], ref, ref + FRESH) if t[1] == payload and t not in used), None)
      frame = {"stage": m["stage"], "counter": m["counter"], "send_ns": tx[0] if tx else None, "panda": "missing"}
      row["frames"].append(frame)
      if tx:
        frame["buttons"] = bytes.fromhex(tx[1])[7] & 7
        used.add(tx)
        for ts, data, result in between(streams["echo"], tx[0], ref + FRESH):
          if data == payload:
            frame.update(panda=result, echo_ms=(ts - tx[0]) / MS)
            break
    frames = row["frames"]
    if not frames:
      if "rejected" in stages or "queue_rejected" in stages or row["queued"] is False:
        row["outcome"] = "REJECTED"
      elif "discarded" in stages:
        row["outcome"] = "DISCARDED"
      elif stages.get("preview", {}).get("blocked") and "request" not in stages:
        row["outcome"] = "PREVIEW_ONLY"
      else:
        row["flags"].append("missing_controller_trace")
    else:
      if frames[0]["stage"] == "assertion" and frames[0]["send_ns"]:
        row.update(feedback(streams, frames[0]["send_ns"], direction))
      if [f["stage"] for f in frames] != ["assertion", "release"]:
        row["flags"].append("cancel_or_incomplete_sequence")
      elif [f.get("buttons") for f in frames] != [4 if direction == 1 else 2, 0]:
        row["flags"].append("button_mismatch")
      elif not 0 < frames[1]["send_ns"] - frames[0]["send_ns"] <= WINDOW:
        row["flags"].append("release_timing")
      if "cleanup_confirmed" not in stages or any(stage in stages for stage in ("cleanup_rejected", "timeout", "panda_rejected")):
        row["flags"].append("cleanup_or_echo_unconfirmed")
      if "request" not in stages or not stages["request"]["valid"] or not row["queued"]:
        row["flags"].append("incomplete_request")
      elif (sum(m["stage"] == "request" for m in trace) != 1 or stages["request"]["emitted_ns"] != request_id or
            any(m.get("direction", direction) != direction for m in trace) or "rejected" in stages):
        row["flags"].append("ambiguous_request")
      for frame in frames:
        if frame["panda"] != "returned":
          row["flags"].append(frame["stage"] + ("_" + frame["panda"] if frame["send_ns"] else "_missing_sendcan"))
      if row["flags"]:
        row["outcome"] = "INCONCLUSIVE"
    yield row
  for ts, data in streams["tx"]:
    if (ts, data) not in used and bytes.fromhex(data)[7] & 6:
      yield {"request_id": None, "send_ns": ts, "payload": data, "outcome": "UNATTRIBUTED_ASSERTION"}


def audit(files):
  for _, group in groupby(enumerate(files), key=lambda item: item[1][0] - item[0]):
    events = (event for _, (_, path) in group for event in LogReader(str(path), only_union_types=True))
    yield from analyze(events)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--rlog", nargs="+", required=True, type=Path, help="One local route directory or its full-rate segments")
  parser.add_argument("--json", action="store_true", help="Emit one complete JSON record per request")
  args = parser.parse_args()
  counts = Counter()
  try:
    files = segments(args.rlog)
    for a, b in pairwise(files):
      if b[0] != a[0] + 1:
        print(f"Gap between segments {a[0]} and {b[0]}. Analyzing separately.", file=sys.stderr)
    for row in audit(files):
      counts[row["outcome"]] += 1
      if args.json:
        print(json.dumps(row))
      else:
        frames = " ".join(f"{f['stage']}#{f['counter']}={f['panda']}" for f in row.get("frames", []))
        reasons = [m["reason"] for m in row.get("trace", []) if m.get("reason")]
        reasons += [reason for m in row.get("trace", []) for reason in m.get("reasons", [])]
        fields = [str(row["request_id"] or row.get("send_ns")), {1: "UP", -1: "DOWN"}.get(row.get("direction"), "?"), row["outcome"]]
        if row.get("queued") is not None:
          fields.append(f"queued={row['queued']}")
        if "initial" in row:
          fields.extend([f"{row['initial']}->{row['expected']} {row['units'] or ''}", f"dash={row['dash']['final']} status={row['status']['final']}"])
        if "latency_ms" in row:
          fields.append(f"latency_ms={row['latency_ms']:.1f}")
        print(*fields, frames, *reasons, *row.get("flags", []))
    print(f"{len(files)} segments, {sum(counts.values())} records", dict(counts), file=sys.stderr)
  except (ValueError, OSError) as exc:
    parser.error(str(exc))


if __name__ == "__main__":
  main()
