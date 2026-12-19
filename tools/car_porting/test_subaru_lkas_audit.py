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
  def test_missing_segment(self):
    with self.assertRaisesRegex(ValueError, "consecutive segments"):
      audit([(2, Path("drive--2/rlog.zst")), (4, Path("drive--4/rlog.zst"))])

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
    policy.selfdrive = SimpleNamespace(CS_prev=self.previous, enabled=acc, enabled_prev=acc and not pcm_enable)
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
      acc_display = []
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
          pcm_enable = cs.cruiseState.enabled and not previous.cruiseState.enabled
          if edges or previous.cruiseState.available != cs.cruiseState.available or pcm_enable:
            self.previous = previous
            actions = self.actions(cs, enabled, True, pcm_enable=pcm_enable)
            if pcm_enable:
              acc_display.append(cs.outbackLkasReady)
              self.assertIn(EventName.pcmEnable, self.removed)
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
      self.assertEqual(acc_display, [True] * 4 if i == 0 else [True, False, False])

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


class TestDirectionalPermission(unittest.TestCase):
  def setUp(self):
    from unittest.mock import MagicMock, patch
    from opendbc.safety import ALTERNATIVE_EXPERIENCE
    from openpilot.selfdrive.selfdrived.events import Events
    from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
    from openpilot.sunnypilot.mads.state import StateMachine

    fp = gen_empty_fingerprint()
    fp[1][0x146] = 8
    cp = CarInterface.get_params(CAR.SUBARU_OUTBACK, fp, [], False, False, False)
    cp.alternativeExperience = ALTERNATIVE_EXPERIENCE.ENABLE_MADS
    self.ps = SimpleNamespace(safetyModel=cp.safetyConfigs[0].safetyModel, safetyParam=cp.safetyConfigs[0].safetyParam,
                              alternativeExperience=cp.alternativeExperience, safetyRxChecksInvalid=False, controlsAllowed=True, controlsAllowedLateral=True)
    self.now = 1_000_000_000
    self.sm = MagicMock()
    self.sm.__getitem__.return_value = [self.ps]
    self.sm.logMonoTime = {"pandaStates": self.now}
    self.sm.valid = {"pandaStates": True}
    self.sm.alive = {"pandaStates": True}
    clock = patch("openpilot.sunnypilot.mads.mads.time.clock_gettime_ns", side_effect=lambda _: self.now)
    clock.start()
    self.addCleanup(clock.stop)
    p = self.policy = ModularAssistiveDrivingSystem.__new__(ModularAssistiveDrivingSystem)
    p.CP = cp
    p.events, p.events_sp = Events(), EventsSP()
    p.selfdrive = SimpleNamespace(CS_prev=structs.CarState(), enabled=True, active=True, enabled_prev=False, initialized=True, sm=self.sm,
                                  events=p.events, events_sp=p.events_sp, state_machine=SimpleNamespace(current_alert_types=[]))
    p.selfdrive.CS_prev.cruiseState.available = True
    p.selfdrive.CS_prev.outbackLkasReady = True
    p.enabled_toggle = p.main_enabled_toggle = p.unified_engagement_mode = True
    p.enabled = p.active = p.no_main_cruise = p.allow_always = False
    p.steering_mode_on_brake = p.lateral_mismatch_counter = 0
    p._request_ns = None
    p._pending_unified = False
    p.state_machine = StateMachine(p)

  def tick(self, edge=None, *, elapsed=10, report=False, brake=False, pcm=False, fresh=True, acc=True, ready=True):
    p = self.policy
    self.now += elapsed * 1_000_000
    if report:
      self.sm.logMonoTime["pandaStates"] = self.now
    p.events.clear()
    p.events_sp.clear()
    p.selfdrive.state_machine.current_alert_types.clear()
    for _ in range(int(pcm)):
      p.events.add(EventName.pcmEnable)
    cs = structs.CarState(canValid=True, brakePressed=brake)
    cs.cruiseState.available = True
    cs.cruiseState.enabled = acc
    cs.outbackLkasReady = ready and edge is not False
    if edge is not None:
      cs.buttonEvents = [structs.CarState.ButtonEvent(type="lkas", pressed=edge)]
    p.update(cs, fresh=fresh)
    p.selfdrive.CS_prev = cs
    return p.active

  def configure_unified(self, enabled):
    from unittest.mock import Mock
    from opendbc.car.subaru.values import SubaruSafetyFlags
    from openpilot.sunnypilot.mads.helpers import set_alternative_experience

    params = Mock()
    params.get_bool.side_effect = {"Mads": True, "MadsUnifiedEngagementMode": enabled}.__getitem__
    params.get.return_value = 0
    set_alternative_experience(self.policy.CP, structs.CarParamsSP(), params)
    self.ps.safetyParam = self.policy.CP.safetyConfigs[0].safetyParam
    self.assertEqual(bool(self.ps.safetyParam & SubaruSafetyFlags.OUTBACK_UNIFIED), enabled)
    self.policy.unified_engagement_mode = enabled

  def test_unified_requires_new_permission_and_off_wins(self):
    from openpilot.selfdrive.selfdrived.events import ET
    self.configure_unified(True)
    self.assertFalse(self.tick(pcm=True, report=True))
    self.assertFalse(self.tick())
    self.assertNotIn(ET.ENABLE, self.policy.selfdrive.state_machine.current_alert_types)
    self.assertTrue(self.tick(report=True))
    self.assertIn(ET.ENABLE, self.policy.selfdrive.state_machine.current_alert_types)
    self.assertFalse(self.tick(False, report=True))
    self.assertFalse(self.tick(report=True))
    self.assertFalse(self.tick(pcm=True, report=True))

  def test_unified_off_waits_for_manual_ready(self):
    self.configure_unified(True)
    self.policy.selfdrive.CS_prev.outbackLkasReady = False
    self.assertFalse(self.tick(pcm=True, ready=False))
    self.assertTrue(self.policy.events_sp.has(EventNameSP.manualSteeringRequired))
    self.assertFalse(self.tick(report=True, ready=False))
    self.assertFalse(self.tick(True))
    self.assertTrue(self.tick(report=True))
    self.assertFalse(self.tick(False, report=True))

  def test_unified_lost_display_cancels_pending(self):
    self.configure_unified(True)
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(ready=False, report=True))
    self.assertFalse(self.tick(report=True))

  def test_unified_pre_enabled_is_not_active(self):
    self.configure_unified(True)
    self.policy.selfdrive.active = False
    self.assertFalse(self.tick(pcm=True))
    self.policy.selfdrive.active = True
    self.assertFalse(self.tick(report=True))

  def test_unified_needs_both_grants_only_at_engagement(self):
    self.configure_unified(True)
    self.ps.controlsAllowed = False
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(report=True))
    self.ps.controlsAllowed = True
    self.assertTrue(self.tick(report=True))
    self.ps.controlsAllowed = False
    self.policy.selfdrive.active = self.policy.selfdrive.enabled = False
    self.assertTrue(self.tick(acc=False, report=True))

  def test_unified_permission_denied(self):
    self.configure_unified(True)
    self.ps.controlsAllowedLateral = False
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(report=True))
    self.assertFalse(self.tick(elapsed=251, report=True))
    self.assertTrue(self.policy.events_sp.has(EventNameSP.manualSteeringRequired))
    self.ps.controlsAllowedLateral = True
    self.assertFalse(self.tick(report=True))

  def test_unified_cancellation(self):
    self.configure_unified(True)
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(acc=False, report=True))
    self.assertFalse(self.tick(report=True))

  def test_unified_off_same_batch(self):
    self.configure_unified(True)
    self.assertFalse(self.tick(False, pcm=True))
    self.assertFalse(self.tick(report=True))

  def test_unified_brake_or_rejected_engagement(self):
    self.configure_unified(True)
    self.assertFalse(self.tick(pcm=True, brake=True))
    self.assertFalse(self.tick(report=True))
    self.policy.selfdrive.active = self.policy.selfdrive.enabled = False
    self.assertFalse(self.tick(acc=False))
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(report=True))

  def test_disabled_unified_still_allows_lane_centering(self):
    self.configure_unified(True)
    self.configure_unified(False)
    self.assertFalse(self.tick(pcm=True))
    self.assertFalse(self.tick(report=True))
    self.assertFalse(self.tick(True))
    self.assertTrue(self.tick(report=True))

  def test_acc_cannot_grant_or_mask_loss(self):
    from openpilot.selfdrive.selfdrived.events import ET
    self.assertFalse(self.tick(pcm=2))
    self.assertFalse(self.tick(True, report=True))
    self.assertFalse(self.policy.events_sp.has(EventNameSP.lkasEnable))
    self.assertFalse(self.tick())
    self.assertTrue(self.tick(report=True))
    self.assertTrue(self.policy.events_sp.has(EventNameSP.lkasEnable))
    self.ps.controlsAllowedLateral = False
    self.assertFalse(self.tick(report=True))
    self.assertIn(ET.IMMEDIATE_DISABLE, self.policy.selfdrive.state_machine.current_alert_types)
    self.ps.controlsAllowedLateral = True
    self.assertFalse(self.tick(report=True))

  def test_off_and_missing_car_state_cancel_pending(self):
    self.assertFalse(self.tick(True))
    self.assertFalse(self.tick(False, report=True))
    self.assertFalse(self.tick(report=True))
    self.assertFalse(self.tick(True))
    self.assertFalse(self.tick(report=True, fresh=False))
    self.assertFalse(self.tick(report=True))

  def test_wrong_or_missing_permission_times_out(self):
    from openpilot.selfdrive.selfdrived.events import ET
    self.assertFalse(self.tick(True))
    self.sm.__getitem__.return_value = []
    self.assertFalse(self.tick(report=True))
    self.sm.__getitem__.return_value = [self.ps]
    self.ps.safetyParam = 1
    self.assertFalse(self.tick(report=True))
    self.ps.safetyParam = self.policy.CP.safetyConfigs[0].safetyParam
    self.sm.valid["pandaStates"] = False
    self.assertFalse(self.tick(report=True))
    self.sm.valid["pandaStates"] = True
    self.assertFalse(self.tick(elapsed=221, report=True))
    self.assertIn(ET.USER_DISABLE, self.policy.selfdrive.state_machine.current_alert_types)
    self.assertFalse(self.tick(report=True))

  def test_brake_pause_needs_fresh_permission(self):
    from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
    self.policy.steering_mode_on_brake = MadsSteeringModeOnBrake.PAUSE
    self.assertFalse(self.tick(True))
    self.assertTrue(self.tick(report=True))
    self.assertFalse(self.tick(brake=True))
    self.assertTrue(self.policy.enabled)
    self.assertFalse(self.tick())
    self.assertTrue(self.tick(report=True))
    self.assertFalse(self.tick(elapsed=251))
    self.assertFalse(self.policy.enabled)

  def test_missing_sample_cancels_brake_resume(self):
    from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
    self.policy.steering_mode_on_brake = MadsSteeringModeOnBrake.PAUSE
    self.assertFalse(self.tick(True))
    self.assertTrue(self.tick(report=True))
    self.assertFalse(self.tick(brake=True))
    self.assertFalse(self.tick())
    self.assertFalse(self.tick(fresh=False))
    self.assertFalse(self.policy.enabled)
    self.assertFalse(self.tick(elapsed=2000, report=True))

  def test_brake_disengage_and_same_batch_release(self):
    from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake
    self.policy.steering_mode_on_brake = MadsSteeringModeOnBrake.DISENGAGE
    self.assertFalse(self.tick(True))
    self.assertTrue(self.tick(report=True))
    self.assertFalse(self.tick(brake=True))
    self.assertFalse(self.policy.enabled)
    self.assertFalse(self.tick(True))
    self.assertFalse(self.tick(report=True))
