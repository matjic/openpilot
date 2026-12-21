"""Passive Outback comparisons recorded only in the full route log."""
import json
import time

from openpilot.cereal import messaging
from openpilot.sunnypilot.selfdrive.car.outback_limits import limit_snapshot
from openpilot.sunnypilot.selfdrive.car.outback_shadow import Shadow
from openpilot.sunnypilot.selfdrive.car.outback_signals import Signals

TOPIC = "customReservedRawData0"
SERVICES = ("carState", "carControl", "longitudinalPlanSP", "liveMapDataSP", "carStateSP", "selfdriveStateSP")
MS = 1_000_000


class Observer:
  def __init__(self):
    self.shadow = Shadow()
    self.signals = Signals()
    self.seq = 0
    self.previous = None
    self.last_send = None
    self.pending = {}
    self.active = set()

  def step(self, now_ns, sm, can_events):
    for event in can_events:
      if event.valid and 0 <= now_ns - event.logMonoTime <= 250 * MS:
        self.signals.update(event.logMonoTime, event.can)
      else:
        self.signals = Signals()

    def fresh(name, max_ms=250):
      return sm.valid[name] and 0 <= now_ns - sm.logMonoTime[name] <= max_ms * MS

    data = self.signals.snapshot(now_ns)
    metric = None if data["units_mph"] is None else not data["units_mph"]
    cs, cc, plan = sm["carState"], sm["carControl"], sm["longitudinalPlanSP"]
    valid = fresh("carState") and fresh("carControl") and fresh("longitudinalPlanSP")
    switches = (data["main_button"], data["set_button"], data["resume_button"])
    shadow = self.shadow.update(now_ns, cs, cc, plan, metric, valid, manual=any(switches))
    if cs.cruiseState.enabled:
      targets = (data["status_target"], data["dash_target"])
      if (None in targets or targets[0] != targets[1] or targets[0] != shadow["cluster"] or None in switches
          or data["status_engaged"] != 1 or data["dash_state"] != 0 or data["acc_hold"] != 0):
        shadow["decision"] = "suppress"
        shadow["reasons"] = (shadow["reasons"] + ",feedback").lstrip(",")
    data["mads"] = sm["selfdriveStateSP"].mads.enabled if fresh("selfdriveStateSP") else None
    data["lat_active"] = cc.latActive if fresh("carControl") else None
    data["brake"] = cs.brakePressed if fresh("carState") else None
    data["gas"] = cs.gasPressed if fresh("carState") else None
    # A brief intervention can begin and end between emitted snapshots.
    active = set(shadow["reasons"].split(",")) & {"manual", "cancel", "brake", "gas", "override", "resume", "hold", "fault", "feedback"}
    for key in active - self.active:
      self.pending.setdefault(key, now_ns)
    self.active = active
    # Raw CAN and carState retain short transitions. Bound optional telemetry to 10 Hz.
    elapsed = now_ns - self.last_send if self.last_send is not None else None
    if elapsed is not None and 0 <= elapsed < 100 * MS:
      return None
    limits = limit_snapshot(plan, sm["liveMapDataSP"], sm["carStateSP"], metric, fresh("longitudinalPlanSP"),
                            fresh("liveMapDataSP", 2000), fresh("carStateSP")) if metric is not None else {}
    snapshot = (shadow, data, limits)
    if elapsed is not None and 0 <= elapsed < 1000 * MS and snapshot == self.previous and not self.pending:
      return None
    onsets, self.pending = self.pending, {}
    self.previous = snapshot
    self.last_send = now_ns
    self.seq += 1
    return {"type": "outback_observer", "version": 1, "seq": self.seq - 1, "time_ns": now_ns,
            "shadow": shadow, "signals": data, "limits": limits, "source_ns": sm.logMonoTime.copy(), "onsets_ns": onsets}


def encode(row):
  payload = json.dumps(row, allow_nan=False, separators=(",", ":")).encode()
  return messaging.new_message(None, valid=True, customReservedRawData0=payload)


def main():
  sm = messaging.SubMaster(list(SERVICES), poll="carState")
  can = messaging.sub_sock("can")
  pm = messaging.PubMaster([TOPIC])
  observer = Observer()
  while True:
    sm.update()
    events = messaging.drain_sock(can)
    row = observer.step(time.monotonic_ns(), sm, events)
    if row is not None:
      pm.send(TOPIC, encode(row))


if __name__ == "__main__":
  main()
