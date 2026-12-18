# CarTap | Verification record · 18 December 2026

[Team guide](README.md) · [VM suite](../../scripts/vm_verify.sh)

## Simplification pass · 18 December, afternoon

Parts that were hard to explain and not needed for the project were removed. The original `CarTap-Team.zip` is unchanged and still holds them.

| Removed | Replaced by |
|---|---|
| `extras/oled/` (parked OLED patch and a full second copy of the project) | Nothing. The OLED stays out of scope. |
| Hand-written WebSocket protocol in `server.py` and `app.js` (handshake, frame encoding, masking) | The page asks `GET /api/state` ten times a second. Simulation commands go to `POST /api/control`. Live mode refuses them with 403. |
| Optional `python-can` and `cantools` code paths | One path each: a plain Linux CAN socket and the small built-in DBC decoder. |
| Gearbox ratios, torque converter slip, Ackermann geometry and drag formula in `car_physics.py` | A speed table for the automatic gear, RPM from speed and gear, outer wheels 5 % faster in a turn. The CAN encoders are unchanged. |
| Windows COM-port driver (ctypes), optional pyserial and Windows key reader in `feed.py` | Linux only, which is where the driver runs. Raw serial mode is set with `tty.setraw`. |
| Black-box size parameter, its allocation and the two-step copy in `cartap_bb_show` | A fixed array of 256 frames printed oldest-first under one lock. |
| Separate state copy and bus-off carrier handling in `cartap.c` | `ct->can.state` is the only CAN state, set to active when can0 goes up. The carrier is controlled only by the watchdog. Repeated delivery code is now `cartap_deliver` and `cartap_line_alive`. |
| `tests/test_challenger_probes.py` (fuzzing, concurrency probes) | The C parser cross-check in `test_wire_and_dbc.py` and new HTTP tests in `test_dashboard_server.py`. |

**Re-checked after the pass:** C parser and firmware host tests passed. 20 Python tests passed on Linux. `cartap.ko` compiled against the Linux 7.0 source tree with `W=1` and no warnings. **Not yet re-run:** `sudo bash scripts/vm_verify.sh` on the Ubuntu 26.04 VM. Run it before the next rehearsal and expect `PASS=11 FAIL=0`.

## Earlier run (before the simplification pass)

The source in this run was the software serial feed. The Linux kernel module and SocketCAN interface were real. Frame totals are samples, not performance targets.

## What changed

- The driver checks whether Linux accepted listen-only configuration and frees the device on failure. The unused terminal pointer was removed.
- Scene setup and keyboard handling share common logic. The server shares decoding across simulated updates and uses one set of wheel and door names. Browser controls share slider and key handling. Releasing a steering arrow now returns it to center.
- The VM script uses named virtual serial endpoints, one disconnect routine and a loop for the five rejection counters. It stops if an existing can0 is present, times out stalled captures and preserves diagnostic output after closing the serial handle.
- The presentation uses the decoder's RPM scale and labels the optional display. The current receive parser accepts F, E and S.

## Results

| Environment and test | Observed evidence |
|---|---|
| Windows GCC, C11 with warnings treated as errors | Parser and firmware host tests passed. |
| Windows PlatformIO, clean esp32dev build | Firmware image built. 23,408 bytes RAM and 307,657 bytes flash reported. No upload. |
| Python discovery on Windows and Ubuntu | 21 tests passed on each, including C/Python parser agreement, bit packing, five scenes, HTTP, WebSocket and malformed commands. The Ubuntu result is also part of VM check 11. |
| Before/after comparison by the refactoring agent | Matched state and telemetry for 1,000 commands, 3,000 steps and 33,147 frames. All 36 sampled browser control messages matched. |
| Ubuntu 26.04, Linux 7.0.0-44-generic | 11 checks passed, zero failed. Module compiled and loaded. Compiler and pahole version notices remained. The ignored listen-only return warning was gone. |
| Read-only and reception | SocketCAN denied the write. TX packets stayed unchanged. One acceleration run counted 408 accepted frames. |
| Faults and disconnect | Five rejection classes rose by two each. State became ERROR-PASSIVE, reported drops rose by three, the watchdog tripped and recovered, and 256 history entries survived simulated unplug. |
| Dashboard in live mode and candump | Both received virtual serial traffic via the driver. A WebSocket sample reported simulation disabled, 375 frames, 13.2 km/h and 2,681.2 RPM. |
| Capture and replay | Recorded 683 synthetic messages with black-box permissions 0400 and observed replay on a temporary virtual CAN interface. |
| Service configuration | systemd-analyze verified the service. Ubuntu found ldattach at /usr/bin/ldattach. No permanent startup rules installed during this run. |

## Repeat and report

Run the [three-terminal rehearsal](README.md#rehearsal-on-ubuntu-2604) with the board disconnected. Keep the kernel version, suite exit code, first failure if any and one raw frame with its decoded value. Each walkthrough gives a smaller check for its component.

**Still open for the lab team** — physical ESP32 flashing, the actual transceiver and BOOT button, automatic CP2102 USB startup, physical unplug and replug, and a timed presentation with all four people. No vehicle was connected. The virtual test does not establish electrical behavior or real vehicle compatibility.
