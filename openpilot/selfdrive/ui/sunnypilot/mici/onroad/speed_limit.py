"""Read-only posted limit for the compact HUD."""
import math
from typing import NamedTuple

from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.common import Mode


class LimitSign(NamedTuple):
  value: int
  ahead: bool
  warning: bool


def limit_sign(state, speed: float) -> LimitSign | None:
  mode = state.speed_limit_mode
  if mode not in (Mode.information, Mode.warning, Mode.assist):
    return None
  sm = state.sm
  for service in ("longitudinalPlanSP", "carState"):
    if not state.received_since_started(service) or not sm.valid[service] or not sm.alive[service]:
      return None

  resolver = sm["longitudinalPlanSP"].speedLimit.resolver
  if not resolver.speedLimitValid or resolver.source == "none" or not 0 < resolver.speedLimit * CV.MS_TO_KPH < 255:
    return None
  if not math.isfinite(resolver.distToSpeedLimit) or resolver.distToSpeedLimit < 0:
    return None

  factor = CV.MS_TO_KPH if state.is_metric else CV.MS_TO_MPH
  value = round(resolver.speedLimit * factor)
  if value <= 0:
    return None
  ahead = resolver.distToSpeedLimit > 0
  threshold = resolver.speedLimitFinal * factor
  warning = (mode >= Mode.warning and not ahead and math.isfinite(speed) and math.isfinite(threshold)
             and threshold > 0 and round(speed) > round(threshold))
  return LimitSign(value, ahead, warning)
