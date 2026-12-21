"""Passive comparison of the resolver, map and reported vehicle limits."""
import math

from openpilot.common.constants import CV


def _limit(mps, factor):
  if 0 < mps * CV.MS_TO_KPH < 255:
    return round(mps * factor) or None
  return None


def _distance(meters):
  return round(meters, 1) if math.isfinite(meters) and meters >= 0 else None


def limit_snapshot(plan, live_map, cs_sp, metric, plan_valid, map_valid, car_valid):
  """Caller supplies service freshness and validity. A missing value never implies a blank factory display."""
  factor = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
  plan_valid = plan_valid and plan is not None
  map_valid = map_valid and live_map is not None
  car_valid = car_valid and cs_sp is not None

  source = resolved = distance = None
  if plan_valid:
    resolver = plan.speedLimit.resolver
    source = str(resolver.source)
    if resolver.speedLimitValid and source in ("car", "map"):
      distance = _distance(resolver.distToSpeedLimit)
      if distance is not None:
        resolved = _limit(resolver.speedLimit, factor)

  current = upcoming = upcoming_distance = writer_ms = None
  if map_valid:
    writer_ms = live_map.speedLimitSourceUnixMillis or None
    if live_map.speedLimitValid:
      current = _limit(live_map.speedLimit, factor)
    if live_map.speedLimitAheadValid:
      upcoming_distance = _distance(live_map.speedLimitAheadDistance)
      if upcoming_distance is not None:
        upcoming = _limit(live_map.speedLimitAhead, factor)

  return {
    "limit_units": "km/h" if metric else "mph",
    "limit_plan_valid": plan_valid, "limit_map_valid": map_valid, "limit_car_valid": car_valid,
    "limit_source": source, "limit_resolved": resolved, "limit_ahead_m": distance if resolved is not None else None,
    "limit_car": _limit(cs_sp.speedLimit, factor) if car_valid else None,
    "limit_map": current, "limit_map_ahead": upcoming, "limit_map_ahead_m": upcoming_distance if upcoming is not None else None,
    "limit_map_writer_ms": writer_ms,
  }
