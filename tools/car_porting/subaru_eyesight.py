"""Observe Gen 2 Outback EyeSight diagnostics, buttons, brake signals and bookmarks."""
import argparse
import json
import sys
from collections import Counter, deque
from pathlib import Path

from opendbc.can import CANParser
from opendbc.car import Bus, uds
from opendbc.car.subaru.values import CAR, DBC, CanBus, GEN2_ES_BUTTONS_DID, GLOBAL_ES_ADDR

from tools.car_porting.subaru_brakes import MS, STREAMS, BrakeMonitor, route_events

RESPONSE_ADDR = uds.get_rx_addr_for_tx_addr(GLOBAL_ES_ADDR)
READ = uds.SERVICE_TYPE.READ_DATA_BY_IDENTIFIER
PORTS = {bytes.fromhex("41b1"): 14, bytes.fromhex("41b2"): 16}
WATCHED = (GEN2_ES_BUTTONS_DID, *PORTS)
MAX_FRAME_GAP_NS = 1_000_000_000


class EyeSightMonitor:
  def __init__(self, bus=CanBus.camera):
    self.bus = bus
    self.counts = Counter()
    self.buttons = CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt], [("Cruise_Buttons", float("nan"))], CanBus.alt)
    self.last_buttons = None
    self.camera = CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt], [("ES_LKAS_State", float("nan"))], CanBus.camera)
    self.last_hud = None
    self.pending = None
    self.reads = []
    self.uncertain_read = False

  def abandon_reply(self):
    if self.pending is not None:
      self.counts["incomplete"] += 1
      self.pending = None

  @property
  def missing_reads(self):
    return self.counts["missing_reads"] + sum(did in WATCHED for _, did in self.reads)

  def expire_reads(self, now):
    active = []
    for start, did in self.reads:
      if now is not None and 0 <= now - start <= MAX_FRAME_GAP_NS:
        active.append((start, did))
      elif did in WATCHED:
        self.counts["missing_reads"] += 1
    if len(active) != len(self.reads):
      self.uncertain_read = bool(active)
    self.reads = active

  def response(self, now, data):
    # Observe existing ISO-TP exchanges only. Never generate flow-control frames.
    if not 1 <= len(data) <= 8:
      self.abandon_reply()
      return None
    kind = data[0] >> 4
    if kind == 2:
      if self.pending is None:
        return None
      last, seq, remaining, did, payload = self.pending
      self.pending = None
      if (data[0] & 0xf) != seq or not 0 <= now - last <= MAX_FRAME_GAP_NS or len(data) < 1 + min(7, remaining):
        self.counts["incomplete"] += 1
        return None
      payload.extend(data[1:1 + remaining])
      if remaining > 7:
        self.pending = now, (seq + 1) % 16, remaining - 7, did, payload
        return None
      return did, bytes(payload)

    self.abandon_reply()
    if kind == 0 and 3 <= data[0] < len(data) and data[1] == READ + 0x40:
      return data[2:4], data[4:1 + data[0]]
    if kind == 1 and len(data) == 8 and data[2] == READ + 0x40:
      size = int.from_bytes(data[:2], "big") & 0xfff
      if size > 7:
        self.pending = now, 1, size - 6, data[3:5], bytearray(data[5:])
    return None

  def observe(self, event):
    if not event.valid:
      self.expire_reads(None)
      self.abandon_reply()
      return
    now = event.logMonoTime
    self.expire_reads(now)
    if self.pending is not None and not 0 <= now - self.pending[0] <= MAX_FRAME_GAP_NS:
      self.abandon_reply()
    for frame in event.can:
      if frame.src == self.bus and frame.address == GLOBAL_ES_ADDR:
        data = frame.dat
        if 3 <= len(data) <= 8 and 0x30 <= data[0] <= 0x32:
          if data[0] == 0x32:
            self.abandon_reply()
          continue
        self.abandon_reply()
        if 4 <= len(data) <= 8 and data[0] == 3 and data[1] == READ:
          did = data[2:4]
          self.reads.append((now, did))
          if did in WATCHED:
            self.counts[f"{did.hex()}_requests"] += 1
            yield {"time_ns": now, "bus": self.bus, "event": "observed_read", "did": did.hex()}
        elif self.reads:
          self.uncertain_read = True
      elif frame.src == self.bus and frame.address == RESPONSE_ADDR:
        self.counts["eyesight_rx_frames"] += 1
        data = frame.dat
        reply = self.response(now, data)
        if reply is not None:
          did, payload = reply
          if not payload:
            self.uncertain_read = bool(self.reads)
            continue
          for index, (_, requested_did) in enumerate(self.reads):
            if requested_did == did:
              del self.reads[index]
              break
          else:
            self.uncertain_read = bool(self.reads)
          if not self.reads:
            self.uncertain_read = False
          if did not in WATCHED:
            continue
          self.counts[f"{did.hex()}_replies"] += 1
          record = {"time_ns": now, "bus": self.bus, "did": did.hex(), "payload": payload.hex()}
          if did == GEN2_ES_BUTTONS_DID:
            self.counts["button_replies"] += 1
          else:
            record["candidate_port"] = PORTS[did]
            # Comparison SSM3 records only. Never use these estimates for button events.
            if len(payload) == 1 and payload[0] <= 50:
              record["candidate_volts"] = payload[0] / 10
          yield record
        elif 4 <= len(data) <= 8 and data[:3] == bytes([3, 0x7f, READ]):
          # A negative response identifies only the service. Attribute it only to a unique read.
          if self.uncertain_read or len(self.reads) > 1:
            if any(did in WATCHED for _, did in self.reads):
              self.counts["ambiguous_responses"] += 1
              yield {"time_ns": now, "bus": self.bus, "event": "ambiguous_response", "nrc": data[3]}
          elif self.reads:
            _, did = self.reads.pop()
            pending = data[3] == 0x78
            if pending:
              self.reads.append((now, did))
            if did in WATCHED:
              status = "response_pending" if pending else "negative_response"
              self.counts[status] += 1
              yield {"time_ns": now, "bus": self.bus, "event": status, "preceding_did": did.hex(), "nrc": data[3]}
        elif self.pending is not None:
          _, _, _, did, _ = self.pending
          self.reads = [(now if requested_did == did else start, requested_did) for start, requested_did in self.reads]
        elif self.reads:
          self.uncertain_read = True
      elif frame.src == CanBus.camera and frame.address == 0x322 and len(frame.dat) == 8:
        if self.camera.update([(now, [(frame.address, frame.dat, frame.src)])]):
          hud = int(self.camera.vl["ES_LKAS_State"]["LKAS_Dash_State"])
          if hud != self.last_hud:
            self.last_hud = hud
            yield {"time_ns": now, "bus": frame.src, "lkas_dash_state": hud}
      elif frame.src == CanBus.alt and frame.address == 0x146 and len(frame.dat) == 8:
        if not self.buttons.update([(now, [(frame.address, frame.dat, frame.src)])]):
          continue
        self.counts["button_frames"] += 1
        values = self.buttons.vl["Cruise_Buttons"]
        pressed = [name for name in ("Main", "Set", "Resume") if values[name]]
        if pressed != self.last_buttons:
          self.last_buttons = pressed
          yield {"time_ns": now, "bus": frame.src, "pressed": pressed}


