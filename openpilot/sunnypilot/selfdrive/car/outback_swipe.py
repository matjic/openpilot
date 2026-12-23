"""Outback touchscreen swipe preview and one-shot adjustment intent handoff.

This module only produces a diagnostic label and a validated direction. It does
not build or transmit vehicle commands.
"""
import math
from dataclasses import dataclass

from opendbc.car import structs
from opendbc.sunnypilot.car.subaru.icbm import SWIPE_FEEDBACK_FRESH_NS, swipe_feedback_fresh
from openpilot.common.constants import CV

REQUEST_SERVICE = "outbackCruiseRequest"
REQUEST_MAX_AGE_NS = 500_000_000

PHYSICAL_SWIPE_BUTTONS = frozenset(("mainCruise", "setCruise", "resumeCruise"))
_BUTTON_VALUES = {int(getattr(structs.CarState.ButtonEvent.Type, name)): name for name in PHYSICAL_SWIPE_BUTTONS}


def _physical_button_name(event) -> str | None:
  button = getattr(event, "type", None)
  if button is None:
    return None
  name = str(button)
  if name in PHYSICAL_SWIPE_BUTTONS:
    return name
  if isinstance(button, int):
    return _BUTTON_VALUES.get(button)
  try:
    return _BUTTON_VALUES.get(int(button))
  except (TypeError, ValueError):
    return None


@dataclass(frozen=True)
class SwipeRequest:
  direction: int
  request_id: int
  emitted_ns: int
  valid: bool = True
  started_ns: int = 0


@dataclass(frozen=True)
class SwipeDecision:
  direction: int | None = None
  reasons: tuple[str, ...] = ()


def make_swipe_request(step: int, now_ns: int, started_ns: int) -> SwipeRequest | None:
  if step not in (-1, 1):
    return None
  return SwipeRequest(step, now_ns, now_ns, started_ns=started_ns)


def parse_swipe_request(msg, valid: bool = True) -> SwipeRequest:
  return SwipeRequest(int(msg.direction), int(msg.requestId), int(msg.emittedNs), bool(valid), int(msg.startedNs))


def vehicle_blockers(cs, cc=None, wheel_button_down: bool = False) -> tuple[str, ...]:
  if cs is None:
    return ("no_data",)

  reasons = []
  cruise = cs.cruiseState
  if not swipe_feedback_fresh(cs):
    reasons.append("invalid_can")
  if cs.outbackSwipeInterrupted:
    reasons.append("interrupted")
  if not cruise.enabled or not cruise.available:
    reasons.append("cruise_inactive")
  if getattr(cruise, "nonAdaptive", False):
    reasons.append("non_adaptive")
  if cs.standstill or cruise.standstill or getattr(cs, "brakeHoldActive", False):
    reasons.append("hold")
  if getattr(cs, "parkingBrake", False):
    reasons.append("parking_brake")
  if not math.isfinite(cs.vEgo) or cs.vEgo <= 0:
    reasons.append("not_moving")
  if cs.brakePressed:
    reasons.append("brake")
  if cs.gasPressed or getattr(cs, "gasPressedAny", False):
    reasons.append("gas")
  if cs.accFaulted:
    reasons.append("fault")
  if wheel_button_down or any(_physical_button_name(event) is not None for event in getattr(cs, "buttonEvents", ()) or ()):
    reasons.append("wheel_button")
  if not 0 < cruise.speedCluster * CV.MS_TO_KPH < 255:
    reasons.append("invalid_target")
  if getattr(cs, "outbackFactoryCancel", False):
    reasons.extend(("cancel", "factory_cancel"))
  if cc is not None and getattr(cc.cruiseControl, "cancel", False):
    reasons.append("cancel")
  return tuple(reasons)


