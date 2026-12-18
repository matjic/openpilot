"""Score generic ICBM intent against recorded Gen 2 Outback inputs, offline only."""
import argparse
import bz2
import json
import math
import sys
from collections import Counter
from pathlib import Path

import zstandard
from opendbc.can import CANParser
from opendbc.car import Bus
from opendbc.car.structs import car
from opendbc.car.subaru.values import CAR, DBC, CanBus
from openpilot.cereal import custom, log
from openpilot.common.constants import CV
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.controller import (
  IntelligentCruiseButtonManagement, SendButtonState,
)
from tools.car_porting.subaru_acc import MESSAGES, MS, segments

SIGNALS = {**MESSAGES, (CanBus.main, 0x390): ("Dashlights", ("UNITS",))}
PLAN = "longitudinalPlanSP"
SOURCES = ("carState", "carControl", PLAN, *(name for name, _ in SIGNALS.values()))
SWITCHES = ("Cruise_Buttons", "ES_Distance")
DIRECTION = {SendButtonState.increase: "increase", SendButtonState.decrease: "decrease", SendButtonState.none: "none"}
# Analysis windows only. No vehicle timeout or switch timing is inferred.
FRESH_MS = 250
GUARD_MS = 500
PROGRESS_MS = 1500


def finite(value):
  return value if value is not None and math.isfinite(value) else None


