"""Paired offline experiments. Timing ranges are synthetic stress inputs."""
import argparse
import json
import random
from collections import Counter
from pathlib import Path

from outback_icbm_replay.simulation import BUTTONS, DROPS, EVENTS, simulate

PROFILES = ("timing", "loss", "retarget", "reverse", "extend", "driver", "early", "committed", "combined")


def cases(seed, count):
  rng = random.Random(seed)
  for index in range(count):
    start = 45
    sign = rng.choice((-1, 1))
    goal = start + sign * (5 if index % 2 else rng.randint(1, 4))
    other = start - sign * (rng.randint(1, 4) if index % 2 else 5)
    delay, first = rng.randint(4, 30), rng.randint(55, 95)
    due = 50 + (delay if goal % 5 == 0 else first)
    common = {"start": start, "goal": goal, "metric": bool(index % 4 < 2), "ticks": 600,
              "delay": delay, "first": first, "repeat": rng.randint(40, 90), "release": rng.randint(0, 55),
              "hold_lag": rng.randint(0, 35), "tap_lag": rng.randint(0, 35)}
    button = rng.choice(sorted(EVENTS - DROPS))
    driver = (button, due - rng.randint(0, 3), 0 if button in BUTTONS and rng.random() < 0.5 else rng.randint(1, 50))
    loss = [(rng.choice(sorted(DROPS)), due - 4, rng.randint(10, 95))]
    if index % 3 == 0:
      loss = [("drop_dash", due - 2, 55), ("drop_status", due - 2, 55)]
    change = (due + rng.randint(-4, 4), other)
    for profile in PROFILES:
      args = common.copy()
      if profile in ("retarget", "combined"):
        args["retarget"] = change
      elif profile == "reverse":
        args["retarget"] = (change[0], 2 * start - goal)
      elif profile == "extend":
        args["retarget"] = (change[0], goal + sign * 5)
      args["events"] = loss.copy() if profile in ("loss", "combined") else []
      if profile in ("driver", "committed", "combined"):
        args["events"].append(driver)
      if profile == "early":
        args["events"].append((button, 51, driver[2]))
      args["abortable"] = profile not in ("early", "committed", "combined")
      yield index, profile, args


def evaluate(args, adaptive):
  model = "adaptive" if adaptive else "sustained" if args["goal"] % 5 else "tap"
  run = simulate(**args, model=model, guarded=True)
  failures = ("wrong_way", "overshoots", "reversals", "after_intervention", "new_during_driver")
  clean = run["settled"] and not any(run[k] for k in failures)
  return {"clean": clean, **{k: run[k] for k in ("settled", "error", *failures)}}


def experiment(seed, count):
  totals = {p: {s: Counter() for s in ("fixed", "adaptive")} for p in PROFILES}
  runs = []
  for index, profile, args in cases(seed, count):
    result = {"index": index, "profile": profile, "inputs": args}
    for strategy, counts in totals[profile].items():
      score = evaluate(args, strategy == "adaptive")
      result[strategy] = score
      counts.update({k: int(bool(v)) for k, v in score.items() if k != "error"})
    runs.append(result)
  return {"seed": seed, "pairs_per_profile": count, "runs_with_outcome": totals, "runs": runs}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--seed", type=int, default=20261216)
  parser.add_argument("--count", type=int, default=32)
  parser.add_argument("--output", type=Path)
  args = parser.parse_args()
  if args.count < 1:
    parser.error("Expected a positive number of cases")
  report = experiment(args.seed, args.count)
  if args.output:
    args.output.write_text(json.dumps(report, indent=2) + "\n")
  report.pop("runs")
  print(json.dumps(report, indent=2))
