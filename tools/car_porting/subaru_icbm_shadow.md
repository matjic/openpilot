# Outback ICBM shadow replay

Run from the repository root in a built sunnypilot Python environment. The tool uses the adjacent Subaru ACC analyzer for route selection and CAN definitions. Supply one Gen 2 Outback route at a time, with the original numbered segment directories.

```sh
python -m tools.car_porting.subaru_icbm_shadow --rlog /path/to/route/*--*/rlog.zst > decisions.jsonl
```

Each recorded carState produces one JSON line. The summary on stderr counts samples. Reasons can overlap. A burst of 10 samples at 100 Hz represents roughly 100 ms of intent.

* **direction** comes from the generic controller with a private software-speed configuration and private button timers. It receives recorded carState, carControl and longitudinalPlanSP data. No future endpoint is used as a goal. A null direction means there was insufficient input to run the probe. A direction of `none` means the controller ran and proposed no change.
* **decision** is the generic direction when the observer finds no blockers and `suppress` otherwise. **suppress** and **reasons** are the observer's independent assessment. `false_intent` counts increases and decreases that coincide with any suppression reason. This is an evaluation criterion, not ground truth about driver intent.
* **signals** contains the last accepted CAN fields. **source_ns** gives each last accepted monotonic timestamp and **age_ms** measures time since that sample. **source_valid** tracks receipt and transport validity. Check reasons separately for stale or implausible values. An invalid carState row shows the current event at **time_ns** even if its last accepted timestamp is older. Invalid or stale sources can leave an older value visible to the probe while the observer flags it. Missing values stay distinct from zero. A segment discontinuity or time regression restarts the observer.
* **edges** contains timestamp, source, field and pressed state in observation order. The two CAN switch reports may represent the same action. The cancel bit can coincide with Main. Count Cruise_Buttons rises alone for comparison with the review. Raw edges inform the observer only. No synthetic button events enter the controller.
* **goal** and the two CAN targets use the Dashlights display units. Fields ending in `_mps` use meters per second. The observer assumes floors of 20 mph and 30 km/h. A unit mismatch means the other conversion would explain the dashboard value.

* **target_error** is the rounded planner goal minus the rounded cluster target in display units. Actual speed stays separate. Agreement between ES_DashStatus and Cruise_Status corroborates the target without establishing independent computation. Either can lead. Disagreement blocks the observer until the signals converge.
* **models** compares two synthetic feedback assumptions above or at the floor. A tap moves to the next five-unit boundary in the requested direction. One-unit feedback moves by one instead. The observer uses tap reachability. With a goal of 32, repeated taps can cycle from 30 to 35 and back to 30 in either unit system. Neither model feeds back into replay.
* **risks** scores proposal samples during manual intervention, direction reversals, and increases during disengagement or HOLD (potential resume or HOLD release). These are counterfactual exposures. The recording cannot show the outcome of an unissued request.

The analysis requires positive finite measured speed, clear standstill flags, adaptive cruise, dashboard state 0 and matching activation. It marks inputs older than 250 ms stale and guards startup, cruise activation, HOLD exit, cancellation, unit changes and manual input for 500 ms. A held cruise switch refreshes the guard. After any of these transitions except startup, the observer also waits for a changed, fresh rounded goal reachable with the tap model. A transient unreachable goal leaves the previous goal blocked. If the goal was missing, the first fresh value establishes the blocked baseline. The observer flags 1.5 seconds of continuous intent without directional progress. These windows apply only to replay. Reversal detection spans neutral controller ticks until the goal is reached, units change or the probe resets.

## December 16 regression

Set `OUTBACK_OBMON` to the parent of the original 29 segment directories to include both recordings. Without it the recording test skips.

```sh
export OUTBACK_OBMON="$HOME/subaru/rlogs/obmon-20261216"
python -m unittest tools.car_porting.test_subaru_icbm_shadow
```

On the lightweight review host, the existing evidence harness supplies the 10 ms control period and import substitutes for Params and speed-limit assist. To reproduce there in a separate Python process, use the following commands from the repository root.

```sh
export PYTHONPATH="$PWD:$PWD/opendbc_repo:/private/tmp/subaru-acc-deps:$HOME/subaru/icbm-review/evidence"
py=/private/tmp/sunnypilot-subaru-venv/bin/python
"$py" -c 'import generic, unittest; unittest.main(module=None)' tools.car_porting.test_subaru_icbm_shadow
"$py" -c 'import generic, runpy; runpy.run_module("tools.car_porting.subaru_icbm_shadow", run_name="__main__")' \
  --rlog "$OUTBACK_OBMON"/00000000--14a0789a18--* > drive1.jsonl
```

| Drive | Samples | Increase | Decrease | Suppressed proposals | Engaged zero cluster |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 78,781 | 15 | 38 | 53 | 37 |
| 2 | 84,385 | 9 | 12 | 21 | 14 |

All 74 proposed adjustments coincided with the manual guard. Of those, 43 had disagreeing feedback, 17 had unreachable tap goals and four failed the measured speed check. These categories overlap. No proposal scored as a reversal, potential resume or HOLD release. Signed errors of −5, −3, −1, +1, +5 and +15 mph occurred 35, 3, 12, 9, 11 and 4 times respectively. The regression checks both recorded speed sequences, all 39 switch rises by pre-press category and five HOLD releases with retained targets. The replay has no vehicle output path and cannot establish what an external adjustment would do.
