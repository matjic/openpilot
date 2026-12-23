# Outback cruise swipe re-review

> Updated 2026-12-22: production fingerprint detection now sets `OUTBACK_SWIPE`, so swipes can actuate. The review conclusions below describe the pre-activation host validation and its remaining bench/vehicle gaps.

## Latest independent review

**No open findings in the final targeted recheck. Production remains preview-only.** Four reviewers rechecked the current working trees after the changes below. These are host results. No firmware or vehicle behavior was validated.

The first pass found five additional cases despite a passing suite. Each was fixed and independently rechecked.

| Case reproduced | Final result |
|---|---|
| A 300 ms outage and recovery arrived in one CAN drain | Each of seven missing streams broke eligibility. A new gesture after recovery passed. A consumer stall over 150 ms also starts a new eligibility period. |
| Factory sequence 5→13→14→15 after a gap | Both pending neutral and host CANCEL used counter 0 after three ordered samples. No new assertion was permitted on the recovery tick. |
| Factory CANCEL persisted between samples | A gesture starting during cached CANCEL was rejected even when released after CANCEL cleared. A subsequent gesture passed. |
| Replay used the first timestamp of a multi-event drain | The opt-in configuration uses the last CAN event for request age and controller timing. Other configurations retain their original timing. |
| A second finger or debounce prevented a swipe but triggered Home | Widget and scroller checks showed no click or publication for those releases. A normal tap opened Home once. A valid swipe previewed by default and published once in the opt-in fixture. |

**Final verification.** Across the expanded suite and Subaru interface checks, 483 tests passed and 19 were skipped (502 total). The release-mode host safety rerun is separate and overlaps those tests. Ruff, whitespace checks in both repositories and the existing native route test passed. The release build was a host library, not flashed firmware.

## Resolution after the earlier fix and review cycles

**All eight findings have host-side fixes. Keep live swipe actuation disabled pending isolated bench validation.** Fingerprint detection still leaves the independent swipe flag off. The original reproductions below describe the pre-fix working tree.

| Finding | Current behavior and regression coverage |
|---|---|
| Repeated counters | The sender tracks the extended factory sequence and the last host transmission. Duplicate, reordered, held CANCEL and complete-wrap cases are covered. Ambiguous jumps block new gestures until synchronized. |
| Partial CAN outages | The host checks all seven input streams against the CAN clock. Panda independently validates a fresh camera-bus dash sample in the opt-in configuration. Tests remove each stream individually. |
| Batched transitions | HOLD, conventional mode, invalid targets, stopped wheels, factory SET/RES and cruise faults now interrupt eligibility even when followed by normal samples. Cached HOLD and held switches remain blockers. |
| Gesture across an interruption | The consumer requires touch-down and release in one eligible period. Requests without a valid start are rejected. Mici suppresses publication after a blocker without turning a swipe into a Home click. |
| Cleanup race | A matching Panda return is required after sending cleanup. Rejection, timeout or an unknown CAN clock blocks further assertions. A later confirmed standalone CANCEL can restore eligibility. The staggered host and Panda test covers this sequence. |
| Split touch poll | A completed poll is queued atomically. The interleaving test drains the queue between slot reads. |
| Parent scroll handling | An invalid release position uses the last held position. Tests cover vertical release at the origin and genuine horizontal movement. |
| Saved guides | Regenerated and visually checked the [one-page quick guide](output/pdf/outback-quick-guide.pdf) and [two-page field guide](output/pdf/outback-field-guide.pdf). |

**Earlier verification.** The expanded suite ran 482 tests with 463 passes and 19 skips. All 15 additional Subaru interface tests passed. A separate release-mode host build reran the Subaru safety suite with 267 passes and 16 skips. The existing native route executable, Ruff and both working-tree whitespace checks passed. See [the handoff](QWEN_HANDOFF.md) for implementation links and validation limits.

No firmware flash, physical CAN transmission or vehicle test was performed. A Panda return marks TX queue submission and cannot confirm delivery or an EyeSight target change.

## Original findings before fixes

Reviewed the working trees over sunnypilot `a2bdd33d1` and opendbc `29809d4f`, including uncommitted fixes. Four independent reviews covered the Subaru sender, Panda safety, card and replay, and Mici input. Paths starting with `opendbc/` are relative to `opendbc_repo/`. That review pass changed only this report.

