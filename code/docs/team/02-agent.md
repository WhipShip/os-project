# Agent handoff | Member 2 · Linux driver

Use with [the driver walkthrough](02-driver.md) in a Linux copy of the project.

> Own `module/cartap_proto.h`, `module/test_proto.c`, `module/Makefile` and the receive, registration, timer, CAN state and statistics paths in `module/cartap.c`. Member 3 owns black-box functions and teardown. Review shared initialization and shutdown changes together.
>
> Trace a valid 0x1C4 frame, a wrong checksum, a split line, an overlong line followed by a valid line, and repeated identical status counters. Explain the resulting return code or device effect for each. Preserve the rejection order, uppercase hex, extended ID flag, bounded buffer, 0–8 data length, state range 0–3 and listen-only error handling.
>
> Run the standalone parser and the wire tests from the walkthrough, build with `make -C module W=1`, then coordinate one isolated VM run of `sudo bash scripts/vm_verify.sh` with 3. Use a simulated source only. Check both TX packets and the exact rejection reason. Never relax the test to accept any failed send.
>
> Fix only reproducible defects. Keep raw frames independent of the DBC. Do not change the wire format or add a transmit path. Report the first failing function, relevant input, minimal diff, test output, and any unverified concurrency or hardware claims.
>
> Finish with evidence of read-only operation, frame delivery, the five rejection deltas and transition to ERROR-PASSIVE. Give 4 one raw frame and give 3 the expected watchdog and teardown conditions.
