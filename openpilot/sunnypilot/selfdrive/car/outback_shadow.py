"""Read-only Outback target comparison. No controller, CAN, or parameter access."""
import math

from openpilot.common.constants import CV

# Observation thresholds only. No vehicle or button timing is inferred.
GAP_NS = 250_000_000
GUARD_NS = 500_000_000


class Shadow:
  def __init__(self):
    self.last_ns = None
    self.metric = None
    self.down: set[str] = set()
    self.guard_until = 0
    self.intervened = False
    self.baseline = None

  def update(self, now_ns, cs, cc, plan, metric, valid, manual=False):
    """Call on every carState. The caller checks source freshness and transport validity."""
    reasons = []
    if self.last_ns is None:
      self.guard_until = now_ns + GUARD_NS
    elif not 0 < now_ns - self.last_ns <= GAP_NS:
      reasons.append("gap")
    self.last_ns = now_ns
    if self.metric is not None and self.metric != metric:
      reasons.append("units_changed")
    self.metric = metric
    units = ("km/h" if metric else "mph") if metric is not None else None
    factor = CV.MS_TO_KPH if metric else CV.MS_TO_MPH

    def display(speed):
      return (round(speed * factor) or None) if units and 0 < speed * CV.MS_TO_KPH < 255 else None

    cruise = cs.cruiseState
    control = cc.cruiseControl
    cluster = display(cruise.speedCluster)
    planner = display(plan.vTarget)
    source = str(plan.longitudinalPlanSource)
    limit = plan.speedLimit.resolver
    limit_source = str(limit.source)
    posted = display(limit.speedLimit) if limit.speedLimitValid and limit_source in ("map", "car") else None

    # Stock cruise usually feeds its own target back to the planner. Compare a
    # separate hypothetical limit in that case without claiming Assist is active.
    goal = goal_source = None
    if source in ("sccVision", "sccMap", "speedLimitAssist"):
      goal, goal_source = planner, source
    elif source == "cruise" and posted and limit.distToSpeedLimit == 0:
      goal, goal_source = display(limit.speedLimitFinal), "hypothetical_" + limit_source

    for event in cs.buttonEvents:
      key = str(event.type)
      if key in ("accelCruise", "decelCruise", "resumeCruise", "setCruise", "cancel", "mainCruise"):
        manual = True
        if event.pressed:
          self.down.add(key)
        else:
          self.down.discard(key)

    for name, condition in (("invalid", not valid or not cs.canValid or cs.canTimeout), ("units_unknown", units is None),
                            ("fault", cs.accFaulted), ("brake_hold", cs.brakeHoldActive or cs.parkingBrake),
                            ("invalid_planner", not math.isfinite(plan.vTarget) or plan.vTarget < 0),
                            ("inactive", not cruise.available or not cruise.enabled or not cc.enabled),
                            ("conventional", cruise.nonAdaptive), ("hold", cruise.standstill),
                            ("stopped", cs.standstill or not math.isfinite(cs.vEgo) or cs.vEgo <= 0),
                            ("brake", cs.brakePressed), ("gas", cs.gasPressed), ("cancel", control.cancel),
                            ("resume", control.resume), ("override", control.override), ("manual", manual or self.down)):
      if condition:
        reasons.append(name)

    floor = 30 if metric else 20
    delta = goal - cluster if goal is not None and cluster is not None else None
    reachable = (delta == 0 or goal % 5 == 0) if delta is not None and min(cluster, goal) >= floor else None
    # Hypothetical endpoints only. A held switch may affect engagement or HOLD.
    tap = fine = None
    if reachable is not None:
      tap = (cluster // 5 + 1) * 5 if delta > 0 else ((cluster - 1) // 5) * 5 if delta < 0 else cluster
      fine = cluster + (delta > 0) - (delta < 0)
    if reasons:
      self.guard_until = now_ns + GUARD_NS
      self.intervened = True
      self.baseline = None
    if now_ns < self.guard_until:
      reasons.append("guard")
    if not cluster or cluster < floor:
      reasons.append("invalid_cluster")
    if goal is None:
      reasons.append("no_goal")
    elif goal < floor:
      reasons.append("below_floor")
    elif reachable is False:
      reasons.append("unreachable_tap")

    if self.intervened:
      # A cached goal following an intervention cannot establish new intent.
      # Require a different, reachable value in the same display units.
      if self.baseline is None and valid and cs.canValid and goal is not None:
        self.baseline = goal
      if reasons or self.baseline == goal:
        reasons.append("unchanged_goal")
      else:
        self.intervened = False

    decision = "suppress" if reasons else "increase" if delta > 0 else "decrease" if delta < 0 else "equal"
    return {"units": units, "cluster": cluster, "planner": planner, "source": source, "posted": posted,
            "limit_source": limit_source, "goal": goal, "goal_source": goal_source, "delta": delta,
            "tap_reachable": reachable, "tap_model": tap, "fine_model": fine,
            "decision": decision, "reasons": ",".join(reasons)}
