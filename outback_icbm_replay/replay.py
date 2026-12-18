"""Replay recorded windows or simulate synthetic set-speed feedback.
Purely offline, no CAN output. Tests this checkout's ICBM controller, not a vehicle interface.
"""
import argparse
import json
import sys
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
from types import ModuleType

import zstandard
try:
  from openpilot.cereal import custom, log
except ImportError:  # Legacy obtest checkout keeps the schemas at the repository root.
  from cereal import car, custom, log
else:
  from opendbc.car.structs import car
from tools.car_porting.subaru_acc import analyze, route_changes, segments

# Host substitutes only for unrelated device dependencies. The controller, timers and speed helpers are real.
for module, attrs in [('common.realtime', {'DT_CTRL': 0.01}), ('common.params', {'Params': object}),
                      ('sunnypilot.selfdrive.controls.lib.speed_limit.speed_limit_assist', {'ACTIVE_STATES': ()})]:
  stub = ModuleType('openpilot.' + module)
  vars(stub).update(attrs)
  sys.modules[stub.__name__] = stub

from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.controller import (
  CV,
  IntelligentCruiseButtonManagement,
  SendButtonState,
)


def read(files):
  times, samples, options = [], [], set()
  controls = []
  for _, file in files:
    with zstandard.ZstdDecompressor().stream_reader(file.read_bytes()) as f:
      data = f.read()
    for e in log.Event.read_multiple_bytes(data):
      if not e.valid:
        continue
      t = e.logMonoTime
      if e.which() == 'carParamsSP':
        options.add((e.carParamsSP.pcmCruiseSpeed, e.carParamsSP.intelligentCruiseButtonManagementAvailable))
      if e.which() == 'carControl':
        cr = e.carControl.cruiseControl
        controls.append((t, e.carControl.enabled, cr.override, cr.cancel, cr.resume))
      if e.which() == 'carState' and controls:
        cs = e.carState
        times.append(t)
        samples.append((cs.cruiseState.speedCluster, cs.cruiseState.enabled, cs.cruiseState.standstill, cs.brakePressed,
                        cs.gasPressed, cs.canValid, [(b.type.raw, b.pressed) for b in cs.buttonEvents]))
  assert times == sorted(times)
  controls.sort()
  control_times = [c[0] for c in controls]
  for i, t in enumerate(times):
    k = bisect_right(control_times, t)
    samples[i] += (controls[max(0, k-1)],)
  return times, samples, options


