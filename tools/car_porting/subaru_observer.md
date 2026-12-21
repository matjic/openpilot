# Outback observer recordings

The on-road `outback_observer` process runs for `SUBARU_OUTBACK`. It writes versioned JSON snapshots to
`customReservedRawData0` in full-rate rlogs. It does not issue vehicle commands. Older recordings and qlogs
do not contain these snapshots.

[Copy one route](subaru_acc.md#copy-a-recording-from-a-comma-four) with consecutive segments starting at zero.
Keep private recordings and extracted data outside the repository. In the project Python environment run

```sh
dest="$HOME/subaru/rlogs/REPLACE_WITH_ROUTE"
python -m tools.car_porting.subaru_observer --rlog "$dest" > "$dest/observer.jsonl"
```

Each stdout line is one valid `outback_observer` version 1 snapshot. Compare `time_ns` with device monotonic
timestamps in the same route. Use `shadow.decision` and `shadow.reasons` to review hypothetical decisions,
`signals` to inspect observed CAN fields and `limits` to compare speed-limit information. Candidate bits need
[independent labels](subaru_outback_field_tests.md) before assigning physical meaning.

The stderr summary counts snapshots per decision and reason. Reasons can overlap. Sequence numbers begin
at zero. Forward jumps contribute to `gaps` and `missing`. A repeat or backward jump is reported separately
and starts a new baseline. These counts cannot distinguish logging loss from a process restart or decoding
failure. Other users of the shared raw topic may contribute unreadable payloads. No valid records causes
a nonzero exit.

Changes are rate limited to 10 Hz with a periodic snapshot at 1 Hz. Counts describe observations, not
elapsed time or physical presses. Check the original CAN and control messages for exact edge ordering.

## Reading a comparison

- The process runs independently of vehicle controls. Its sole publisher is the full-log data channel.
  Losing the process can lose observations. The manager still reports its status, and its absence does
  not trigger a disengagement.
- Compare the recorded planner target with the cluster and status targets. When the planner reports
  factory cruise as its source, a valid, current resolved limit with the configured offset can supply a
  hypothetical goal. An approaching limit alone does not supply one. The goal source distinguishes these
  cases. A missing independent goal yields suppression.
- The tap and fine models estimate the next five-unit boundary and a one-unit change. They do not
  simulate physical switch duration or establish that a vehicle accepts commands. Values can be present
  while the comparison is suppressed. The floor assumptions are 20 mph and 30 km/h.
- For each reason in `onsets_ns` the timestamp is the first observed onset since the previous emission.
  Cross-check the original messages for repeated edges and actions between observations. The process
  consumes the latest carState and a queue of CAN batches. It can miss events under load.
- The 250 ms source age, two-second map publication age and 500 ms intervention guard are diagnostic
  choices. Missing units leave `limits` empty. Raw map values describe the writer output, which may
  differ from the resolver's accepted value. `limit_car` is the port's reported speed limit. This
  Subaru port currently supplies no verified factory posted limit. Use the separate
  [cluster label comparison](subaru_outback_field_tests.md) to test possible encodings.

## Parked media and phone button test

Run from the Mac at the repository root with the comma awake, ignition on, vehicle in Park and
sunnypilot recording. Replace HOST with the comma's SSH address. The script runs from stdin once.
It subscribes only to CAN and needs no installation or restart. Prompts appear on the Mac.

```sh
ssh comma@HOST 'cd /data/openpilot && python3 -u -' < tools/car_porting/subaru_media_buttons.py > ~/subaru/media-buttons.json
```

Keep other controls still. After five quiet seconds, tap and release each requested button within
two seconds. Each prompt is followed by a one-second rest. The full sequence takes about 77 seconds.
For a subset, append `--buttons pick-up hang-up voice` after `python3 -u -` inside the quotes.
Use only buttons present on the wheel. Repeat with a different order to check reproducibility.

The JSON includes device monotonic prompt times for alignment with rlogs. Each edge candidate
changed in two or three of that button's three windows, with no changes in quiet windows.
Bit 0 is the least significant bit of byte 0. A frame_presence candidate appeared in all three
windows and no quiet windows. Lower other_hits means fewer matching windows for other buttons.
Prioritize repeatable three-of-three matches. Shared encodings, infotainment responses and random
traffic can all correlate. An empty result can miss signals due to timing, background changes or
gateway filtering. No result by itself establishes button identity or absence.

### Offline video option

Save [Outback-buttons.mp4](Outback-buttons.mp4) to the phone. Play once at normal speed while parked with the comma
recording. Use the phone speaker and screen so the car's media controls won't skip the video.
Swipe left on the comma road view at each amber prompt (5 and 82 seconds). Tap the named
wheel control once per green prompt. Don't pause. Leave a few seconds of logging after the end.

After copying the full route, run in the project environment

```sh
PYTHONPATH=opendbc_repo python3 -m tools.car_porting.subaru_media_buttons --rlog "$dest" > ~/subaru/media-buttons.json
```

The analyzer expects a single consecutive bookmark pair 77 seconds apart within one second.
The first swipe release is assumed to follow the cue by 700 ms. Vary --delay-ms when checking
sensitivity to reaction time. The second marker checks elapsed time only.
