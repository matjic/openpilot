# Can a pending adjustment reengage cruise?

December 17, 2026. Offline comparison of four engine controller exports, one related EyeSight package and two US Outback recordings.

**The ordinary resume logic distinguishes a held input from a newly recognized press.** The comparison ECMs remember the preceding processed switch state even when resume is inhibited. A RES signal already seen as high, continuously high through cancellation and still high when eligibility returns, supplies no new rising edge. A press first recognized after cancellation could qualify. A delayed target report alone establishes neither event. This conclusion is limited to the identified branch and sampled internal state.

## Interpretation of the earlier simulation

The 94/96 result counts synthetic numeric target deliveries under a deliberately delayed interruption assumption. The simulation does not feed switch events into factory engagement logic. Those 94 events cannot be counted as reengagements or used to estimate their probability. There is no identified queue in the reviewed ECM branch that guarantees an already scheduled repeat will execute after cancellation.

| What the ECM samples | Evidence in the comparison branch |
|---|---|
| RES already high, remains high through inhibition | The saved state remains high. No second edge for ordinary resume. |
| RES rises while resume is inhibited | The branch records the input even on rejection. Recovery of eligibility alone does not replay that edge. |
| RES is observed as newly high after eligibility returns | The ordinary resume branch can consider retained speed, current state and other conditions. |
| Release of a short RES press | A release can participate in active target adjustment. The ordinary resume check uses a press edge. |
| Numeric target changes or remains stored | Target memory and engagement have separate update rules. Neither observation is a sufficient engagement test. |

## Engine firmware evidence

The local exports in `~/subaru/ROM-decompilations/pass2/` are three 2022 Foresters and a 2022 Crosstrek. No verified image matches the logged engine response `E222603007`. Routine names below describe inferred behavior. References use `XE1R202G00G/decompiled.c` line numbers.

- **Input and ordering.** Lines 60360–81 and 60427–81 derive switch and cancel-like states. Switch processing and cruise decisions have different callers (46318, 46470, 60639–50). Ordering within the decision pass at 64011–46 cannot settle how physically simultaneous inputs arrive.
- **Cancellation.** Lines 62127–85 inhibit the main and secondary eligibility gates when the inferred cancel flag is sampled. The primary request clears at 62658–67. Clearing the target is a separate decision at 62226–42 and 63175–79. The physical brake, a cancel-like input and a falling engagement indication are distinct observations.
- **Engagement.** Lines 62282–62365 check new SET, or RES with apparently empty memory. Lines 62419–92 check the saved and current RES state for ordinary resume and update saved state on rejected paths. Another state-dependent route at 62384–62417 can reach the resume decision without this edge. The inferred cancellation condition clears a prerequisite latch. Its exact role remains unresolved.
- **Adjustments.** Lines 62841–64 distinguish short-release and alternative press logic. Eligibility updates at 62970–89, after the increase decision. Four initial-duration counters reset when all three gates are low at 62997–63002. Separate repeat counters have conditional resets at 63637–38, 63757–60 and 63857–62. An outer branch can skip them. A universal reset on every disengagement is unproven.
- **Cross-build limits.** The cancel candidate, ordinary resume routine, active increment decision and adjustment eligibility have matching normalized structure in all four builds. The downstream engagement routine differs between the Foresters and Crosstrek. Structural matching cannot establish identical calibrations, caller inputs or the US Outback implementation.

## EyeSight evidence

The recovered comparison package `87501AN103` is catalogued for a 2021 Europe/General Outback. The recovered directory is `/private/tmp/subaru-eyesight-hpwl6pqj/decrypted-87501AN103/` on the review host. Package metadata distinguishes EYE_2 vision software and EYE_1 MCU software. The recorded US camera response was `0000659A001F40203100`. The package has no verified match to that camera.

In `unpacked/disassembly/librecog.so.1.0.0.asm.gz`, the A53 drawing routine at 0x2bf45c–0x2bf4a0 reads a field of StpPreVehicleData, compares it with one and formats the diagnostic ACC_SET value. Other readers include Fn_Void_Halt_ForwardVehicle and Fn_Void_Halt_Prejudge_Main. This establishes consumption of that state in recognition. The two structures have distinct storage. The system receive buffer byte +0x12 bit 1 goes to stCar_data_from_SYS+0x39 (0x31fdc4–0x31fe2c), then stOwn+0x176 (0x30f324–0x30f328). Fn_Void_Hold_Previous_Vehicle copies 0x230 bytes from stOwn into the backing buffer of StpPreVehicleData at 0x3103e8. This explains the diagnostic read as a previous-frame snapshot. The name ACC_SET alone does not establish a physical SET press. The reviewed interprocessor path reaches an internal communications channel. Neither that path nor the R5 monitor established switch filtering or engagement authority. The separate EYE_1 payload has no verified executable mapping in the available analysis.

## Recorded transitions

Both switch streams contained 22 presses on drive 1 and 17 on drive 2. All seven observed carState engagement rises followed a recent press (five SET, two RES). Neither switch stream had an observed press spanning an engagement fall or brake change. The recordings therefore lack a direct test of the disputed held-across-cancel case.

For the two RES engagements, carState reported enabled 21.12 and 31.66 ms after ES_Distance reported release. Relative to Cruise_Buttons release the same transitions occurred 9.07 ms before and 1.61 ms after. Message ordering can look different depending on the stream. These times do not identify internal processing latency. The earlier stopped SET cases with brake already indicated also preclude inferring a universal brake rule from this dataset.

## Reproduction

Run from the obnew root. The first command groups normalized pseudocode by matching structure. The second compares logged engagement and brake transitions with observed switch intervals. The 500 ms lookback only associates events.

```sh
python3 outback_icbm_replay/firmware_check.py
python -m outback_icbm_replay.transition_check "$OUTBACK_OBMON"
```

For the lightweight review host, use the [observer environment](../tools/car_porting/subaru_icbm_shadow.md) for the second command.

```sh
"$py" -c 'import generic,runpy;runpy.run_module("outback_icbm_replay.transition_check",run_name="__main__")' "$OUTBACK_OBMON"
```

No firmware was executed or modified. The evidence leaves camera filtering, exact US firmware behavior and any external request acceptance unresolved.
