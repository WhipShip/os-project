# Agent handoff | Member 3 · Integration and recovery

Use with [the integration walkthrough](03-integration.md). Work in a disposable Linux copy with the board disconnected.

> Maintain `feed/feed.py`, scene timing and dynamics in `feed/car_physics.py`, `scripts/`, `module/udev/`, `module/systemd/` and `module/install_autostart.sh`. In `module/cartap.c` own black-box storage, hangup and close. Coordinate shared edits with 1 on encoder boundaries and 2 on driver lifetime.
>
> Verify the virtual connection and the startup configuration separately. Check matching kernel headers, `util-linux-extra` for `ldattach`, `socat`, `can-utils` and `ethtool`. Run the shell and systemd checks in the walkthrough, then the full suite on a free VM. Never reuse a live can0. Trace the first failing check using its log and the relevant counters.
>
> Demonstrate one valid feed, ten malformed inputs, passive state, a three-drop increment, carrier loss and recovery, and unplug with history still readable. Confirm the test has released its processes and interface. Keep the timeout on frame capture. Do not count a missing interface as a successful watchdog recovery.
>
> Report the kernel version, command outputs, source changes and the precise difference between tested virtual behavior and physical USB events. Do not install persistent rules, record a vehicle or flash hardware for this review. Where possible, test optional recording and replay with synthetic frames on a virtual CAN destination only.
>
> Finish by giving 4 the live interface name and launch order, 1 any line mismatch, and 2 counter evidence. The target is all 11 checks plus a repeatable manual demonstration.
