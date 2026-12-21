# Outback ICBM handoff

Pick up in the `obnew` sunnypilot worktree at `1e7814bb1` with opendbc `7e5558e` and Panda `bb6cef0`. This worktree had the newest local code and documentation edits when the handoff was written. The existing replay files are local working changes. Preserve those changes. The December 16 recordings came from `obtest` at `7448a370e`.

## Offline work completed December 17

The original patch and closed-loop simulation are implemented in this working tree. [Reproduction commands](outback_icbm_replay/README.md) cover the 39 recorded windows and [stress comparison](outback_icbm_replay/STRESS.md). The late-intervention tests expose pending target changes after suppression. Keep the factory configuration unchanged. The next evidence gap is independent factory behavior, especially intervention during an outstanding adjustment. The original task and baseline follow for provenance.

## First patch

Extend the existing offline [observer](tools/car_porting/subaru_icbm_shadow.py) and [tests](tools/car_porting/test_subaru_icbm_shadow.py). Keep the generic proposal visible in replay alongside a separate decision and suppression reason. Preserve the Outback's factory speed ownership, ICBM availability flag, adapter behavior and safety policy while working on this patch.

1. Require fresh, coherent evidence of moving adaptive cruise. Cover HOLD, disengagement, brake and accelerator input, startup, unsupported or unknown modes, and contradictions between motion and standstill flags. In particular, zero measured speed must invalidate an otherwise eligible moving state even if both standstill flags are clear.
2. Preserve any manual SET or RES edge within an update. A press and release in the same update must suppress a pending proposal. Cover explicit cancellation, HOLD exit and reengagement. An unchanged cached goal should not automatically rearm a pending adjustment after one of these transitions.
3. Keep dashboard target, ECM status target, actual speed and planner goal distinct. Record source times and validity. Test missing and stale data, nonfinite goals, no progress, conflicting targets, and normal temporary disagreement while signals catch up. Agreement corroborates a target but does not establish independent computation.
4. Test reachability in mph and km/h. Under the five-unit tap model, 32 mph is unreachable from 30 and repeated comparisons can produce 30 → 35 → 30. Treat one-unit feedback as a separate modeled capability. Also cover below-minimum goals and a change in units.
5. Compare results with the recorded windows. Score manual input, unintended resume or HOLD release, and reversal separately from numeric target error. Make overlapping suppression reasons visible. Keep the recorded factory data, synthetic model, and counterfactual generic proposals distinguishable.

The existing observer uses exploratory freshness and intervention windows. Keep those values scoped to the replay unless evidence supports a wider claim.

## Baseline and reproduction

Run from the worktree root in a built sunnypilot Python environment. The recorded regression skips if its capture directory is missing. See the [observer documentation](tools/car_porting/subaru_icbm_shadow.md) for the fallback command on the original Mac review environment.

```sh
export OUTBACK_OBMON="$HOME/subaru/rlogs/obmon-20261216"
python -m unittest tools.car_porting.test_subaru_icbm_shadow
```

Seven replay tests passed at the baseline. The 29 recorded segments contain 39 press windows, including 23 active, 10 inactive and 6 in HOLD. The synthetic generic-controller replay produced 74 proposals. All overlapped the observer's manual intervention guard, and 43 overlapped conflicting target feedback. Categories overlap. The original Outback port had ICBM unavailable throughout the recordings.

When tested in isolation with higher-level controls forced enabled, the generic controller continued an increase through HOLD, physical standstill, factory disengagement, brake, accelerator, invalid CAN and a same-update RES press and release. A single press, explicit cancellation, override, resume indication or disabled controls suppressed it. The offline observer had a separate blind spot with zero measured speed and both standstill flags false. Use passing suppression cases as controls when extending regression coverage.

## Where to look in code

| Topic | Starting point |
|---|---|
| Subaru engagement, displayed target, HOLD and optional button events | [Subaru CarState](opendbc_repo/opendbc/car/subaru/carstate.py#L96) |
| Generic target conversion and readiness | [ICBM controller](openpilot/sunnypilot/selfdrive/car/intelligent_cruise_button_management/controller.py#L53) |
| Same-update manual edge handling and shared timer state | [Cruise helper](openpilot/sunnypilot/selfdrive/car/cruise_ext.py#L30) |
| Planner freshness and publication of intent | [selfdrived](openpilot/selfdrive/selfdrived/selfdrived.py#L100) |
| Factory ownership and ICBM unavailable | [Outback configuration test](opendbc_repo/opendbc/car/subaru/tests/test_outback.py#L12) |
| Stock Subaru adapter handles cancellation and has no ICBM consumer | [Subaru carcontroller](opendbc_repo/opendbc/car/subaru/carcontroller.py#L111) |

## Firmware evidence and open questions

- The factory wheel feeds EyeSight through hardwired switch inputs. The comparison engine ECUs consume decoded switch state on CAN, apply state-dependent speed arithmetic locally, and stage a separate status value. That status can temporarily differ from the retained target. The two observed target streams converge, but the dashboard can lead on active taps and the ECM status can lead on holds.
- The recovered Europe/General camera has A53 vision code, an R5 safety monitor and a separate EYE_1 MCU image. The traced vision-side transport uses private interprocessor message IDs. The producer of the numeric `ES_DashStatus` target is still unresolved. Neither camera nor ECM comparison firmware is an exact match for the logged US Outback.
- Ordinary active moving ACC uses five-unit boundaries for taps and one-unit steps for sustained input. Driver acceleration can change SET semantics and capture a higher actual speed. RES can reengage at a retained speed or release HOLD without changing the number. [2022 Subaru EyeSight manual, pp. 56–61](https://techinfo.subaru.com/stis/doc/ownerManual/MSA5M2214A_STIS.pdf#page=56)
- The missing production evidence is a supported adjustment interface for this exact configuration and a verified effect on engagement, HOLD and driver priority. The offline work can proceed without that evidence. It does not change whether the Outback should advertise ICBM.

For local evidence, see `~/subaru/icbm-review/FINDINGS.md`, `~/subaru/ROM-decompilations/pass2/README.md`, and the existing [recording and replay notes](outback_icbm_replay/README.md). Additional component probes and deep firmware notes were saved in `/private/tmp/outback-icbm-code-review/` and `/private/tmp/outback-icbm-fault-review/`. Those temporary files are optional for starting the patch.