## P1 · A repeated factory frame can still make CANCEL reuse the RES counter

`opendbc/sunnypilot/car/subaru/icbm.py:104–110,123–126,168–177` · `opendbc/car/subaru/carcontroller.py:124–129` · `opendbc/can/parser.py:90–96`

Reading the pending counter before reset fixed the original case with no new sample. A byte-identical factory frame received 10 ms later still advances the sample timestamp. The parser tolerates an isolated counter mismatch, and the sender treats the timestamp change alone as counter progression.

| Factory input after RES | RES counter | Host CANCEL counters at +10, +20, +30 ms |
|---|---:|---|
| No further frame | 6 | 7, 6, 6 |
| Counter 5 repeated once at +10 ms | 6 | 6, 6, 6 |

The RES 6 → CANCEL 6 sequence with a repeated factory frame was also reproduced with packed CAN through `CarInterface.update`. CAN stayed valid. Holding CANCEL exposes a second problem because the first CANCEL resets the host history. Receiver behavior remains unknown.

**Fix and test.** Track accepted counter progression separately from arrival time. Preserve the last host counter across cleanup and repeated CANCEL until factory progression reconciles it. Keep CANCEL available. Test identical retransmissions, held CANCEL, neutral release, 15→0 and a full 16-frame batch. The current tests at `opendbc/car/subaru/tests/test_outback.py:874–910` simulate a full wrap with one timestamp change and freeze the timestamp for the duplicate case.

## P1 · Partial CAN outages allow stale or delayed adjustments

`opendbc/car/subaru/carstate.py:125–131,147–148,163–167` · `opendbc/sunnypilot/car/subaru/icbm.py:112–121` · `openpilot/sunnypilot/selfdrive/car/outback_swipe.py:64–67,145–150` · `opendbc/safety/modes/subaru.h:286–296`

An empty socket read now breaks eligibility. Losing just one message while the other streams continue has different results. Packed-message probes through the real interface kept `canValid=True` and `canTimeout=False`.

- **Missing ES_DashStatus.** At 300 ms of dash age, the preview still predicted 60→65 km/h and the controller emitted RES on bus 1, address `0x221`. A separate 590 ms probe passed the compiled Panda safety hook. The host uses cached dash values for target, adaptive mode and HOLD. Neither the sender's two timestamps nor Panda's five fresh inputs establish dash freshness.
- **Missing ES_Distance or CruiseControl.** With either stream absent for 290 ms, the sender correctly refused stale feedback but the consumer retained its eligibility period. At 300 ms the stream returned. A request emitted halfway through the outage passed immediately and produced RES in both cases.

**Fix and test.** Expose the accepted dash timestamp. Share CAN-clock freshness checks across preview, consumer and assertion. Break eligibility on any missing, future or expired required sample. Bound dash age using verified message timing and independently validate mode and HOLD at the safety boundary before enabling. Test each stream separately, including age boundaries and recovery with a delayed request. Keep standalone CANCEL and pending cleanup independent of new assertion requirements.

## P1 · A short HOLD or conventional-mode transition disappears inside a batch

`opendbc/car/subaru/carstate.py:119–125,147–148` · `openpilot/sunnypilot/selfdrive/car/outback_swipe.py:64–76`

Packed dash samples with `Cruise_State` changing 3→0 or `Conventional_Cruise` changing 1→0 in one update left standstill, nonAdaptive and outbackSwipeInterrupted all false. In the full interface probe, an interruption 20 ms before the final sample allowed a request emitted 25 ms before that sample to produce an assertion. A transient invalid target of 255 also passed.

**Fix and test.** Extend the Outback interruption check to accepted `ES_DashStatus` samples after registering the message. Preserve final displayed state separately. Replay each pair through the parser, reject the pre-interruption request and require a fresh gesture after recovery. Preserve pending cleanup.

## P1 · A gesture can start before an interruption and publish after recovery

`openpilot/cereal/custom.capnp:499–503` · `openpilot/selfdrive/ui/mici/onroad/augmented_road_view.py:244–264` · `openpilot/sunnypilot/selfdrive/car/outback_swipe.py:145–150,174–179,201–218`

A mocked Mici gesture started at 12.500 s. The consumer observed an interruption at 12.650 s and recovered at 12.660 s. Releasing the same finger at 13.000 s produced a request accepted at 13.010 s. The wire message carries only release time, so card cannot tell when the gesture began. This occurs even when the interruption is correctly detected.

