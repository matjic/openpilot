"""Passive Gen 2 Outback brake observations for the EyeSight monitor."""
import bz2
import heapq
from collections import Counter, deque

from opendbc.can import CANParser
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC, CanBus
from tools.car_porting.subaru_speeds import SpeedMonitor

MS = 1_000_000
FRESH_NS = 350 * MS
WINDOW_NS = 3000 * MS

# One physical stream per message. Ignore Panda transmit echoes and mirrored copies.
STREAMS = {
  (CanBus.main, 0x048): ("Transmission", ("Gear",)),
  (CanBus.main, 0x040): ("Throttle", ("Throttle_Pedal",)),
  (CanBus.main, 0x390): ("Dashlights", ("SEATBELT_FL",)),
  (CanBus.main, 0x3ac): ("BodyInfo", ("DOOR_OPEN_FL",)),
  (CanBus.alt, 0x138): ("Brake_Pressure_L_R", ("Brake_1", "Brake_2")),
  (CanBus.alt, 0x139): ("Brake_Pedal", ("Brake_Pedal", "Brake_Lights")),
  (CanBus.alt, 0x13a): ("Wheel_Speeds", ("FL", "FR", "RL", "RR")),
  (CanBus.alt, 0x13c): ("Brake_Status", ("Brake", "ES_Brake")),
  (CanBus.alt, 0x220): ("ES_Brake", ("Brake_Pressure", "Cruise_Brake_Active", "Cruise_Brake_Lights", "AEB_Status")),
  (CanBus.alt, 0x221): ("ES_Distance", ("Cruise_EPB", "Cruise_Brake_Active", "Cruise_Cancel", "Cruise_Resume")),
  (CanBus.alt, 0x222): ("ES_Status", ("Cruise_Hold", "Brake_Lights")),
  (CanBus.alt, 0x240): ("CruiseControl", ("Cruise_On", "Cruise_Activated")),
  (CanBus.camera, 0x321): ("ES_DashStatus", ("Cruise_State", "Brake_Lights")),
}
TARGETS = {"ES_Distance": "Cruise_EPB", "ES_Status": "Cruise_Hold"}


TIMED = {**TARGETS, "Brake_Pedal": "Brake_Pedal_nonzero", "Brake_Status": "Brake",
         "Wheel_Speeds": "all_wheels_zero", "ES_Brake": "Brake_Pressure_nonzero"}
TIMING_NS = 10_000 * MS


def brake_events(path):
  # The small opendbc rlog schema omits userBookmark. Use the full schema here.
  from openpilot.cereal import log
  import zstandard

  data = path.read_bytes()
  if data.startswith(b"BZh"):
    data = bz2.decompress(data)
  elif data.startswith(b"\x28\xb5\x2f\xfd"):
    with zstandard.ZstdDecompressor().stream_reader(data) as reader:
      data = reader.read()
  for event in log.Event.read_multiple_bytes(data):
    if event.which() in ("can", "userBookmark"):
      yield event


def route_events(files):
  # Loggerd drains each socket separately. Collect the sparse bookmarks across
  # segment boundaries, copying them so they don't retain entire rlog buffers.
  # Leave CAN in recorded order so clock reversals still invalidate the baseline.
  marks = [event.as_builder() for _, path in files for event in brake_events(path) if event.which() == "userBookmark"]
  marks.sort(key=lambda event: event.logMonoTime)
  can = (event for _, path in files for event in brake_events(path) if event.which() == "can")
  yield from heapq.merge(can, marks, key=lambda event: event.logMonoTime)


def decode(name, signals, values):
  # Keep raw DBC counts alongside the predicates used for transition timing.
  if name == "Wheel_Speeds":
    return {"all_wheels_zero": all(values[s] == 0 for s in signals)}
  result = {s: int(values[s]) for s in signals}
  for s in signals:
    if s in ("Brake_Pressure", "Brake_Pedal", "Throttle_Pedal"):
      result[s + "_nonzero"] = values[s] != 0
  return result


