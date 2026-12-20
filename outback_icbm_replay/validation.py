"""Offline comparison for the December 16 and December 20 Outback captures (mph)."""
import argparse
import json
import math
import sys
from bisect import bisect_right
from collections import Counter
from itertools import pairwise
from pathlib import Path
from statistics import mean

from tools.car_porting.subaru_acc import MS, SPEEDS, analyze, changes, segments
from tools.car_porting.subaru_icbm_shadow import FRESH_MS, PLAN, Shadow, modeled_step, read_segment
from outback_icbm_replay.simulation import FIRST, HOLD_LAG, REPEAT, TAP_LAG, simulate

ROUTES = ("00000000--14a0789a18", "00000001--d02f5932ef")


def windows(root, capture="dec16"):
  if capture == "dec20":
    files = segments([root])
    if [index for index, _ in files] != list(range(38)):
      raise ValueError("Expected all 38 numbered segments for December 20")
    yield from _route_windows(files[0][1].parent.name.rpartition("--")[0], files)
    return
  if capture != "dec16":
    raise ValueError("Unknown capture")
  for route, count in zip(ROUTES, (14, 15), strict=True):
    files = segments(root.glob(f"{route}--*"))
    if [index for index, _ in files] != list(range(count)):
      raise ValueError(f"Expected all {count} numbered segments for {route}")
    yield from _route_windows(route, files)


def _route_windows(route, files):
  times, states = [], []
  manual = {}
  shadow = Shadow()

  def events():
    for _, path in files:
      for e in read_segment(path):
        if e.which() == "can":
          shadow.observe_can(e)
          yield e
        elif e.which() in ("carControl", PLAN):
          shadow.receive(e.logMonoTime, e.which(), getattr(e, e.which()), e.valid)
        elif e.which() == "carState":
          row = shadow.decide(e.logMonoTime, e.carState, e.valid)
          for t, source, button, down in row["edges"]:
            if source == "Cruise_Buttons" and down:
              manual[t, button] = "manual" in row["reasons"] and row["decision"] == "suppress"
          if not e.valid:
            continue
          cs = e.carState
          times.append(e.logMonoTime)
          states.append((cs.cruiseState.enabled, cs.cruiseState.standstill, cs.vEgo, cs.standstill,
                         cs.gasPressed, cs.brakePressed, cs.canValid, cs.cruiseState.nonAdaptive))

  stream = list(changes(events(), Counter()))
  if not times or any(a > b for a, b in pairwise(times)):
    raise ValueError(f"Missing or out-of-order carState in {route}")
  presses = [p for p in analyze(iter(stream)) if p["kind"] == "press"]
  for i, press in enumerate(presses):
    t = press["time_ns"]
    if press["release_ns"] is None:
      raise ValueError(f"Incomplete press in {route} at {t}")
    stop = press["release_ns"] + 750 * MS
    if i + 1 < len(presses):
      stop = min(stop, presses[i+1]["time_ns"])
    if stop > times[-1] or any(name == "gap" and t - 50 * MS <= now < stop for now, name, _ in stream):
      raise ValueError(f"Incomplete observation window in {route} at {t}")
    idx = bisect_right(times, t - 50 * MS) - 1
    if idx < 0 or t - times[idx] > FRESH_MS * MS:
      raise ValueError("Missing pre-press state")
    enabled, hold, speed, stopped, gas, brake, valid, conventional = states[idx]
    category = "inactive" if not enabled else "hold" if hold else "active"
    observed = {k: [] for k in SPEEDS}
    last = press["before"].copy()
    for now, name, data in stream:
      if name in SPEEDS and t <= now < stop and last[name] != data["Cruise_Set_Speed"]:
        last[name] = data["Cruise_Set_Speed"]
        observed[name].append((round((now - t) / MS, 3), last[name]))
    end = bisect_right(times, min(stop - 1, t + 500 * MS)) - 1
    if times[end] < t or min(stop - 1, t + 500 * MS) - times[end] > FRESH_MS * MS:
      raise ValueError(f"Missing post-press state in {route} at {t}")
    if (t, press["button"]) not in manual:
      raise ValueError(f"Missing manual edge in {route} at {t}")
    yield {"manual_suppressed": manual[t, press["button"]],
           "hold_exit": hold and not states[end][1], "engagement": not enabled and states[end][0],
           "route": route, "index": i, "time_ns": t, "button": press["button"], "duration_ms": press["duration_ms"],
           "category": category, "speed": speed, "stopped": stopped, "gas": gas, "brake": brake, "valid": valid, "conventional": conventional,
           "before": press["before"], "observed": observed}


