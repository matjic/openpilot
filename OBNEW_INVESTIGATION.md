# 2022 Outback Limited investigation register

20 December 2026 • obnew 78ed841d3 • opendbc b20624b • Panda cfe6745

This review covers the 14 branch changes plus the merge relative to a5e55a425, both pinned dependencies, and issues in the earlier Subaru reviews. It distinguishes the 29 December 16 segments on the older 7448a370e build from the 38 December 20 segments on this branch. Only December 20 includes the driver narration used here. A recorded message can establish what the software saw or sent. It cannot establish physical switch timing or what appeared on a screen.

**Answered** means the specific question has direct evidence within the stated scope. **Strong** means several observations agree but independent confirmation is missing. **Offline** means code, fixtures or simulations address the question with limited vehicle evidence. **Partial** means a material part remains unresolved. **Open** means the needed evidence or fix is missing. These grades describe investigations, not roadworthiness. A known defect may be well understood and still need a fix.

## At a glance

The original port already read factory cruise speed. The branch established how button actions, engagement and two target reports interact. The largest open questions are the physical lane switch, independent brake labels, factory posted-limit transport and external speed-adjustment authority.

| Area | Answered | Strong | Offline | Partial | Open |
|---|---:|---:|---:|---:|---:|
| Map speed limits and factory navigation | 2 | 1 | 4 | 1 | 1 |
| Lane centering, MADS and Panda | 4 | 3 | 2 | 4 | 1 |
| Brake, hold and motion | 3 | 5 | 0 | 3 | 0 |
| Factory cruise, firmware and automatic adjustment | 4 | 3 | 3 | 3 | 3 |
| Displays, controls and other Subaru review items | 1 | 1 | 6 | 9 | 5 |
| **72 questions** | **14** | **13** | **15** | **20** | **10** |

Counts include historical backlog items. They are not a percentage of engineering work completed.

## 1. Map speed limits and factory navigation

