# CarTap | Four-person lab guide

The demo answers one question. **Can an ordinary Linux program read the ESP32 as a standard CAN device?** Show the same traffic in `candump` and the dashboard at once. Then stop one reader. The other keeps receiving because Linux owns the device.

## Pick your role

Each member owns 10 estimated work points and 2½ minutes of the ten-minute demo. Points estimate effort and debugging risk. They are a planning tool, not measured hours. Put names beside the four numbers before rehearsal. Give each person the whole project so all four can run integration tests. Each agent file is a prompt to use with a coding assistant in that project.

| Member | Work allocation | Read first | Visual guide | Video | Give to your agent |
|---|---|---|---|---|---|
| 1 · Device and frame encoding | Firmware and mode logic 4 · matching C/Python encoders 3 · desk checks and test vectors 3 | [Walkthrough](01-device.md) | [Guide](../../../member-1-device/guide.html) | [Video](../../../member-1-device/video.mp4) | [Handoff](01-agent.md) |
| 2 · Linux driver | Parser and network interface 4 · status and timer 3 · rejection counters and tests 3 | [Walkthrough](02-driver.md) | [Guide](../../../member-2-driver/guide.html) | [Video](../../../member-2-driver/video.mp4) | [Handoff](02-agent.md) |
| 3 · Integration and recovery | Virtual serial and fault tests 4 · startup 2 · disconnect and black box 4 | [Walkthrough](03-integration.md) | [Guide](../../../member-3-integration/guide.html) | [Video](../../../member-3-integration/video.mp4) | [Handoff](03-agent.md) |
| 4 · Dashboard and presentation | Decoding 3 · live server and UI 4 · slides and rehearsal 3 | [Walkthrough](04-dashboard.md) | [Guide](../../../member-4-dashboard/guide.html) | [Video](../../../member-4-dashboard/video.mp4) | [Handoff](04-agent.md) |

**Start here:** watch the [whole-project overview](../../../CarTap_overview_explained.mp4) (about 2 minutes) before your own part.

**Guides and videos.** Each visual guide (open in a browser) shows where your part sits, how it works step by step and what you hand to the others. Each video walks through the same part in about two minutes, with real code and output.

**What is already built?** The code and a working virtual demo exist. Your assignment is to understand, test and present your part, then fix reproducible faults. [Verification notes](verification.md) distinguish tested paths from remaining desk work.

## Follow one message together

```text
1  ESP32 or Python encoder  ── 34 bytes of text ──┐
3  USB serial or virtual serial pair ─────────────┘
                         │
2  Linux driver → checks line → creates a CAN frame → can0
                         │                            ├─ candump → raw bytes
3  /proc/cartap/blackbox ← recent accepted frames      └─ 4 dashboard → RPM
```

Use `$F,000001C4,8,07D0120000000000,54` followed by one LF as a shared example. Member 1 explains the bytes and checksum. Member 3 explains how the bytes reach Linux. Member 2 explains why valid data appears as ID `1C4` with eight bytes. Member 4 decodes the first two bytes as 1,562.5 RPM. A status line starts with `$S` and updates device health instead of the RPM gauge.

Two files cross ownership boundaries. In `feed/car_physics.py`, 1 owns encoding, 3 owns scene timing and dynamics. In `module/cartap.c`, 3 owns the black box, hangup and close, 2 owns the remaining driver and coordinates edits to initialization and cleanup. Agree on one editor per shared file at a time. Any protocol change needs a sample line, parser result and decoded output reviewed together.

## Rehearsal on Ubuntu 26.04

Open three terminals in the same writable Linux copy of the project, in the directory containing `module/`. Use a path without spaces for the kernel build. The Windows shared folder is for transfer. Copy sources to a Linux folder first. Use a fresh copy for each full test so an old kernel binary cannot mask a build failure.

**Preflight, before the ten-minute clock.** Leave the ESP32 disconnected for this version. Member 3 runs the suite with no existing `can0`. It builds and unloads the driver. The script uses sudo, so use a dedicated test copy for any root-owned build products.

```bash
uname -r
sudo apt install build-essential linux-headers-$(uname -r) can-utils ethtool socat util-linux-extra python3
sudo bash scripts/vm_verify.sh
```

Expect `PASS=11 FAIL=0` and exit status zero. If it fails, fix the first failure before rehearsing. Skip the package command when already installed. The test script unloads a previously loaded idle CarTap module, so run it separately from the live demo.

**Terminal A · member 3** loads the freshly built module and starts a virtual serial pair. Leave the feed running. Member 1 can use keys 5–9 here to change scenes.

```bash
sudo modprobe -a can can_raw can_dev
sudo insmod module/cartap.ko
sudo python3 feed/feed.py --auto-attach --interactive
```

**Terminal B · member 2** checks the interface and samples traffic. Use `candump can0` without a limit for the two-reader demonstration. Stop that reader with Ctrl+C.

```bash
ip -details -statistics link show can0
candump -n 12 -T 3000 can0
ethtool -S can0
```

**Terminal C · member 4** starts the live reader. Open [the dashboard](http://127.0.0.1:8080/) inside Ubuntu. Keep A running. The `--sim` option would bypass the kernel.

```bash
python3 dashboard/server.py --iface can0
```

## Ten minutes at the desk

| Clock | Speaker | Action and handoff |
|---|---|---|
| 0:00–2:30 | 1 | Explain the physical source and the simulated replacement. Press 6 in A. Trace the example line and ask 2 how Linux checks it. |
| 2:30–5:00 | 2 | Show B and C reading together. Stop B's reader. Show listen-only and rejection evidence. Ask 4 how the bytes become a reading. |
| 5:00–7:30 | 4 | Show RPM, braking and door changes with 6, 7 and 9 in A. Compare one raw ID with its row. Ask 3 what happens when the source goes quiet. |
| 7:30–10:00 | 3 | Show watchdog and recovery, then stop A. Show the missing interface and surviving black box. State what still needs physical hardware. |

**Finish in order.** Stop C with Ctrl+C and quit A with Esc if still running. In B, `ip link show can0` should report no device. Run `tail -5 /proc/cartap/blackbox` before `sudo rmmod cartap`. Removing the module clears the history. Repeat the rehearsal with a second person driving the keyboard.

**Fallbacks.** If function keys are intercepted, use the automated suite's recorded checks. If the board fails, use the virtual feed above and say so. If the driver cannot be loaded, `python3 dashboard/server.py --sim` demonstrates the UI only. Never present that mode as kernel evidence. Keep the graded demo on a desk, disconnected from a vehicle.