def live_events():
  from openpilot.cereal import messaging
  sock = messaging.sub_sock("can")
  marks = messaging.sub_sock("userBookmark")
  can = deque()
  bookmarks = deque()
  emitted = None
  while True:
    try:
      event = messaging.recv_one(sock)
    except KeyboardInterrupt:
      yield from sorted([*can, *bookmarks], key=lambda e: e.logMonoTime)
      raise
    if event is None:
      continue
    if can and event.logMonoTime < can[-1].logMonoTime:
      yield from sorted([*can, *bookmarks], key=lambda e: e.logMonoTime)
      can.clear()
      bookmarks.clear()
      emitted = None
    can.append(event)
    bookmarks.extend(messaging.drain_sock(marks))
    # Both sockets are FIFO. Wait for CAN to catch up to queued bookmarks,
    # allowing 100 ms for late delivery from the UI. CAN wins timestamp ties.
    cutoff = event.logMonoTime - 100 * MS
    while can or bookmarks:
      queue = bookmarks if bookmarks and (not can or bookmarks[0].logMonoTime < can[0].logMonoTime) else can
      if queue[0].logMonoTime > cutoff:
        break
      item = queue.popleft()
      if emitted is not None and item.logMonoTime < emitted and queue is bookmarks:
        print("Late bookmark, replay the rlog for accurate context", file=sys.stderr)
      emitted = item.logMonoTime
      yield item