class BrakeMonitor:
  def __init__(self):
    self.counts = Counter()
    self.intervals = {}
    self.speeds = SpeedMonitor()
    self.reset()

  def reset(self):
    self.speeds.reset()
    self.parsers = {bus: CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt],
                                   [(name, float("nan")) for (b, _), (name, _) in STREAMS.items() if b == bus], bus)
                    for bus in (CanBus.main, CanBus.alt, CanBus.camera)}
    self.samples = {}
    self.history = deque()
    self.last_transition = {}
    self.last_can = None

  def snapshot(self, now):
    return {name: values if 0 <= now - ts <= FRESH_NS else None
            for name, (ts, values) in self.samples.items()}

  def correlate(self, now, target=None, value=None):
    while self.history and self.history[0][0] < now - WINDOW_NS:
      self.history.popleft()
    for ts, signal, state in self.history:
      if (target is None) == (signal is None) or abs(now - ts) > WINDOW_NS:
        continue
      marker, edge = (now, ts) if target is None else (ts, now)
      self.counts["matches"] += 1
      yield {"event": "bookmark_match", "time_ns": now, "bookmark_ns": marker, "edge_ns": edge,
             "offset_ms": (edge - marker) / MS, "signal": signal or target, "value": state if target is None else value}
    self.history.append((now, target, value))

  def transition(self, now, field, value):
    preceding = {other: {"value": state, "elapsed_ms": (now - ts) / MS}
                 for other, (ts, state) in self.last_transition.items() if other != field and 0 <= now - ts <= TIMING_NS}
    for other, prior in preceding.items():
      if field in TARGETS.values() or other in TARGETS.values():
        key = other, prior["value"], field, value
        dt = prior["elapsed_ms"]
        stats = self.intervals.setdefault(key, {"count": 0, "total": 0., "min_ms": dt, "max_ms": dt})
        stats["count"] += 1
        stats["total"] += dt
        stats["min_ms"] = min(stats["min_ms"], dt)
        stats["max_ms"] = max(stats["max_ms"], dt)
    self.last_transition[field] = now, value
    self.counts["transitions"] += 1
    return {"event": "brake_transition", "time_ns": now, "signal": field, "value": value, "preceding": preceding}

  def summary(self):
    for (before, start, after, end), stats in sorted(self.intervals.items()):
      yield {"event": "brake_timing", "from": before, "from_value": start, "to": after, "to_value": end,
             "count": stats["count"], "min_ms": stats["min_ms"], "max_ms": stats["max_ms"], "mean_ms": stats["total"] / stats["count"]}

  def observe(self, event):
    now = event.logMonoTime
    if event.which() == "userBookmark":
      if event.valid:
        self.counts["bookmarks"] += 1
        yield {"event": "bookmark", "time_ns": now, "context": self.snapshot(now)}
        yield from self.correlate(now)
      return

    if not event.valid or (self.last_can is not None and not 0 <= now - self.last_can <= FRESH_NS):
      self.reset()
      self.counts["gaps"] += 1
      yield {"event": "brake_gap", "time_ns": now}
      if not event.valid:
        return
    self.last_can = now
    for name, field in TIMED.items():
      if name in self.samples and now - self.samples[name][0] > FRESH_NS:
        self.last_transition.pop(field, None)
    updates = []
    asserted = 0
    for frame in event.can:
      key = frame.src, frame.address
      if key not in STREAMS:
        continue
      name, signals = STREAMS[key]
      parser = self.parsers[frame.src]
      if len(frame.dat) != 8 or not parser.update([(now, [(frame.address, frame.dat, frame.src)])]):
        self.counts["rejected"] += 1
        self.speeds.reject(name)
        self.samples.pop(name, None)
        # Invalidate in frame order, including after a valid change in this batch.
        updates.append((frame.src, name, None, None))
        continue
      self.counts[name] += 1
      yield from self.speeds.observe(now, name, parser.vl[name])
      values = decode(name, signals, parser.vl[name])
      if name == "ES_Distance":
        asserted += values["Cruise_EPB"]
      ts, old = self.samples.get(name, (now, None))
      if now - ts > FRESH_NS:
        old = None
      self.samples[name] = now, values
      if values != old:
        updates.append((frame.src, name, old, values))

    if asserted:
      context = self.snapshot(now)
      cruise = context.get("CruiseControl") or {}
      hold = context.get("ES_Status") or {}
      self.counts["EPB_samples"] += asserted
      for field, value in (("Main", cruise.get("Cruise_On")), ("ACC", cruise.get("Cruise_Activated")), ("Hold", hold.get("Cruise_Hold"))):
        self.counts[f"EPB_with_{field}_{value if value is not None else 'unknown'}"] += asserted

    for bus, name, old, values in updates:
      if values is None:
        self.last_transition.pop(TIMED.get(name), None)
        continue
      record = {"event": "brake_signal", "time_ns": now, "bus": bus, "message": name, "initial": old is None, "values": values}
      field = TIMED.get(name)
      if field and old is not None and old[field] != values[field]:
        yield self.transition(now, field, values[field])
      target = TARGETS.get(name)
      if target and old is not None and old[target] != values[target]:
        self.counts[target + "_edges"] += 1
        record.update(edge=target, context={**self.snapshot(now), name: values})
        yield record
        yield from self.correlate(now, target, values[target])
      else:
        yield record
