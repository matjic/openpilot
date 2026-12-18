# Stock Outback speed adjustments and sunnypilot Panda

Reviewed local obnew at `1e7814bb1`, Panda `bb6cef0`, opendbc `7e5558e`. The current stock Gen 2 path supports cancellation. There is no stock Subaru ICBM override in this checkout.

## Which safety code runs?

The [submodule definitions](../.gitmodules) select the sunnypilot forks. [SConstruct](../SConstruct#L33) selects the repository opendbc and includes the [Panda build](../panda/SConscript#L98). [Panda main](../panda/board/main.c#L13) includes opendbc safety. The [host input path](../panda/board/can_comms.h#L98) uses the [transmit check](../panda/board/drivers/can_common.h#L163). [The safety dispatcher](../opendbc_repo/opendbc/safety/safety.h#L226) requires the selected model's approval. A message's presence in the permitted message list alone does not grant permission for its contents.

[Subaru safety](../opendbc_repo/opendbc/safety/modes/subaru.h#L154) rejects SET and RES, including when paired with cancellation. It requires standalone cancellation with inactive throttle for that message. [Gen 2 selection](../opendbc_repo/opendbc/safety/modes/subaru.h#L198) uses the same check. The sunnypilot MADS extension handles lateral engagement state and provides no exception here. Both existing [stock cancellation tests](../opendbc_repo/opendbc/safety/tests/test_subaru.py#L108) passed against the host-compiled policy, including checks with controls allowed and disallowed.

## Earlier software checks

- [Outback configuration](../opendbc_repo/opendbc/car/subaru/tests/test_outback.py#L12) leaves speed ownership with factory cruise and ICBM unavailable, even with button detection. [ICBM](../openpilot/sunnypilot/selfdrive/car/intelligent_cruise_button_management/controller.py#L117) skips adjustments under factory speed ownership.
- The [Subaru adapter](../opendbc_repo/opendbc/car/subaru/carcontroller.py#L29) accepts the shared extension object but never consumes an ICBM request. The [cancel helper](../opendbc_repo/opendbc/car/subaru/subarucan.py#L63) clears both adjustment fields. The Gen 2 Outback does not use the separate stop-and-go extension.
- The driver resume prompt and input decoding are separate from transmitting a request. Other supported makes have explicit controller integration. Fourteen Outback, HUD and stop-and-go tests passed offline.

The Outback resume prompt is now suppressed because the vehicle-state parser has no verified parking-brake status. The EyeSight `Cruise_EPB` signal still needs validation against manual parking-brake application and release with cruise off.

## Version boundary

Sunnypilot commit `eb0ba04e3` pins opendbc `7e5558e`, which explicitly enforces standalone cancel. The older obtest recording checkout at `7448a370e` already required cancel for the stock path but lacked the newer explicit exclusion check. That distinction does not establish an adjustment feature or factory acceptance.

Across 29 December segments, all valid recorded carParams safety configurations identified Subaru Gen 2 with openpilot longitudinal control off. Valid pandaStates included 16,233 Subaru Gen 2 samples and 151 diagnostic-mode samples. These fields identify the selected policy, not the exact running binary. The obnew build directory has no signed firmware image, and no matching Panda startup signature log was found in those captures. No connected device was queried and no firmware was installed.

[Factory firmware findings](FIRMWARE_TRANSITIONS.md) concern processing of factory switches. They leave independent adjustment acceptance unverified. Panda permission alone would not resolve that question.