| Question | Grade | Evidence and remaining work |
|---|---|---|
| Why were no speed limits shown? | Strong | SSH confirmed empty map directory and no BIG override on Mici. The recorded build also lacked the compact HUD sign. Startup download timestamp zero, Information mode, map priority. 43,539 valid GPS fixes, mapd and manager running in all 4,478 manager reports, no road names or valid current/upcoming limits in 2,243 map publications. All 44,728 planner samples selected no source. A repeat with coverage would isolate the effect. |
| Could the car supply the fallback? | Answered | All 223,678 valid carStateSP samples reported zero. The current Subaru port provides no posted-limit decoder. The resolver only has car and map sources. |
| Is there a separate factory display? | Answered | The [2022 cluster manual](https://manual.dot.report/subaru/2022-subaru-outback-combination-meter-display-color-lcd-user-manual/amp) lists a speed-limit indicator if equipped. The [center display manual](https://manual.dot.report/subaru/outback/2022-subaru-outback-center-information-display-cid-user-manual) distinguishes posted limits. The owner reports built-in navigation. NewCar2020.pdf pp. 941, 961, 1027–28 describes a shared cockpit controller, TomTom and a limit tile. This earlier platform document supports a possible path, without proving the source on this car. |
| Is the posted limit visible on comma CAN? | Open | No verified field. Three full-rate route screens and a 16-phase search found only the two known cruise target messages as direct mph matches. Other encodings and networks remain possible. See the extended findings below. |
| GPS and map clock mismatch | Offline | Resolver now distinguishes epoch time and message age, rejects stale data and expires map history. Confirm on a known mapped route. |
| Map writer freshness | Offline | Current and upcoming timestamps checked for order, age, write separation and changes during reads. A fresh timestamp alone did not supply a usable value on this drive. |
| Approaching limits and sign changes | Offline | Invalid values, distance jumps and replacement targets have targeted tests. Real changes remain unobserved. |
| Speed confirmation and loss of data | Offline | Confirmation tied to current prompt. Assisted cap retention and invalid-limit guards apply to eligible configurations. No live control case on this Outback. |
| Information, warning and automatic adjustment | Partial | Drive began in Information mode. Warning needs a valid source and Warning mode. Factory speed ownership prevents active assist here. Downloading maps cannot by itself enable speed adjustment. |

[Map writer](openpilot/sunnypilot/mapd/live_map_data/osm_map_data.py) · [Resolver](openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/speed_limit_resolver.py) · [Tests](openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/tests) · [Modes](openpilot/sunnypilot/selfdrive/controls/lib/speed_limit/common.py)

## 2. Lane centering, MADS and Panda

| Question | Grade | Evidence and remaining work |
|---|---|---|
| Old inversion and Main activation pulse | Answered | December 16 had 41 Off → Ready toggles including 28 that turned MADS off. Twelve brief Main-related pulses. December 20 had zero within 150 ms of 14 availability rises. |
| Directional decoding and rearming | Answered | On December 20, eight of 19 Ready rises occurred with Main held and were filtered. Eleven generated presses, ten enabled steering and one was in Park. All 19 falls generated releases. |
| Perceived double tap | Strong | Four repeated sequences. Main restored Ready while MADS stayed off. Off requested disable, then Ready enabled steering. Times of initial Ready were 456.875, 986.735, 2205.935 and 2213.635 seconds. Explains the perception. Independent physical press count unknown. |
| Main alone, ACC alone and independent steering | Answered | Main alone did not start steering. ACC ran without steering at 697.357–715.957. Steering continued after ACC disengaged at 1783.807. |
| Unified engagement | Strong | ACC started steering with prior Ready at 1670.790. Off with ACC permitted separate later engagement. Invalid, stale, simultaneous, denial, override and brake cases have offline coverage. Other settings and faults lack equivalent road evidence. |
| Host and Panda coordination | Strong | All 11 MADS starts had lateral permission and lateral activation within 10 ms of MADS start. Separate health flag, fresh post-request check, timeout, loss handling and torque-history reset implemented. No mixed-version road validation. |
| Slow enables and replay timing | Answered | Two starts took about 105 ms from camera rise. The earlier 100 ms snapshot missed them. Recorded edge timing resolves both. |
| Safety reset and latch | Offline | Raw state reset and Off rearming implemented. Exact original-versus-patched release replay with heartbeat timing remains incomplete. |
| Independent permission on invalid feedback | Offline | Reproduced on b20624b. With the local opendbc patch, all 84 synthetic cases revoked lateral permission immediately. Re-entry requires a healthy periodic check and a fresh qualifying request. No device validation. |
| Mismatch accumulation and old steering rejects | Partial | Directional Outback checks improved. Generic mismatch accumulation and two older isolated steering rejects near disable remain separate issues. |
| Physical Lane Centering input | Open | Port 14 is the documented shared analog input. No physical measurement. Across three routes no independent pulse matched more than seven of 78 non-Main transitions. A dashboard change alone cannot verify a missed press. |
| SSM3, SSM4 and passive diagnostics | Partial | Database labels for 1130, 41B1 and 41B2 located. Shared SSM4 tables lack proven vehicle-specific mapping. No qualifying diagnostic read on this drive. |
| Camera firmware | Partial | Comparison image distinguishes derived standby, active and mode data. Internal message IDs do not establish an external CAN field. Exact US camera match, physical input path and final display producer remain unknown. |
| Temporary steering warnings | Partial | 62 publications came from four slow-turn EPS warnings. Commands reached zero within 12–23 ms. Lateral control resumed after three. MADS was off by clearance of the fourth. No permanent error bit. Underlying EPS cause unresolved. |

[Lane evidence and search limits](tools/car_porting/subaru_lkas_audit.md) · [Host](openpilot/sunnypilot/mads/mads.py) · [Panda policy](opendbc_repo/opendbc/safety/modes/subaru.h) · [Regression cases](tools/car_porting/test_subaru_lkas_audit.py)

## 3. Brake, hold and motion

| Question | Grade | Evidence and remaining work |
|---|---|---|
| Does Cruise_EPB report manual parking brake? | Answered | It missed the narrated manual cycle with Main off. All 898 positive samples on December 20 had ACC engaged. Unsuitable as a universal applied flag. |
| Parking brake operation | Strong | 0x32B bits 24–26 showed seven 1 → 3 → 2 sequences and five 2 → 4 → 1 sequences. Consistent with released, applying, applied and releasing. Only one independently narrated pair. |
| Applied indication and physical switch | Partial | Bit 35 tracked state 2 within 11 ms. Lamp and switch identities remain unverified. Park selection is not a manual label. The driver clarified that application may have varied. |
| AVH setting | Strong | 0x32B bit 45 followed all three narrated setting changes. A fourth change at 994.015 was unlabeled. |
| AVH operation | Strong | Bit 46 tracked all nine episodes of 0x139 bits 61–63 value 6 within 10.6 ms. Only occurred with bit 45 set. Both December 16 routes provided negative controls. Code 6 is a distinct comparison ECM value. Exact semantic label and bit boundaries on 0x32B need independent confirmation. |
| 12:57 stop | Partial | Setting appeared enabled. Operation candidate cleared 58 ms after entering Park and returned 8 ms after Drive. Brake stayed pressed. Consistent with NewCar2020.pdf p. 564. Manual EPB application unknown. |
| ACC HOLD versus AVH and pedal | Strong | Eight factory HOLD intervals across three drives, including two on this build. No overlapping candidate AVH operation. Both December 20 RES taps in HOLD retained the target. More operating modes remain untested. |
| Press Resume prompt | Answered | Deliberately withheld pending verified parking-brake state. Both HOLD windows had no planner resume request. No positive test of prompt usefulness. parkingBrake and brakeHoldActive remained false even during narrated actions. |
| Pedal speed versus wheel mean | Answered | 111,998 pairs including 8,551 at or above 20 m/s. Mean absolute difference 0.113 m/s, p99 0.412, max 0.569. One missing and two stale matches. Agreement does not establish independent accuracy. |
| Stop classification | Partial | 307 pedal-only zeros and two wheel-only zeros. Exact zero predicates are not interchangeable. No control threshold inferred. |
| Capture quality | Strong | 67 segments. 232,817 bus 1 brake/status frames passed additive checksum. Startup gaps and counter discontinuities remain documented. Audio was aligned using device time. No direct cluster video or independent switch measurement. |

[Field checklist](tools/car_porting/subaru_outback_field_tests.md) · [Brake monitor](tools/car_porting/subaru_brakes.py) · [Signal review](tools/car_porting/subaru_acc.md). Local factory evidence includes G2610BE pp. 39–40 and 60 and NewCar2020.pdf pp. 558, 564–565.

## 4. Factory cruise, firmware and automatic adjustment

| Question | Grade | Evidence and remaining work |
|---|---|---|
| Could openpilot already read the cruise target? | Answered | Yes. Before this work, opendbc bce48b3 Subaru carstate.py lines 104–108 read ES_DashStatus.Cruise_Set_Speed on 0x321 and converted units. interfaces.py lines 298–299 copied the speed into speedCluster when unset. Those two software fields can share a source. |
| What does the second report add? | Strong | The separate 0x241 Cruise_Status target generally converges with the display. On December 16 the dash led by median 30.4 ms on 19 adjustments. Status led by about 60 ms on two sustained presses. Neither ordering proves target ownership. |
| Button input and paired releases | Answered | This branch recognizes the eight-byte 0x146 fingerprint on bus 1. All 28 Main, 22 SET and 26 RES presses had releases on December 20. Same-update preservation has offline coverage. |
| Normal tap arithmetic | Answered | All 19 moving adjustments reached the next five-mph boundary. A 28 → 30 or 44 → 45 change can be a short tap. These are separate from 27 inactive taps and two HOLD resumes. |
| Apparent SET increase | Answered | Re-engagement at about 44.5 mph. EyeSight request at 1263.185 s, status at 1263.215, button at 1263.225 and dash at 1263.385. The analyzer's button-time snapshot misclassifies this. The local offline analyzer now exposes the pre-request state separately. Across 87 presses EyeSight led by 9.2–40.6 ms. This was the only change in engagement classification. |
| Sustained fine adjustment | Partial | Two December 16 holds produced one-mph steps. December 20 had 48 taps, no sustained press, consistent with driver recollection. No new-build fine-adjustment demonstration. |
| HOLD, resume and engagement semantics | Strong | Both December 20 HOLD resumes retained the number. Earlier data include SET from 35 to 20 while stopped. A stable target alone cannot prove no state change. |
| Other modes and interruption | Open | No December 20 SET/RES interval crossed brake-switch change or ACC disengagement. Limited evidence on accelerated SET, conventional cruise, metric display, floor behavior, long holds and fault transitions. |
| Who computes the target? | Partial | Four comparison ECMs show local arithmetic and a separate staged status. The exact US Outback ECM and camera paths, authoritative retained target and dashboard producer remain unverified. |
| Harness and network reach | Strong | Published Subaru B design separates the Advanced Safety pair. PU1 remains shared. Analog switches pass through. No evidence that a cable swap alone provides independent command authority. Exact installed hardware revision not physically checked. |
| Supported stock adjustment interface | Open | No verified external stock SET or RES path. The adapter handles cancel. Current Panda policy rejects SET and RES. ICBM stays unavailable and factory cruise owns speed. Automatic increments and map or vision target control remain blocked. |
| Generic controller weaknesses | Offline | Isolated fixtures exposed missing factory-state checks, same-update intervention loss, stale intent, single-source feedback and unreachable goals. This describes simulated use on Subaru. The branch does not activate that controller here. |
| Five shadow evaluation tasks | Offline | Moving-state freshness, manual-edge and cached-goal handling, separate timestamps and validity, unit and reachability analysis, and risk scoring implemented. All 74 counterfactual proposals on the older routes were suppressed. 43 overlapped disagreeing feedback. |
| Closed-loop and fault experiments | Offline | Replayed 39 older and 48 newer windows. All 42 active sequences reproduced. A five-unit model can oscillate around 32 from 30. Across 1,728 synthetic stress trials, both strategies still delivered pending changes in 94 of 96 deliberately late interventions per strategy. This is a fixture result. |
| Pending RES and driver priority | Partial | Comparison code distinguishes a continuously recognized held input from a fresh edge. Late target delivery cannot prove re-engagement. Real cancellation latency, abort guarantees and driver priority remain unknown. |
| Direct throttle and brake control | Open | Separate porting project. No verified actuation, routing or safety qualification from this work. |

[Historical investigation](outback_icbm_research.md) · [Harness](outback_harness_findings.md) · [Shadow observer](tools/car_porting/subaru_icbm_shadow.md) · [Simulation](outback_icbm_replay/README.md) · [Stress](outback_icbm_replay/STRESS.md) · [Firmware transitions](outback_icbm_replay/FIRMWARE_TRANSITIONS.md)

## 5. Displays, controls and other Subaru review items

| Question | Grade | Evidence and remaining work |
|---|---|---|
| Gray ACC icon | Strong | All 3,300 replayed status samples at 1267–1300 s implied engaged or override, with ACC and lateral activity true. The comma dial is white at nominal 90% opacity. All 330 outgoing Subaru ACC frames matched recent camera payloads apart from checksum and counter. Screen identity and actual pixels unverified. |
| Lane indicator | Answered | Outgoing lane indication tracks lateral activity. At 1820–1880 s the camera reported Ready and outgoing messages showed Active while ACC was off. Cluster pixels unavailable. |
| Collision message priority | Offline | Original conflict reproduced and covered for tested cluster and infotainment alerts. Unknown stock messages and actual display arbitration remain open. |
| Infotainment detection and fidelity | Partial | Camera 0x323 appeared within 140 ms on all routes. No unmodeled bits set in 38,815 frames. All 38,592 submissions matched a Panda return including five rejections. Counter discontinuities at all three handovers, no observed obstacle alert. Cluster behavior unverified. |
| Standalone cancellation | Partial | Conflicting SET/RES bits cleared in code and absent in all 12 recorded sends. Offline replay reproduced both six-send sequences byte for byte. Brake coincided, so factory acceptance remains unknown. |
| Numbered gears | Offline | 1–6 now map to manumatic without expanding eligibility. No numbered gear in this drive. |
| Liftgate and doors | Offline | Outback trunk bit now contributes to doorOpen. All 24,684 December 20 body samples had doors and trunk closed. |
| Older-model Stop-and-Go interruption | Offline | Host cancels interrupted attempts, resets baseline and timers, bounds retries and avoids disabled subscriptions. Independent freshness and actual older-car behavior need testing. This Gen 2 Outback is excluded. |
| Stop-and-Go settings | Offline | Shared eligibility, invalid-platform handling and master switch with manual-brake selector implemented across runtime, device and Sunnylink. Hardware coverage by variant remains incomplete. |
| Stop-and-Go firmware and forwarding | Open | Independent replacement payload and eligibility enforcement, plus duplicate Pre-Global camera traffic, remain unresolved. |
| Pre-Global message integrity | Partial | Invalid checksum acceptance reproduced. Parser and writer integrity need remediation. |
| Pre-Global simulated Main | Partial | Repeated requests and interaction with driver Main were reproduced in earlier fixtures. Actual vehicle effects unresolved. |
| Pre-Global firmware availability | Partial | Debug-only registration identified. Shipping combinations require verification. Distinct from host test discovery. |
| Pre-Global steering rate | Open | Missing rate input. Sign, cadence and filtering remain unvalidated. |
| Pre-Global button control | Open | Older architecture was identified as a separate research candidate. No demonstrated speed-adjustment interface. |
| Torque compensation | Partial | Shared history-dependent jerk multiplier identified by source review. Effect and correction unverified. |
| Fuzzy vehicle identification | Partial | Mixed steering-family firmware matches reproduced synthetically. Hardening and fleet regression remain open. |
| Wheelbase values | Partial | The direct metric 2022 specification is 2.745 m, replacing the earlier 2.746 m estimate from rounded inches. Recorded wheelbase was 2.670 m. Local 2020–22 Outback and Legacy parameters now use 2.745 and 2.750 m respectively. Model sensitivity evaluated offline. Estimator and closed-loop effects remain unverified. |
| Distance encoding | Open | Far_Distance documentation omits a bin. Raw endpoints and lead-absent behavior need confirmation. |
| EyeSight initialization and teardown | Partial | The local interface raises on reported communication-control failure during setup or teardown. The helper returns success after issuing the request without checking the final response. Stock Outback skips this path. |
| Compatibility documentation | Open | Hybrid and angle-steering exclusions and missing Forester Hybrid route coverage remain outstanding. |
| Regression infrastructure | Offline | Pinned host release-build helper and cross-mode discovery improved. CI step added with private recordings excluded. No fresh full CI or device build verified in this audit. |

[Original issues](subaru_review.md) · [Earlier backlog](future_fixes.md) · [Prior findings](findings.md) · [Outback tests](opendbc_repo/opendbc/car/subaru/tests) · [Indicator](openpilot/selfdrive/ui/mici/onroad/long_indicator.py) · [Prompt regression](openpilot/selfdrive/car/tests/test_subaru_events.py)

## Verification and priorities

Local reruns passed 35 Subaru port tests, 451 Subaru safety tests with 43 skips, and 115 monitoring, replay and event tests. The last group used the December 16 recordings and lightweight substitutes for native messaging, hardware, Params, timing and other import dependencies. The real event and MADS policy modules ran. Startup CAN warnings appeared during replay. These runs exclude a full native application build, the full map/UI suite and device fault testing.

The private December 20 evidence is in ~/subaru/rlogs/00000000--0103d63a49/followup/Findings.md. The earlier untracked notes and external recordings are local references. No raw recordings are included here.

1. Review the local permission-loss patch on a bench and resolve cancellation counter timing separately. Preserve Main filtering and factory speed ownership.
2. Validate offline map coverage and factory display limits separately. A useful recording would include independent timestamps for posted limits with the cruise target fixed or unset.
3. Confirm EPB and AVH candidates against independent indications before exposing them to vehicle state or a resume prompt. Keep the uncertain Park stop unlabeled.
4. Retain the double-tap finding as a state mismatch until independent switch observations can distinguish automatic restoration from physical intent.

## Extended findings from the three recordings

### Native navigation and cruise are separate questions

The driver has factory navigation and has never observed its posted limit adjusting cruise. There is no synchronized record of the displayed road limit. Cruise targets were used to check the search method, never as road-limit labels.

[Subaru bulletin 15-259-20R](https://static.nhtsa.gov/odi/tsbs/2022/MC-10207175-0001.pdf#page=1) identifies Denso Gen 4 CP1 on 2020–22 Outbacks. The [Gen 4 troubleshooting guide](https://www.scribd.com/document/897729703/gen-4-tsg), pp. 44 and 110–113, describes cockpit rendering and a video link to the meter. The local 2022 CAN wiring PDF, pp. 2, 4 and 7–9, places the cockpit controller on E/C CAN and the meter on Body CAN. The camera sees Advanced Safety and PU1. A speed-limit symbol can therefore appear without a separate numerical value reaching the camera connector. Gateway forwarding or duplication elsewhere remains possible.

- A passive screen used 70 recurrent streams per route after startup. It compared slowly changing 4–16 bit slices in both byte orders with several speed encodings. The direct mph hits on December 20 and the second December 16 drive overlapped the existing cruise targets. The first December 16 drive yielded no direct mph match. Scaled slices gave many ambiguous matches.
- A separate December 20 screen covered 4,460,219 frames. Two sparse streams were diagnostic traffic. Splitting regular messages into 16 phases produced 118,720 byte-window checks. Direct mph matches were still limited to 0x321 and 0x241. A simple phase search cannot rule out a different selector or encoding.
- Local GPS comparison found only 14 same-direction matched pairs between drives. A search of 108,780 candidate fields produced no convincing independent posted-limit match. No coordinates are included here.
- The strongest next evidence would be independently timed factory limit changes with unchanged or unset cruise, including a period with the display blank. Factory display observations and sunnypilot offline-map validation answer different questions.

### Steering, brakes and cancellation

The December 20 lane pulse scan recovered 28 of 28 Main presses. Six leading apparent lane matches were bits of a checksum verified on 22,396 frames. The remaining candidates matched at most one of 21 camera Off boundaries outside Main. All three routes together recovered 63 of 63 Main presses. A physical lane measurement is still missing.

The parking-brake and AVH investigation remains limited by independent labels. Additional decoding of the same recordings cannot turn a Park transition into a confirmed manual application. Keep these candidates out of engagement checks until separately verified.

On unmodified b20624b, the host safety fixture covered seven checked inputs, two unified settings, three phases and two fault durations. In the 42 persistent cases independent permission persisted for 100, 500 or 900 ms until the next scheduled check. In 42 isolated cases the replacement valid sample arrived before the check and independent permission stayed set. This is a permission-state result from a synthetic clock. It does not demonstrate applied torque or a road incident.

Across 67 segments, 16 falling edges of bus 1 CruiseControl.Cruise_Activated included two with host CANCEL traffic. Both had six sendcan messages and six matching Panda echoes. All times below are logged milliseconds relative to the first host send. Both 0x240 and 0x241 reported ACC off in the same batch. The sixth send followed that batch by about 2.8 ms in both cases. Message timestamps cannot establish when each process consumed the update.

| Route and first send (s) | Brake onset | Factory 0x221 bit 34 rise | ACC off | Host counters | Sends before ACC off, recorded → filtered |
|---|---:|---:|---:|---|---:|
| Dec 16 14a0789a18 at 594.466 | −13.5 | +16.5 | +46.7 | 5, 5, 6, 6, 6, 6 | 5 → 2 |
| Dec 20 0103d63a49 at 895.877 | −12.3 | −2.4 | +47.9 | 1, 1, 1, 1, 1, 2 | 5 → 1 |

The DBC labels bit 34 Cruise_Soft_Disable. It rose within 71 ms of all 14 other ACC disengagements too. It cannot identify host acknowledgement. On December 20 it rose before the first host send. Neither sequence isolates the effect of CANCEL from braking.

[Offline replay](tools/car_porting/test_subaru_cancel.py) feeds recorded factory bytes to the Outback parser and controller at the observed send opportunities. The controller uses the latest factory counter plus one modulo 16 on each request. Keeping only the first send per consecutive counter would retain two sends per event. Each retained value also appears in the next factory frame. Filtering therefore leaves shared counter values on the bus and removes every pre-disengagement retry on December 20 if the first send is lost, assuming fixed timestamps. This comparison cannot predict how the car would respond.

Keep retry timing unchanged. On an isolated bench, compare a no-command baseline with a host-only cancel while brake and physical buttons remain inactive. Capture receiver state independently of Panda echoes, including with the first frame dropped, a delayed factory update, counter wrap and release followed by a fresh request. Verify that retries cease on release.

Separately, six steering requests were rejected around lateral disengagements. They were submitted 3.3–3.8 ms before logged lateral activity fell and rejection echoes arrived 2.6–4.3 ms after it fell. These are consistent with requests in transit. The timing does not establish the precise rejection condition.

### Vehicle geometry

The 2022 technical manual newcarinfo2022.pdf, PDF p. 5, gives 2,745 mm. The earlier platform manual NewCar2020.pdf pp. 5–6 gives 2,750 mm for the sedan. NewCar2020.pdf p. 6 also confirms the Outback value. The local change separates both 2020–22 platforms and preserves 2.670 m for the unverified 2023 configuration. The steering ratios are unchanged. Holding logged steering, roll and learned parameters fixed across 77,917 valid active samples, changing Outback geometry alone changed calculated lateral acceleration by 0.0184 m/s² at the 95th percentile and 0.0727 m/s² at peak. This measures model sensitivity. It cannot predict tracking improvement or a refitted estimator.

### Local Outback permission patch

This follow-up is opendbc e22cfae based on b20624b. The updated pin is 605f2fa. The car is unchanged. The change applies to directional Outback MADS only. Rejected checked inputs revoke independent lateral permission in the receive hook. A failed periodic check also clears queued steering and brake-pause restarts. Recovery waits for the next healthy 1 Hz check, so even a brief fault may inhibit engagement for about a second. A healthy check alone does not grant steering. Existing checksum, counter and message timeout criteria are unchanged.

- The [six new tests](opendbc_repo/opendbc/safety/tests/test_subaru.py) cover the seven checked inputs, repeated-counter rejection, blocked steering requests, brake pause, stale engagement history, periodic lag and recovery. The 84-case receive fixture now clears permission on rejection and retains no grant through the next check.
- The full host safety run passed 10,713 tests with 1,099 skips, including host development and release build checks. All 35 Subaru vehicle tests passed.
- A separate receive-only replay compared the two safety libraries with unified engagement enabled and identical one-second tick scheduling. The seven checked input streams supplied 739,725 frames on December 20 and 261,270 and 278,934 on December 16. None failed input checks. Lateral permission agreed after every one of the 1,279,929 frames. This comparison omits real heartbeat scheduling, host requests, outgoing command behavior and device timing. The synthetic fixtures supply the fault evidence.

### Offline follow-up on the local changes

- In 100,266 valid enabled selfdriveState publications across 16 enabled intervals, the latest valid Panda status was always within 250 ms. In each interval the total count of controlsAllowed disagreements equaled the longest consecutive run, ranging from one to nine publications. No interval showed separated runs accumulating. This timestamp join approximates what selfdrived saw. It does not recover subscription delivery times or establish that the shared counter should be reset on agreement. The shared counter still resets on disable and uses a threshold of 200, despite the two-sample comment. Independent lateral permission is a separate signal.
- The 39 Subaru port tests passed. Yaw-rate inversion and steady-state model agreement also passed for Outback, Legacy and 2023 Outback with their local parameters. These are internal consistency checks. Learned parameters and closed-loop behavior still require validation.
- The 47 standalone monitoring tests, 43 native shadow and LKAS tests, two event tests and 29 replay tests passed. Temporary native Params and msgq bindings allowed both December captures to run without import substitutes. Startup CAN warnings appeared in the recorded tests. See the [December 20 replay](outback_icbm_replay/README.md#december-20-follow-up) for the recorded and synthetic outcomes. The full application build and device timing remain unverified.

### Publication follow-up

The compact HUD now shows valid current limits and marks upcoming ones AHEAD. Warning color applies only to current limits above the configured threshold in warning-capable modes. Resolver validity, fresh services, current session and alert visibility gate the display. Three UI logic tests passed and isolated native raylib rendering covered current, warning, upcoming and metric signs. The full device layout and a real mapped drive remain untested. All 75 native map and speed-limit tests passed. The December 20 shadow replay had 223,602 no-change decisions and 84 unknown samples. No adjustments proposed or transmitted.

A second host simulation placed inferred heartbeats at health reports and varied tick placement across the uptime boundary. Both libraries agreed with all 22,354 December 20 permission reports. Six nonzero steering rejections were reproduced after revocation. Two older rejections could be reproduced by moving the simulated send after revocation in the echo batch. Actual Panda transmit order is unknown. Seven older lateral reports differed on the first December 16 recording. The replay cannot substitute for a bench test.

Bus 1 CAN errors increased to 34,937 during two early ELM327 multiplexing windows on December 20. Two TX losses and an interruptRateCan2 fault appeared. The first December 16 drive showed a similar pattern. No further errors accumulated in Subaru mode on the three routes. Investigate the startup routing separately before attributing cause. No changes to diagnostic routing or the interrupt threshold.
