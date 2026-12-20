# 2022 Outback Limited · offline ACC investigation

**The car reports the set speed reliably once it is established. No reviewed source demonstrates a supported way to change that target externally with factory EyeSight active on this generation.** The ECM is a plausible place to look for target storage. Which module calculates it remains unresolved.

## Evidence from the two December 16 drives

The recordings cover 29 full-rate segments from obmon 7448a370e. ICBM was unavailable and inactive throughout all 163,164 valid selfdriveStateSP samples. No vehicle connection, message generation or configuration change was used in this investigation.

- All 31,796 positive, engaged speed samples matched the UI input rounded to mph. Another 51 engaged samples had zero feedback in four short intervals of about 0.11–0.13 seconds. Zero is not a usable target.
- Both speed fields showed the same 34 changes in order, including resets. On all 19 taps that changed speed while engaged outside HOLD, ES_DashStatus changed in the same CAN batch that the corresponding ES_Distance switch flag cleared. Cruise_Status followed by a median 30 ms. On all five one-mph steps during two long presses, Cruise_Status led instead. Message periods and batching limit timing precision. Neither field consistently leads.
- The manual switches were visible on CAN. The recorded obmon carState lacked the standard cruise button events that normally pause ICBM during driver input. This finding applies to the recorded build. The separate obnew branch includes additional button decoding.

## December 20 follow-up

Use the directory containing all 38 original segment folders. The default capture remains December 16.

```sh
export OUTBACK_OBNEW="$HOME/subaru/rlogs/REPLACE_WITH_DEC20_ROUTE"
python -m outback_icbm_replay.validation "$OUTBACK_OBNEW" --capture dec20
python -m unittest outback_icbm_replay.test_validation.TestValidation.test_december20_windows
```

The observer suppressed proposals at all 48 manual edges. Of 27 inactive inputs, nine coincided with engagement. Two inputs during HOLD coincided with exit. The tap model matched both recorded target sequences in all 19 active windows. Mean absolute timing errors were 18.01 ms for status and 31.02 ms for the dash. The replay uses carState from 50 ms before each button report. The separate [CAN analyzer](../tools/car_porting/subaru_acc.md) pairs each button with the earlier EyeSight request. Both methods give the same group counts.

In 15 synthetic intermediate-goal comparisons, the generic tap model produced 690 direction reversals and settled in zero cases. The guarded tap model avoided reversals and remained short of all 15 goals. The selective model reached all 15 by assuming sustained inputs. No sustained input was observed on December 20. These comparisons do not demonstrate external command acceptance.

## Controller experiment

The replay uses the generic controller with a private in-memory configuration and synthetic planner targets. It replays recorded speeds and the last recorded controls at or before each state sample. Each window starts with up to one second of history. Future recorded speeds never depend on the simulated decisions. The test checks feedback handling, not prediction or command acceptance.

| Probe | Result |
|---|---|
| 39 SET/RESUME presses | 23 engaged outside HOLD, 10 disengaged and 6 in HOLD excluded from the adjustment test |
| Desired speed set retrospectively to each changed endpoint | 20 of 21 requested the matching direction. In the remaining case the car reached 35 mph from 30 during the controller's initial 400 ms delay. All 21 requested nothing at the endpoint. |
| Two SET taps at 20 mph with an artificial 15 mph goal | No decrease below the controller's minimum |
| One-mph goals on 16 five-mph taps | All 16 requested the opposite direction after passing the goal. For example, an artificial 31 mph goal with recorded 30 → 35 mph feedback produced a decrease request. Repeated oscillation was not tested. |

In separate six-second component tests, matching feedback, a recognized manual button, cancellation, override, resume or disabled controls each stopped the increase decision. With controls artificially held enabled, frozen feedback continued to produce an increase through the end of the test. Brake, HOLD, invalid CAN or a zero reading alone did not stop it either. These tests isolate one controller. Other vehicle and safety layers were absent. The results do not describe actual vehicle motion.

## Closed-loop simulation on obnew

Run from the obnew repository root. These examples require no recordings.

