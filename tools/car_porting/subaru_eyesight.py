#!/usr/bin/env python3
"""Observe Gen 2 EyeSight button diagnostics and compare with ordinary Outback CAN."""
import argparse
import json
import sys
from collections import Counter

from opendbc.can import CANParser
from opendbc.car import Bus, uds
from opendbc.car.subaru.values import CAR, DBC, CanBus, GEN2_ES_BUTTONS_DID, GLOBAL_ES_ADDR

RESPONSE_ADDR = uds.get_rx_addr_for_tx_addr(GLOBAL_ES_ADDR)
BUTTON_RESPONSE = bytes([uds.SERVICE_TYPE.READ_DATA_BY_IDENTIFIER + 0x40]) + GEN2_ES_BUTTONS_DID
MAX_FRAME_GAP_NS = 1_000_000_000


class EyeSightMonitor:
  def __init__(self, bus=CanBus.camera):
    self.bus = bus
    self.counts = Counter()
    self.buttons = CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt], [("Cruise_Buttons", float("nan"))], CanBus.alt)
    self.last_buttons = None
    self.pending = None

  def response(self, now, data):
    # Observe existing ISO-TP exchanges only. Never generate flow-control frames.
    if not 1 <= len(data) <= 8:
      if self.pending is not None:
        self.counts["incomplete"] += 1
      self.pending = None
      return None
    kind = data[0] >> 4
    if kind == 2:
      if self.pending is None:
        return None
      last, seq, remaining, payload = self.pending
      self.pending = None
      if (data[0] & 0xf) != seq or not 0 <= now - last <= MAX_FRAME_GAP_NS or len(data) < 1 + min(7, remaining):
        self.counts["incomplete"] += 1
        return None
      payload.extend(data[1:1 + remaining])
      if remaining > 7:
        self.pending = now, (seq + 1) % 16, remaining - 7, payload
        return None
      return bytes(payload)

    if self.pending is not None:
      self.counts["incomplete"] += 1
      self.pending = None
    if kind == 0 and 3 < data[0] < len(data) and data[1:4] == BUTTON_RESPONSE:
      return data[4:1 + data[0]]
    if kind == 1 and len(data) == 8 and data[2:5] == BUTTON_RESPONSE:
      size = int.from_bytes(data[:2], "big") & 0xfff
      if size > 7:
        self.pending = now, 1, size - 6, bytearray(data[5:])
    return None

  def observe(self, event):
    if not event.valid:
      if self.pending is not None:
        self.counts["incomplete"] += 1
        self.pending = None
      return
    now = event.logMonoTime
    for frame in event.can:
      if frame.src == self.bus and frame.address == RESPONSE_ADDR:
        self.counts["eyesight_rx_frames"] += 1
        payload = self.response(now, frame.dat)
        if payload is not None:
          self.counts["button_replies"] += 1
          yield {"time_ns": now, "bus": self.bus, "did": GEN2_ES_BUTTONS_DID.hex(), "payload": payload.hex()}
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
  from cereal import messaging
  sock = messaging.sub_sock("can")
  while True:
    event = messaging.recv_one(sock)
    if event is not None:
      yield event


def recorded_events(filename):
  import bz2
  from pathlib import Path

  import zstandard
  from cereal import log

  # The release branch's minimal opendbc schema omits Event.valid.
  data = Path(filename).read_bytes()
  if data.startswith(b"BZh"):
    data = bz2.decompress(data)
  elif data.startswith(b"\x28\xb5\x2f\xfd"):
    with zstandard.ZstdDecompressor().stream_reader(data) as reader:
      data = reader.read()

  for event in log.Event.read_multiple_bytes(data):
    if event.which() == "can":
      yield event


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  source = parser.add_mutually_exclusive_group(required=True)
  source.add_argument("--live", action="store_true", help="Subscribe to the local can service until Ctrl-C")
  source.add_argument("--rlog", help="Path to a full-rate rlog, including .bz2 or .zst")
  parser.add_argument("--bus", type=int, choices=(0, 1, 2), default=CanBus.camera, help="EyeSight diagnostic response bus (default 2)")
  args = parser.parse_args()
  monitor = EyeSightMonitor(args.bus)
  events = live_events() if args.live else recorded_events(args.rlog)
  print("Passive only. No diagnostic replies are expected unless another device requests them.", file=sys.stderr)
  try:
    for event in events:
      for record in monitor.observe(event):
        print(json.dumps(record), flush=True)
  except KeyboardInterrupt:
    pass
  counts = monitor.counts
  print(f"EyeSight RX frames: {counts['eyesight_rx_frames']}, DID 1130 replies: {counts['button_replies']}, " +
        f"incomplete replies: {counts['incomplete'] + int(monitor.pending is not None)}, " +
        f"valid cruise button frames: {counts['button_frames']}", file=sys.stderr)


if __name__ == "__main__":
  main()