def predict(window):
  """Open-loop manual input, independent of observed endpoints and controller proposals."""
  start = window["before"]["ES_DashStatus"]
  direction = 1 if window["button"] == "Resume" else -1
  duration = window["duration_ms"]
  result = {k: [] for k in SPEEDS}
  sustained = duration >= FIRST * 10
  speed = start
  for time in (range(FIRST * 10, int(duration) + 1, REPEAT * 10) if sustained else [duration]):
    updated = max(20, modeled_step(speed, speed + direction, 1 if sustained else 5))
    if speed == updated:
      break
    speed = updated
    result["Cruise_Status"].append((time if sustained else time + TAP_LAG * 10, speed))
    result["ES_DashStatus"].append((time + HOLD_LAG * 10 if sustained else time, speed))
  return result


def compare(window):
  reasons = []
  if window["category"] != "active":
    reasons.append(window["category"])
  if window["speed"] is None or not math.isfinite(window["speed"]):
    reasons.append("invalid_speed")
  elif window["speed"] <= 0 or window["stopped"]:
    reasons.append("standstill")
  reasons.extend(k for k in ("gas", "brake", "conventional") if window[k])
  if not window["valid"]:
    reasons.append("invalid_can")
  if window["category"] == "active" and any(not isinstance(window["before"].get(k), int) or window["before"][k] < 20 for k in SPEEDS):
    reasons.append("invalid_baseline")
  if len(set(window["before"].values())) != 1:
    reasons.append("feedback_disagreement")
  window = window.copy()
  result = {"manual_suppressed": window.pop("manual_suppressed"), "recorded": window, "excluded": reasons}
  if "invalid_speed" in reasons:
    window["speed"] = None
  if window["category"] != "active" or set(reasons) - {"standstill", "gas", "brake"}:
    return result
  if any(not isinstance(value, int) or value < 20 for updates in window["observed"].values() for _, value in updates):
    reasons.append("invalid_feedback")
    return result
  predicted = predict(window)
  result["predicted"] = predicted
  errors = {}
  for key, actual in window["observed"].items():
    if [v for _, v in predicted[key]] == [v for _, v in actual]:
      errors[key] = [round(p[0] - a[0], 3) for p, a in zip(predicted[key], actual, strict=True)]
  result["sequence_match"] = len(errors) == len(SPEEDS)
  result["timing_error_ms"] = errors
  if reasons:
    return result
  start = window["before"]["ES_DashStatus"]
  observed = window["observed"]["ES_DashStatus"]
  endpoint = observed[-1][1] if observed else start
  goals = {"retrospective": endpoint}
  if abs(endpoint - start) == 5:
    goals["intermediate"] = start + (2 if endpoint > start else -2)
  result["experiments"] = {}
  for scenario, goal in goals.items():
    scores = {}
    for name, model, guarded in (("generic", "tap", False), ("guarded", "tap", True),
                                 ("selective", "sustained" if goal % 5 else "tap", True)):
      run = simulate(start, goal, model=model, guarded=guarded, ticks=600)
      scores[name] = {k: run[k] for k in ("model", "settled", "error", "overshoots", "reversals")}
    result["experiments"][scenario] = {"goal": goal, "scores": scores}
  return result


def summarize(rows):
  rows = list(rows)
  categories = Counter()
  strategies = {}
  timing = {key: [] for key in SPEEDS}
  for row in rows:
    categories[row["recorded"]["category"]] += 1
    for key, errors in row.get("timing_error_ms", {}).items():
      timing[key].extend(map(abs, errors))
    for scenario, experiment in row.get("experiments", {}).items():
      for name, score in experiment["scores"].items():
        counts = strategies.setdefault(scenario, {}).setdefault(name, Counter())
        counts["runs"] += 1
        counts["settled"] += score["settled"]
        counts["absolute_error_sum"] += abs(score["error"])
        for key in ("overshoots", "reversals"):
          counts[key] += score[key]
  outcomes = Counter({key: sum(r["recorded"][key] for r in rows) for key in ("hold_exit", "engagement")})
  outcomes["manual_suppressed"] = sum(r["manual_suppressed"] for r in rows)
  return {"categories": categories, "observations": outcomes, "sequence_matches": sum(r.get("sequence_match", False) for r in rows),
          "timing": {k: {"changes": len(v), "mae_ms": round(mean(v), 2) if v else None} for k, v in timing.items()},
          "strategies": strategies}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path)
  parser.add_argument("--capture", choices=("dec16", "dec20"), default="dec16")
  args = parser.parse_args()
  rows = [compare(w) for w in windows(args.root, args.capture)]
  for row in rows:
    print(json.dumps(row, allow_nan=False))
  print(json.dumps(summarize(rows)), file=sys.stderr)
