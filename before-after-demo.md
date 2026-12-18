# Before and after the driver · demo script

This shows what the CarTap kernel module adds. Do **Before** first, while the driver is not attached to the port. Then do **After**.

Everything runs inside the Ubuntu VM, from `~/os-project/code`, with the ESP32 plugged in and passed to the VM (VirtualBox → **Devices → USB → Silicon Labs CP2102**).

> **Recorded on 19 Dec 2026** with the real flashed ESP32 (desk setup: 120 Ω across OBD pins 6–14, MODE switch in position 1, no 12 V). Outputs marked *recorded* are real. Outputs marked *expected* still need to be run once in rehearsal.

## One-time setup in the VM

```bash
sudo apt update
sudo apt install -y git build-essential linux-headers-$(uname -r) can-utils ethtool socat util-linux-extra python3
cd ~
git clone --depth 1 https://github.com/WhipShip/os-project.git
cd ~/os-project/code
make -C module
```

Start every new terminal with `cd ~/os-project/code`.

---

## Before: no driver

Make sure the driver is not attached: `sudo pkill ldattach` (no output if it was not running).

### 1. Linux has no CAN device, so standard tools cannot see the car

```bash
ip link show can0
candump can0
```

*Expected:* both say the device `can0` does not exist.

### 2. The data is only text on a serial port, and only root can open it

```bash
python3 feed/feed.py --read /dev/ttyUSB0 --duration 5
```

*Recorded:*

```text
PermissionError: [Errno 13] Permission denied: '/dev/ttyUSB0'
```

`/dev/ttyUSB0` belongs to root and the `dialout` group. Show the raw text with root:

```bash
sudo stty -F /dev/ttyUSB0 921600 raw -echo
sudo cat /dev/ttyUSB0
```

*Expected:* lines like `$F,000001C4,8,0EC9000800000000,XX` scroll past. Stop with Ctrl+C. No standard program understands them.

### 3. One reader works, but only because we wrote a parser for it

```bash
sudo python3 feed/feed.py --read /dev/ttyUSB0 --duration 5
```

*Recorded (last screen):*

```text
--- CarTap Reader (/dev/ttyUSB0) ---
Frames:1468  Status:10 (ERROR-ACTIVE, drops=0)  Errors:1
IDs: 025:247 0A6:124 0AA:248 0B4:248 1C4:248 230:124 382:25 3BC:124
```

| Reading | Meaning |
|---|---|
| 1468 frames in 5 s | ≈ 294 frames/s, matching the firmware schedule (≈ 296/s) |
| `025 0AA 0B4 1C4` ≈ 248 | 50 Hz: steering, wheel speeds, speed, RPM |
| `0A6 230 3BC` ≈ 124 | 25 Hz: brake, brake switch, gear |
| `382` = 25 | 5 Hz: climate (the reader prints only the first 8 IDs; 614, 620, 638 and 701 also arrive) |
| `Status:10`, `ERROR-ACTIVE`, `drops=0` | A health line every 500 ms; the CAN bus on the shield is healthy |
| `Errors:1` | The reader started in the middle of a line; that first half line was rejected |

### 4. Two programs fight over the port

Open **two terminals** and start this in both at the same time:

```bash
sudo python3 feed/feed.py --read /dev/ttyUSB0 --duration 10
```

*Expected:* each reader gets only part of the bytes, so `Frames` grows more slowly than with one reader and `Errors` keeps rising (lines are cut in half between the two programs).

---

## After: with the driver

```bash
sudo modprobe -a can can_raw can_dev
sudo insmod module/cartap.ko
sudo ldattach -d -s 921600 29 /dev/ttyUSB0 &
sleep 1
sudo ip link set can0 up
```

### 1. Linux now has a real CAN interface

```bash
ip -details -statistics link show can0
```

*Recorded:*

![ip -details -statistics link show can0 with the real ESP32](demo-evidence/can0-after-esp32.png)

```text
can0: <NOARP,UP,LOWER_UP> mtu 16 qdisc pfifo_fast state UP
    can <LISTEN-ONLY> state ERROR-ACTIVE restart-ms 0
          bitrate 500000 sample-point 0.000
          re-started bus-errors arbit-lost error-warn error-pass bus-off
          0          0          0          0          0          0
    RX:  bytes packets errors dropped  missed   mcast
        11208    1416      0       0       0       0
    TX:  bytes packets errors dropped carrier collsns
            0       0      0       0       0       0
```

