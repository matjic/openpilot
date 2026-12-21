# Outback cruise adjustment handoff

- Branch `obnew`, 2022 Subaru Outback (Global Gen 2), opendbc `605f2fad`, Panda `cfe67455`.
- Goal is a single manually triggered factory cruise set-speed adjustment with ICBM off and EyeSight controlling acceleration and braking.
- Current Subaru controller has no stock SET/RES sender. The host safety tests passed 32 Outback cases across both steering configurations. Standalone cancel was accepted and SET/RES was rejected. EyeSight acceptance remains unknown. No vehicle transmissions were performed.
- The touchscreen swipe feature only displays and logs a predicted target. Use it to check gesture recognition and compare a preview with a physical stock button tap.
- Prior traces show moving taps going to the next 5 mph boundary. RES in HOLD can resume without changing the set speed. Compare the cluster and both factory target reports (`0x241`, `0x321`) using `python -m tools.car_porting.subaru_acc --rlog <route>`.
- For an active test, first identify a supported adjustment path with the factory and Panda protections in place. Success is one intended change in the factory target with no unexpected engagement. The repo has no documented isolated bench result for this question.

See [field test workflow](tools/car_porting/subaru_outback_field_tests.md), [investigation](OBNEW_INVESTIGATION.md#4-factory-cruise-firmware-and-automatic-adjustment), and [swipe tests](openpilot/sunnypilot/selfdrive/car/test_outback_swipe.py).
