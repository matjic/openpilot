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

## Analyze locally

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
  `distance_ms` measures the first matching ES_Distance rising edge. `first_change_ms` measures each speed
  field's first change relative to the button edge. Missing fields mean no such transition was observed.
- **unmatched_speed** flags a change outside a press and its post-release window (`--window-ms 750` by default).
  A new press ends the previous window. A missing button stream can make all changes appear unmatched.
- **gap** marks a missing segment, invalid CAN batch, timestamp reversal or more than one second without an
  expected stream. Baselines reset there. A missing segment has no known timestamp.

For ACC adjustments, review samples where cruise stays engaged and conventional mode is off. Separate
cancellation, initial engagement and resume from HOLD. Compare with the [EyeSight manual, pp. 56–57](https://techinfo.subaru.com/stis/doc/ownerManual/MSA5M2214A_STIS.pdf#page=56).
A brief press goes to the next five-unit boundary. Holding moves in one-unit steps. Timing correlations
cannot establish controller ownership or prove that the vehicle would accept an external command.
