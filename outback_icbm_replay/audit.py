"""Check the two December 16 Outback recordings. Reads only local log files."""
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import sys

import zstandard
from cereal import log
from openpilot.tools.car_porting.subaru_acc import analyze, route_changes, segments


def audit(files, stats):
  changes = list(route_changes(files, Counter()))
  speeds = defaultdict(list)
  releases = set()
  previous = {}
  for t, name, fields in changes:
    if name == "gap":
      previous.clear()
    old = previous.get(name)
    if old and name == "ES_Distance":
      for button in ("Set", "Resume"):
        key = "Cruise_" + button
        if old[key] and not fields[key]:
          releases.add((t, button))
    if old and "Cruise_Set_Speed" in fields and old["Cruise_Set_Speed"] != fields["Cruise_Set_Speed"]:
      speeds[name].append((t, fields["Cruise_Set_Speed"]))
    previous[name] = fields

  pairs = list(zip(speeds["ES_DashStatus"], speeds["Cruise_Status"], strict=True))
  states = []
  for _, path in files:
    with zstandard.ZstdDecompressor().stream_reader(path.read_bytes()) as stream:
      data = stream.read()
    for e in log.Event.read_multiple_bytes(data):
      if not e.valid:
        continue
      if e.which() == "selfdriveStateSP":
        icbm = e.selfdriveStateSP.intelligentCruiseButtonManagement
        stats["ICBM", str(icbm.state), str(icbm.sendButton)] += 1
      if e.which() == "carState":
        cs = e.carState
        states.append((e.logMonoTime, cs.cruiseState.enabled, cs.cruiseState.standstill))
        if cs.cruiseState.enabled:
          speed = cs.cruiseState.speedCluster
          if speed:
            assert round(speed / 0.44704) == round(cs.vCruiseCluster / 1.609344)
          stats["valid positive feedback" if speed else "zero while engaged"] += 1

  times = [s[0] for s in states]
  for (_, vd), (_, vs) in pairs:
    assert vd == vs
    stats["paired speed changes"] += 1
  for p in analyze(iter(changes)):
    if p["kind"] != "press":
      continue
    t = p["time_ns"]
    _, enabled, hold = states[bisect_right(times, t - 50_000_000) - 1]
    if not enabled or hold:
      continue
    window = [(td, ts) for (td, _), (ts, _) in pairs if t <= td <= p["release_ns"] + 100_000_000]
    for td, ts in window:
      stats[p["type"], "dash first" if td < ts else "status first" if ts < td else "same"] += 1
      if (td, p["button"]) in releases:
        stats[p["type"], "dash change at ES_Distance release"] += 1


if __name__ == "__main__":
  counts = Counter()
  routes = defaultdict(list)
  for path in Path(sys.argv[1]).glob("*--*/rlog.zst"):
    routes[path.parent.name.rsplit("--", 1)[0]].append(path)
  assert routes, "No rlogs found"
  for files in routes.values():
    audit(segments(files), counts)
  for key, count in counts.items():
    print(key, count)
