"""Read-only Global Gen 2 Outback CAN observations. Never use candidates as vehicle state."""
from opendbc.car.subaru.subarucan import subaru_checksum

FRESH_NS = 250_000_000

# Bus and address select one physical source. Offsets are little-endian except
# the 12-bit Motorola target in Cruise_Status, decoded separately below.
# Keep unsigned raw codes, including unknown codes and zero targets.
FIELDS = {
  (1, 0x32B): (("epb_state_candidate", 24, 3), ("epb_applied_candidate", 35, 1),
               ("avh_enabled_candidate", 45, 1), ("avh_active_candidate", 46, 1)),
  (1, 0x139): (("brake_hold_code", 61, 3),),
  (1, 0x146): (("main_button", 42, 1), ("set_button", 43, 1), ("resume_button", 44, 1)),
  (1, 0x221): (("cruise_epb", 38, 1),),
  (1, 0x222): (("acc_hold", 31, 1),),
  (1, 0x241): (("status_engaged", 55, 1),),
  (0, 0x390): (("units_mph", 24, 1),),
  (2, 0x321): (("dash_target", 40, 8), ("dash_state", 60, 4)),
  (2, 0x322): (("lane_state", 18, 2), ("lane_alert", 32, 5)),
  (2, 0x323): (("infotainment_state", 20, 3),),
}


class Signals:
  """Latest sample per stream, with missing or stale readings represented by None."""

  def __init__(self):
    self.samples: dict[tuple[int, int], tuple[int, bytes]] = {}
    self.last_ns: int | None = None

  def update(self, now_ns: int, frames) -> None:
    if self.last_ns is not None and now_ns < self.last_ns:
      self.samples.clear()
      return
    self.last_ns = now_ns
    for frame in frames:
      key = (frame.src, frame.address)
      if key not in FIELDS:
        continue
      data = frame.dat
      if len(data) != 8 or subaru_checksum(key[1], None, data) != data[0]:
        self.samples.pop(key, None)
      else:
        self.samples[key] = (now_ns, bytes(data))

  def snapshot(self, now_ns: int) -> dict[str, int | None]:
    result: dict[str, int | None] = {}
    for key, fields in FIELDS.items():
      sample = self.samples.get(key)
      data = sample[1] if sample and 0 <= now_ns - sample[0] <= FRESH_NS else None
      raw = int.from_bytes(data, "little") if data else None
      for name, offset, width in fields:
        result[name] = (raw >> offset) & ((1 << width) - 1) if raw is not None else None
      if key == (1, 0x241):
        result["status_target"] = ((data[6] & 0xF) << 8) | data[7] if data else None
    return result
