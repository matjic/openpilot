"""Screen full-rate Outback CAN against independently labeled parking-brake changes."""
import json
from bisect import bisect_left
from collections import defaultdict

import numpy as np
from opendbc.can.dbc import DBC as Database
from opendbc.car import Bus
from opendbc.car.subaru.values import CAR, DBC
from tools.car_porting.subaru_brakes import MS

RADIUS = 1500 * MS
TOLERANCE = 1000 * MS
MAX_INTERVAL = 250 * MS


class BrakeBitSearch:
  def __init__(self, labels):
    if not isinstance(labels, list) or len(labels) < 4:
      raise ValueError("Supply at least two apply and two release labels")
    self.times = []
    self.states = []
    for row in labels:
      if not isinstance(row, dict) or type(row.get("time_ns")) is not int or row["time_ns"] < 0 or row.get("state") not in ("applied", "released"):
        raise ValueError("Each label needs integer time_ns and state applied or released")
      t, state = row["time_ns"], row["state"] == "applied"
      if self.times and (t - self.times[-1] <= 2 * RADIUS or self.states[-1] == state):
        raise ValueError("Labels must alternate in time order more than three seconds apart")
      self.times.append(t)
      self.states.append(state)
    self.last = None
    self.windows = [defaultdict(bytearray) for _ in labels]

  @classmethod
  def load(cls, path):
    return cls(json.loads(path.read_text()))

  def observe(self, event):
    now = event.logMonoTime
    i = bisect_left(self.times, now - RADIUS)
    if self.last is not None and now < self.last:
      raise ValueError("CAN time reversed during label search")
    self.last = now
    if i == len(self.times) or now < self.times[i] - RADIUS:
      return
    if not event.valid:
      raise ValueError(f"Invalid CAN batch near label {i + 1}")
    stamp = now.to_bytes(8, "little")
    for frame in event.can:
      if frame.src in (0, 1, 2) and frame.dat:
        self.windows[i][frame.src, frame.address, len(frame.dat)] += stamp + frame.dat

  def results(self):
    dbc = Database(DBC[CAR.SUBARU_OUTBACK][Bus.pt])
    eligible = 0
    candidates = []
    for key in sorted(set.intersection(*(set(w) for w in self.windows))):
      bus, address, size = key
      valid = np.ones(size * 8, dtype=bool)
      offsets = []
      polarity = None
      for t, applied, window in zip(self.times, self.states, self.windows, strict=True):
        rows = np.frombuffer(window[key], dtype=np.uint8).reshape(-1, size + 8)
        times = rows[:, :8].copy().view("<i8").ravel() - t
        if times[0] > -RADIUS + MAX_INTERVAL or times[-1] < RADIUS - MAX_INTERVAL or np.any(np.diff(times) > MAX_INTERVAL):
          break
        bits = np.unpackbits(rows[:, 8:], axis=1, bitorder="little")
        changes = bits[1:] != bits[:-1]
        edge = times[changes.argmax(axis=0) + 1]
        valid &= (changes.sum(axis=0) == 1) & (np.abs(edge) <= TOLERANCE)
        inverted = bits[-1] != applied
        if polarity is None:
          polarity = inverted
        valid &= inverted == polarity
        offsets.append(edge)
      else:
        eligible += 1
        msg = dbc.addr_to_msg.get(address)
        for bit in np.flatnonzero(valid).tolist():
          mask = (1 << bit).to_bytes(size, "little")
          fields = [s.name for s in msg.sigs.values() if s.get_raw_value(mask)] if msg and msg.size == size else []
          if any(field.upper() in ("COUNTER", "CHECKSUM") for field in fields):
            continue
          candidates.append({"bus": bus, "address": hex(address), "length": size, "bit": bit,
                             "applied_value": int(not polarity[bit]), "dbc_fields": fields,
                             "offsets_ms": [int(row[bit]) / MS for row in offsets]})
    if not eligible:
      raise ValueError("No continuous CAN stream covers every label. Check route and device timestamps")
    return {"event": "brake_bit_search", "labels": len(self.times), "eligible_streams": eligible, "candidates": candidates}
