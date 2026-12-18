"""Compare the historical dashboard toggle with the Outback directional policy."""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace

from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR, SubaruFlags
from opendbc.sunnypilot.car.subaru.mads import MadsCarState
from openpilot.sunnypilot.mads.mads import EventName, EventNameSP, ModularAssistiveDrivingSystem
from tools.car_porting.subaru_lkas_audit import audit, segments


class TestLkasPolicy(unittest.TestCase):
  def setUp(self):
    self.cp = structs.CarParams(brand="subaru", carFingerprint=CAR.SUBARU_OUTBACK, flags=SubaruFlags.HAS_CRUISE_BUTTONS.value)
    self.decoder = MadsCarState(self.cp, structs.CarParamsSP())
    self.previous = structs.CarState()
    self.now = 0

  def events(self, hud, enabled, main=True, acc=False, held=False, toggle=True, valid=True):
    self.now += 100_000_000
    cs = structs.CarState(canValid=valid)
    cs.cruiseState.available = main
    cs.cruiseState.enabled = acc
    cam = SimpleNamespace(vl_all={"ES_LKAS_State": {"LKAS_Dash_State": [hud]}}, ts_nanos={"ES_LKAS_State": {"LKAS_Dash_State": self.now}})
    alt = SimpleNamespace(vl_all={"Cruise_Buttons": {"Main": [held]}, "CruiseControl": {"Cruise_On": [main]}},
                          vl={"Cruise_Buttons": {"Main": held}},
                          ts_nanos={"Cruise_Buttons": {"Main": self.now}, "CruiseControl": {"Cruise_On": self.now}})
    self.decoder.update_mads(cs, {Bus.cam: cam, Bus.alt: alt})
    return self.actions(cs, enabled, toggle)

  def actions(self, cs, enabled, toggle, pcm_enable=False, brake_mode=0):
    acc = cs.cruiseState.enabled
    policy = ModularAssistiveDrivingSystem.__new__(ModularAssistiveDrivingSystem)
    policy.CP = self.cp
    policy.selfdrive = SimpleNamespace(CS_prev=self.previous, enabled=acc, enabled_prev=acc)
    policy.enabled = enabled
    policy.main_enabled_toggle = toggle
    policy.no_main_cruise = policy.allow_always = False
    policy.lateral_mismatch_counter = 0
    policy.steering_mode_on_brake = brake_mode
    policy.state_machine = SimpleNamespace(state=None)
    actions = []
    self.removed = []
    policy.unified_engagement_mode = True
    policy.events = SimpleNamespace(has=lambda e: pcm_enable and e == EventName.pcmEnable, remove=self.removed.append)
    policy.events_sp = SimpleNamespace(add=actions.append, contains_in_list=lambda _: False, contains=actions.__contains__)
    policy.update_events(cs)
    self.previous = cs
    return actions

  def test_main_then_ready(self):
    self.assertEqual(self.events(0, False, main=False), [])
    self.assertEqual(self.events(0, False), [])
    self.assertEqual(self.events(0, False), [])
    self.assertEqual(self.events(1, False), [EventNameSP.lkasEnable])
    self.assertEqual(self.events(0, True), [EventNameSP.lkasDisable])
    self.assertEqual(self.events(0, False), [])
    self.assertEqual(self.events(1, False), [EventNameSP.lkasEnable])

  def test_brake_and_off_require_a_new_engagement(self):
    from openpilot.selfdrive.selfdrived.events import Events
    from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
    from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
    from openpilot.sunnypilot.mads.state import StateMachine, State

    policy = ModularAssistiveDrivingSystem.__new__(ModularAssistiveDrivingSystem)
    policy.CP = self.cp
    policy.events, policy.events_sp = Events(), EventsSP()
    policy.selfdrive = SimpleNamespace(CS_prev=self.previous, enabled=False, enabled_prev=False,
                                       events=policy.events, events_sp=policy.events_sp, state_machine=SimpleNamespace(current_alert_types=[]))
    policy.enabled = policy.main_enabled_toggle = True
    policy.no_main_cruise = policy.allow_always = False
    policy.lateral_mismatch_counter = 0
    policy.steering_mode_on_brake = MadsSteeringModeOnBrake.PAUSE
    policy.state_machine = StateMachine(policy)
    policy.state_machine.state = State.enabled
    self.previous.cruiseState.available = True
    for brake in (True, False):
      policy.events_sp.clear()
      cs = structs.CarState(canValid=True, brakePressed=brake)
      cs.cruiseState.available = True
      if brake:
        cs.buttonEvents = [structs.CarState.ButtonEvent(type="lkas", pressed=False)]
      policy.update_events(cs)
      policy.enabled, policy.active = policy.state_machine.update()
      self.assertFalse(policy.enabled)
      self.assertFalse(policy.active)
      policy.selfdrive.CS_prev = cs

  def test_main_off_setting_and_delayed_restore(self):
    self.events(0, False, main=False)
    self.assertEqual(self.events(0, False, held=True, toggle=False), [])
    self.assertEqual(self.events(0, False, toggle=False), [])
    self.assertEqual(self.events(1, False, toggle=False), [])

  def test_active_then_off_then_ready(self):
    self.events(1, True)
    self.assertEqual(self.events(2, True, acc=True), [])
    self.assertEqual(self.events(0, True, acc=True), [EventNameSP.manualSteeringRequired])
    self.assertEqual(self.events(0, False, acc=True), [])
    self.assertEqual(self.events(1, False, acc=True), [EventNameSP.lkasEnable])

  def test_invalid_and_duplicate_enable(self):
    for valid, enabled in ((False, False), (True, True)):
      self.events(0, False)
      self.events(0, False)
      self.assertEqual(self.events(1, enabled, valid=valid), [])

  def test_off_wins_simultaneous_main_and_acc_enable(self):
    cs = structs.CarState(canValid=True, buttonEvents=[structs.CarState.ButtonEvent(type="lkas", pressed=False)])
    cs.cruiseState.available = True
    self.assertEqual(self.actions(cs, False, True), [])
    self.assertEqual(self.actions(cs, False, True, pcm_enable=True), [])
    self.assertIn(EventName.pcmEnable, self.removed)

  def test_ready_during_brake_does_not_queue_enable(self):
    from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake

    self.previous.cruiseState.available = True
    for mode in (MadsSteeringModeOnBrake.PAUSE, MadsSteeringModeOnBrake.DISENGAGE):
      cs = structs.CarState(canValid=True, brakePressed=True, buttonEvents=[structs.CarState.ButtonEvent(type="lkas", pressed=True)])
      cs.cruiseState.available = True
      self.assertEqual(self.actions(cs, False, True, brake_mode=mode), [])
      cs = structs.CarState(canValid=True)
      cs.cruiseState.available = True
      self.assertEqual(self.actions(cs, False, True, brake_mode=mode), [])

  def test_invalid_main_rise(self):
    self.assertEqual(self.events(0, False, valid=False), [])

  def test_other_fingerprints_still_toggle(self):
    self.cp.carFingerprint = CAR.SUBARU_LEGACY
    self.cp.flags = 0
    self.previous.cruiseState.available = True
    for pressed, expected in ((False, []), (True, [EventNameSP.lkasDisable])):
      cs = structs.CarState(buttonEvents=[structs.CarState.ButtonEvent(type="lkas", pressed=pressed)])
      cs.cruiseState.available = True
      self.assertEqual(self.actions(cs, True, False), expected)

  @unittest.skipUnless(os.getenv("OUTBACK_OBMON"), "Requires December 16 recordings")
  def test_full_interface(self):
    import zstandard
    from openpilot.cereal import log

    root = Path(os.environ["OUTBACK_OBMON"])
    for i, expected in enumerate(((22, 33, 11), (7, 7, 1))):
      fp = gen_empty_fingerprint()
      fp[1][0x146] = 8
      model = CAR.SUBARU_OUTBACK
      self.cp = CarInterface.get_params(model, fp, [], False, False, False)
      ci = CarInterface(self.cp, CarInterface.get_params_sp(self.cp, model, fp, [], False, False, False))
      previous = structs.CarState()
      last_rise = None
      presses = releases = restores = 0
      enabled = False
      for _, path in segments(root.glob(f"0000000{i}--*")):
        with zstandard.ZstdDecompressor().stream_reader(path.read_bytes()) as stream:
          data = stream.read()
        for event in log.Event.read_multiple_bytes(data):
          if not event.valid or event.which() != "can":
            continue
          before = ci.CS.lkas_button
          cs, _ = ci.update([(event.logMonoTime, [(f.address, f.dat, f.src) for f in event.can])])
          if cs.cruiseState.available and not previous.cruiseState.available:
            last_rise = event.logMonoTime
          edges = [b.pressed for b in cs.buttonEvents if b.type == "lkas"]
          if before == 0 and ci.CS.lkas_button == 1 and last_rise is not None and 0 <= event.logMonoTime - last_rise <= 150_000_000:
            restores += 1
            self.assertEqual(edges, [])
          if edges:
            self.assertTrue(cs.canValid)
            presses += edges.count(True)
            releases += edges.count(False)
          if edges or previous.cruiseState.available != cs.cruiseState.available:
            self.previous = previous
            actions = self.actions(cs, enabled, True)
            if EventNameSP.lkasEnable in actions:
              self.assertFalse(enabled)
              self.assertEqual(edges, [True])
              enabled = True
            if EventNameSP.lkasDisable in actions or EventNameSP.manualSteeringRequired in actions:
              enabled = False
            if edges == [False] or not cs.cruiseState.available:
              self.assertFalse(enabled)
            elif edges == [True] and previous.cruiseState.available:
              self.assertTrue(enabled)
          previous = cs
      self.assertEqual((presses, releases, restores), expected)

  @unittest.skipUnless(os.getenv("OUTBACK_OBMON"), "Requires December 16 recordings")
  def test_recordings(self):
    root = Path(os.environ["OUTBACK_OBMON"])
    drives = [audit(segments(root.glob(route + "--*"))) for route in ("00000000--14a0789a18", "00000001--d02f5932ef")]
    self.assertEqual([r["availability_rises"] for r in drives], [13, 5])
    self.assertEqual([len(r["pulses"]) for r in drives], [11, 1])
    self.assertTrue(all(p["ready_between"] for r in drives for p in r["pulses"]))
    edges = [e for r in drives for e in r["edges"]]
    self.assertEqual(len(edges), 88)
    for action, count, changed in (("press", 41, True), ("release", 40, False), (None, 7, False)):
      matches = [e for e in edges if e["baseline_decoder"] == action]
      self.assertEqual(len(matches), count)
      self.assertTrue(all((e["mads_before"] != e["mads_after"]) == changed for e in matches))
