# 3 | Start the driver, break the feed and recover

> **Your files:** [video](video.mp4) (about 2 min) · [visual guide](guide.html) (download and open in a browser) · [agent handoff](agent-handoff.md) · [full code](../code)

[Team rehearsal](../code/docs/team/README.md) · [Agent handoff](agent-handoff.md)

**You make the demo repeatable.** You provide a replacement for the board, exercise failures on demand and show what Linux retains after a device disappears. Keep a clear distinction between a silent connection, a disconnected port and an unloaded module.

## Understand both ways in

**Physical path.** [The udev rule](../code/module/udev/99-cartap.rules) matches a newly added CP2102 serial device with vendor/product `10c4:ea60`. The device manager requests an instance such as `cartap@ttyUSB0.service`. [The service](../code/module/systemd/cartap@.service) runs `/usr/bin/ldattach -d -s 921600 29 /dev/ttyUSB0` and retries bringing `can0` up. The process holds the port open. Member 2's kernel callback parses the bytes.

**Virtual path.** [feed.py](../code/feed/feed.py) creates two software serial endpoints with `socat`. They behave like the two ends of a cable. `AutoAttachSession.start` attaches Linux to one endpoint. `run_scene` or `run_interactive` writes to the other. [car_physics.py](../code/feed/car_physics.py) advances the car state, then member 1's encoders turn that state into bytes. This path still uses the real driver. The dashboard's separate `--sim` switch does not.

## Reproduce the automated test

In a dedicated Ubuntu copy, follow [preflight](../code/docs/team/README.md#rehearsal-on-ubuntu-2604). Start with no board and no existing `can0`. Use Bash from the project root.

```bash
command -v socat ldattach candump cansend ethtool
systemd-analyze verify module/systemd/cartap@.service
for file in scripts/*.sh module/install_autostart.sh; do bash -n "$file" || break; done
set -o pipefail
sudo bash scripts/vm_verify.sh 2>&1 | tee /tmp/cartap-vm.log
```

Expect the unit check to exit zero and the script to end with `PASS=11 FAIL=0`. If the service file was copied with Windows executable permissions, check a copy with mode 0644, the mode used by the installer. Syntax validation alone does not prove USB startup.

Read [vm_verify.sh](../code/scripts/vm_verify.sh) in groups. Checks 1–4 build, load and attach. Checks 5–6 reject a send and receive Toyota traffic. Checks 7–9 inject faults. Check 10 disconnects the simulated cable before the module unloads. Check 11 runs Python tests. The script keeps one endpoint open between short Python commands so the cable does not disappear accidentally.

## Rehearse the failures

Start terminals A, B and C as in the team guide. Only A receives the simulator keys. In B run `watch -n 0.2 'ip -details link show can0; ethtool -S can0'`. Use Ctrl+C to leave that view.

| In A | In B | What changed |
|---|---|---|
| Press 6 | RX count increases | The virtual vehicle accelerates. Ask 4 to confirm RPM. |
| Press F1 once | Five errors increase by two each | Ten malformed lines reach 2's validator. |
| Press F3 once | Brief `NO-CARRIER`, then recovery and another watchdog trip | The writer pauses 1.5 seconds with the port still open. |
| From initial state 0, press F2 twice | `ERROR-PASSIVE` | A health message changed the CAN state. The automated test separately injects three dropped frames. |
| Stop C, then Esc in A | `can0` disappears | The serial attachment ended. There is no new data source. |

If function keys are captured by the desktop, show the corresponding log lines from the automated suite. Avoid starting a second feeder on the same interface.

```bash
ip link show can0
wc -l /proc/cartap/blackbox
tail -5 /proc/cartap/blackbox
sudo rmmod cartap
```

The first command should now report no device. Read the history before unloading. In [cartap.c](../code/module/cartap.c), `cartap_bb_record` overwrites the oldest entry once all 256 slots are full. `cartap_bb_show` prints the ring from oldest to newest while holding the same lock, so no new frame can change it halfway through. The buffer belongs to the module. `cartap_ldisc_hangup` marks the connection as closing. `cartap_ldisc_close` synchronizes the timer, unregisters the interface and releases device memory. Unloading frees the ring. It does not survive a reboot.

## Physical check still owed

For an agreed persistent installation on the lab VM, inspect [the installer](../code/module/install_autostart.sh) first. It writes module, service, boot and device rules. Run `sudo bash module/install_autostart.sh` only in that setup. Pass the isolated desk board through VirtualBox Devices → USB. Use `ls /dev/ttyUSB*` and substitute the observed port below.

```bash
systemctl status cartap@ttyUSB0.service --no-pager
journalctl -u cartap@ttyUSB0.service -b --no-pager | tail -25
ip -details link show can0
```

Check unplug, surviving history and replug. If no USB port appears, inspect pass-through with 1. If it exists but the unit fails, check `command -v ldattach` and the journal before changing driver code. The installer supports `--uninstall` for removing its installation. Keep this separate from the temporary virtual run.

**Deliver** the VM summary, the observed count and state changes, one black-box line after disconnect and the physical checklist marked tested or pending. Give 2 the first failing check and 4 the fallback demo commands.