```sh
export PYTHONPATH="$PWD:$PWD/opendbc_repo:${PYTHONPATH:-}"
python outback_icbm_replay/replay.py --simulate 30 32
python outback_icbm_replay/replay.py --simulate 30 32 --metric --retarget 125 40
python outback_icbm_replay/replay.py --simulate 35 45 --delay 30 --retarget 60 30
python outback_icbm_replay/replay.py --simulate 30 31 --first 10 --repeat 10 --release 6 --ticks 70
python outback_icbm_replay/replay.py --simulate 30 35 --event resume 55 0 --event hold 80 10 --retarget 160 40 --ticks 1100
```

Each command prints four JSON lines, one per independent run. The generic controller reads the simulated dashboard target. The observer also compares the ECM status. Only the guarded tap run uses the observer decision to schedule changes. The other runs follow generic proposals and show the observer's tap assessment for comparison.

| Default 30 → 32 mph run | Feedback sequence | Outcome after 300 ticks |
|---|---|---|
| Generic with taps | 30 → 35 → 30 → … | 21 goal crossings and 21 scheduled reversals |
| Generic with one-unit feedback | 30 → 31 → 32 | Settled at 32 |
| Observer with taps | 30 | Suppressed, 2 mph short |
| Generic sustained input | 30 → 31 → 32 | Settled at 32 after two delayed steps |

### Timing and feedback

One tick is 10 ms. The simulation defaults to 300 ticks. All timing options use ticks.

- A tap changes the dashboard at simulated release after `--delay 10`. ECM status follows by `--tap-lag 3`, reflecting the recorded 30 ms median. The ideal one-unit comparison updates both together after the same delay.
- Sustained input changes ECM status after `--first 76`, repeats every `--repeat 75` and updates the dashboard `--hold-lag 6` ticks after each change. The two recorded sustained presses showed first status changes after about 760 and 771 ms, three repeat intervals near 750 ms and dashboard updates about 60 ms later. These are sample observations. Physical switch timing remains unknown.
- When the generic proposal stops or changes direction, sustained input continues for `--release 2` ticks. Release wins a tie with a repeat. An early release cancels the pending step. This model does not convert a short sustained attempt into a tap. The fourth example deliberately shortens repeat timing so a late release carries the target past 31 to 32. The release delay and tap duration are synthetic.

### Interventions and scoring

Repeat `--event NAME START DURATION` to overlap events. Names are `set`, `resume`, `brake`, `gas`, `cancel`, `hold` and `disengage`. For SET and RES, zero duration emits both edges in one update. Manual input tests priority without assigning a manual speed change. HOLD sets measured speed to zero and both standstill flags. Otherwise measured speed is fixed at 12 m/s. Higher-level controls stay enabled to isolate the controller. Events end automatically.

Guarded taps abort pending changes on intervention, including on the delivery tick. Already committed feedback still propagates. Generic discrete runs complete outstanding changes. Retargeting alone leaves a pending tap intact. These are simulation assumptions. No run models vehicle motion or establishes factory command acceptance.

The trace records changes only. `speed` and `status` are the last observed dashboard and ECM targets. `pending` gives the next scheduled step and `reports` lists delayed feedback. Error is goal minus the synthetic target. Reversals count opposite scheduled directions within a goal. Overshoots count crossings and steps away from exact equality. `proposal_risks` counts exposed generic samples even when the observer suppresses them. Settled requires agreement at the goal, neutral intent and no pending input or feedback.

For the host-only Python setup see the [observer instructions](../tools/car_porting/subaru_icbm_shadow.md). Add `outback_icbm_replay.test_simulation` to the unittest command there.

## Protocol evidence

