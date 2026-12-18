"""Isolated component probes. No board, bus, vehicle interface, or actuator outputs."""
from replay import CV, IntelligentCruiseButtonManagement, car, custom, SendButtonState


def check(mode):
  icbm = IntelligentCruiseButtonManagement(car.CarParams(), custom.CarParamsSP(pcmCruiseSpeed=False))
  icbm.cruise_button_timers = dict(icbm.cruise_button_timers)
  cs = car.CarState(canValid=True)
  cs.cruiseState.enabled = cs.cruiseState.available = True
  cc = car.CarControl(enabled=True)
  plan = custom.LongitudinalPlanSP(vTarget=35 * CV.MPH_TO_MS)
  changes = []
  for tick in range(600):
    speed = 30
    if mode == 'startup' and tick < 14:
      speed = 0
    if tick >= 100:
      if mode in ('cancel', 'override', 'resume'):
        setattr(cc.cruiseControl, mode, True)
      elif mode == 'disabled':
        cc.enabled = False
      elif mode == 'manual' and tick == 100:
        cs.buttonEvents = [car.CarState.ButtonEvent(type='setCruise', pressed=True)]
      elif mode == 'manual':
        cs.buttonEvents = []
      elif mode == 'brake':
        cs.brakePressed = True
      elif mode == 'hold':
        cs.cruiseState.standstill = True
      elif mode == 'invalid':
        cs.canValid = False
      elif mode == 'zero':
        speed = 0
      elif mode in ('startup', 'matched'):
        speed = 35
    cs.cruiseState.speedCluster = speed * CV.MPH_TO_MS
    icbm.run(cs, cc, plan, False)
    decision = {SendButtonState.none: "none", SendButtonState.increase: "increase", SendButtonState.decrease: "decrease"}[icbm.cruise_button]
    if not changes or changes[-1][1] != decision:
      changes.append((tick, decision))
  print(mode, changes)


if __name__ == '__main__':
  for mode in ('startup', 'matched', 'manual', 'cancel', 'override', 'resume', 'disabled', 'frozen', 'brake', 'hold', 'invalid', 'zero'):
    check(mode)
