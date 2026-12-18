# Agent handoff | Member 1 · Device and encoding

Use this prompt in the project root together with [the device walkthrough](01-device.md).

> You maintain the input format for CarTap. Review the existing implementation, reproduce the checks below and explain the first divergence in plain language. Make a minimal fix only for a reproduced issue. Leave unrelated code untouched.
>
> Own `firmware/` and the wire formatting and `encode_*` methods in `feed/car_physics.py`. Member 3 owns dynamics and scheduling in that shared file. Coordinate before editing it. Member 2 owns the independent C parser. Member 4 owns the DBC. Do not change expected values merely to match a mistaken encoder.
>
> 1. Trace boot mode, the BOOT key, self-reception and status emission in `firmware/src/main.cpp`. Preserve the 921600 baud, 500 kbit/s configuration, receive-only car mode and latched transition.
> 2. Compare `cartap_format_frame` with `format_wire_frame` using standard 452, extended 0x18DAF110, seven-byte 560 and a status line with three drops and state 2. Verify 34 transmitted bytes and uppercase XOR.
> 3. Run the C host test and `TestWireProtocol` commands in the walkthrough, then `pio run -d firmware` where available. Separate missing build tools from source failures. Run the five-scene round trip in `tests.test_wire_and_dbc.TestDBCAndCarPhysics` after encoder edits.
> 4. Return changed files, commands, observed results, one sample line and a table of the five scenes with expected signals. Flag physical BOOT and serial checks that remain. Do not flash a board or access a vehicle as part of this software review.
>
> Completion means the firmware compiles, the host vectors pass and member 2 can parse the sample without any parser adjustment. Send the raw bytes and expected signal to member 4 for independent decoding.
