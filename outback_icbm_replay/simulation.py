"""Synthetic set-speed feedback only. No recording, vehicle dynamics or output bus."""
from collections import Counter
from heapq import heappop, heappush

from opendbc.car.structs import car
from opendbc.sunnypilot.car.subaru.icbm import SubaruICBMReplay
from openpilot.cereal import custom
from openpilot.common.constants import CV
from tools.car_porting.subaru_icbm_shadow import MS, PLAN, Shadow, modeled_step

TAP_LAG, HOLD_LAG = 3, 6
FIRST, REPEAT = 76, 75

DROPS = {"drop_dash", "drop_status", "drop_plan"}
EVENTS = DROPS | {"set", "resume", "brake", "gas", "cancel", "hold", "disengage"}
BUTTONS = {"set": "setCruise", "resume": "resumeCruise"}


def observe(shadow, tick, metric, dash, status, plan, active, edges):
  now = tick * 10 * MS
  hold = "hold" in active
  enabled = "disengage" not in active
  cs = car.CarState(canValid=True, vEgo=0 if hold else 12, standstill=hold,
                     brakePressed="brake" in active, gasPressed="gas" in active)
  cs.cruiseState.available = True
  cs.cruiseState.enabled = enabled
  cs.cruiseState.standstill = hold
  cs.cruiseState.speedCluster = dash * (CV.KPH_TO_MS if metric else CV.MPH_TO_MS)
  cs.buttonEvents = [car.CarState.ButtonEvent(type=BUTTONS[name], pressed=down) for name, down in edges]
  cc = car.CarControl(enabled=True)
  cc.cruiseControl.cancel = "cancel" in active
  shadow.receive(now, "carControl", cc)
  if "drop_plan" not in active:
    shadow.receive(now, PLAN, plan)
  shadow.receive(now, "Dashlights", {"UNITS": int(not metric)})
  if "drop_status" not in active:
    shadow.receive(now, "Cruise_Status", {"Cruise_Set_Speed": status, "Cruise_Activated": int(enabled)})
  if "drop_dash" not in active:
    shadow.receive(now, "ES_DashStatus", {"Cruise_Set_Speed": dash, "Cruise_Activated_Dash": int(enabled),
                                       "Conventional_Cruise": 0, "Cruise_State": 3 if hold else 0})
  shadow.receive(now, "Cruise_Buttons", {"Set": int("set" in active), "Resume": int("resume" in active), "Main": 0})
  shadow.receive(now, "ES_Distance", {"Cruise_Set": int("set" in active), "Cruise_Resume": int("resume" in active),
                                     "Cruise_Cancel": int("cancel" in active)})
  return shadow.decide(now, cs)


