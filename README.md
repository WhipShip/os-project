# CarTap · OS course kernel module project

CarTap reads a car's CAN bus through an ESP32 on an OBD-II shield. Our Linux kernel module (`cartap.ko`) turns the ESP32's serial lines into a standard CAN interface, `can0`, so any program (candump, our dashboard) can read the car. Demo: Wednesday 23 December 2026.

## Start here

Watch **[CarTap_overview_explained.mp4](CarTap_overview_explained.mp4)** (about 2 minutes). It follows one message from the car to the dashboard and shows who owns each step.

## Run it with the ESP32

[run-with-esp32.md](run-with-esp32.md) has the steps to load the driver, attach it to the board and open the dashboard.

## Before and after the driver

[before-after-demo.md](before-after-demo.md) is the step-by-step demo of what the kernel module adds, with real output recorded on the flashed ESP32.

## Pick your part

| Folder | Part | What you do |
|---|---|---|
| [member-1-device](member-1-device) | Device and frame encoding | ESP32 firmware: car messages become one 34-character text line. Check the encoding, flash the board. |
| [member-2-driver](member-2-driver) | Linux driver | The kernel module: checks every line, creates can0, watchdog, CAN states, counters. The main OS part. |
| [member-3-integration](member-3-integration) | Integration and recovery | Connect the board or the virtual cable, break it on purpose (F1–F3), unplug, black box, run the test suite. |
| [member-4-dashboard](member-4-dashboard) | Dashboard and presentation | The web dashboard that turns bytes into gauges, plus the slides and rehearsals. |

Each folder has:
- `README.md`: the walkthrough for that part
- `video.mp4`: a 2-minute explainer
- `guide.html`: a visual guide (GitHub shows it as code, so download it and open it in a browser)
- `agent-handoff.md`: a prompt to give a coding assistant for that part

## Code

[`code/`](code) is the full project after the simplification pass of 18 December. Start with [`code/README.md`](code/README.md) and the team plan in [`code/docs/team/README.md`](code/docs/team/README.md). What was removed and why is listed in [`code/docs/team/verification.md`](code/docs/team/verification.md).

Before the next rehearsal, run `sudo bash scripts/vm_verify.sh` from `code/` on the Ubuntu 26.04 VM and expect `PASS=11 FAIL=0`.
