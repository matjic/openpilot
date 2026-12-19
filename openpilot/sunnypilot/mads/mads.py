"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

import time

from openpilot.cereal import log, custom

from opendbc.car import structs
from opendbc.car.hyundai.values import HyundaiFlags
from opendbc.car.subaru.values import SubaruSafetyFlags, uses_directional_lkas
from opendbc.safety import ALTERNATIVE_EXPERIENCE
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.common.params import Params
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake, read_steering_mode_param, MADS_NO_ACC_MAIN_BUTTON
from openpilot.sunnypilot.mads.state import StateMachine, GEARS_ALLOW_PAUSED_SILENT

State = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState
ButtonType = structs.CarState.ButtonEvent.Type
EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
GearShifter = structs.CarState.GearShifter
SafetyModel = structs.CarParams.SafetyModel

PANDA_CLOCK = getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC)
PANDA_TIMEOUT_NS = 250_000_000  # pandaStates runs at 10 Hz
SET_SPEED_BUTTONS = (ButtonType.accelCruise, ButtonType.resumeCruise, ButtonType.decelCruise, ButtonType.setCruise)
IGNORED_SAFETY_MODES = (SafetyModel.silent, SafetyModel.noOutput)


class ModularAssistiveDrivingSystem:
  def __init__(self, selfdrive):
    self.CP = selfdrive.CP
    self.CP_SP = selfdrive.CP_SP
    self.params = selfdrive.params

    self.enabled = False
    self.active = False
    self.available = False
    self.lateral_mismatch_counter = 0
    self._request_ns: int | None = None
    self._pending_unified = False
    self.allow_always = False
    self.no_main_cruise = False
    self.selfdrive = selfdrive
    self.selfdrive.enabled_prev = False
    self.state_machine = StateMachine(self)
    self.events = self.selfdrive.events
    self.events_sp = self.selfdrive.events_sp
    self.disengage_on_accelerator = Params().get_bool("DisengageOnAccelerator")
    if self.CP.brand == "hyundai":
      if self.CP.flags & (HyundaiFlags.HAS_LDA_BUTTON | HyundaiFlags.CANFD):
        self.allow_always = True
    if self.CP.brand == "tesla":
      self.allow_always = True

    if self.CP.brand in MADS_NO_ACC_MAIN_BUTTON:
      self.no_main_cruise = True

    # read params on init
    self.enabled_toggle = self.params.get_bool("Mads")
    self.main_enabled_toggle = self.params.get_bool("MadsMainCruiseAllowed")
    self.steering_mode_on_brake = read_steering_mode_param(self.CP, self.CP_SP, self.params)
    self.unified_engagement_mode = self.params.get_bool("MadsUnifiedEngagementMode")

  def read_params(self):
    self.main_enabled_toggle = self.params.get_bool("MadsMainCruiseAllowed")
    self.unified_engagement_mode = self.params.get_bool("MadsUnifiedEngagementMode")

  def pedal_pressed_non_gas_pressed(self, CS: structs.CarState) -> bool:
    # ignore `pedalPressed` events caused by gas presses
    if self.events.has(EventName.pedalPressed) and not (CS.gasPressed and not self.selfdrive.CS_prev.gasPressed and self.disengage_on_accelerator):
      return True

    return False

  def should_silent_lkas_enable(self, CS: structs.CarState) -> bool:
    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE and (CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS)):
      return False

    if self.events_sp.contains_in_list(GEARS_ALLOW_PAUSED_SILENT):
      return False

    return True

  def block_unified_engagement_mode(self) -> bool:
    # UEM disabled
    if not self.unified_engagement_mode:
      return True

    if self.enabled:
      return True

    if self.selfdrive.enabled and self.selfdrive.enabled_prev:
      return True

    return False

  def get_wrong_car_mode(self, alert_only: bool) -> None:
    if alert_only:
      if self.events.has(EventName.wrongCarMode):
        self.replace_event(EventName.wrongCarMode, EventNameSP.wrongCarModeAlertOnly)
    else:
      self.events.remove(EventName.wrongCarMode)

  def transition_paused_state(self):
    if self.state_machine.state != State.paused:
      self.events_sp.add(EventNameSP.silentLkasDisable)

  def replace_event(self, old_event: int, new_event: int):
    self.events.remove(old_event)
    self.events_sp.add(new_event)

  def data_sample(self):
    # When the safety and selfdrived do not agree on controls_allowed_lateral
    # we want to disengage sunnypilot. However the status from the panda goes through
    # another socket other than the CAN messages and one can arrive earlier than the other.
    # Therefore we allow a mismatch for two samples, then we trigger the disengagement.
    if not self.active or self.selfdrive.enabled:
      self.lateral_mismatch_counter = 0
    elif any(not ps.controlsAllowedLateral for ps in self.selfdrive.sm['pandaStates']
             if ps.safetyModel not in IGNORED_SAFETY_MODES):
      self.lateral_mismatch_counter += 1

  def update_events(self, CS: structs.CarState):
    if not self.selfdrive.enabled and self.enabled:
      if CS.standstill:
        if self.events.has(EventName.doorOpen):
          self.replace_event(EventName.doorOpen, EventNameSP.silentDoorOpen)
          self.transition_paused_state()
        if self.events.has(EventName.seatbeltNotLatched):
          self.replace_event(EventName.seatbeltNotLatched, EventNameSP.silentSeatbeltNotLatched)
          self.transition_paused_state()
      if self.events.has(EventName.wrongGear) and (CS.vEgo < 2.5 or CS.gearShifter == GearShifter.reverse):
        self.replace_event(EventName.wrongGear, EventNameSP.silentWrongGear)
        self.transition_paused_state()
      if self.events.has(EventName.reverseGear):
        self.replace_event(EventName.reverseGear, EventNameSP.silentReverseGear)
        self.transition_paused_state()
      if self.events.has(EventName.brakeHold):
        self.replace_event(EventName.brakeHold, EventNameSP.silentBrakeHold)
        self.transition_paused_state()
      if self.events.has(EventName.parkBrake):
        self.replace_event(EventName.parkBrake, EventNameSP.silentParkBrake)
        self.transition_paused_state()

      if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
        if CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS):
          self.transition_paused_state()

      self.events.remove(EventName.preEnableStandstill)
      self.events.remove(EventName.belowEngageSpeed)
      self.events.remove(EventName.speedTooLow)
      self.events.remove(EventName.cruiseDisabled)
      self.events.remove(EventName.manualRestart)
      self.events.remove(EventName.espActive)

    selfdrive_enable_events = self.events.has(EventName.pcmEnable) or self.events.has(EventName.buttonEnable)
    set_speed_btns_enable = any(be.type in SET_SPEED_BUTTONS for be in CS.buttonEvents)
    directional_lkas = uses_directional_lkas(self.CP)
    lkas_off = directional_lkas and any(be.type == ButtonType.lkas and not be.pressed for be in CS.buttonEvents)

    # wrongCarMode alert only or actively block control
    self.get_wrong_car_mode(selfdrive_enable_events or set_speed_btns_enable)

    if selfdrive_enable_events:
      if self.pedal_pressed_non_gas_pressed(CS):
        self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

      if directional_lkas or self.block_unified_engagement_mode():
        self.events.remove(EventName.pcmEnable)
        self.events.remove(EventName.buttonEnable)
    else:
      # Main can restore the Outback display without a Lane Centering press.
      if self.main_enabled_toggle and not directional_lkas:
        if CS.cruiseState.available and not self.selfdrive.CS_prev.cruiseState.available:
          self.events_sp.add(EventNameSP.lkasEnable)

    for be in CS.buttonEvents:
      if be.type == ButtonType.cancel:
        if not self.selfdrive.enabled and self.selfdrive.enabled_prev:
          self.events_sp.add(EventNameSP.manualLongitudinalRequired)
      if be.type == ButtonType.lkas and (CS.cruiseState.available or self.allow_always):
        if directional_lkas:
          # A restored Ready must never toggle an existing engagement off.
          brake_blocks = (CS.brakePressed or self.selfdrive.CS_prev.brakePressed) and self.steering_mode_on_brake in (
            MadsSteeringModeOnBrake.PAUSE, MadsSteeringModeOnBrake.DISENGAGE)
          if be.pressed == self.enabled or (be.pressed and (lkas_off or brake_blocks or not CS.canValid or not self.selfdrive.CS_prev.cruiseState.available)):
            continue
        elif not be.pressed:
          continue
        if self.enabled:
          if self.selfdrive.enabled:
            self.events_sp.add(EventNameSP.manualSteeringRequired)
          else:
            self.events_sp.add(EventNameSP.lkasDisable)
        else:
          self.events_sp.add(EventNameSP.lkasEnable)

    if not CS.cruiseState.available and not self.no_main_cruise:
      self.events.remove(EventName.buttonEnable)
      if self.selfdrive.CS_prev.cruiseState.available:
        self.events_sp.add(EventNameSP.lkasDisable)

    if directional_lkas and self.enabled and self.selfdrive.enabled and CS.brakePressed and self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
      self.transition_paused_state()

    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.DISENGAGE:
      if self.pedal_pressed_non_gas_pressed(CS) or (directional_lkas and self.enabled and CS.brakePressed):
        if self.enabled:
          self.events_sp.add(EventNameSP.lkasDisable)
        else:
          # block lkasEnable if being sent, then send pedalPressedAlertOnly event
          if self.events_sp.contains(EventNameSP.lkasEnable):
            self.events_sp.remove(EventNameSP.lkasEnable)
            self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

    if not lkas_off and self.should_silent_lkas_enable(CS):
      if self.state_machine.state == State.paused:
        self.events_sp.add(EventNameSP.silentLkasEnable)

    if self.lateral_mismatch_counter >= 200:
      self.events_sp.add(EventNameSP.controlsMismatchLateral)

    self.events.remove(EventName.pcmDisable)
    self.events.remove(EventName.buttonCancel)
    self.events.remove(EventName.pedalPressed)
    self.events.remove(EventName.wrongCruiseMode)

  def _panda_allows_steering(self, now: int) -> bool:
    sm = self.selfdrive.sm
    timestamp = sm.logMonoTime["pandaStates"]
    if not sm.valid["pandaStates"] or not sm.alive["pandaStates"] or not 0 <= now - timestamp <= PANDA_TIMEOUT_NS:
      return False
    if self._request_ns is not None and timestamp <= self._request_ns:
      return False
    states = sm["pandaStates"]
    if not states or not self.CP.safetyConfigs or any(ps.safetyModel not in IGNORED_SAFETY_MODES for ps in list(states)[1:]):
      return False
    ps = states[0]
    if self._request_ns is not None and self._pending_unified and not ps.controlsAllowed:
      return False
    return (ps.safetyModel == SafetyModel.subaru and ps.safetyParam == self.CP.safetyConfigs[0].safetyParam and
            ps.alternativeExperience == self.CP.alternativeExperience and bool(ps.alternativeExperience & ALTERNATIVE_EXPERIENCE.ENABLE_MADS) and
            not ps.safetyRxChecksInvalid and ps.controlsAllowedLateral)

  def _unified_acc_edge(self, CS: structs.CarState) -> bool:
    prev = self.selfdrive.CS_prev
    return (not self.block_unified_engagement_mode() and self.selfdrive.active and self.events.has(EventName.pcmEnable) and
            prev.cruiseState.available and not prev.cruiseState.enabled and CS.cruiseState.enabled and
            not prev.brakePressed and not CS.brakePressed and bool(self.CP.safetyConfigs) and
            bool(self.CP.safetyConfigs[0].safetyParam & SubaruSafetyFlags.OUTBACK_UNIFIED))

  def _check_directional_permission(self, CS: structs.CarState, now: int, fresh: bool, unified: bool):
    # Keep both the engagement alert and the state transition pending until a
    # post-request Panda sample confirms independent lateral permission.
    resume = self.events_sp.has(EventNameSP.silentLkasEnable)
    requested = self.events_sp.has(EventNameSP.lkasEnable)
    # Events can contain duplicates and remove() consumes only one occurrence.
    for events, names in ((self.events, (EventName.pcmEnable, EventName.buttonEnable)),
                          (self.events_sp, (EventNameSP.lkasEnable, EventNameSP.silentLkasEnable))):
      for name in names:
        while events.has(name):
          events.remove(name)
    off = any(be.type == ButtonType.lkas and not be.pressed for be in CS.buttonEvents)
    # ACC alone must not start steering with the camera already Off. Otherwise
    # the next Lane Centering tap can produce Ready instead of a disable.
    pending_unified = self._request_ns is not None and self._pending_unified
    missing_display = (unified or pending_unified) and not requested and not (self.selfdrive.CS_prev.outbackLkasReady and CS.outbackLkasReady)
    blocked = (off or missing_display or not CS.cruiseState.available or not CS.canValid or not fresh or
               (CS.brakePressed and self.steering_mode_on_brake != MadsSteeringModeOnBrake.REMAIN_ACTIVE) or
               any(self.state_machine.check_contains(et) for et in (ET.NO_ENTRY, ET.USER_DISABLE, ET.IMMEDIATE_DISABLE)))
    alerts = self.selfdrive.state_machine.current_alert_types
    # A paused system generates a new resume event every tick. A lost sample
    # must not let it silently restart the permission timeout.
    if self.enabled and self._request_ns is not None and blocked and not off:
      self.events_sp.add(EventNameSP.manualSteeringRequired)
    if blocked and (requested or unified or self._request_ns is not None) and not off and not self.enabled:
      self.events_sp.add(EventNameSP.manualSteeringRequired)
      alerts.append(ET.USER_DISABLE if self.selfdrive.enabled or not self.state_machine.check_contains(ET.NO_ENTRY) else ET.NO_ENTRY)
    if pending_unified:
      if requested:
        # A separate qualified Lane Centering request supersedes the pending ACC request.
        self._request_ns = None
      elif not (self.selfdrive.active and CS.cruiseState.enabled and self.unified_engagement_mode) or CS.brakePressed:
        self._request_ns = None
    if blocked or (self.enabled and not resume):
      self._request_ns = None
    elif (requested or resume or unified) and self._request_ns is None:
      self._request_ns = now
      self._pending_unified = unified and not requested

    if self._request_ns is not None:
      if now - self._request_ns > PANDA_TIMEOUT_NS:
        self._request_ns = None
        self.events_sp.add(EventNameSP.controlsMismatchLateral)
        self.events_sp.add(EventNameSP.manualSteeringRequired)
        alerts.append(ET.USER_DISABLE if self.selfdrive.enabled else ET.NO_ENTRY)
      elif self._panda_allows_steering(now):
        self._request_ns = None
        self.events_sp.add(EventNameSP.silentLkasEnable if resume else EventNameSP.lkasEnable)
        # ACC engaged on an earlier tick, so its alert types no longer include ENABLE.
        if self.selfdrive.enabled and not resume and ET.ENABLE not in alerts:
          alerts.append(ET.ENABLE)
    elif self.active and not self.events_sp.contains(ET.USER_DISABLE) and not self._panda_allows_steering(now):
      self.events_sp.add(EventNameSP.controlsMismatchLateral)
      if self.selfdrive.enabled:
        alerts.append(ET.IMMEDIATE_DISABLE)

  def update(self, CS: structs.CarState, *, fresh: bool = True):
    if not self.enabled_toggle:
      return

    directional = uses_directional_lkas(self.CP)
    if not directional:
      self.data_sample()

    # Capture the accepted PCM edge before removing cruise events from MADS.
    unified = directional and self._unified_acc_edge(CS)
    self.update_events(CS)

    if not self.CP.passive and self.selfdrive.initialized:
      if directional:
        self._check_directional_permission(CS, time.clock_gettime_ns(PANDA_CLOCK), fresh, unified)
      self.enabled, self.active = self.state_machine.update()

    # Copy of previous SelfdriveD states for MADS events handling
    self.selfdrive.enabled_prev = self.selfdrive.enabled
