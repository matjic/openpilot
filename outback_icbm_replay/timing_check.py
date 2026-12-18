"""Offline timing cross-check using only the recorded fields of december16.jsonl.

Hold out each drive for taps. Only drive one has sustained presses, so hold out
each whole press there. The 500 ms cutoff labels samples for analysis only.
All times refer to recorded messages, not physical switch operation.
"""
import json
from itertools import pairwise
from pathlib import Path
from statistics import mean, median

DASH, ECM = "ES_DashStatus", "Cruise_Status"


def times(press, channel):
  return [t for t, _ in press["observed"][channel]]


def tap_offsets(press):
  dash, = times(press, DASH)
  status, = times(press, ECM)
  return dash - press["duration_ms"], status - press["duration_ms"], status - dash


def tap_fold(train, test):
  # Median offsets from Cruise_Buttons release and inter-stream lag are separate estimates.
  fit = [median(values) for values in zip(*map(tap_offsets, train), strict=True)]
  observed = list(map(tap_offsets, test))
  return {
    "presses": len(test),
    **{key: {"training_median_ms": round(predicted, 2),
             "test_median_ms": round(median(values), 2),
             "test_mae_ms": round(mean(abs(predicted - x) for x in values), 2)}
       for key, predicted, values in zip(("dash_minus_release", "ecm_minus_release", "ecm_minus_dash"),
                                         fit, zip(*observed, strict=True), strict=True)},
  }


def hold_fold(train, test):
  status = times(train, ECM)
  period = median(b - a for a, b in pairwise(status))
  lag = median(d - s for d, s in zip(times(train, DASH), status, strict=True))
  count = max(0, 1 + int((test["duration_ms"] - status[0]) // period))
  result = {"test_index": test["index"], "predicted_steps": count, "observed_steps": len(times(test, ECM))}
  for key, offset in ((DASH, lag), (ECM, 0)):
    actual = times(test, key)
    if len(actual) == count and count:
      result[key + "_mae_ms"] = round(mean(abs(status[0] + i * period + offset - t) for i, t in enumerate(actual)), 2)
  return result


def check(path):
  active = [p for line in path.read_text().splitlines() if (p := json.loads(line)["recorded"])["category"] == "active"]
  taps = [p for p in active if p["duration_ms"] < 500 and times(p, DASH)]
  holds = [p for p in active if p["duration_ms"] >= 500]
  routes = sorted({p["route"] for p in taps})
  if len(routes) != 2 or len(holds) != 2:
    raise ValueError("Expected two drives with changed taps and two sustained presses in total")
  return {
    "active_without_timing": len(active) - len(taps) - len(holds),
    "taps_by_test_drive": {r: tap_fold([p for p in taps if p["route"] != r], [p for p in taps if p["route"] == r])
                           for r in routes},
    "sustained_by_test_press": [hold_fold(holds[1-i], p) for i, p in enumerate(holds)],
  }


if __name__ == "__main__":
  print(json.dumps(check(Path(__file__).with_name("december16.jsonl")), indent=2))
