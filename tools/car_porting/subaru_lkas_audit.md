# 2022 Outback LKAS double press and apparent inversion

## Outback change and replay

The [Outback decoder](../../opendbc_repo/opendbc/sunnypilot/car/subaru/mads.py) and [MADS handler](../../openpilot/sunnypilot/mads/mads.py) must be reviewed together. They apply to SUBARU_OUTBACK with HAS_CRUISE_BUTTONS, set by the eight-byte 0x146 fingerprint on bus 1. Other configurations retain the previous toggle behavior. Panda uses the matching OUTBACK_LKAS safety flag and a checked 50 Hz Main switch input. No diagnostic measurement is used for control.

- Ready or Active → Off requests lateral disengagement if enabled. With ACC engaged the policy emits manualSteeringRequired. Off takes priority over a simultaneous enable. An already enabled system ignores a Ready request.
- A rising request needs two single-sample Off updates with available cruise, a recent released Main report and a subsequent Ready. Main activity or cruise unavailability clears that history. The decoder rejects rising requests on startup, after a camera gap above 250 ms, with Main or cruise timestamps later than the camera report or more than 150 ms old, or in a batch with multiple camera reports. A batch containing a fall still yields a disable request. The host checks CAN validity before enabling. With MADS enabled, Cruise Main alone cannot request steering. Unified Engagement Mode is sampled at startup and passed to Panda as OUTBACK_UNIFIED. An accepted ACC engagement can then request steering with Main already available. The host checks outbackLkasReady on both sides of the ACC edge and during confirmation. Panda independently requires Ready or Active within 250 ms, a recent released Main sample, no brake and no Off edge within 250 ms. With the camera Off, ACC stays independent until a qualified Lane Centering request. This avoids starting steering when the next Off → Ready transition would leave it engaged. Off cancels a pending request and holding ACC on cannot restart steering. ACC disengagement cancels a pending unified request but leaves already engaged MADS steering independent. With MADS disabled the stock control path is unchanged. An explicit Off overrides a simultaneous brake pause and cancels automatic brake-release reactivation. Reserved display samples invalidate rising eligibility but preserve an outstanding fall.
- The host waits up to 250 ms for a new Panda report after a request or brake-pause release. The report must match the vehicle safety configuration and grant lateral permission separately from ACC. A stale or missing permission cannot start steering. Loss of permission while active triggers a controls mismatch. The host, opendbc and Panda changes must ship together. The two original health-packet bits retain their upstream meaning. Bit 2 reports independent Outback MADS permission. The new host treats a missing directional bit in older firmware as denial.
- The two-sample rule and time windows are engineering choices. They can miss a fast tap. A sufficiently delayed automatic Ready after a stable Off interval can still resemble a press. The independent physical input remains unresolved. A dashboard state change does not prove driver intent.

The full-interface test fed 163,843 valid CAN batches from both recordings through CarInterface, with the bus 1 cruise-button fingerprint supplied. Drive 1 produced 22 rising and 33 falling events. Drive 2 produced 7 rising and 7 falling events. All 69 events were on CAN-valid updates. The 12 Ready restorations within 150 ms of cruise becoming available produced no extra LKAS event. Drive 2 included ACC engagements with the camera Off at 289.387 s and 398.647 s. The replay checks the new eligibility field at all seven ACC rises across both drives. At 268.065 s in drive 2 the fall now requests manual steering when supplied an enabled MADS state and active ACC. The following rise at 269.266 s cannot disable MADS.

Replay carries lateral state forward from each policy decision, starting disabled. It checks directional LKAS and Main events and removal of raw ACC enable events. Separate state-machine tests exercise the unified request path and inject synthetic permission reports. The paired synthetic test delivers the same packed frames to Panda and CarState. Panda processes individual frames and cannot observe host batching or host CAN validity. It does not simulate a closed loop, prove physical tap counts, or validate steering permission on hardware. The published obnew baseline at 08cb3650c with opendbc 78c3fb6 still toggles only on presses.

## Historical evidence

Both December 16 drives identify clean obmon 7448a370e. MADS, Main engagement and unified engagement were enabled. Brake behavior was Remain Active. The 29 segments are not a drive on obnew 08cb3650c. The audit requires consecutive segment numbers so it cannot infer a transition across a missing segment. The replay feeds each camera report into the baseline camera-only decoder and compares the result with the recorded MADS enabled bit immediately before and 100 ms after the report. The data show associations. A camera report is not an independent measurement of the switch.

| Camera transition | Count | Baseline decoder | Recorded MADS changes |
|---|---:|---|---:|
| Off → Ready | 41 | Press | 41 (13 on, 28 off) |
| Ready or Active → Off | 40 | Release | 0 |
| Ready ↔ Active | 7 | None | 0 |

