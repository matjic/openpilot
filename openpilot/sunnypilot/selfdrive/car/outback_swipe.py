"""Outback touchscreen experiment. Only produces a diagnostic label."""
import math

from openpilot.common.constants import CV


class SwipePreview:
  def __init__(self):
    self.start = None
    self.last_y = 0.
    self.last_preview = -1.

  def update(self, event) -> int:
    if event.slot != 0:
      self.start = None
    elif event.left_pressed:
      self.start = event
      self.last_y = event.pos[1]
    elif self.start is not None:
      x, y = self.start.pos
      elapsed = event.t - self.start.t
      if not 0 <= elapsed <= 0.75:
        self.start = None
      elif event.left_released:
        # Release coordinates can be invalid after the touch disappears.
        self.start = None
        dy = self.last_y - y
        if elapsed >= 0.06 and abs(dy) >= 120 and event.t - self.last_preview >= 0.8:
          self.last_preview = event.t
          return 1 if dy < 0 else -1
      elif event.left_down:
        self.last_y = event.pos[1]
        if abs(event.pos[0] - x) > 40:
          self.start = None
    return 0


def tap_preview(speed: int, step: int, metric: bool) -> int | None:
  """Model one stock tap in display units. A held switch is a different experiment."""
  floor = 30 if metric else 20
  if step not in (-1, 1) or speed < floor:
    return None
  target = (speed // 5 + 1) * 5 if step > 0 else ((speed - 1) // 5) * 5
  return target if target >= floor else None


def preview_label(step, cs, metric):
  prefix = "Preview UP" if step > 0 else "Preview DOWN"
  if cs is None or not cs.canValid or cs.canTimeout:
    return f"{prefix} · no data"
  cruise = cs.cruiseState
  if not cruise.enabled or not cruise.available:
    return f"{prefix} · cruise off"
  if (not math.isfinite(cs.vEgo) or cs.vEgo <= 0 or cs.standstill or cruise.standstill
      or cs.brakeHoldActive or cs.parkingBrake or cs.brakePressed or cs.buttonEvents
      or cs.gasPressed or cs.accFaulted or cruise.nonAdaptive or not 0 < cruise.speedCluster * CV.MS_TO_KPH < 255):
    return f"{prefix} · blocked"
  scale, units = (CV.MS_TO_KPH, "km/h") if metric else (CV.MS_TO_MPH, "mph")
  speed = round(cruise.speedCluster * scale)
  target = tap_preview(speed, step, metric)
  if target is None:
    return f"{prefix} · blocked"
  return f"{prefix} · {speed} to {target} {units}"
