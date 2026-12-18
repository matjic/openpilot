# Outback offline stress results

**A suppressed proposal cannot establish driver priority over an adjustment already in flight.** In 94 of 96 deliberately late interventions with no immediate abort, at least one modeled change still arrived. Both strategies had this result. Even an earlier intervention left 48 of 96 cases with a later change. The synthetic timing ranges are experimental. These fractions describe test cases only.

## What changed

The fixed strategy selects taps or sustained input from the original goal. The adaptive strategy can switch when the received goal changes and waits for both target reports to acknowledge a tap. Both use the offline observer. Neither strategy sends output to the car. The original recorded controller configuration continues to assign speed ownership to factory cruise with ICBM unavailable.

[First run](stress_20261216.json) used 32 paired inputs per profile. [Second run](stress_918273.json) used a separate seed and 64 pairs per profile. Nine profiles, two strategies and 96 inputs give 1,728 six-second simulations. Each strategy saw the same inputs within each pair. The profiles reuse the same starting cases and should not be treated as independent observations.

## Results

Each cell counts runs out of 96. A clean finish requires both reports and the underlying target to agree at the goal, no pending input or feedback, and no wrong-way step, crossing, reversal, post-intervention delivery or new start during intervention. The metric includes the six-second deadline. In driver scenarios deliberate suppression can leave the goal unmet, so the intervention metric takes priority.

| Profile | Fixed settled | Adaptive settled | Fixed clean | Adaptive clean | Post-intervention changes, each strategy |
|---|---:|---:|---:|---:|---:|
| Timing variation | 95 | 95 | 95 | 95 | — |
| Message loss | 95 | 95 | 70 | 95 | — |
| Reverse and switch goal type | 3 | 55 | 1 | 23 | — |
| Reverse within goal type | 56 | 56 | 24 | 24 | — |
| Extend in original direction | 51 | 51 | 51 | 51 | — |
| Immediate abort assumed | 23 | 23 | 23 | 23 | 0 |
| Early intervention, ordinary release | 60 | 60 | 12 | 12 | 48 |
| Late intervention, ordinary release | 68 | 68 | 0 | 0 | 94 |
| Loss, goal change and late intervention | 0 | 17 | 0 | 2 | 90 |

- During loss, both strategies settled in 95 cases. The fixed strategy overshot in 26 cases and adaptive in one. Agreement checks help prevent duplicate taps when both reports remain frozen. A held switch can still repeat before stale data is detected.
- The benefit of switching input type was specific to changing between goals on and off a five-unit boundary. Both strategies made a wrong-way step in 58 of 96 such reversals. Already scheduled changes and the delay before feedback limit recovery.
- Neither strategy started a new press during an injected driver event. A pending tap or a repeat from an earlier press can still change the target. A regression with accelerated repeats and delayed release delivers three changes after a same-update SET press and release.
- Long input outages can leave a generic proposal suppressed by the no-progress check after data returns. The observer keeps that conservative behavior. A changed numeric goal seen only during invalid, stale or conflicting feedback cannot clear a blocked goal.

## Scope of evidence

All cases start at 45 display units and cover both mph and km/h. Tap delays span 4–30 ticks, sustained recognition 55–95, repeat 40–90, release 0–55, and report lags 0–35. One tick is 10 ms. Late events occur zero to three ticks before the first expected delivery. Early events occur one tick after the startup guard expires. A synthetic dropout withholds updates but leaves the prior sample visible. See the [reproduction commands](README.md#fault-injection-and-strategy-comparison) and [scenario generator](stress.py).

The timing cross-check uses separate drives for tap fitting and evaluation. Across 14 changed taps on drive 1 the median ECM lag was 30.14 ms, versus 70.04 ms across five on drive 2. Using each drive's median on the other gave 32.11 and 36.39 ms mean absolute lag errors respectively. Each sustained press predicted the other's step count, but both came from drive 1. No additional independent drive was found locally.

The simulator models displayed targets. It cannot establish physical button acceptance, engagement, vehicle motion, actual release latency or driver override guarantees. No production change is justified by this experiment. Further validation needs independent passive recordings and evidence about the exact factory interface and interruption behavior.
