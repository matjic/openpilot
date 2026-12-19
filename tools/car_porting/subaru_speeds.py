"""Passive comparison of Gen 2 Outback speed reports in recorded frame order."""
from collections import Counter
from math import ceil

MAX_AGE_NS = 50_000_000


class SpeedMonitor:
  def __init__(self):
    self.counts = Counter()
    self.errors_mmps = Counter()
    self.by_speed = {}
    self.total_delta = self.total_abs = 0.
    self.peak = None
    self.max_wheel_mps = None
    self.reset()

  def reset(self):
    self.wheel = None
    self.last_sample = None

  def reject(self, name):
    if name == "Wheel_Speeds":
      self.wheel = None
      self.counts["rejected_wheel"] += 1
    elif name == "Brake_Pedal":
      self.counts["rejected_pedal"] += 1

  def observe(self, now, name, values):
    if name == "Wheel_Speeds":
      self.counts["wheel_frames"] += 1
      self.wheel = now, sum(values[key] for key in ("FL", "FR", "RL", "RR")) / 4 / 3.6
      return
    if name != "Brake_Pedal":
      return
    self.counts["pedal_frames"] += 1
    if self.wheel is None:
      self.counts["missing_wheel"] += 1
      return
    ts, wheel = self.wheel
    if not 0 <= now - ts <= MAX_AGE_NS:
      self.counts["stale_wheel"] += 1
      return

    pedal = values["Speed"] / 3.6
    delta = pedal - wheel
    error = abs(delta)
    self.counts["pairs"] += 1
    if self.max_wheel_mps is None or wheel > self.max_wheel_mps:
      self.max_wheel_mps = wheel
    self.total_delta += delta
    self.total_abs += error
    self.errors_mmps[round(error * 1000)] += 1
    band = "stopped" if wheel == 0 else "0_to_2" if wheel < 2 else "2_to_20" if wheel < 20 else "20_plus"
    stats = self.by_speed.setdefault(band, {"pairs": 0, "max_abs_mps": 0.})
    stats["pairs"] += 1
    stats["max_abs_mps"] = max(stats["max_abs_mps"], error)
    zero_mismatch = (pedal == 0) != (wheel == 0)
    if zero_mismatch:
      self.counts["pedal_zero_only" if pedal == 0 else "wheels_zero_only"] += 1
    if error > 2:
      self.counts["over_2_mps"] += 1
    peak = self.peak is None or error > abs(self.peak["delta_mps"])
    emit = zero_mismatch or error > 2 or self.last_sample is None or now - self.last_sample >= 1_000_000_000
    if peak or emit:
      sample = {"time_ns": now, "wheel_age_ms": (now - ts) / 1e6, "wheel_mps": wheel, "pedal_mps": pedal,
                "delta_mps": delta, "zero_mismatch": zero_mismatch}
      if peak:
        self.peak = sample
      if emit:
        self.last_sample = now
        yield {"event": "speed_sample", **sample}

  def percentile(self, fraction):
    # Nearest rank, with bounded storage even during a long live session.
    rank = ceil(self.counts["pairs"] * fraction)
    for error, count in sorted(self.errors_mmps.items()):
      rank -= count
      if rank <= 0:
        return error / 1000
    return None

  def summary(self):
    n = self.counts["pairs"]
    keys = ("wheel_frames", "pedal_frames", "rejected_wheel", "rejected_pedal", "missing_wheel", "stale_wheel",
            "pairs", "pedal_zero_only", "wheels_zero_only", "over_2_mps")
    return {"event": "speed_summary", **{key: self.counts[key] for key in keys},
            "mean_delta_mps": self.total_delta / n if n else None, "mean_abs_mps": self.total_abs / n if n else None,
            "p50_abs_mps": self.percentile(.5), "p99_abs_mps": self.percentile(.99),
            "peak": self.peak, "max_wheel_mps": self.max_wheel_mps, "by_wheel_mps": self.by_speed}