**Fix and test.** Capture touch-down before the recognizer clears it and carry it separately from the release-based ID. Require the whole gesture to fall within the current eligible period. Reject missing or inconsistent start times for actuation. Cancel pending gestures on observed blockers. Test a brake tap, ACC cycle and control outage between touch-down and release, then verify a wholly new gesture succeeds.

## P2 · Panda can reject cleanup after the host has retired it

`opendbc/sunnypilot/car/subaru/icbm.py:248–254` · `opendbc/safety/modes/subaru.h:279–283,292–301`

A staggered host and compiled safety-hook probe produced this sequence.

| Time | Event | Panda result | Host frames left |
|---|---|---|---:|
| 1.000 s | RES | Accepted | 1 |
| 1.050 s | Panda sees physical SET before the host sends neutral | Rejected | 0 |
| 2.000 s | Fresh neutral inputs, new RES | Rejected | 1 |
| 2.050 s | Second cleanup | Accepted | 0 |

The simultaneous-input tests miss this ordering. Panda protects driver priority, but the host assumes successful cleanup and the next gesture is lost.

**Fix and test.** Add the staggered delivery regression. Reconcile transport outcomes before accepting another assertion. Investigate the rejected and returned bus markers in `openpilot/selfdrive/pandad/panda.cc:230–239` with bounded matching by bus, payload and time. Fail closed on uncertain state, avoid automatic assertion retries and preserve CANCEL. Transport feedback cannot establish EyeSight acceptance.

## P2 · A single touch poll can be split across UI frames

`openpilot/system/ui/lib/application.py:146–150,174–191` · `openpilot/selfdrive/ui/mici/onroad/augmented_road_view.py:235–244`

Tracking held slots fixes a stationary second finger from a previous frame. The input thread still appends each changed slot under a separate lock. A forced drain between slots delivered primary release first and secondary press in the next frame. Publication can occur before either secondary-touch guard sees the second finger. This was a controlled interleaving, with no measurement of device frequency.

**Fix and test.** Collect all changed slots for one poll locally and append the batch under one lock. Force a drain during sampling and verify that the UI receives either the whole poll or none of it.

## P2 · The parent scroller can cancel a valid vertical preview

`openpilot/selfdrive/ui/mici/layouts/main.py:23–56` · `openpilot/system/ui/lib/scroll_panel2.py:166–179,276–278` · `openpilot/system/ui/widgets/scroller.py:145–148`

The recognizer ignores unreliable release coordinates, but its horizontal parent uses release X. In a panel probe, down at (100, 300), move to (100, 120) and release at (0, 0) changed the panel from PRESSED to MANUAL_SCROLL and invalidated the touch. This can suppress preview even in the default configuration.

**Fix and test.** Use the last valid held position for drag classification when release coordinates are unavailable. Exercise the parent and road view together with both a vertical swipe and a real horizontal drag.

## P3 · The saved quick guide still contains two pages

The generators now use distinct paths. Running `tmp/pdfs/field.sh` and `tmp/pdfs/render.sh` in both orders in scratch directories produced a two-page field guide and a one-page quick guide. The existing untracked `output/pdf/outback-quick-guide.pdf` still has two pages, and `output/pdf/outback-field-guide.pdf` is absent. Regenerate and inspect both before distribution. This review left the saved artifacts untouched.

## Original verification and scope

- **441 host tests ran, 422 passed, 19 skipped.** Coverage included card replay, Mici publication, gesture recognition, handoff, Subaru controller and safety, ICBM replay, simulation and shadow behavior. The additional probes above exposed cases outside those passing tests.
- The existing native `openpilot/tools/replay/tests/test_route` executable exited 0. Both repositories passed `git diff HEAD --check`.
- The independent swipe flag, future-ID rejection, empty-drain invalidation, stationary-finger tracking and batched brake/ACC checks passed their focused regressions. No normal fingerprint enabled swipe actuation in the reviewed configuration.
- All CAN and safety probes ran locally. No firmware flash, physical bus transmission, bench validation or vehicle test occurred. Now that production detection enables the flag, verify driver priority, CANCEL sequencing, cleanup, HOLD behavior and exactly one intended target change using independent factory feedback on an isolated bench.
