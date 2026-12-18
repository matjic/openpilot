"""Compare camera HUD transitions, baseline toggle decoder and recorded MADS. Local rlogs only."""
import argparse
import json
from bisect import bisect_right
from collections import Counter
from itertools import pairwise
from pathlib import Path

import zstandard
from opendbc.can import CANParser
from opendbc.car import Bus, structs
from opendbc.car.subaru.values import CAR, DBC, CanBus
from opendbc.sunnypilot.car.subaru.mads import MadsCarState
from openpilot.cereal import log
from tools.car_porting.subaru_acc import MS, segments


def audit(files):
  files = list(files)
  if any(b != a + 1 for (a, _), (b, _) in pairwise(files)):
    raise ValueError("LKAS audit requires consecutive segments to establish HUD transitions")
  dbc = DBC[CAR.SUBARU_OUTBACK][Bus.pt]
  cam = CANParser(dbc, [("ES_LKAS_State", float("nan"))], CanBus.camera)
  alt = CANParser(dbc, [("Cruise_Buttons", float("nan"))], CanBus.alt)
  # Reproduce the old camera-only decoder without the optional button fingerprint.
  decoder = MadsCarState(structs.CarParams(carFingerprint=CAR.SUBARU_OUTBACK), structs.CarParamsSP())
  channels = {k: [] for k in ("main", "available", "acc", "mads", "lat")}
  edges = []
  previous = start = None
  for _, path in files:
    with zstandard.ZstdDecompressor().stream_reader(path.read_bytes()) as stream:
      data = stream.read()
    for e in log.Event.read_multiple_bytes(data):
      if not e.valid:
        continue
      t = e.logMonoTime
      if start is None:
        start = t
      if e.which() == "can":
        for f in e.can:
          if (f.src, f.address) not in ((CanBus.camera, 0x322), (CanBus.alt, 0x146)):
            continue
          parser = cam if f.src == CanBus.camera else alt
          if not parser.update([(t, [(f.address, f.dat, f.src)])]):
            raise ValueError(f"Rejected input at {t}")
          if parser is alt:
            channels["main"].append((t, bool(alt.vl["Cruise_Buttons"]["Main"])))
          else:
            hud = int(cam.vl["ES_LKAS_State"]["LKAS_Dash_State"])
            cs = structs.CarState()
            decoder.update_mads(cs, {Bus.cam: cam})
            if previous is not None and previous != hud:
              event = next(("press" if b.pressed else "release" for b in cs.buttonEvents if b.type == "lkas"), None)
              edges.append((t, previous, hud, event))
            previous = hud
      elif e.which() == "carState":
        channels["available"].append((t, e.carState.cruiseState.available))
        channels["acc"].append((t, e.carState.cruiseState.enabled))
      elif e.which() == "selfdriveStateSP":
        channels["mads"].append((t, e.selfdriveStateSP.mads.enabled))
      elif e.which() == "carControl":
        channels["lat"].append((t, e.carControl.latActive))

  changes = {}
  for key, samples in channels.items():
    samples.sort(key=lambda item: item[0])
    changes[key] = [(t, val) for i, (t, val) in enumerate(samples) if not i or samples[i-1][1] != val]

  def value(key, t):
    i = bisect_right(changes[key], t, key=lambda item: item[0])
    return changes[key][i - 1][1] if i else None

  def rises(key):
    return [t for t, state in changes[key][1:] if state]

  rows = []
  for t, old, new, action in edges:
    main_near = value("main", t) and any(0 <= t - tm <= 100 * MS for tm in rises("main"))
    rows.append({"seconds": round((t - start) / 1e9, 3), "hud": f"{old}->{new}", "baseline_decoder": action,
                 "main_near": main_near, "acc": value("acc", t), "mads_before": value("mads", t - 1),
                 "mads_after": value("mads", t + 100 * MS), "lat_after": value("lat", t + 100 * MS)})

  # Retrospective association windows only. MADS enabled and actual lateral control are distinct.
  pulses = []
  for t in rises("available"):
    window = [(time, state) for time, state in changes["mads"] if t <= time <= t + 150 * MS]
    if [v for _, v in window] == [True, False]:
      enabled, disabled = (time for time, _ in window)
      pulses.append({"seconds": round((t - start) / 1e9, 3), "duration_ms": round((disabled - enabled) / MS, 2),
                     "ready_between": any(enabled <= now <= disabled and (a, b) == (0, 1) for now, a, b, _ in edges),
                     "lat_rise": any(enabled <= now <= disabled for now in rises("lat"))})
  return {"main_rises": len(rises("main")), "availability_rises": len(rises("available")), "pulses": pulses,
          "transitions": Counter(row["hud"] for row in rows), "edges": rows}


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path)
  root = parser.parse_args().root
  for route in ("00000000--14a0789a18", "00000001--d02f5932ef"):
    print(json.dumps(audit(segments(root.glob(f"{route}--*")))))