def recorded_events(filename):
  from opendbc.car.logreader import LogReader
  for event in LogReader(filename, only_union_types=True):
    if event.which() == "can":
      yield event


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  source = parser.add_mutually_exclusive_group(required=True)
  source.add_argument("--live", action="store_true", help="Subscribe to local CAN and bookmarks until Ctrl-C")
  source.add_argument("--rlog", nargs="+", help="One route directory or consecutive full-rate rlogs")
  parser.add_argument("--labels", type=Path, help="JSON parking-brake transition labels for offline CAN bit search")
  parser.add_argument("--bus", type=int, choices=(0, 1, 2), default=CanBus.camera, help="EyeSight diagnostic response bus (default 2)")
  args = parser.parse_args()
  search = None
  if args.labels:
    if args.live:
      parser.error("--labels requires a recorded route")
    from tools.car_porting.subaru_brake_bits import BrakeBitSearch
    try:
      search = BrakeBitSearch.load(args.labels)
    except (ValueError, OSError) as exc:
      parser.error(str(exc))
  monitor = EyeSightMonitor(args.bus)
  brakes = BrakeMonitor()
  if args.live:
    events = live_events()
  else:
    from tools.car_porting.subaru_acc import segments
    try:
      files = segments([Path(path) for path in args.rlog])
    except ValueError as exc:
      parser.error(str(exc))
    if files[-1][0] - files[0][0] + 1 != len(files):
      parser.error("Use consecutive segments from one route for bookmark matching")
    events = route_events(files)
  print("Passive only. No diagnostic replies are expected unless another device requests them.", file=sys.stderr)
  try:
    for event in events:
      for record in brakes.observe(event):
        print(json.dumps(record), flush=True)
      if event.which() != "can":
        continue
      if search is not None:
        search.observe(event)
      for record in monitor.observe(event):
        print(json.dumps(record), flush=True)
  except (ValueError, OSError) as exc:
    parser.error(str(exc))
  except KeyboardInterrupt:
    search = None
  print(json.dumps(brakes.speeds.summary()))
  for record in brakes.summary():
    print(json.dumps(record))
  if search is not None:
    try:
      print(json.dumps(search.results()))
    except ValueError as exc:
      parser.error(str(exc))
  print("Brake monitor:", dict(brakes.counts), file=sys.stderr)
  missing = [name for name, _ in STREAMS.values() if not brakes.counts[name]]
  if missing:
    print("Missing brake context:", ", ".join(missing), file=sys.stderr)
  counts = monitor.counts
  for did in WATCHED:
    key = did.hex()
    print(f"DID {key}: {counts[key + '_requests']} observed reads, {counts[key + '_replies']} complete replies", file=sys.stderr)
  print(f"EyeSight RX frames: {counts['eyesight_rx_frames']}, incomplete replies: {counts['incomplete'] + int(monitor.pending is not None)},",
        f"negative responses: {counts['negative_response']}, pending: {counts['response_pending']},",
        f"ambiguous responses: {counts['ambiguous_responses']}, reads without a confirmed reply: {monitor.missing_reads},",
        f"valid cruise button frames: {counts['button_frames']}", file=sys.stderr)


if __name__ == "__main__":
  main()
