# Reviewing Outback ACC speed changes

Use a completed recording from the 2022 Outback with several manual speed adjustments. Five to ten consecutive
minutes containing both short and sustained presses, steady cruise and a cancellation are a good starting point.
The device already logs full-rate CAN in `rlog.zst`. The reduced-rate `qlog.zst` can miss an entire button press.
No camera files are needed. Keep the original rlogs private because they can include location and other trip data.

## Copy a recording from a comma four

While parked, connect the Mac and the powered device to the same trusted Wi-Fi. Under **Settings → Developer**,
enable SSH and set **SSH Keys** to your own GitHub username. The matching public key must be registered on
GitHub and the private key must be available on the Mac. See [comma's connection guide](https://docs.comma.ai/how-to/connect-to-comma/).
Use the device's Wi-Fi IP address in place of the example below. Run these commands on the Mac.

```bash
device=comma@192.168.1.123
ssh "$device" 'ls -lt /data/media/0/realdata/ | head -40'
```

A directory such as `000001a3--c20ba54385--9` is segment 9 of route `000001a3--c20ba54385`.
Each segment is about one minute. Pick one route and replace the example segment numbers below.
The loop skips locked or missing files and copies each completed rlog to its own directory.
An interrupted transfer leaves a temporary file that the directory reader ignores.

```bash
route=000001a3--c20ba54385
dest="$HOME/subaru/rlogs/$route"
for n in 7 8 9 10 11 12; do
  segment="${route}--${n}"
  remote="/data/media/0/realdata/$segment"
  local_dir="$dest/$segment"
  ssh "$device" "test -s '$remote/rlog.zst' && test ! -e '$remote/rlog.lock'" || continue
  mkdir -p "$local_dir" || break
  scp "$device:$remote/rlog.zst" "$local_dir/.partial" &&
    mv "$local_dir/.partial" "$local_dir/rlog.zst" || break
done
```

## Audit touchscreen swipes

Copy the completed full-rate segments as above, including a segment on either side of each swipe when available.
Use the same sunnypilot checkout and Python environment as the recording. Run from the repository root on the Mac.

```bash
.venv/bin/python -m tools.car_porting.subaru_swipes --rlog "$dest"
.venv/bin/python -m tools.car_porting.subaru_swipes --rlog "$dest" --json > "$dest/swipes.jsonl"
```

The summary groups previews, published requests, card decisions and Subaru controller events by the monotonic
release timestamp in nanoseconds. JSON includes the full trace, reasons, payloads, counters and per-source target
changes. The analyzer compares generated frames with bus 1 `sendcan` and matching Panda returns or rejections
within 150 ms of the controller's CAN reference. A return records queue submission only.

The offline observation window starts at the assertion's `sendcan` timestamp and lasts 750 ms, shorter than
the 800 ms assertion cooldown. Targets use factory cluster units. Latency measures when the slower of the
two factory reports first reached the prediction. These are observed associations. They cannot prove ECU
acceptance, physical delivery or that a swipe caused the change.

| Result | Interpretation |
|---|---|
| MATCH | The assertion and neutral release have matching returns and confirmed host cleanup. Both targets changed once to the prediction. |
| NO_CHANGE / MISMATCH | Neither target changed, or the observed targets differed from the prediction. |
| INCONCLUSIVE | Inspect flags for interruptions, multiple changes, missing data, CANCEL, or unconfirmed frames. |
| PREVIEW_ONLY / REJECTED / DISCARDED | The gesture stopped before publication, during validation or queueing, or before assertion. |
| UNATTRIBUTED_ASSERTION | A SET or RES send lacks a matching controller trace. Check for missing segments or older software. |

Gaps in segment numbering split the analysis. Older recordings without the structured events cannot provide
full request attribution. Keep the original rlogs and JSON reports private.

## Analyze physical buttons locally

From the repository root in the sunnypilot Python environment, run the following commands.
The environment needs the checked-out opendbc package, pycapnp and zstandard.

```bash
PYTHONPATH="opendbc_repo:${PYTHONPATH:-}" python3 -m tools.car_porting.subaru_acc --rlog "$dest" > "$dest/adjustments.jsonl"
grep '"kind": "press"' "$dest/adjustments.jsonl" | head
```

A single local file or several segment files after `--rlog` also work. Directory discovery looks for
`rlog.zst`, `rlog.bz2` or `rlog`. Keep the original segment folder names for numeric ordering.
The analyzer rejects mixed routes and duplicate segment numbers. It reports frame and event counts on stderr.
If a message is missing, check the route and bus coverage before interpreting an absence of changes.

| Message | Logical bus | Observations |
|---|---|---|
| Cruise_Buttons (0x146) | 1 | Set, Resume and Main |
| ES_Distance (0x221) | 1 | Set, Resume and Cancel |
| Cruise_Status (0x241) | 1 | Set speed and cruise engagement |
| ES_DashStatus (0x321) | 2 | Display set speed, activation, conventional mode and cruise state |

### Read the JSON lines

- **signal** records show initial values and changes. Times are device monotonic nanoseconds. Equal timestamps
  indicate a single batch with unresolved ordering. The analyzer processes button samples first within a batch.
- **press** records summarize an observed Set or Resume rising edge. The summary appears after the observation
  window closes and carries the original press timestamp. `duration_ms` spans the observed press and release.
  `--hold-ms 500` is a tunable analysis threshold. A press already down at log start has no observed edge.
  A missing release produces `incomplete`.
- **before**, **after** and **delta** use each DBC signal's native numbers. `status_per_dash_unit` divides
  the status change by the nonzero dashboard change. Compare many clean examples before assigning units.
  `distance_ms` is signed. A negative value means the matching ES_Distance request rose before the button
  report. The analyzer pairs a still-active request once, up to 100 ms early, or a rising edge while the
  button is down. This window is an analysis choice. `first_change_ms` measures each speed
  field's first change relative to the button edge. Missing fields mean no such transition was observed.
- **pre_input** captures engagement, dashboard cruise state and both targets just before the earlier paired
  edge, falling back to the button edge. Use this to distinguish re-engagement from an active adjustment.
  The top-level `engaged` and `before` retain the button-time observations. A speed change between the
  request and switch reports can still appear as `unmatched_speed` under the button-based window.
- **unmatched_speed** flags a change outside a press and its post-release window (`--window-ms 750` by default).
  A new press ends the previous window. A missing button stream can make all changes appear unmatched.
- **gap** marks a missing segment, invalid CAN batch, timestamp reversal or more than one second without an
  expected stream. Baselines reset there. A missing segment has no known timestamp.

For ACC adjustments, review samples where cruise stays engaged and conventional mode is off. Separate
cancellation, initial engagement and resume from HOLD. Compare with the [EyeSight manual, pp. 56–57](https://techinfo.subaru.com/stis/doc/ownerManual/MSA5M2214A_STIS.pdf#page=56).
A brief press goes to the next five-unit boundary. Holding moves in one-unit steps. Timing correlations
cannot establish controller ownership or prove that the vehicle would accept an external command.

## Check parking brake and cruise hold

Use the EyeSight monitor on the comma four, or replay consecutive full-rate segments from one route on a computer. The standard rlog already contains the necessary CAN and bookmark events. The live command is optional. It subscribes to existing services and sends no CAN frames or diagnostic requests.

```bash
python3 -m tools.car_porting.subaru_eyesight --live > brakes.jsonl
python3 -m tools.car_porting.subaru_eyesight --rlog "$dest" > replay-brakes.jsonl
grep -E '"event": "bookmark(_match)?"|"edge":' replay-brakes.jsonl
```

Use a separate observation of the parking-brake indicator to label each bookmark with the actual state and whether Auto Vehicle Hold was in use. Include observations with cruise Main off and pedal-only observations. Keep the action order and times separately because a bookmark carries no apply/release label. The most useful comparison is whether the candidate tracks the indicator through both application and release with cruise off.

| Source | What to compare |
|---|---|
| Bus 1 ES_Distance, ES_Status and CruiseControl | Candidate Cruise_EPB, Cruise_Hold, Main, ACC, cancel, resume and cruise braking |
| Bus 1 Brake_Status, Brake_Pedal, Brake_Pressure_L_R and ES_Brake | Pedal input, brake lights, EyeSight braking, nonzero pressure and AEB status |
| Bus 1 Wheel_Speeds and bus 0 Transmission, Throttle, Dashlights and BodyInfo | All wheels zero, raw gear (4 is Park), accelerator input, left front belt and door bits |
| Bus 2 ES_DashStatus | Display cruise state and brake lights |

`brake_signal` shows initial values and changes. Brake_Pedal, Throttle_Pedal and EyeSight Brake_Pressure include raw counts and nonzero flags. Brake_Pressure_L_R (0x138) adds Brake_1 and Brake_2 as raw counts. No physical units, sensor locations or VDC/Auto Vehicle Hold attribution have been verified for these two channels. An `edge` on Cruise_EPB or Cruise_Hold includes the most recent context from the CAN batch. Missing streams are omitted and samples older than 350 ms appear as null. A CAN gap, reversed time or invalid batch resets the baseline. The first sample after a reset cannot establish an edge.

Replay reads the route twice to merge bookmarks with CAN by device timestamp across segment boundaries. Live monitoring buffers 100 ms of CAN to allow for delayed bookmarks and warns on stderr if a bookmark arrives too late. Use replay to recover the context in that case. Both modes process CAN first when timestamps match.

`bookmark_match` pairs each bookmark with every observed EPB or hold edge within three seconds. Positive offsets mean the edge followed the bookmark. A match is timing evidence only. Check the summary on stderr for missing streams, rejected frames and counts of asserted EPB samples by Main, ACC and hold state. An absent or stale signal is unknown.

Across the two December 16 recordings, ACC was active for all 2,216 asserted Cruise_EPB samples. Cruise_Hold was active for 2,199 of them. Fifteen of the exceptions followed hold releases and two were isolated one-frame pulses. These observations do not establish manual parking-brake or Auto Vehicle Hold status. No output from this monitor feeds vehicle control.

### Compare reported speeds

Both commands above automatically compare bus 1 `Brake_Pedal.Speed` (0x139) with the mean of the four `Wheel_Speeds` fields (0x13a). Each accepted pedal frame uses the most recent accepted wheel frame already seen in CAN order, at most 50 ms old. Multiple pedal frames can share a wheel reading. Age uses CAN batch timestamps, so zero age can mean two frames in the same batch.

```bash
grep '"event": "speed_summary"' replay-brakes.jsonl
grep '"zero_mismatch": true' replay-brakes.jsonl | grep '"event": "speed_sample"'
```

`speed_sample` shows both speeds and their difference (pedal message minus wheel mean) in m/s. It prints about once per second while pairs are available, plus every exact-zero disagreement and every absolute difference above 2 m/s. The threshold is for observation only.

`speed_summary` appears at replay completion or live Ctrl-C. Check rejected, missing and stale counts alongside the paired count. Percentiles use all pairs rounded to the nearest mm/s. The peak records the largest absolute difference. Speed bands separate stopped, moving below 2 m/s, 2 to below 20 m/s, and 20 m/s or faster. Absent bands have no observations. Agreement alone cannot establish accuracy or independence since both reports may use the same sensors.

### Transition timing

Each `brake_transition` reports a change in EPB, hold, driver brake switch, brake pedal nonzero, EyeSight pressure nonzero or all wheels zero. Its `preceding` object gives the latest transition of each other signal within ten seconds, including the new value and elapsed milliseconds. A missing or stale stream loses its timing history. Changes in one CAN batch share a timestamp and their frame order cannot establish causality.

At end of replay or on Ctrl-C, `brake_timing` groups intervals involving EPB or hold by the two fields and their transition directions. Count, minimum, mean and maximum describe those observed pairs. The same earlier transition can contribute to multiple observations.

### Screen for a separate parking-brake bit

Copy the device monotonic `time_ns` values from bookmarks or independently timed observations into a JSON file. Each state is the independently observed indicator state **after** the change. Use at least four alternating changes more than three seconds apart. The sample times below are placeholders.

```json
[
  {"time_ns": 10000000000, "state": "applied"},
  {"time_ns": 15000000000, "state": "released"},
  {"time_ns": 20000000000, "state": "applied"},
  {"time_ns": 25000000000, "state": "released"}
]
```

```bash
python3 -m tools.car_porting.subaru_eyesight --rlog "$dest" --labels labels.json > labeled.jsonl
grep '"event": "brake_bit_search"' labeled.jsonl
```

The offline search checks both polarities on buses 0–2, grouped by address and payload length. Each 3-second window must contain exactly one transition of a candidate bit, within one second of the label. Streams need coverage within 250 ms of both window boundaries and no interval above 250 ms. Known DBC checksum and counter fields are excluded. Bit zero is the low bit of byte zero. Offsets are measured from each label to the first changed sample.

The search reports mapped and unmapped candidates. A matching bit may track pedal use, ACC hold, or another correlated action. Check it against independent observations including pedal-only events and a separate recording. An empty list rules out only matches under these timing and coverage conditions. This search cannot distinguish unlabeled actions from bookmarks alone.
