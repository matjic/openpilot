# 2022 Subaru Outback | Passive follow-up after December 20

The three recordings already cover highway speeds, manual cruise inputs and Main-related lane state changes. The remaining field evidence needs **independent observations** of the Subaru speed-limit display, parking-brake and AVH indications, and physical lane-button presses. A single well-timed observation can be useful. Leave anything uncertain unlabeled.

Keep existing driver assistance and safety settings intact. Use ordinary trips and normal parked operation. No experimental build, extra diagnostics, commands to the vehicle or speed changes are required. Leave all in-motion observations to a passenger. Skip any observation that could distract the driver. A missing response in Park cannot establish on-road behavior.

## Before recording

- [ ] While parked, check whether the comma has a completed offline map download covering this route. Record region, completion status and download date if available. If missing, use the normal offline maps UI to download coverage before the trip. Mark incomplete or unknown coverage explicitly.
- [ ] Note date, time zone, software version, units, speed-limit mode and source priority, Main engagement, MADS and brake behavior settings. Confirm the comma is recording when possible. If parked logging is unavailable, skip those observations.
- [ ] Establish a time reference. For example, while parked, note a numbered bookmark in a passenger's timestamped video and match that bookmark in the rlog. A second anchor near the end helps quantify drift. A bookmark alone provides no state label. Spoken descriptions are useful context, but can lag the event.
- [ ] Keep recordings and notes private. Stop if a warning appears or a control behaves unexpectedly.

## Factory navigation and comma maps

A passenger can record the following during an ordinary trip. Capture the initial value, multiple changes and, if it occurs, an interval with the Subaru indicator blank. Prefer stretches where cruise happens to be unset or its target stays unchanged. Skip any sample that cannot be read clearly.

| Observation | What to record at each change |
|---|---|
| Factory display | Time, previous and new limit, units, and whether the source is the instrument cluster or center screen. Keep the two displays separate. |
| Independent context | Visible roadside sign and time if available, cruise set speed or unset, and whether cruise is engaged. Record unknowns explicitly in the notes. |
| Comma | Time and displayed limit or blank, including changes that occur earlier or later than the Subaru indication. |

Use only the factory cluster for the label file below. Actual speed, a road sign, the cruise target and the comma map are different measurements. A map download alone cannot establish reception of an OEM limit over CAN.

## Parked and stop observations

Park on level ground, select P and secure the vehicle. Follow the owner's manual. Keep the service brake applied during ordinary parking-brake release. Leave the parking brake applied when finished. Do not cycle the EPB repeatedly, force a hold transfer, release a brake to test holding, or shift out of Park to obtain a recording.

| ID | During normal operation | Independent labels |
|---|---|---|
| P1 | Observe one parking-brake application or release, preferably with Main off. | Separate times for physical switch action and EPB lamp change. Record steady or flashing, pedal, gear, Main and AVH. If the switch is unseen, mark it unknown even when Park is selected. |
| P2 | Observe AVH while parked and, if naturally encountered, during a routine stop and subsequent parking. | Separate times for AVH setting indicator, AVH operation indicator, EyeSight HOLD, gear, brake pedal and EPB lamp. Preserve any period where AVH is enabled but inactive. Have a passenger observe any in-motion portion. |
| P3 | With the car secured and cruise unset, observe Main changing while the lane button stays untouched. | Physical Main action, any automatic lane icon restoration, and comma steering indication, each with its own timestamp. |
| P4 | With Main stable and cruise unset, observe an isolated Lane Centering tap while parked if supported. | Independent press and release times, lane icon before and after, comma indication and alerts. Preserve a no-response first tap. Let the displays settle without a corrective tap. |

An independently observed pedal-only stop or factory ACC HOLD helps distinguish AVH operation. Keep stops with uncertain manual EPB action unlabeled.

## Offline review

