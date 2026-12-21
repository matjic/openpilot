"""Extract passive Outback observer snapshots from one full-rate rlog route."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from tools.car_porting.subaru_acc import segments
from tools.car_porting.subaru_infotainment import read_events

TOPIC = "customReservedRawData0"


def extract(events, summary):
  previous = None
  decisions, reasons = Counter(), Counter()
  summary.update(records=0, missing=0, gaps=0, resets_or_repeats=0, decisions=decisions, reasons=reasons,
                 invalid=0, unreadable=0, unsupported_version=0)
  for event in events:
    if event.which() != TOPIC:
      continue
    try:
      row = json.loads(event.customReservedRawData0)
      json.dumps(row, allow_nan=False)
    except (ValueError, RecursionError):
      summary["unreadable"] += 1
      continue
    if not isinstance(row, dict) or row.get("type") != "outback_observer":
      continue
    if type(row.get("version")) is not int or row["version"] != 1:
      summary["unsupported_version"] += 1
      continue
    if (not event.valid or any(type(row.get(k)) is not int or row[k] < 0 for k in ("time_ns", "seq"))
        or any(not isinstance(row.get(k), dict) for k in ("shadow", "signals", "limits"))
        or not isinstance(row["shadow"].get("decision"), str)
        or not isinstance(row["shadow"].get("reasons", ""), str)):
      summary["invalid"] += 1
      continue

    seq = row["seq"]
    if previous is not None and seq <= previous:
      summary["resets_or_repeats"] += 1
    else:
      expected = 0 if previous is None else previous + 1
      if seq > expected:
        summary["gaps"] += 1
        summary["missing"] += seq - expected
        print(f"Sequence gap before {row['time_ns']} ns, expected {expected}, got {seq}", file=sys.stderr)
    previous = seq
    summary["records"] += 1
    decisions[row["shadow"]["decision"]] += 1
    reasons.update(r for r in row["shadow"].get("reasons", "").split(",") if r)
    yield row


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--rlog", required=True, type=Path, nargs="+")
  args = parser.parse_args()
  summary = {}
  try:
    for row in extract(read_events(segments(args.rlog)), summary):
      print(json.dumps(row, allow_nan=False))
  except (ValueError, OSError) as exc:
    parser.error(str(exc))
  print(json.dumps(summary), file=sys.stderr)
  if not summary["records"]:
    parser.error("No valid Outback observer v1 records in this route")


if __name__ == "__main__":
  main()