The old host often emitted an unknown button on Off. The published baseline emits a release on Off, which its consumer ignores. The incoming camera display state and the cluster message rewritten by sunnypilot are separate. The [updated output](../../opendbc_repo/opendbc/car/subaru/subarucan.py#L124) follows lateral activity. That change cannot fix the input policy.

- **Drive 2, ACC engaged.** At 268.065 s Active → Off left MADS enabled and latActive true. At 269.266 s Off → Ready generated an LKAS press. The host reported manualSteeringRequired and lateral activity stopped while ACC stayed engaged. At 270.466 s Ready → Off left MADS off.
- **Drive 1, Main restoration.** At 252.913 s the Main switch report rose. Cruise became available at 252.945, MADS enabled at 252.949 and latActive rose at 252.951. The camera returned to Ready at 252.983. The host emitted LKAS at 252.985, disabled MADS at 252.988 and cleared latActive at 252.989. Elapsed times are relative to the first valid route event.
- **Repeated pattern.** 11 of 13 and 1 of 5 cruise availability rises were followed by MADS enabling and disabling within 150 ms. Every such interval contained an Off → Ready transition. MADS stayed enabled 11.6–41 ms. Five of these 12 intervals included a latActive rise. This does not measure steering torque. In the two drives 24 camera Off/Ready changes came within 100 ms of a Main rise while Main was still held. Timing windows are analysis choices.

## What firmware adds

The US factory service manual G2610BE, EyeSight input specifications and switch diagnostic procedure (pp. 22–24, 61), identifies separate analog values for Main and Lane Centering. The [owner manual, p. 79](https://techinfo.subaru.com/stis/doc/ownerManual/MSA5M2214A_STIS.pdf#page=79) distinguishes Off, standby and operating. The engine ECU comparison exports cover cruise switch processing, with no verified physical Lane Centering input. No independent lane switch diagnostic response or synchronized video was available in these recordings.

The recovered 2021 Europe/General Outback EyeSight package 87501AN103 is not a verified match to the US camera. In its A53 librecog, Fn_Void_Update_Lks_State (0x3a9708) stores previous LKS and lane-departure states and maps the result of Fn_Void_Decide_Cdc_Status into internal states. It is called at 0x3b3060, 0x3b3720 and 0x3b3ac8. No direct correspondence with the camera HUD field was established. The symbol U08v_SW_LKS_Active resolves through the ELF relocation at 0x7ec6f0. Fn_Void_FrameInit_Lane_Manage (0x3f759c–0x3f766c) sets and clears it using different numeric thresholds. It is a derived flag, insufficient evidence of switch actuation. The separate EYE_1 MCU remains unresolved. See [firmware provenance](../../outback_icbm_replay/FIRMWARE_TRANSITIONS.md).

### Physical input and camera trace

The best independent measurement is the factory monitor **Cruise Control SW Voltage (Port14)**. G2610BE lists idle 3.6–4.5 V, Main 0–0.5 V and Lane Centering 1.6–2.5 V on the same circuit. The documented EyeSight-to-ECM switch enumeration omits Lane Centering. The Subaru B harness passes the analog wires through without connecting them to the box. The camera monitor value and a periodic CAN field are different sources. No existing recording provides the former.

Comparison package 87501AN103, EYE_2 0021080B34. Addresses below are ELF virtual addresses in librecog (SHA-256 prefix 5b73cb384083) unless marked libfrm (04c5c7ec9180). The [US camera fingerprint](../../opendbc_repo/opendbc/car/subaru/fingerprints.py#L505) does not establish a ROM match.

- At 0x31f498–0x31f4a4, vReadCanDataOsCar registers eight bytes at U08_SysComm_Rx+0xd0 via descriptor index 0x1b. The libfrm table at 0x14b230 maps that index to internal message 0x0aca. No vehicle CAN address follows from that ID.
- The first byte is copied into St_Sas_Data_From_SYS+4 at 0x32148c–0x3214c8. Fn_Void_LineData_From_Sh2a_To_Sh4 reads it at 0x3f69e4. Bits 0, 1, 3, 6 and 7 supply LKS standby, LKS active, ALKB standby, LKS mode and LDP mode. This reader leaves bits 2, 4 and 5 unresolved. Mode is worth tracing upstream if a matching producer becomes available. Neither its polarity nor its response to a tap can be inferred from the name.
- At 0x3f6a08 and 0x3f6a30, a 24-bit cancellation word from receive offsets 0xd5–0xd7 is updated and saved on loss of active status. The observed snapshot readers do not identify a switch reason. The SSM writer at 0x31a500 contains calibration and recognition data. No Port14 mirror was identified there.
- U08v_ALKTJA_Switch_Flg takes 1 or 2 according to a meter velocity threshold of 16665 on channel zero (0x4722a8–0x472300). U08v_ALC_Switching_Lane_Flg follows lane change state with a hold period (0x3a10f0–0x3a1198). Neither establishes a physical tap.

### What the comma four actually recorded

The recorded obmon decoder reads camera LKAS_Dash_State and names entry into Ready from Off `lkas`. Drive 2 shows Active → Off at 268.0655 s and `unknown, pressed=True` at 268.0673 s. Off → Ready at 269.2655 s produces `lkas, pressed=True` at 269.2674 s. These are software interpretations of the same source. The current obnew decoder emits a release on that first transition if latched.

Both drives have camera identification in carParams. Only drive 1 has the corresponding traffic in valid can/sendcan batches. At startup the device sent three F182 reads and one F100 read on bus 0. Responses appeared on both buses 2 and 0, so counting both would double count the exchanges. No 1130 request or response appeared on either drive. The transmission reported Drive immediately before the first read. These logs do not demonstrate a parked test. [Cached firmware](../../opendbc_repo/opendbc/car/car_helpers.py#L95) can explain the second drive's metadata without a fresh exchange.

The [prototype author's account](https://github.com/commaai/openpilot/pull/28403#issuecomment-1676717744) distinguishes direct button reads from a dynamically configured message. [The later prototype](https://github.com/commaai/openpilot/pull/30372/files) uses 1130 and refers to Main, Resume and Set. The [earlier DBC test](https://github.com/commaai/opendbc/pull/854) uses a different identifier. Neither supplies a verified Lane Centering bit or Port14 voltage conversion. [Startup identification](../../openpilot/selfdrive/pandad/panda_safety.cc#L5) and the [Gen2 runtime transmit list](../../opendbc_repo/opendbc/safety/modes/subaru.h#L177) are separate. Selecting Park alone does not authorize diagnostic traffic in the latter.

### SSM diagnostic databases, 2022.01

The archive referenced by ~/subaru/EyeSight-handoff.md contains both FlashWrite updates and Select Monitor databases. In the inner archive ending -3-001.zip, the SSM3 English locale table names the following items. Offsets are file positions of the locale ID in Select Monitor/Database/DBFUK010.dll and the corresponding two-byte item in Cfap/DBFUK010.sdb. Both database representations agree on the item, record key, multiplier and range.

| SSM3 label | Locale | Item | DLL | SDB | Scale |
|---|---:|---|---|---|---|
| Cruise Control SW (EyeSight→ECM) | 27550 | 0x1130 | 0x12488 | 0x10590 | 1 |
| Cruise Control SW Voltage (Port14) | 30927 | 0x41B1 | 0x2A548, 0x2A6C8 | 0x1064C, 0x2B9C8 | 0.1 V, 0–5 V |
| Cruise Control SW Voltage (Port16) | 30928 | 0x41B2 | 0x2A608, 0x2A788 | 0x10708, 0x2BA84 | 0.1 V, 0–5 V |

These are comparison database identifiers. The records alone do not prove direct wire request semantics, response layout, or support on US camera 0000659A001F40203100. The two representations come from one release. They are not tests on two vehicles. Observing 1130 alone cannot establish Port14 voltage.

The SSM4 EU V28.6.0 installer also contains a North America database directory with 90 files ending in _DTM.xml. Their contents were binary. The English language resource sZBWoDdHEhGgp_.mLW (installer record 1185) contains both voltage labels at byte offsets 989411 and 989481. Their positions in the string index are localization references only. No SSM4 vehicle-specific mapping was verified.

The [SSM4 inventory checker](subaru_ssm4_inventory.py) verified identical names and SHA-256 digests for all 90 DTM files in each of AP, CSA, EU, JP, ME and NA. All six VehicleSystem.xml files differ. The presence of a shared table in the NA directory cannot establish which vehicle uses it. No matching vehicle definition surfaced in the training fixtures. The SSM3 DLL carries a February 2019 timestamp, which does not establish model year.

The [startup logic](../../openpilot/selfdrive/pandad/panda_safety.cc) changes safety configuration after fingerprinting. The current software has no documented active parked reader for these values. The passive monitor needs an already-visible exchange. Missing or ambiguous responses leave support unresolved.

Both checkers read the archive as data. The [SSM3 checker](subaru_ssm_records.py) pins the two database hashes and the English locale hash. The SSM4 checker pins the installer hash. Neither runs the installer or DLL.

```sh
python3 tools/car_porting/subaru_ssm_records.py ~/Downloads/SSM3*FlashWrite*-1-003.zip
python3 tools/car_porting/subaru_ssm4_inventory.py ~/Downloads/SSM3*FlashWrite*-1-003.zip
```

### Port14 voltage search using Main as a reference

The [older decoder tests](https://github.com/commaai/opendbc/pull/848/files) use synthetic F300 replies for three cruise buttons. The [author's explanation](https://github.com/commaai/opendbc/pull/854) describes the choice of identifier for that experiment. Copying those bit definitions to 1130 would be speculative. The factory data list gives separate entries for switch status and switch voltage.

Main and Lane Centering share the same analog input. A regular, linearly encoded voltage field should move toward one extreme for Main and show an intermediate value for Lane Centering. The [offline scanner](subaru_port14.py) uses 26 and 9 complete Main pulses. It compares the midpoint with samples 250 ms before and after each pulse, trying shared offsets from −100 through +100 ms every 20 ms and allowing up to 60 ms sample skew. It requires a change in a consistent direction relative to both comparison samples for at least 75% of pulses in each drive.

The 56 eligible streams yielded 81,536 candidate unsigned contiguous fields, 2–16 bits in both byte orders, with both polarities tested. Of 382 matches, 22 depended on counters in 0x40 and 0x41. Their low nibbles incremented modulo 16 on over 99.99% of consecutive samples. Clearing those nibbles in an offline copy removed all 22 matches. All remaining matches included bus 1 frame 0x146 bit 42 (253 fields) or 0x221 bit 56 (107 fields). For the 57 HUD changes outside the Main window, the scanner checked every recorded sample from 200 ms before through 100 ms after each change, including both endpoints. None of the remaining fields reached 20–80% of the median idle-to-Main span. These are overlapping candidate fields, not independent measurements.

This weakens the hypothesis of a regularly broadcast scalar voltage. It cannot exclude a diagnostic-only value, a different encoding, a slow stream or presses without HUD changes. No physical Lane Centering labels were assumed. The [tests](test_subaru_port14.py) check a simulated nine-bit field crossing a byte boundary in both polarities and a binary control.

```sh
python -m tools.car_porting.subaru_port14 "$OUTBACK_OBMON"
python -m unittest tools.car_porting.test_subaru_port14 tools.car_porting.test_subaru_eyesight
```

### Passive pulse search

Run `python -m tools.car_porting.subaru_lkas_pulses "$OUTBACK_OBMON"` in the same environment as the audit. The [scanner](subaru_lkas_pulses.py) reads 3,284,993 frames from valid CAN batches on buses 0, 1 and 2. It screens each bit in both polarities, grouped by bus, address and length. It requires a return within 500 ms, no gap over 150 ms across the pulse, and onset from 200 ms before through 100 ms after the reference. Each pulse can match once per reference group. The ranking excludes 0x322 checksum, counter and HUD state bits and limits each candidate to 200 pulses total. These are exploratory filters.

Of 81 changes into or out of Off, 24 followed a Main rise within 100 ms. The other 57 include one Active → Off and 56 Off ↔ Ready changes. The Main reference itself yielded 35 complete pulses in 35 rises. A second field, bus 1 0x221 bit 56, overlapped 34 of those rises and zero of the 57 other changes. The best match for the 57 was only 7 on drive 1 and 0 on drive 2, from 0x138 bits 28–31 within the signed steering angle. No convincing independent switch pulse emerged.

This search cannot exclude multibit codes, multiplexed data, long holds, uncommon events, or presses that leave the display unchanged. The 57 reference events have no independent press labels. A synchronized recording of physical actuation or the factory Port14 monitor alongside passive CAN would allow actual missed and false presses to be counted. Include Main-only changes and automatic state changes as negative controls.

## Scope and remaining issues

Panda's Off → Ready recognition and rearming on Off address a separate stale latch. Neither a release nor a green cluster indication proves what the host requested. No controlsMismatchLateral or heartbeatLost was observed in these drives. Two isolated steering rejects near disable on drive 1 and a temporary steering fault late on drive 2 warrant separate treatment. They do not explain the repeated Main/Ready sequence.

The separate sunnypilot-obtest draft remains untouched. It uses a different Main confirmation policy. No live changes or remote pushes were made.

## Reproduce

Run in a built checkout with OUTBACK_OBMON pointing at the parent of both recorded routes.

```sh
python -m tools.car_porting.subaru_lkas_audit "$OUTBACK_OBMON" > /tmp/lkas-audit.jsonl
python -m unittest tools.car_porting.test_subaru_lkas_audit
```

The JSON audit uses the legacy camera-only path for historical comparisons. The test suite checks that baseline separately from the full interface and the new directional policy. On the lightweight review Mac, use the [review environment](subaru_icbm_shadow.md) and run the tests in a separate Python process. The unused state machine and native Params imports require substitutes.

```sh
"$py" - <<'PY'
import generic, sys, unittest
from types import SimpleNamespace
sys.modules["openpilot.sunnypilot.mads.state"] = SimpleNamespace(StateMachine=object, GEARS_ALLOW_PAUSED_SILENT=[])
unittest.main(module=None, argv=["test", "tools.car_porting.test_subaru_lkas_audit"])
PY
```
