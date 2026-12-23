# Outback cruise adjustment handoff

Start from `obnew` at swipe preview commit `aef6c4fba`, with opendbc `605f2fad` and Panda `cfe67455`. The goal is one manually requested factory cruise set-speed adjustment per Mici swipe on the 2022 Subaru Outback (Global Gen 2), with ICBM off and EyeSight controlling acceleration and braking.

## Current behavior

**Production configurations enable live swipe actuation.** Fingerprint detection sets `OUTBACK_SWIPE` (bit 5) alongside `GEN2` and `OUTBACK_LKAS` for the Gen 2 Outback with detected cruise buttons. Mici publication, the card consumer, the Subaru controller and Panda still require this flag as an additional arm, and all freshness, gating and cleanup checks remain in force. EyeSight acceptance of the injected sequence has not been verified on a bench or vehicle. Standalone CANCEL remains available independently.

“Request sent” confirms UI publication only. There is no ECU acknowledgement or confirmation of a target change. The Panda hook checks fresh camera-bus dash data for conventional mode, HOLD and an invalid target. EyeSight acceptance, driver priority, CANCEL sequencing, deferred cleanup and these gating conditions still need isolated bench validation.

## Behavior with live actuation

- [Mici](openpilot/selfdrive/ui/mici/onroad/augmented_road_view.py) keeps previews available without carControl. All changed slots from one touch poll enter the queue together. Secondary touches cancel recognition. Canceled multitouch gestures and debounced vertical drags cannot open Home. A blocker at touch-down or during movement prevents publication for that gesture while preserving click suppression. Predictions use factory cluster units and convert to display units.
- [The request](openpilot/cereal/custom.capnp) carries monotonic touch-down in `startedNs` and release in both `emittedNs` and `requestId`. [The consumer](openpilot/sunnypilot/selfdrive/car/outback_swipe.py) accepts gestures lasting 60–750 ms whose entire duration falls inside uninterrupted eligibility. Old requests without a start time fail closed. Future, malformed and mismatched IDs cannot advance the duplicate filter.
- [card](openpilot/selfdrive/car/card.py) requires initialization and current, alive, valid carControl. Empty CAN reads, consumer stalls over 150 ms and accepted sample gaps over 150 ms break eligibility, including recovery in the same drain. A factory CANCEL stays active until a neutral sample arrives. The preview, consumer and controller require accepted ES_Distance, CruiseControl, ES_DashStatus, switch, wheel, brake and throttle samples no older than 150 ms on the CAN clock. [Subaru decoding](opendbc_repo/opendbc/car/subaru/carstate.py) retains interruptions within a batch even when its final sample looks healthy.
- [The controller](opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py) spaces assertions by at least 800 ms. An unsent press expires after 150 ms. RES increases and SET decreases, both with inactive throttle. The sender tracks accepted factory counter transitions across wraps and retains host progress across CANCEL and cleanup. Ambiguous jumps of eight or more block new gestures. Three consecutive ordered samples can establish a new baseline for cleanup without allowing a new assertion on that tick.
- Neutral cleanup is due after 50 ms. It waits for valid distance and cruise feedback and neutral physical switches. Fresh ACC-off retires a pending release. Factory CANCEL during a press takes priority over neutral cleanup. Standalone host CANCEL remains available. For a sent cleanup, the sender requires a matching Panda return on the expected bus with the same payload within 150 ms of the CAN reference. A missing, rejected or late return blocks further assertions. A subsequent standalone CANCEL with a valid CAN clock and matching return can clear the block. There is no automatic press retry. The Panda return marks TX queue submission only.
- [Panda](opendbc_repo/opendbc/safety/modes/subaru.h) requires both Outback flags, fresh wheel-speed, brake, throttle, switch, cruise and dash inputs, active controls, cruise Main, motion, no pedal or driver input, and inactive throttle. It checks the dash conventional-mode bit, HOLD states 1 and 3 and raw target sentinels. Only one neutral release is accepted per latched press while the switches are neutral. CANCEL can clear the latch. [Safety tests](opendbc_repo/opendbc/safety/tests/test_subaru.py) · [Controller tests](opendbc_repo/opendbc/car/subaru/tests/test_outback.py) · [Handoff tests](openpilot/sunnypilot/selfdrive/car/test_outback_handoff.py)
- Default route replay blocks `outbackCruiseRequest` alongside `userBookmark`, preserving the Mici publisher’s ownership. `--all` retains every service, while card process replay explicitly inputs `outbackCruiseRequest`. With the swipe flag, request age and controller timing use the final CAN event in a replay batch. [Replay](openpilot/tools/replay/replay.cc#L13) · [Mici handler](openpilot/selfdrive/ui/mici/onroad/augmented_road_view.py#L257)
- Recorded moving taps went to the next 5 mph boundary in the requested direction when within the allowed range. A physical RES press in HOLD can resume without changing the set speed. Compare the cluster and both factory target reports (`0x241`, `0x321`) using `python -m tools.car_porting.subaru_acc --rlog <route>`. [Investigation](OBNEW_INVESTIGATION.md#4-factory-cruise-firmware-and-automatic-adjustment)

## Swipe diagnostics

Use the [SSH copy and offline audit instructions](tools/car_porting/subaru_acc.md#audit-touchscreen-swipes) for completed full-rate rlogs.
Structured `outback_swipe` events in `logMessage` carry the same request ID from Mici through card and the controller.
The [analyzer](tools/car_porting/subaru_swipes.py) checks raw transmissions, Panda echoes and both factory target reports.
Outcome classification runs offline and has no control authority.

## Remaining work

1. EyeSight acceptance of the injected `ES_Distance` assertion/release sequence is still unverified on a vehicle. Verify on an isolated bench that one gesture causes exactly one intended factory target change with no unexpected engagement or HOLD release, using the cluster and factory target reports (`0x241`, `0x321`). [Field test workflow](tools/car_porting/subaru_outback_field_tests.md)
2. Verify a freshly built Panda with the updated Subaru safety hook accepts the intended assertion/release sequence and rejects the same frames outside the gated conditions.
3. Revisit the Subaru safety packet/test expectations and field workflow once bench evidence exists. Keep ICBM disabled.

Focused host tests and the existing native route test passed. No firmware flash, bench transmission or vehicle validation was performed.
