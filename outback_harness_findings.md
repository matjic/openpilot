# 2022 Outback Limited with EyeSight and comma four

**Keep the Subaru B harness for now.** The published v3 design already exposes both networks. A replacement cable alone cannot add a second independent bridge or enable stock ACC speed changes.

## What reaches the device

The [roof diagram, grid B-2](<../../../../subaru/LEGACY 22MY PubNo_ G2610BE Version_ 037 roof wiring.pdf#page=1>) locates the 16-way Rf21 connector at the overhead stereo camera. The table matches Subaru's [camera terminal table, pp. 23–24](<../../../../subaru/PubNo_ G2610BE Version_ 037.pdf#page=23>) and [CAN drawing, p. 2](<../../../../subaru/2022 Subaru Outback - CAN Communication Wiring (macOS).pdf#page=2>) to the [Subaru B cable](../../commaai/hardware/harness/v3/Subaru_B_Harness.pdf) and [v3 harness box](../../commaai/hardware/harness/v3/Harness_Box.pdf). Connector views differ between drawings. The mapping follows terminal numbers.

| Rf21 | Factory circuit | Subaru B routing |
|---|---|---|
| 1 and 2 | Advanced Safety CAN | CAN0 on the car side and CAN2 on the camera side. The box can separate these two sides. |
| 9 and 10 | Power Unit CAN (PU1) | Both ends share CAN1. The camera and vehicle remain directly connected. |
| 14 through 16 | Steering switch inputs and return | Straight through on PT3 through PT5. The box has no connection to these switch wires. |

The generic box drawing calls CAN1 “radar”. Subaru's own circuit name here is Power Unit CAN. U1 and U2 switch the two wires of **one** CAN pair together. The repeated CAN1 pins share the same electrical connections. A device can hear and transmit on that shared network, but it cannot withhold an original camera message from the vehicle. See [comma's v3 guide](../../commaai/hardware/harness/BUILD_HARNESS.md#L28-L40).

## Why another cable or panda isn't enough

Two independent inline CAN bridges need four simultaneously active endpoints. The internal panda [has three controllers](panda/board/can.h#L4). [Cuatro](panda/board/boards/cuatro.h#L124) uses [shared controller routing](panda/board/boards/red.h#L29-L66) for the normal and OBD paths. The fourth transceiver is an alternate connection. Moving the one split to PU1 would lose the existing Advanced Safety split used for steering.

The [2023 Gen 2 experiment](https://github.com/commaai/openpilot/issues/28159) reported custom hardware and a second panda for longitudinal control. This branch [selects one internal panda](openpilot/selfdrive/pandad/pandad.py#L63-L76) and [expects exactly one](openpilot/selfdrive/pandad/pandad.py#L119-L132). The experiment does not establish that stock EyeSight will accept both speed adjustments.

## What the software establishes

[Outback state parsing](opendbc_repo/opendbc/car/subaru/carstate.py#L155-L176) can observe optional button events on CAN1. The [controller](opendbc_repo/opendbc/car/subaru/carcontroller.py#L121-L125) already uses that network for cancellation. The [stock safety policy](opendbc_repo/opendbc/safety/modes/subaru.h#L153-L165) rejects SET and RESUME. Seeing a switch report establishes neither which ECU owns the target nor whether it accepts a substitute report.

The most useful remaining evidence would be an archived, full-rate stock Outback log with known taps, holds and displayed target changes. Compare the [signals listed here](outback_icbm_research.md#best-next-investigation-on-obnew) offline. This can resolve timing and feedback questions. Establishing command acceptance would require separate isolated bench evidence with factory EyeSight active.

## Verification scope

Reviewed hardware fd24089, sunnypilot 1e7814bb1, panda bb6cef0 and opendbc 7e5558e. Offline tests ran from `opendbc_repo` with 81 passes and 7 skips.

```sh
python -m unittest opendbc.car.subaru.tests.test_outback opendbc.safety.tests.test_subaru.TestSubaruGen2TorqueStockLongitudinalSafety
```

No physical harness revision, continuity or ECU behavior was measured. No vehicle traffic was sent.