def modeled_step(speed, goal, step):
  """Synthetic feedback after one comparison, assuming ordinary moving ACC."""
  if speed == goal:
    return speed
  return (speed // step + 1) * step if speed < goal else ((speed - 1) // step) * step


def new_probe():
  # Private counterfactual configuration. Never use the recorded carParamsSP as a builder.
  probe = IntelligentCruiseButtonManagement(car.CarParams(pcmCruise=True), custom.CarParamsSP(pcmCruiseSpeed=False))
  probe.cruise_button_timers = dict.fromkeys(probe.cruise_button_timers, 0)
  return probe


class Shadow:
  def __init__(self):
    self.parsers = {bus: CANParser(DBC[CAR.SUBARU_OUTBACK][Bus.pt],
                                   [(name, float("nan")) for (b, _), (name, _) in SIGNALS.items() if b == bus], bus)
                    for bus in {b for b, _ in SIGNALS}}
    self.values = {}
    self.seen = {}
    self.invalid = set()
    self.edges = []
    self.down = set()
    self.probe = new_probe()
    self.previous = None
    self.guard = {}
    self.blocked_goal = None
    self.cancel_seen = False
    self.units = None
    self.last_direction = None
    self.progress = None

  def receive(self, now, name, value, valid=True):
    if not valid:
      self.invalid.add(name)
      return
    self.invalid.discard(name)
    if name == "carControl" and value.cruiseControl.cancel:
      self.cancel_seen = True
    old = self.values.get(name)
    if name in SWITCHES and old is not None:
      for key, pressed in value.items():
        if old[key] != pressed:
          self.edges.append((now, name, key, bool(pressed)))
    self.values[name] = value
    self.seen[name] = now

  def observe_can(self, event):
    now = event.logMonoTime
    if not event.valid:
      self.invalid.update(name for name, _ in SIGNALS.values())
      return
    for f in event.can:
      if (f.src, f.address) not in SIGNALS:
        continue
      name, fields = SIGNALS[f.src, f.address]
      parser = self.parsers[f.src]
      if len(f.dat) != 8 or not parser.update([(now, [(f.address, f.dat, f.src)])]):
        self.invalid.add(name)
        continue
      self.receive(now, name, {k: int(parser.vl[name][k]) for k in fields})

  def history(self, now, direction, cluster, goal, reasons):
    if direction in (None, "none"):
      self.progress = None
      if direction is None or cluster == goal:
        self.last_direction = None
      return
    if self.last_direction and direction != self.last_direction:
      reasons.append("reversal")
    if self.progress is None or direction != self.last_direction:
      self.progress = now, cluster
    start, best = self.progress
    if (cluster > best if direction == "increase" else cluster < best):
      self.progress = now, cluster
    elif now - start >= PROGRESS_MS * MS:
      reasons.append("no_progress")
    self.last_direction = direction

  def interventions(self, now, cs, goal, units, hold, fresh_goal, reasons):
    cruise = cs.cruiseState
    transitions = []
    if self.previous is None:
      self.guard["startup"] = now
    else:
      enabled, held = self.previous
      if cruise.enabled and not enabled:
        transitions.append("reengagement")
      if held and not hold:
        transitions.append("hold_exit")
    self.previous = cruise.enabled, hold
    if units in (0, 1):
      if self.units is not None and units != self.units:
        transitions.append("units_changed")
        self.last_direction = self.progress = None
      self.units = units
    if self.cancel_seen:
      transitions.append("cancellation")
      self.cancel_seen = False
    cruise_edge = bool(self.edges)
    for b in cs.buttonEvents:
      key = str(b.type)
      self.edges.append((now, "carState", key, b.pressed))
      if b.type.raw not in self.probe.cruise_button_timers:
        continue
      cruise_edge = True
      if b.pressed:
        self.down.add(key)
      else:
        self.down.discard(key)
    if cruise_edge or self.down or any(any(self.values.get(k, {}).values()) for k in SWITCHES):
      transitions.append("manual")
    for key in transitions:
      self.guard[key] = now
    reasons.extend(k for k, t in self.guard.items() if now - t < GUARD_MS * MS)
    # Repeated publication of the same rounded goal cannot establish new intent.
    if transitions:
      self.blocked_goal = (goal, units) if fresh_goal else (None, None)
    if self.blocked_goal is not None:
      if fresh_goal and self.blocked_goal == (None, None):
        self.blocked_goal = goal, units
      # A transient goal while other inputs are incoherent must not unlock the old goal.
      if fresh_goal and not reasons and self.blocked_goal != (goal, units):
        self.blocked_goal = None
      else:
        reasons.append("unchanged_goal")

  @staticmethod
  def feedback(cs, cc, status, dash, cluster, units, floor, reasons):
    cruise = cs.cruiseState
    control = cc.cruiseControl if cc is not None else None
    for reason, condition in (("invalid_can", not cs.canValid), ("unavailable", not cruise.available), ("inactive", not cruise.enabled),
                              ("hold", cruise.standstill), ("standstill", cs.standstill), ("brake", cs.brakePressed),
                              ("gas", cs.gasPressed), ("conventional", cruise.nonAdaptive or dash.get("Conventional_Cruise") == 1)):
      if condition:
        reasons.append(reason)
    if dash.get("Conventional_Cruise") not in (0, 1) or dash.get("Cruise_State") not in (0, 1, 2, 3):
      reasons.append("unknown_mode")
    if dash.get("Cruise_State") in (1, 3):
      reasons.append("dash_hold")
    if dash.get("Cruise_State") == 2:
      reasons.append("ready")
    if status.get("Cruise_Set_Speed") is None or dash.get("Cruise_Set_Speed") is None:
      reasons.append("missing_target")
    if control is not None:
      if not cc.enabled:
        reasons.append("disabled")
      reasons.extend(k for k in ("override", "cancel", "resume") if getattr(control, k))
    if status.get("Cruise_Activated") != cruise.enabled or dash.get("Cruise_Activated_Dash") != cruise.enabled:
      reasons.append("activation_disagreement")
    speeds = [s for s in (cluster, status.get("Cruise_Set_Speed"), dash.get("Cruise_Set_Speed")) if s is not None]
    if any(s < 0 for s in speeds):
      reasons.append("negative_feedback")
    if 0 in speeds:
      reasons.append("zero_feedback")
    if len(set(speeds)) > 1:
      reasons.append("feedback_disagreement")
    if units in (0, 1) and any(0 < s < floor for s in speeds):
      reasons.append("feedback_below_floor")
    if cluster and cluster != dash.get("Cruise_Set_Speed") and units in (0, 1):
      other = CV.MS_TO_MPH if units == 0 else CV.MS_TO_KPH
      if round(cruise.speedCluster * other) == dash.get("Cruise_Set_Speed"):
        reasons.append("unit_mismatch")

  def decide(self, now, cs, valid=True):
    if "carState" in self.seen and now - self.seen["carState"] > FRESH_MS * MS:
      self.probe = new_probe()
      self.guard["startup"] = now
      self.last_direction = self.progress = None
      self.down.clear()
    self.receive(now, "carState", cs, valid)
    ages = {k: (now - self.seen[k]) / MS if k in self.seen else None for k in SOURCES}
    reasons = []
    for key, age in ages.items():
      if key in self.invalid:
        reasons.append(f"invalid.{key}")
      if age is None:
        reasons.append(f"missing.{key}")
      elif age < 0:
        reasons.append(f"future.{key}")
      elif age > FRESH_MS:
        reasons.append(f"stale.{key}")

    cc = self.values.get("carControl")
    control = cc.cruiseControl if cc is not None else None
    plan = self.values.get(PLAN)
    source = str(plan.longitudinalPlanSource) if plan is not None else None
    target = plan.vTarget if plan is not None else None
    cruise = cs.cruiseState
    status = self.values.get("Cruise_Status", {})
    dash = self.values.get("ES_DashStatus", {})
    units = self.values.get("Dashlights", {}).get("UNITS")
    metric = units == 0
    factor = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
    floor = 30 if metric else 20
    cluster = goal = direction = None
    if units not in (0, 1):
      reasons.append("unknown_units")
    if not math.isfinite(cs.vEgo) or cs.vEgo <= 0:
      reasons.append("invalid_speed")
    if target is not None and not math.isfinite(target):
      reasons.append("invalid_goal")
    if not math.isfinite(cruise.speedCluster):
      reasons.append("invalid_cluster")
    if units in (0, 1):
      if math.isfinite(cruise.speedCluster):
        cluster = round(cruise.speedCluster * factor)
      if target is not None and math.isfinite(target):
        goal = round(target * factor)
        if goal < floor:
          reasons.append("goal_below_floor")
        if cc is not None and valid and cluster is not None:
          self.probe.run(cs, cc, plan, metric)
          direction = DIRECTION[self.probe.cruise_button]
    if direction is None:
      self.probe = new_probe()

    hold = cruise.standstill or dash.get("Cruise_State") in (1, 3)
    fresh_goal = goal is not None and goal >= floor and all(k not in self.invalid and 0 <= ages[k] <= FRESH_MS for k in (PLAN, "Dashlights"))
    self.feedback(cs, cc, status, dash, cluster, units, floor, reasons)
    models = {}
    if cluster is not None and goal is not None and min(cluster, goal) >= floor:
      for name, step in (("tap", 5), ("one_unit", 1)):
        models[name] = {"reachable": goal == cluster or goal % step == 0, "next": modeled_step(cluster, goal, step)}
      if not models["tap"]["reachable"]:
        reasons.append("unreachable_tap")
    # Only a reachable new goal may clear the intervention latch.
    self.interventions(now, cs, goal, units, hold, fresh_goal, reasons)
    self.history(now, direction, cluster, goal, reasons)
    proposed = direction in ("increase", "decrease")
    risks = []
    if proposed:
      risks.extend(k for k in ("manual", "reversal") if k in reasons)
      if direction == "increase":
        if not cruise.enabled:
          risks.append("resume")
        if hold:
          risks.append("hold_release")
    edges, self.edges = self.edges, []
    return {
      "decision": "suppress" if reasons else direction, "risks": risks, "models": models,
      "cluster": cluster, "target_error": goal - cluster if goal is not None and cluster is not None else None,
      "source_ns": self.seen.copy(), "source_valid": {k: k in self.seen and k not in self.invalid for k in SOURCES},
      "time_ns": now, "age_ms": ages, "signals": {k: self.values.get(k) for k, _ in SIGNALS.values()},
      "units": {0: "km/h", 1: "mph"}.get(units), "available": cruise.available, "engaged": cruise.enabled, "hold": cruise.standstill,
      "standstill": cs.standstill, "speed_mps": finite(cs.vEgo), "cluster_mps": finite(cruise.speedCluster), "can_valid": cs.canValid,
      "brake": cs.brakePressed, "gas": cs.gasPressed, "edges": edges, "controls_enabled": cc.enabled if cc is not None else None,
      "control": {k: getattr(control, k) for k in ("override", "cancel", "resume")} if control is not None else None,
      "goal_mps": finite(target), "goal": goal, "source": source, "direction": direction, "suppress": bool(reasons), "reasons": reasons,
    }


def read_segment(path):
  data = path.read_bytes()
  if data.startswith(b"BZh"):
    data = bz2.decompress(data)
  elif data.startswith(b"\x28\xb5\x2f\xfd"):
    with zstandard.ZstdDecompressor().stream_reader(data) as stream:
      data = stream.read()
  events = [e for e in log.Event.read_multiple_bytes(data) if e.which() in ("can", "carState", "carControl", PLAN, "carParams")]
  if any(e.which() == "carParams" and e.carParams.carFingerprint != CAR.SUBARU_OUTBACK for e in events):
    raise ValueError("Expected SUBARU_OUTBACK")
  return sorted(events, key=lambda e: e.logMonoTime)


def replay(files):
  last = index = None
  for number, path in files:
    if index is None or number != index + 1:
      shadow = Shadow()
      last = None
    index = number
    for e in read_segment(path):
      kind, now = e.which(), e.logMonoTime
      if kind == "carParams":
        continue
      if last is not None and not 0 <= now - last <= FRESH_MS * MS:
        shadow = Shadow()
      last = now
      if kind == "can":
        shadow.observe_can(e)
      elif kind == "carState":
        yield shadow.decide(now, e.carState, e.valid)
      else:
        shadow.receive(now, kind, getattr(e, kind), e.valid)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--rlog", type=Path, required=True, nargs="+")
  args = parser.parse_args()
  counts, blocked, false_intent = Counter(), Counter(), Counter()
  risks, errors = Counter(), Counter()
  for row in replay(segments(args.rlog)):
    counts[row["direction"] or "unknown"] += 1
    blocked.update(row["reasons"])
    risks.update(row["risks"])
    if row["direction"] in ("increase", "decrease"):
      errors[f'{row["target_error"]} {row["units"]}'] += 1
      if row["suppress"]:
        counts["false_intent"] += 1
        false_intent.update(row["reasons"])
    print(json.dumps(row, allow_nan=False))
  if not counts:
    parser.error("No carState samples")
  print(json.dumps({"proposal_risks": risks, "proposal_errors": errors, "decisions": counts,
                    "suppression": blocked, "false_intent_by_reason": false_intent}), file=sys.stderr)


if __name__ == "__main__":
  main()