- Subaru G2610BE v037, H4DO [ECM Data Monitor](https://techinfo.subaru.com/stis/doc/htmlDiagnostics/22_LEGACY_G2610BE_V37/contents/data/s068/s068d02a12.html?id=s068d02a12), saved in ~/subaru/2022-Outback-STIS-reference.pdf pp. 12 and 14, reports a memorized target speed and cruise switch inputs. A diagnostic readout could reflect a mirrored value.
- EyeSight diagnostics, ~/subaru/PubNo_ G2610BE Version_ 037.pdf pp. 35–37 and 61, show switch status going to the ECM and binary set status coming back. The numeric target and display speed are listed separately. The [ECM Active Test](https://techinfo.subaru.com/stis/doc/htmlDiagnostics/22_LEGACY_G2610BE_V37/contents/data/s068/s068a74a12.html?id=s068a74a12) and [Work Support](https://techinfo.subaru.com/stis/doc/htmlDiagnostics/22_LEGACY_G2610BE_V37/contents/data/s068/s068d84a12.html?id=s068d84a12) lists on pp. 24–26 of the reference contain no cruise adjustment or simulated switch function.
- [Gen 2 developer discussion](https://github.com/commaai/openpilot/pull/28589#issuecomment-1616269167) treats powertrain ownership as a hypothesis. The [Gen 2 prototype](https://github.com/commaai/openpilot/pull/28403) replaced factory longitudinal control. The [2015 project](https://github.com/khaled-khurram/subaru-preglobal-icbm) concerns a different generation. [Sunnypilot's supported platforms](https://github.com/sunnypilot/user-docs/blob/master/docs/features/cruise/speed-limit.md) do not list Subaru for ICBM.

The missing evidence is a documented stock Gen 2 external request interface or an independently verified demonstration with factory ACC still in control. More recordings of display changes cannot establish acceptance. Defer hardware purchases.

## Reproduce locally

These scripts target these two routes and the obtest checkout with its updated subaru_acc analyzer. From the sibling sunnypilot-obtest root, use the same Python environment as the monitoring tools with cereal, opendbc and zstandard available. The replay substitutes host stubs for device Params, the 10 ms control clock constant and an unrelated speed-limit import. It runs the actual controller and button timers. Keep Python assertions enabled.

```sh
export PYTHONPATH="$PWD:$PWD/opendbc_repo:${PYTHONPATH:-}"
checks="../sunnypilot/outback_icbm_replay"
logs="$HOME/subaru/rlogs/obmon-20261216"
python "$checks/audit.py" "$logs"
python "$checks/replay.py" "$logs"
python "$checks/edge_checks.py"
```

In the replay's printed sequences each pair gives mph followed by the decision code. Zero means none, one means increase and two means decrease. Assertions and endpoint assumptions are specific to this dataset.

## December 16 simulator comparison

[Per-press results](december16.jsonl) include all 39 Cruise_Buttons rises. From obnew with the Python environment above, run

```sh
python -m outback_icbm_replay.validation "$HOME/subaru/rlogs/obmon-20261216" > comparison.jsonl
```

On the lightweight review host, use the [observer environment](../tools/car_porting/subaru_icbm_shadow.md) and run

```sh
"$py" -c 'import generic, runpy; runpy.run_module("outback_icbm_replay.validation", run_name="__main__")' "$OUTBACK_OBMON" > comparison.jsonl
```

The observer suppressed all 39 manual rises. At 50 ms before each rise, 10 were disengaged, six in HOLD and 23 active outside HOLD. The recorded state showed engagement after seven inactive presses and HOLD exit after six HOLD presses by 500 ms or the next press, whichever came first. Those transitions occurred in factory data. No numeric prediction is assigned to those 16 windows.

For each active window, the manual model takes the initial dashboard target, button and observed Cruise_Buttons duration. It places a tap at release or repeats one-unit steps starting at 760 ms. It compares both complete sequences through 750 ms after release, stopping before the next press. Both streams matched in 23/23 windows including two unchanged floor taps. Across 24 changes per stream the mean absolute timing errors were 18.38 ms on the dashboard and 14.71 ms on ECM status. Signed errors in the file are modeled minus observed milliseconds. The timing defaults came from these drives, so this measures fit on the same data. Cruise_Buttons release can differ from ES_Distance release.

### Six-second synthetic comparisons

Two active windows had a standstill flag and one had accelerator input. The other 20 supplied starting targets for separate runs with synthetic moving inputs and no manual events. Each retrospective goal is the observed dashboard endpoint. For the 15 five-mph changes, a second test sets a goal two mph from the start in the same direction.

| Strategy | Settled at endpoint | Settled at intermediate goal | Reversals across both sets |
|---|---:|---:|---:|
| Generic taps | 18/20 | 0/15 | 782 |
| Guarded taps | 18/20 | 0/15 | 0 |
| Guarded selection | 20/20 | 15/15 | 0 |

Guarded selection chooses taps for multiples of five and sustained input otherwise. The sustained branch ignores only the tap reachability reason. Feedback disagreement requests release, so subsequent steps may require another sustained press. The synthetic guard assumes an intervention can abort a pending step immediately. These scores depend on modeled feedback and release behavior. They do not demonstrate factory acceptance or predict the driver's goal.

## Offline Subaru policy

The `--adaptive` run uses [SubaruICBMReplay](../opendbc_repo/opendbc/sunnypilot/car/subaru/icbm.py). The [shadow observer](../tools/car_porting/subaru_icbm_shadow.py) evaluates source freshness, moving cruise, driver priority and target consistency. The policy consumes that assessment, the generic proposal and the observed targets. It can replace only the tap reachability objection with the sustained-input hypothesis. Other suppression reasons remain in effect.

Each run has its own policy instance. Only a new simulated press starts an expected feedback change. The simulator owns all delays, outstanding effects and releases. `policy_model` and `policy_reasons` explain the adaptive decision separately from the tap observer. A recorded proposal never starts a simulated press in the factory replay.

The [policy tests](../opendbc_repo/opendbc/car/subaru/tests/test_subaru_icbm.py) run in opendbc. The simulator regression also exercises the 35 goals from the two recorded drives with synthetic feedback. The optional recording regression verifies suppression of all 74 generic proposals. The policy has no vehicle interface, CAN packer or production controller import. The [Panda review](PANDA_REVIEW.md) explains the separate production restrictions.

## Fault injection and strategy comparison

See [stress results and limitations](STRESS.md). The examples below run on obnew without recordings using the Python environment above.

```sh
python outback_icbm_replay/replay.py --simulate 45 50 --adaptive --delay 15 --tap-lag 28 \
  --event drop_dash 63 55 --event drop_status 63 55
python outback_icbm_replay/replay.py --simulate 30 31 --adaptive --no-immediate-abort \
  --first 10 --repeat 8 --release 25 --event set 59 0 --ticks 100
python -m outback_icbm_replay.stress --seed 20261216 --count 32 --output /tmp/outback-stress.json
python -m outback_icbm_replay.stress --seed 918273 --count 64
python outback_icbm_replay/timing_check.py
```

The optional fifth run reselects the input model when idle based on the latest received goal. It waits for the expected dashboard and status targets after a tap. During a sustained press the modeled switch can repeat until release, even if a source goes silent. The observer only sees the latest delivered samples. Use `drop_dash`, `drop_status` and `drop_plan` to withhold updates, individually or together. A cached reading remains visible and eventually goes stale. A long outage can leave the observer suppressing unchanged generic intent for lack of progress after communication returns.

In the trace, `proposal` comes from the generic controller, `decision` from the tap observer and `strategy` from the selected model. `new_press` distinguishes starts from repeats. `delivered` is a change to the underlying synthetic target, which may differ from both visible reports. Error uses the final synthetic target. A held input can cause several deliveries after one intervention. The default models immediate interruption for guarded runs. With `--no-immediate-abort`, pending taps complete and sustained inputs follow their configured release delay.

For the lightweight review host, after setting the [observer environment](../tools/car_porting/subaru_icbm_shadow.md), run

```sh
"$py" -c 'import generic, runpy; runpy.run_module("outback_icbm_replay.stress", run_name="__main__")' --seed 20261216 --count 32
"$py" -c 'import generic, unittest; unittest.main(module=None)' \
  tools.car_porting.test_subaru_acc tools.car_porting.test_subaru_icbm_shadow \
  outback_icbm_replay.test_simulation outback_icbm_replay.test_validation \
  outback_icbm_replay.test_faults outback_icbm_replay.test_stress
"$py" -m unittest opendbc.car.subaru.tests.test_subaru_icbm opendbc.car.subaru.tests.test_outback \
  opendbc.car.subaru.tests.test_subaru_hud opendbc.car.subaru.tests.test_subaru_sng
```