def simulate(start, goal, *, metric=False, model="tap", guarded=False, ticks=300, delay=10, retarget=None,
             tap_lag=TAP_LAG, hold_lag=HOLD_LAG, first=FIRST, repeat=REPEAT, release=2, events=(), abortable=True):
  """One private probe. Events are (name, start tick, duration) tuples."""
  floor = 30 if metric else 20
  if start < floor or min(ticks, delay, first, repeat) < 1 or min(tap_lag, hold_lag, release) < 0:
    raise ValueError("Check start speed, positive periods and nonnegative lags")
  if retarget is not None and not 0 < retarget[0] < ticks:
    raise ValueError("Retarget tick must fall inside the simulation")
  for name, begin, duration in events:
    if name not in EVENTS or not 0 <= begin < ticks or duration < 0 or (duration == 0 and name not in BUTTONS):
      raise ValueError("Invalid event name, start tick or duration")
  if guarded and model == "one_unit":
    raise ValueError("Ideal one-unit feedback is an unguarded comparison only")
  adaptive = model == "adaptive"
  if adaptive and not guarded:
    raise ValueError("Adaptive selection requires the observer")
  step = {"tap": 5, "one_unit": 1, "sustained": 1, "adaptive": 5}[model]
  sustained = model == "sustained"
  factor = CV.KPH_TO_MS if metric else CV.MPH_TO_MS
  shadow = Shadow()
  plan = custom.LongitudinalPlanSP(vTarget=goal * factor)
  dash = status = target = start
  pending = previous = held = release_at = last = None
  reports = []
  visible_dash = start
  policy = SubaruICBMReplay()
  delivered_after_intervention = wrong_way = new_during_driver = 0
  intervened = False
  trace = []
  risks = Counter()
  reversals = overshoots = interrupted = 0
  prior = set()
  for tick in range(ticks):
    if retarget is not None and tick == retarget[0]:
      goal = retarget[1]
      plan = custom.LongitudinalPlanSP(vTarget=goal * factor)
      previous = None
    active = {name for name, begin, duration in events if begin <= tick < begin + duration}
    edges = [(name, name in active) for name in BUTTONS if (name in active) != (name in prior)]
    for name, begin, duration in events:
      if tick == begin and duration == 0:
        edges.extend(((name, True), (name, False)))
    prior = active
    intervention = bool(active - DROPS or edges)
    if pending and intervention:
      intervened = True
    aborted = guarded and abortable and pending is not None and intervention
    if aborted:
      interrupted += 1
      held = release_at = pending = None
      policy.reset()
    if release_at == tick:
      held = release_at = pending = None
      policy.reset()
    delivered = None
    if pending is not None and tick == pending[0]:
      delivered = pending[1]
      delivered_after_intervention += intervened
      wrong_way += (delivered - target) * (goal - target) <= 0
      updated = pending[1]
      overshoots += target == goal or (target - goal) * (updated - goal) < 0
      target = updated
      # Only the lagging channel has queued reports. When the input model changes,
      # its new immediate sample supersedes all of them, including ties at this tick.
      immediate_channel = "status" if sustained else "dash"
      if reports and reports[0][1] == immediate_channel:
        reports.clear()
      if sustained:
        status = target
        heappush(reports, (tick + hold_lag, "dash", target))
      else:
        dash = target
        heappush(reports, (tick + (0 if model == "one_unit" else tap_lag), "status", target))
      pending = None
    while reports and reports[0][0] <= tick:
      _, channel, value = heappop(reports)
      if channel == "dash":
        dash = value
      else:
        status = value

    if "drop_dash" not in active:
      visible_dash = dash
    row = observe(shadow, tick, metric, visible_dash, status, plan, active, edges)
    observed_status = (row["signals"]["Cruise_Status"] or {}).get("Cruise_Set_Speed")
    risks.update(row["risks"])
    direction = row["decision"] if guarded else row["direction"]
    assessment = None
    if adaptive:
      assessment = policy.assess(proposal=row["direction"], goal=row["goal"], dash=row["cluster"],
                                 status=observed_status, metric=metric, reasons=tuple(row["reasons"]), held=held)
      direction = assessment.direction
      if held is None and pending is None and assessment.model is not None:
        sustained = assessment.model == "sustained"
        step = 1 if sustained else 5
    elif guarded and sustained and not set(row["reasons"]) - {"unreachable_tap"}:
      direction = row["direction"]
    if sustained and held and direction != held and release_at is None:
      if release:
        release_at = tick + release
      else:
        held = pending = None
        policy.reset()
    applied = None
    new_press = False
    command = held or direction
    if pending is None and command in ("increase", "decrease"):
      sign = 1 if command == "increase" else -1
      updated = max(floor, modeled_step(target, target + sign, step))
      if updated != target:
        period = (repeat if held else first) if sustained else delay
        pending = tick + period, updated
        new_press = held is None
        new_during_driver += new_press and intervention
        intervened = intervention or (not new_press and intervened)
        if assessment is not None and new_press:
          policy.started(assessment)
        if sustained:
          held = command
        applied = command
        reversals += previous is not None and previous != command
        previous = command
    point = {"speed": visible_dash, "status": observed_status, "plant_target": target, "delivered": delivered,
             "received_goal": row["goal"], "awaiting": policy.awaiting, "goal": goal, "proposal": row["direction"], "decision": row["decision"],
             "reasons": row["reasons"], "scheduled": applied, "strategy": direction, "held": held, "release_at": release_at,
             "new_press": new_press, "events": sorted(active), "edges": edges, "aborted": aborted, "risks": row["risks"]}
    if assessment is not None:
      point["policy_model"] = assessment.model
      point["policy_reasons"] = list(assessment.reasons)
    if point != last:
      trace.append({"tick": tick, **point})
    last = point
  return {"mode": "synthetic", "units": "km/h" if metric else "mph", "model": model, "guarded": guarded,
          "ticks": ticks, "delay_ticks": delay, "tap_lag": tap_lag, "hold_lag": hold_lag, "first": first,
          "repeat": repeat, "release": release, "trace": trace, "pending": pending, "reports": sorted(reports),
          "new_during_driver": new_during_driver, "abortable": abortable, "after_intervention": delivered_after_intervention, "wrong_way": wrong_way,
          "error": goal - target, "overshoots": overshoots, "reversals": reversals, "aborted": interrupted,
          "proposal_risks": dict(risks),
          "settled": visible_dash == observed_status == target == goal == row["goal"] and not reports
                     and pending is None and held is None and row["direction"] == "none" and not active}