| Field | Meaning |
|---|---|
| `can0` | The interface our driver registered (`cartap_ldisc_open`) |
| `UP` | Turned on with `ip link set can0 up` (`cartap_net_open`) |
| `LOWER_UP` | Carrier on: valid lines keep arriving, so the 1 s watchdog has not fired |
| `mtu 16` | Each packet is one 16-byte `struct can_frame` |
| `<LISTEN-ONLY>` | Fixed by the driver (`can_set_static_ctrlmode`): nothing can be sent |
| `state ERROR-ACTIVE` | Healthy; comes from the ESP32's `$S` status lines |
| `bitrate 500000` | The car bus speed the driver reports |
| `sample-point`, `tq`, `clock` = 0 | Hardware bus timing is done by the ESP32, not by our driver |
| `error-warn ... bus-off` = 0 | No state changes to warning, passive or bus-off so far |
| RX `packets 1416` | Frames delivered to Linux (`netif_rx`), about 5 s after `ip link set can0 up` |
| RX `bytes 11208` | 11208 ÷ 1416 ≈ 7.9: almost all frames carry 8 bytes; ID 560 carries 7 |
| RX `errors 0` | No line was rejected by the parser |
| TX all 0 | Nothing was ever sent toward the car |

### 2. A standard tool works, with no sudo

```bash
candump can0
```

*Expected:* lines like `can0  1C4   [8]  0E C9 00 08 00 00 00 00`. Press **BOOT** on the ESP32 to switch scene and watch the bytes change.

### 3. Two readers both get every frame

Terminal 1: `candump can0`
Terminal 2: `python3 dashboard/server.py --iface can0`, then open `http://127.0.0.1:8080` in Firefox inside Ubuntu.

*Expected:* both update at the same time with no errors. Stop `candump` with Ctrl+C: the dashboard keeps updating.

### 4. The driver counts why lines are accepted or rejected

```bash
ethtool -S can0
```

*Expected:* `rx_frames_ok` and `rx_status_ok` rising, every `err_*` counter at 0 (or 1 from a half line at attach time).

---

## Side by side

| | Before (`/dev/ttyUSB0`) | After (`can0`) |
|---|---|---|
| Standard tools (`candump`, `ip`, `ethtool`) | Cannot see it | Work unchanged |
| Who can read it | root / `dialout` only | Any user |
| Two readers at once | Split the bytes, broken lines | Each gets every frame |
| Bad lines | Every program must handle them | Driver rejects and counts them once |
| Sending to the car | Possible through the port | Blocked: listen-only |
| Silence, CAN state, history | Each program on its own | Watchdog, CAN states, black box in the kernel |

**Say this honestly if asked:** a user program can also parse the lines from `/dev/ttyUSB0` (step 3 of Before does exactly that), and the driver does not make anything faster. What the driver adds is one shared, standard device that every program and tool can use at the same time, plus the kernel features: watchdog, CAN error states, `ethtool` counters and the black box.

## How long does it run?

As long as the ESP32 is powered and `ldattach` holds the port, the driver keeps receiving (≈ 296 frames/s here) even when no program reads `can0`. Memory does not grow: each frame is freed after delivery, and the black box always holds the last 256 frames.

| Action | Result |
|---|---|
| Unplug the USB cable or `sudo pkill ldattach` | `can0` disappears; the black box stays |
| `sudo ip link set can0 down` | `can0` stays but stops delivering frames |
| Hold the ESP32's **EN** button | After 1 s `can0` shows `NO-CARRIER`; it recovers on release |
| Shut down the VM | Everything stops; nothing starts by itself next boot |

## Stop cleanly

```bash
sudo pkill ldattach
tail -5 /proc/cartap/blackbox
sudo rmmod cartap
```

Keep this order: `rmmod` refuses while `ldattach` is attached, and unloading the module clears the black box. To repeat the **Before** part, the driver must not hold the port (`sudo pkill ldattach`).
