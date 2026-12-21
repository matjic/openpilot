# Future fixes for Subaru in sunnypilot

Review baseline `release-mici` at `802cfde316258e978fd5de3c954e7b82574a2bf2` (`v2026.002.004`). The local `fix/subaru-lkas-button` worktree contains the uncommitted Panda latch patch and its regression test. The review used source inspection and offline tests. Vehicle and ECU behavior remain unverified.

## Safety and Stop-and-Go

1. **Revoke independent MADS permission when safety-critical feedback fails integrity checks.** The release clears standard cruise permission after an invalid receive check, while lateral authorization can persist. The periodic check revokes lateral permission for late messages, and steering still honors independent MADS permission. The local `master` improves the periodic integrity check. Add an offline safety test for immediate inhibition and valid recovery on the release path. [Receive checks](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/safety.h#L98) · [Steering authorization](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/lateral.h#L99)
2. **Cancel an interrupted electronic parking brake Stop-and-Go resume sequence.** The early return on lead loss or cruise disengagement preserves the pending resume count. Standstill gates the start of a sequence but leaves an existing sequence eligible to continue. An offline controller fixture reproduced a resume request at speed after reacquiring the lead without a fresh trigger. This affects eligible Pre-Global and Global Gen 1 cars with the feature enabled. Add tests for losing the lead, disabling cruise, and leaving standstill during a pending sequence. [Resume logic](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/sunnypilot/car/subaru/stop_and_go.py#L61)
3. **Enforce Stop-and-Go constraints in Panda.** The optional Pre-Global and Global Gen 1 modes allow camera-bound Stop-and-Go messages with no firmware check on command contents or resume conditions. Add independent validation that allows normal stock pass-through and limits resume changes to the intended vehicle state. [Firmware checks](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/modes/subaru_common.h#L19)
4. **Resolve duplicate Stop-and-Go forwarding on Pre-Global.** The compiled host safety test showed stock messages still forward to the camera while the controller generates replacements. Verify a single intended source in the enabled case and stock forwarding in the disabled case. The effect on the camera ECU remains open. [Forwarding configuration](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/modes/subaru_preglobal.h#L25)

## LKAS and MADS

1. **Align the host and Panda definitions of an LKAS press.** The local latch patch clears Panda’s cached pressed state when the EyeSight LKAS status goes to off. The existing regression uses `off → active`, which Panda accepts and the host does not recognize as an LKAS press. The offline comparison also showed that both recognize `off → ready`. Build shared cases from the actual Outback route, with coverage for off, ready, active, and unclassified states. [Host decoder](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/sunnypilot/car/subaru/mads.py#L30) · [Panda decoder](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/modes/subaru.h#L110)
2. **Clear the raw button state during Panda safety reconfiguration.** The reset clears the edge tracker while preserving its cached input. In the patched Gen 2 host build, a wheel-speed update restored lateral permission before a fresh LKAS event arrived. Add a regression that exercises the production reset sequence. The existing test initialization clears the stale input on its own. [MADS reset](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/sunnypilot/mads.h#L43) · [Test initialization](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/tests/libsafety/safety.c#L318)
3. **Correct host mismatch tracking and verify what Panda reports.** An offline test showed that the host kept a count of 199 across 100 matching loop updates, then reached the 200-update threshold on the next mismatch. The counter measures host loop iterations and can count the same Panda report multiple times. Panda’s health payload combines standard and independent lateral permissions, which can obscure a mismatch while standard controls are active. Test transient recovery, sustained disagreement, and cruise disengagement separately. [Host mismatch logic](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/sunnypilot/mads/mads.py#L108) · [Panda health report](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/panda/board/main_comms.h#L47) · [Related Subaru report](https://github.com/sunnypilot/sunnypilot/issues/2170)
4. **Make the Global LKAS indicator reflect lateral control.** The controller sends the dashboard state based on overall engagement while the steering request follows lateral engagement. Offline Outback controller tests encoded green LKAS with steering off and the inverse for lateral-only engagement. Verify the encoded indication for both cases and confirm what the cluster displays. [Controller](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/car/subaru/carcontroller.py#L104) · [Dashboard encoding](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/car/subaru/subarucan.py#L122)

## Test infrastructure

The `release-mici` build tests pass `release=` to a helper that accepts no arguments and always enables `ALLOW_DEBUG`. The cross-mode test also treats the build test class as a vehicle test and expects `TX_MSGS`, causing six errors on the unmodified release. The Subaru suites had 340 passes and 53 skips after excluding those six errors. Restore a production-mode host build and make cross-mode discovery select vehicle test classes. [Build test](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/tests/test_release_build.py#L6) · [Cross-mode discovery](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/tests/common.py#L886)

## Offline reproduction and Outback backtest

1. Run the five-press regression with the original and patched headers. The first command group keeps the new test in a temporary copy and restores just `subaru.h` from the release commit. It should fail on presses 2–5 in the Gen 2 stock-longitudinal fixture. The second group runs the patched test across all four Subaru Global configurations. All four should pass. This isolates the Panda latch regression.

   ```bash
   cd ~/repos/github.com/sunnypilot/sunnypilot-subaru-lkas
   baseline_dir=$(mktemp -d /private/tmp/sunnypilot-lkas-repro.XXXXXX)
   ditto opendbc_repo "$baseline_dir/opendbc_repo" &&
     git show 802cfde31:opendbc_repo/opendbc/safety/modes/subaru.h \
       > "$baseline_dir/opendbc_repo/opendbc/safety/modes/subaru.h" &&
     (
       cd "$baseline_dir/opendbc_repo" &&
       /private/tmp/sunnypilot-subaru-venv/bin/python -m unittest \
         opendbc.safety.tests.test_subaru.TestSubaruGen2TorqueStockLongitudinalSafety.test_lkas_button_can_reengage_after_heartbeat_disengagement
     )

   cd opendbc_repo
   /private/tmp/sunnypilot-subaru-venv/bin/python -m unittest \
     opendbc.safety.tests.test_subaru \
     -k test_lkas_button_can_reengage_after_heartbeat_disengagement
   ```

2. Use an existing drive containing the fault. Collect the Outback model year, installed sunnypilot version or commit, the comma Connect route or full `rlog.zst` files, the approximate fault timestamp, and the exact warning text. Include the lead-up from before the first press and the period after the fault. Use full logs with CAN data and preserve the original car and safety configuration from the recording.
3. Build a timeline in monotonic time from the EyeSight LKAS state, the host’s decoded button events, standard cruise engagement, host MADS state, Panda lateral permission and blocked-transmit counter, and the first steering fault. Check the baseline against that ordering before evaluating the patch. This establishes whether the recording exhibits the latch failure or a different mechanism.
4. Replay the same sequence through the original and patched safety logic with identical configuration and initial state. The stock safety replay handles `can` and `sendcan` only. Extend an offline harness to drive MADS heartbeat inputs and checks in time order. `pandad` derives the heartbeat from a valid, live `selfdriveStateSP` with MADS enabled. If the actual device heartbeat timing is unavailable, record how it was inferred and test nearby timing offsets. [Safety replay](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/opendbc_repo/opendbc/safety/tests/safety_replay/replay_drive.py#L63) · [Host heartbeat](https://github.com/sunnypilot/sunnypilot/blob/802cfde31/selfdrive/pandad/pandad.cc#L43)
5. Compare recognized presses, authorization transitions, and steering messages that Panda would block. A useful backtest reproduces the original disagreement and shows that the patch fixes it while keeping expected disengagements. A recorded steering or EyeSight fault remains part of the original input stream. A bench or controlled vehicle test is needed to verify the ECU response to patched firmware.