After parking, [copy consecutive full-rate rlogs starting at segment zero](subaru_acc.md#copy-a-recording-from-a-comma-four) into one directory per route, preserving original segment folders. Keep each route's notes separate. Include event ID, source, timestamp, observed change, time uncertainty and any missing observations.

From the repository root with the project Python environment active, point `dest` to one route. The following commands read local recordings and write new review files.

```bash
dest="$HOME/subaru/rlogs/REPLACE_WITH_ROUTE"
export PYTHONPATH="$PWD/opendbc_repo:$PWD:${PYTHONPATH:-}"
review=$(mktemp -d "$dest/review.XXXXXX")
python -m tools.car_porting.subaru_eyesight --rlog "$dest" > "$review/monitor.jsonl" 2> "$review/coverage.log"
python -m tools.car_porting.subaru_acc --rlog "$dest" > "$review/cruise.jsonl"
grep -E '"event": "(bookmark|brake_gap|brake_transition)"|"lkas_dash_state"|"pressed"' "$review/monitor.jsonl"
```

Check coverage and gaps before interpreting silence. The monitor's `time_ns` is device monotonic time. For a synchronized video, add the elapsed time since its anchor to the corresponding rlog bookmark time. To obtain `time_s`, subtract the first valid rlog event time from that event's aligned device time and divide the nanosecond difference by one billion. Use the same segment selection throughout.

Create `$dest/limits.csv` for that route only. The example below illustrates the format with fictional times. Include at least three distinct numeric limits, each in integer mph. Space rows more than 1.5 seconds apart and choose times where the display stays steady for the next 1.5 seconds. A blank second field means a **confirmed blank indicator**. Omit unreadable or uncertain observations. Keep coordinates and other contextual notes out of this file.

```csv
time_s,limit_mph
48.20,35
89.60,45
142.10,
169.30,30
```

```bash
python -m tools.car_porting.subaru_limit_labels --rlog "$dest" --labels "$dest/limits.csv"
```

The label search checks the interval 0.5–1.5 seconds after each timestamp, allowing 250 ms between CAN samples. It reports stable matches to mph, rounded km/h and five-mph units, with known cruise streams 0x241 and 0x321 separated. Offsets count from the least significant bit after decoding the payload in the reported byte order. The reported width is the shortest slice tested at that offset. Adjacent high bits may also belong to the field. Each candidate's `blank_raw` lists those slice values during confirmed blanks in file order. Null means unstable or insufficient coverage. Map observations use the same windows. Empty map lists indicate no publication in that window. Neither matches nor missing matches establish the signal's identity.

### How to interpret the evidence

- **Map coverage.** Compare GPS availability, valid current and upcoming map limits, selected planner source and comma display. December 20 had no downloaded coverage and no usable limits. Evaluate Subaru cluster labels independently. Check candidate matches on another route before assigning a signal.
- **EPB and AVH.** On bus 1, compare raw 0x32B bits 24–26 and 35 against P1 and bits 45 and 46 against P2. Bit positions start at zero in the little-endian payload. Compare operation with 0x139 bits 61–63 equal to 6. These are hypotheses requiring raw CAN review. The monitor's Cruise_EPB missed the narrated Main-off cycle and cannot serve as an independent EPB label. The optional [bit search](subaru_acc.md#screen-for-a-separate-parking-brake-bit) requires four independently labeled transitions on one continuous route. Use only existing events.
- **Lane control.** Align P3/P4 with Main, incoming bus 2 frame 0x322, recorded button events, MADS and lateral activation. The camera state can restore automatically after Main. Neither a dashboard change nor the absence of one establishes physical press count. Review gaps in the original rlogs.
- **Service references.** In `~/subaru`, `PubNo_ G2610BE Version_ 037.pdf` pp. 22–24, 36–37 and 61 cover switch inputs. Pages 39–40 and 60 distinguish EPB operation, switch and request. `NewCar2020.pdf` pp. 558 and 564–565 distinguish AVH enabled and operating indications. These earlier platform descriptions do not establish 2022 CAN bit identities.
