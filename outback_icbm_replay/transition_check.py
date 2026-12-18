"""Check whether the December logs sample a press across cancellation or braking."""
import argparse
import json
from pathlib import Path

from outback_icbm_replay.validation import ROUTES
from tools.car_porting.subaru_icbm_shadow import FRESH_MS, MS, Shadow, read_segment, segments


def inspect_route(files):
  shadow = Shadow()
  previous = None
  transitions = []
  starts, intervals = {}, []
  gaps = 0
  for _, path in files:
    for event in read_segment(path):
      t = event.logMonoTime
      if event.which() == "can":
        shadow.observe_can(event)
        for edge, source, key, down in shadow.edges:
          button = key.removeprefix("Cruise_")
          if button not in ("Set", "Resume"):
            continue
          if down:
            starts[source, button] = edge
          elif (source, button) in starts:
            intervals.append((source, button, starts.pop((source, button)), edge))
        shadow.edges.clear()
      elif event.which() == "carState" and event.valid:
        cs = event.carState
        enabled, brake = cs.cruiseState.enabled, cs.brakePressed
        if previous is not None:
          time, was_enabled, was_braking = previous
          if not 0 <= t - time <= FRESH_MS * MS:
            gaps += 1
          else:
            if enabled != was_enabled:
              transitions.append((t, "engage" if enabled else "disengage"))
            if brake != was_braking:
              transitions.append((t, "brake_change"))
        previous = t, enabled, brake
  if starts:
    raise ValueError("Incomplete switch reports")
  result = {"state_gaps": gaps}
  for source in ("Cruise_Buttons", "ES_Distance"):
    presses = [(b, start, end) for s, b, start, end in intervals if s == source]
    matches = []
    for t, kind in transitions:
      if kind == "engage":
        recent = [(b, start, end) for b, start, end in presses if 0 <= t - start <= 500 * MS]
        if recent:
          button, start, end = max(recent, key=lambda p: p[1])
          matches.append((button, round((t - start) / MS, 2), round((t - end) / MS, 2)))
        else:
          matches.append(None)
    result[source] = {"presses": len(presses), "engagement_from_rise_and_release_ms": matches,
                      "spanned": {kind: sum(any(a <= t <= b for _, a, b in presses) for t, k in transitions if k == kind)
                                  for kind in ("disengage", "brake_change")}}
  return result


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path)
  root = parser.parse_args().root
  for route in ROUTES:
    print(route, json.dumps(inspect_route(segments(root.glob(f"{route}--*")))))
