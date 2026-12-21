# Subaru review · 2022 Outback Limited first

Reviewed sunnypilot `3c60e59e0` and its pinned opendbc `bce48b334`. Eleven independent reviews covered vehicle state, steering, cruise, displays, MADS, stop-and-go, safety firmware, pre-global, identification, UI and manufacturer documentation. Compared with [prior findings](findings.md) and [release notes from the earlier review](future_fixes.md) after the independent pass. The latter covers a different revision. No changes to driving code.

The [2020–22 Outback](opendbc_repo/opendbc/car/subaru/values.py#L132) uses Global Gen 2, torque steering, and stock EyeSight adaptive cruise. Limited has no separate code branch. The [optional Subaru auto-resume feature](opendbc_repo/opendbc/sunnypilot/car/interfaces.py#L172) excludes Gen 2. [Direct longitudinal control](opendbc_repo/opendbc/car/subaru/interface.py#L92) is disabled across Subaru. The first two findings below are in the active stock-cruise path.

## New findings for the Outback

### 1. A steering prompt can replace two stock collision messages

**Fix first. Reproduced in packed output.** With the incoming cluster message set to pre-collision braking (6), audio alert 5 and optional infotainment state obstacle detected (2), a simultaneous steering prompt encoded hands-on-wheel (1 and 3 respectively). Audio remained 5. See [cluster writer](opendbc_repo/opendbc/car/subaru/subarucan.py#L111), [infotainment writer](opendbc_repo/opendbc/car/subaru/subarucan.py#L246), [cluster definitions](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L298) and [infotainment definitions](opendbc_repo/opendbc/dbc/generator/subaru/subaru_global_2017.dbc#L64).

The [recognized stock AEB event](openpilot/selfdrive/selfdrived/events.py#L305) normally takes highest priority. The [recognition predicate](opendbc_repo/opendbc/car/subaru/carstate.py#L132) requires a specific status and nonzero brake pressure on another message. Check for timing gaps before pressure rises or across different update rates. The fixture supplies simultaneous inputs directly. It establishes neither their frequency nor loss of physical braking.

Preserve stock collision messages on both displays. Test a steering prompt before, during and after a stock warning, with and without the infotainment frame. Include unknown stock alerts in the priority review.

### 2. Cancel can carry a second cruise command and repeat the counter

**Fix first. Reproduced in packed output.** [Controls](openpilot/selfdrive/controls/controlsd.py#L182) can continue requesting cancel while stock cruise remains engaged. The [controller](opendbc_repo/opendbc/car/subaru/carcontroller.py#L122) uses the latest stock counter plus one on every such tick. The [packer](opendbc_repo/opendbc/car/subaru/subarucan.py#L30) copies SET and RESUME, then sets CANCEL and inactive throttle. [Panda](opendbc_repo/opendbc/safety/modes/subaru.h#L147) checks the latter two fields only.

With cached counter 4, five controller ticks produced five bus 1 messages with counter 5. With RESUME initially set, each contained CANCEL and RESUME. A second run produced CANCEL and SET. This does not establish failed cancellation or acceleration. Clear conflicting request bits during cancel and test the same invariant in firmware. Measure actual counter progression, concurrent stock traffic and cancel acknowledgement before changing retry timing. Cover wraparound, delayed frames and an already-released cruise button.

### 3. Two ways to lose infotainment information

**Conditional.** [Startup detection](opendbc_repo/opendbc/car/subaru/interface.py#L24) gates [replacement of 0x323](opendbc_repo/opendbc/car/subaru/carcontroller.py#L108). [Global safety](opendbc_repo/opendbc/safety/modes/subaru.h#L41) always lists it for [static forwarding suppression](opendbc_repo/opendbc/safety/safety.h#L252). If the first frame arrives after fingerprinting, the controller has no replacement. Separately, the [DBC](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L247) describes only 24 of 64 bits. Repacking zeros bit 23 and bits 25–63. A synthetic round trip changed `b80080fe12345678` to `2600000000000000` including checksum recalculation. Check cold-start traces for delayed arrival and nonzero unmodeled bits before changing forwarding or message layout.

### 4. Numbered gears and an open liftgate are invisible to vehicle state

**Reproduced using decoded inputs.** The [gear table](opendbc_repo/opendbc/dbc/generator/subaru/subaru_global_2017.dbc#L65) returns strings 1–6 for raw values 137, 145, 153, 161, 169 and 177. The [generic mapping](opendbc_repo/opendbc/car/interfaces.py#L35) returns unknown for all six, while 121 correctly returns drive. This reaches [wrongGear](openpilot/selfdrive/car/car_events.py#L113). Validate paddle and manual-mode logs before mapping, and decide engagement eligibility independently. No evidence here that every code occurs on the Limited.

[Door parsing](opendbc_repo/opendbc/car/subaru/carstate.py#L111) checks four doors. With only [DOOR_OPEN_TRUNK](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L192) set, doorOpen remained false. Pre-global has a [separate hatch bit](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_preglobal_2015.dbc#L208). The existing Volkswagen door-open check below provides a precedent.

### 5. Optional torque compensation depends on driving history

**Shared code, static finding.** The [friction calculation](openpilot/sunnypilot/selfdrive/controls/lib/latcontrol_torque_ext_base.py#L96) starts with an acceleration-error multiplier of 0.7. A [zero lookahead jerk](openpilot/sunnypilot/selfdrive/controls/lib/latcontrol_torque_ext_base.py#L132) changes it to 1.0 for the life of that instance. Identical later inputs can therefore contribute 1.0 rather than 0.7 times the error. Both [jerk-aware](openpilot/sunnypilot/selfdrive/controls/lib/latcontrol_torque_jerk_aware.py) and [neural](openpilot/sunnypilot/selfdrive/controls/lib/nnlc/nnlc.py) paths use the helper. Compare a curve alone with the same curve after a straight section. Compute the fallback per update if temporary behavior is intended. The multiplier difference does not quantify a change in final steering torque.

### 6. Incompatible steering families can pass fuzzy identification

**Synthetic hardening case only.** Combining the first 2020–22 Outback ABS, engine and transmission entries with 2023 Outback EPS and camera entries returned the older, control-capable Outback as a unique fuzzy match. The 2019–21 and 2022–24 Foresters behaved similarly. [Fuzzy matching](opendbc_repo/opendbc/car/fw_versions.py#L18) excludes EPS and camera, and [vehicle selection](opendbc_repo/opendbc/car/car_helpers.py#L137) accepts a single candidate. The newer families use angle steering and remain dashcam-only. No same-address firmware overlap was found between the paired generations in this database. These deliberately mixed sets provide no evidence of normal cars being misidentified. Consider rejecting positive contradictory steering-family evidence while tolerating missing responses.

## Existing sunnypilot features worth connecting on the 2022 Outback

These are integrations with existing behavior. Each needs a verified Subaru input. Page numbers refer to [2022 EyeSight diagnostics](<../../../../subaru/PubNo_ G2610BE Version_ 037.pdf>).

### 1. Correct the MADS steering indicator and button lifecycle

[Hyundai already selects its LKAS icon using MADS lateral state](opendbc_repo/opendbc/sunnypilot/car/hyundai/mads.py#L55). Use that distinction for Subaru’s existing indicator. Test steering-only, ACC-only, paused, disengaging and disabled states. Preserve stock collision messages during every transition.

The [Subaru event helper](opendbc_repo/opendbc/sunnypilot/car/subaru/mads.py#L30) emits only pressed events. For off → ready → off it emits LKAS pressed, then unknown pressed. The [shared button tracker](openpilot/sunnypilot/selfdrive/selfdrived/button_state_tracker.py#L10) consequently leaves the LKAS bit set and sets the unknown bit. This is a telemetry bug separate from the Panda latch. [MADS itself](openpilot/sunnypilot/mads/mads.py#L174) consumes pressed events directly.

The host recognizes off → ready but skips off → active. [Panda](opendbc_repo/opendbc/safety/modes/subaru.h#L87) accepts every nonzero value and never clears the pressed input on off. Pages 22–24 distinguish physical switches. Pages 45–46 distinguish four display modes from steering control activity. The [DBC](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L301) labels three states. Treat raw 3 as unclassified. Verify physical intent before generating paired events. Test startup already active, lane loss, brake disengagement and repeated presses without resetting either side.

### 2. Connect the existing “Press Resume” alert to confirmed EyeSight hold

[GM raises resumeRequired](openpilot/selfdrive/car/car_events.py#L83), which already has a [driver prompt](openpilot/selfdrive/selfdrived/events.py#L408). Subaru [reports cruise standstill](opendbc_repo/opendbc/car/subaru/carstate.py#L123) but lacks that event. Compare [Cruise_State](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L291) and [Cruise_Hold](opendbc_repo/opendbc/dbc/generator/subaru/subaru_global_2017.dbc#L44) against the cluster. Pages 38–39 distinguish HOLD display and actual hold. Require stock ACC engaged and a verified need for driver action. Exclude ordinary stops, driver braking, automatic restart and lateral-only operation. This uses the existing alert without commanding resume.

### 3. Supply missing inputs to existing engagement checks

- **Liftgate.** [Volkswagen](opendbc_repo/opendbc/car/volkswagen/carstate.py#L184) includes the hatch in doorOpen. Confirm the Outback trunk bit with a stationary open/close trace, then test the [common door event](openpilot/selfdrive/car/car_events.py#L109) with all doors closed and only the liftgate open.
- **Parking brake.** [Toyota](opendbc_repo/opendbc/car/toyota/carstate.py#L72) and [Honda](opendbc_repo/opendbc/car/honda/carstate.py#L155) populate parkingBrake. Subaru already parses the message containing [Cruise_EPB](opendbc_repo/opendbc/dbc/generator/subaru/subaru_global_2017.dbc#L56). Verify it tracks manual application and release even with cruise off, separately from ACC hold and Auto Vehicle Hold. A false positive can cause [disengagement or blocked entry](openpilot/selfdrive/selfdrived/events.py#L533). Reject the signal if it only describes a cruise request.

### 4. Support standard cruise buttons, then assess Intelligent Cruise Button Management

[Mazda](opendbc_repo/opendbc/car/mazda/carstate.py#L121) publishes paired cruise button events. Verify [Subaru Main, Set and Resume](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L65) against labeled taps, holds and releases. Merge events with LKAS. Check [MADS wrong-mode handling](openpilot/sunnypilot/mads/mads.py#L152) and [Speed Limit Assist release handling](openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_assist.py#L149). Receiving buttons alone does not enable speed adjustment.

[Mazda’s adapter](opendbc_repo/opendbc/sunnypilot/car/mazda/icbm.py#L27) illustrates the second requirement, a supported way to request a stock set-speed change. Subaru has no equivalent verified for Gen 2. [Current firmware](opendbc_repo/opendbc/safety/modes/subaru.h#L147) permits only cancellation on ES_Distance. The manual documents physical switch inputs, which do not establish an accepted command path. Keep the capability disabled pending evidence of reliable target feedback, units, increments, driver override, hold behavior and independent safety enforcement.

This is the common dependency for [custom ACC increments and Smart Cruise Control Vision/Map](openpilot/sunnypilot/selfdrive/car/interfaces.py#L78) and [Speed Limit Assist beyond warning mode](openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/helpers.py#L38) with stock EyeSight. The existing [gap-button personality shortcut](openpilot/selfdrive/selfdrived/selfdrived.py#L527) separately requires openpilot longitudinal control, so adding button events would not activate it.

### DBC documentation bug

Page 38 lists 16 distance bins including 70–75 m. The [Far_Distance comment](opendbc_repo/opendbc/dbc/generator/subaru/_subaru_global.dbc#L292) skips that bin, begins at raw 1 and ends at 15. Check raw 0, 1, 14 and 15 with and without a lead before correcting the comment. The optional resume code uses Close_Distance.

## Other platforms and shared support

| Priority | Finding and evidence | Recommended check |
|---|---|---|
| High | Pre-global [parser](opendbc_repo/opendbc/can/dbc.py#L271) lacks the Global integrity handling. Ten identical invalid-checksum ES_Distance samples at 50 ms intervals kept the isolated parser valid. The [writer](opendbc_repo/opendbc/car/subaru/subarucan.py#L302) changed `0100000000000000` to `0100000000000001`, supplying a valid checksum over suspect data. | Validate source checksum, counter and age before regenerating. Test missing, frozen and corrupt input plus recovery. |
| High | Pre-global [MAIN handling](opendbc_repo/opendbc/car/subaru/carcontroller.py#L80) treats physical and simulated presses alike. A held 1 produces 1,0,1 across three sends. Once ready, cruise off also triggers repeated MAIN requests. If accepted after manual off, the resulting availability edge can request [MADS enable](openpilot/sunnypilot/mads/mads.py#L165). | Separate physical input from generated pulses. Replay manual off with main-based MADS enabled. Actual vehicle response is unknown. |
| High | [Subaru parameters](opendbc_repo/opendbc/car/subaru/interface.py#L108) enable pre-global control, but [firmware registration](opendbc_repo/opendbc/safety/safety.h#L369) requires ALLOW_DEBUG. A host C build without it rejected mode 22 and accepted Global mode 11. | Check [build configuration](panda/SConscript#L12) in CI and expose actual capability. This does not identify the installed firmware on any car. |
| Medium | Pre-global [steering rate](opendbc_repo/opendbc/car/subaru/carstate.py#L69) stays zero, so measured jerk is unavailable to the optional torque controllers. | Verify angle cadence, sign, filtering and model training inputs before enabling a derived rate. |
| Medium | A stale or missing platform in a nonempty [settings bundle](openpilot/selfdrive/ui/sunnypilot/layouts/settings/vehicle/brands/subaru.py#L36) can raise KeyError. [Sunnylink](openpilot/sunnypilot/sunnylink/capabilities.py#L129) catches unknown names. | Test invalid and cross-brand bundles. Disable unsupported controls consistently. |
| Medium | [Stop-and-go state collection](opendbc_repo/opendbc/sunnypilot/car/subaru/stop_and_go.py#L117) accesses Brake_Pedal even when disabled. [Lazy registration](opendbc_repo/opendbc/can/parser.py#L116) makes it part of CAN validity even on Gen 2 and hybrids. | Check actual message availability before narrowing subscriptions. No missing-frame route was demonstrated. |
| Documentation | [Compatibility guidance](openpilot/selfdrive/car/CARS_template.md#L33) promises every EyeSight car works despite hybrid and angle exclusions. [Forester Hybrid](opendbc_repo/opendbc/car/tests/routes.py#L30) lacks route coverage. | Qualify by platform, model year and equipment. Obtain hybrid route coverage before expanding support. |

## Relationship to earlier findings

The independent pass also confirmed the mismatched MADS indicator. [Steering](opendbc_repo/opendbc/car/subaru/carcontroller.py#L45) follows lateral activity, while the [dashboard](opendbc_repo/opendbc/car/subaru/carcontroller.py#L104) follows overall engagement. The fixture encoded off during lateral-only use. The disabled branch also retains the incoming LKAS_ACTIVE bit. Test both split engagement states and define ready, paused and active separately.

For eligible older models, [resume state](opendbc_repo/opendbc/sunnypilot/car/subaru/stop_and_go.py#L30) survives interrupted eligibility. An isolated fixture also triggered on the first 3.5 m sample against the initial zero baseline and continued for 14 ticks after re-enabling while moving. Require a fresh baseline and reset pending state. The independent C check confirmed duplicate pre-global pedal forwarding. The missing [firmware checks](opendbc_repo/opendbc/safety/modes/subaru_common.h#L16), conflicting preferences and dashcam-only Forester eligibility remain concerns. Use one mutually exclusive mode and a common eligibility function.

The dormant [EyeSight teardown](opendbc_repo/opendbc/car/subaru/interface.py#L116) misbinds its positional arguments. Initialization also ignores failed ECU communication control. Keep this separate from stock cancellation. Earlier wheelbase measurements, map timing and speed-button experiments were not repeated here.

## Verification and reproduction

Run from the repository root in an environment with opendbc dependencies.

```sh
PYTHONPATH=opendbc_repo python subaru_review_checks.py
PYTHONPATH=opendbc_repo python -m unittest opendbc.car.subaru.tests.test_subaru opendbc.safety.tests.test_subaru opendbc.safety.tests.test_subaru_preglobal
```

The [offline probes](subaru_review_checks.py) print observations, with no vehicle connection. They exercise the real parser, controller, packer and firmware matcher using synthetic inputs. The Outback fixture injects decoded state directly and bypasses event arbitration. All 15 platform definitions initialized and completed a synthetic update/apply smoke check, including passive platforms. The existing suites yielded **417 passed, 58 skipped**. No live ECU, road test or full route replay was performed. The [Outback replay entry](opendbc_repo/opendbc/car/tests/routes.py#L349) is a useful baseline, though button intent and actual displayed warnings still need synchronized evidence.