def replay(files):
  stats = Counter()
  presses = [p for p in analyze(route_changes(files, Counter())) if p['kind'] == 'press']
  times, samples, options = read(files)
  print('pcmCruiseSpeed, ICBM available:', options)
  assert options == {(True, False)}
  for i, p in enumerate(presses):
    t = p['time_ns']
    stats['presses'] += 1
    pre = samples[bisect_right(times, t-50_000_000)-1]
    if not pre[1] or pre[2]:
      stats['disengaged' if not pre[1] else 'HOLD'] += 1
      continue
    before = p['before']['ES_DashStatus']
    after = p['after']['ES_DashStatus']
    assert before == round(pre[0] * CV.MS_TO_MPH)
    # The endpoint is a retrospective test target, not a predicted speed.
    target = after if before != after else 15
    expected = (SendButtonState.increase if target > before else
                SendButtonState.decrease if before > 20 else SendButtonState.none)
    assert before != after or (before == 20 and p['button'] == 'Set')
    stop = min(p['release_ns'] + 750_000_000, presses[i+1]['time_ns'] if i+1 < len(presses) else times[-1])
    def controller(pcm):
      c = IntelligentCruiseButtonManagement(car.CarParams(), custom.CarParamsSP(pcmCruiseSpeed=pcm))
      c.cruise_button_timers = dict(c.cruise_button_timers)
      return c
    stock, probe, intermediate = [controller(v) for v in (True, False, False)]
    sequence = []
    first_match = False
    buttons = set()
    off_grid = before % 5 == 0 and abs(after-before) == 5 and p['type'] == 'tap'
    midway = before + (1 if after > before else -1)
    reversed_request = False
    for j in range(bisect_right(times, t-1_000_000_000), bisect_right(times, stop-1)):
      now = times[j]
      speed, enabled, hold, brake, gas, valid, events, (ct, on, override, cancel, resume) = samples[j]
      assert 0 <= now-ct < 100_000_000 and valid, (now-ct,valid)
      cs = car.CarState(canValid=valid, brakePressed=brake, gasPressed=gas)
      cs.cruiseState.speedCluster = speed
      cs.cruiseState.enabled = enabled
      cs.cruiseState.standstill = hold
      cs.buttonEvents = [car.CarState.ButtonEvent(type=b, pressed=down) for b, down in events]
      cc = car.CarControl(enabled=on)
      cc.cruiseControl.override, cc.cruiseControl.cancel, cc.cruiseControl.resume = override, cancel, resume
      mph = round(speed * CV.MS_TO_MPH)
      plan = custom.LongitudinalPlanSP(vTarget=(target if now >= t else mph)*CV.MPH_TO_MS)
      for c in (stock, probe):
        c.run(cs, cc, plan, False)
      assert stock.cruise_button == SendButtonState.none
      if off_grid:
        plan.vTarget = (midway if now >= t else mph)*CV.MPH_TO_MS
        intermediate.run(cs, cc, plan, False)
        if mph == after and intermediate.cruise_button not in (SendButtonState.none, expected):
          reversed_request = True
      if now < t:
        continue
      buttons.update(b for b, _ in events if b in probe.cruise_button_timers)
      if mph == after and not first_match:
        first_match = True
        if probe.pre_active_timer and before != after:
          print("Goal reached during startup delay at", round((now-t)/1e6), "ms with", probe.pre_active_timer, "ticks remaining")
        assert probe.cruise_button == SendButtonState.none
      if probe.cruise_button != SendButtonState.none:
        assert probe.cruise_button == expected and not first_match
      point = (mph, probe.cruise_button)
      if not sequence or sequence[-1] != point:
        sequence.append(point)
    print(i+1, p['type'], before, after, sequence, 'opposite after overshoot' if reversed_request else '')
    stats['manual buttons observed'] += bool(buttons)
    stats['eligible'] += 1
    stats['observed endpoint matched'] += first_match and before != after
    stats['direction matched'] += before != after and any(b == expected for _, b in sequence)
    stats['floor'] += before == after
    stats['off-grid'] += off_grid
    stats['opposite direction after overshoot'] += reversed_request
  return stats


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__, argument_default=argparse.SUPPRESS)
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("root", nargs="?", type=Path)
  mode.add_argument("--simulate", nargs=2, type=int, metavar=("START", "GOAL"))
  parser.add_argument("--adaptive", action="store_true", help="include guarded adaptive selection as a fifth run")
  parser.add_argument("--no-immediate-abort", action="store_false", dest="abortable",
                      help="allow pending adjustments to survive an intervention until normal release")
  parser.add_argument("--metric", action="store_true", help="simulate km/h instead of mph")
  parser.add_argument("--ticks", type=int, help="simulation duration in 10 ms ticks")
  parser.add_argument("--delay", type=int, help="synthetic feedback delay in ticks")
  parser.add_argument("--retarget", type=int, nargs=2, metavar=("TICK", "GOAL"))
  parser.add_argument("--tap-lag", type=int, help="ticks from tap dashboard change to ECM status")
  parser.add_argument("--hold-lag", type=int, help="ticks from sustained ECM change to dashboard")
  parser.add_argument("--first", type=int, help="ticks to first sustained step")
  parser.add_argument("--repeat", type=int, help="ticks between sustained steps")
  parser.add_argument("--release", type=int, help="ticks to stop sustained input")
  parser.add_argument("--event", nargs=3, action="append", dest="events", metavar=("NAME", "START", "DURATION"),
                      help="set, resume, brake, gas, cancel, hold, disengage, drop_dash, drop_plan or drop_status, in ticks")
  options = vars(parser.parse_args())
  if "simulate" in options:
    from outback_icbm_replay.simulation import simulate

    start_goal = options.pop("simulate")
    runs = [("tap", False), ("one_unit", False), ("tap", True), ("sustained", False)]
    if options.pop("adaptive", False):
      runs.append(("adaptive", True))
    try:
      options["events"] = [(name, int(start), int(duration)) for name, start, duration in options.get("events", [])]
      for model, guarded in runs:
        print(json.dumps(simulate(*start_goal, model=model, guarded=guarded, **options)))
    except ValueError as exc:
      parser.error(str(exc))
    sys.exit(0)

  root = options.pop("root")
  if options:
    parser.error("Simulation options require --simulate START GOAL")

  routes = defaultdict(list)
  for path in root.glob('*--*/rlog.zst'):
    routes[path.parent.name.rsplit('--', 1)[0]].append(path)
  if not routes:
    raise ValueError('Expected route--segment/rlog.zst files')
  total = Counter()
  for route in sorted(routes):
    counts = replay(segments(routes[route]))
    print(counts)
    total.update(counts)
  print('Combined', total)