class SwipeRequestConsumer:
  """Validate and consume at most one UI swipe request per recognized release.

  request_id equals the strictly increasing emission timestamp. emitted_ns and now_ns
  use the same host monotonic clock. A new consumer session rejects requests
  started before its first update, and any eligibility interruption rejects
  gestures started before the following uninterrupted eligible period. Control
  readiness and initialization gate every update, including ticks without a
  request.
  """

  def __init__(self, max_age_ns: int = REQUEST_MAX_AGE_NS):
    self.max_age_ns = max_age_ns
    self.started_ns: int | None = None
    self.last_ns: int | None = None
    self.epoch_started_ns: int | None = None
    self.eligible_prev = False
    self.last_request_id: int | None = None
    self.wheel_buttons_down = set()

  def update(self, now_ns: int, cs, cc=None, request: SwipeRequest | None = None, *,
             car_control_ready: bool = True, initialized: bool = True) -> SwipeDecision:
    first = self.started_ns is None or (self.last_ns is not None and now_ns < self.last_ns)
    if first:
      # First update or monotonic time regression. Never carry history across restart.
      self.started_ns = now_ns
      self.epoch_started_ns = None
      self.eligible_prev = False
      self.last_request_id = None
      self.wheel_buttons_down.clear()
    elif self.last_ns is not None and now_ns - self.last_ns > SWIPE_FEEDBACK_FRESH_NS:
      # No continuous observation across a stalled control loop. Keep the
      # duplicate watermark and held-button history intact.
      self.eligible_prev = False
    self.last_ns = now_ns

    if cs is not None:
      for event in getattr(cs, "buttonEvents", ()) or ():
        button = _physical_button_name(event)
        if button is None:
          continue
        if getattr(event, "pressed", True):
          self.wheel_buttons_down.add(button)
        else:
          self.wheel_buttons_down.discard(button)

    # Button events make this whole update ineligible, including a complete tap
    # whose press and release arrive together and leave no held button behind.
    blockers = list(vehicle_blockers(cs, cc, bool(self.wheel_buttons_down)))
    if not initialized:
      blockers.append("not_initialized")
    if not car_control_ready:
      blockers.append("control_not_ready")
    blockers = tuple(dict.fromkeys(blockers))
    eligible = not blockers
    if eligible and not self.eligible_prev:
      self.epoch_started_ns = self.started_ns if first else now_ns
    elif not eligible:
      self.epoch_started_ns = None
    self.eligible_prev = eligible

    if request is None:
      return SwipeDecision()

    basic_reasons = []
    if not request.valid:
      basic_reasons.append("invalid_message")
    if request.direction not in (-1, 1):
      basic_reasons.append("invalid_direction")
    if request.request_id <= 0:
      basic_reasons.append("invalid_id")
    if basic_reasons:
      return SwipeDecision(None, tuple(basic_reasons))

    if request.emitted_ns > now_ns:
      return SwipeDecision(None, ("future",))
    if request.request_id != request.emitted_ns:
      return SwipeDecision(None, ("invalid_id",))
    if request.started_ns <= 0 or not 60_000_000 <= request.emitted_ns - request.started_ns <= 750_000_000:
      return SwipeDecision(None, ("invalid_start",))
    if self.last_request_id is not None and request.request_id <= self.last_request_id:
      return SwipeDecision(None, ("duplicate",))
    self.last_request_id = request.request_id

    reasons = []
    if request.emitted_ns < self.started_ns:
      reasons.append("before_start")
    elif now_ns - request.emitted_ns > self.max_age_ns:
      reasons.append("stale")
    if self.epoch_started_ns is None or request.started_ns < self.epoch_started_ns:
      reasons.append("before_engagement")
    reasons.extend(blockers)
    if not reasons:
      speed, factory_metric = _factory_speed(cs)
      if tap_preview(speed, request.direction, factory_metric) is None:
        reasons.append("unreachable_target")
    reasons = tuple(dict.fromkeys(reasons))
    if reasons:
      return SwipeDecision(None, reasons)
    return SwipeDecision(request.direction)


class SwipePreview:
  MIN_TRAVEL = 120

  def __init__(self):
    self.start = None
    self.last_y = 0.
    self.last_preview = -1.

  def cancel(self):
    self.start = None
    self.last_y = 0.

  def update(self, event) -> int:
    if event.slot != 0:
      self.cancel()
    elif event.left_pressed:
      self.start = event
      self.last_y = event.pos[1]
    elif self.start is not None:
      x, y = self.start.pos
      elapsed = event.t - self.start.t
      if not 0 <= elapsed <= 0.75:
        self.cancel()
      elif event.left_released:
        # Release coordinates can be invalid after the touch disappears.
        dy = self.last_y - y
        self.cancel()
        if elapsed >= 0.06 and abs(dy) >= self.MIN_TRAVEL and event.t - self.last_preview >= 0.8:
          self.last_preview = event.t
          return 1 if dy < 0 else -1
      elif event.left_down:
        self.last_y = event.pos[1]
        if abs(event.pos[0] - x) > 40:
          self.cancel()
    return 0


def _factory_speed(cs) -> tuple[int, bool]:
  factory_metric = bool(getattr(cs.cruiseState, "speedClusterMetric", False))
  scale = CV.MS_TO_KPH if factory_metric else CV.MS_TO_MPH
  return round(cs.cruiseState.speedCluster * scale), factory_metric


def tap_preview(speed: int, step: int, metric: bool) -> int | None:
  """Model one stock tap in factory units. A held switch is a different experiment."""
  floor = 30 if metric else 20
  if step not in (-1, 1) or speed < floor:
    return None
  target = (speed // 5 + 1) * 5 if step > 0 else ((speed - 1) // 5) * 5
  return target if target >= floor else None


def preview_blockers(step, cs, cc=None) -> tuple[str, ...]:
  reasons = vehicle_blockers(cs, cc)
  if not reasons:
    speed, factory_metric = _factory_speed(cs)
    if tap_preview(speed, step, factory_metric) is None:
      reasons = ("unreachable_target",)
  return reasons


def make_preview_request(step: int, cs, metric: bool, emitted_ns: int, cc=None, *, started_ns: int) -> SwipeRequest | None:
  # metric selects display units only; factory reachability comes from CarState.
  if cc is None or preview_blockers(step, cs, cc):
    return None
  return make_swipe_request(step, emitted_ns, started_ns)


def preview_label(step, cs, metric, cc=None):
  prefix = "Preview UP" if step > 0 else "Preview DOWN"
  if cs is None or not swipe_feedback_fresh(cs):
    return f"{prefix} · no data"
  reasons = preview_blockers(step, cs, cc)
  if "cruise_inactive" in reasons:
    return f"{prefix} · cruise off"
  if reasons:
    return f"{prefix} · blocked"
  speed, factory_metric = _factory_speed(cs)
  target = tap_preview(speed, step, factory_metric)
  if factory_metric != metric:
    conversion = CV.KPH_TO_MPH if factory_metric else CV.MPH_TO_KPH
    speed = round(speed * conversion)
    target = round(target * conversion)
  units = "km/h" if metric else "mph"
  return f"{prefix} · {speed} to {target} {units}"
