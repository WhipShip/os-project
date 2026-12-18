# CarTap — Read-Only Linux 7.0 SocketCAN Driver & Live OBD-II Telemetry

Start with the [four-person team guide](docs/team/README.md) for individual walkthroughs, agent handoffs, and the shared Ubuntu rehearsal.

**CarTap** turns an ESP32 + OBD-II CAN shield (`SN65HVD230` + `CP2102` USB-UART) into a real Linux **SocketCAN** network interface (`can0`) using a custom **Linux 7.0 line-discipline kernel module** (`cartap.ko`), paired with a simple car simulator, a fault injector, a Toyota DBC decoder and a browser instrument-cluster dashboard.

> **OS Course Final Lab Project — Wednesday 23 December 2026**
> Built and verified for **Ubuntu 26.04 (Linux kernel 7.0)** and cross-tested on Windows 11.

---

## Architecture & Packet Path

```text
Toyota Car CAN Bus (or ESP32 Demo Mode self-test scenes)
  │
  ▼  CAN_H / CAN_L (500 kbit/s, 120 Ω desk termination)
SN65HVD230 OBD-II Shield (GPIO4 TX, GPIO5 RX, GPIO32 battery divider)
  │
  ▼  ESP32 TWAI (Car Mode = TWAI_MODE_LISTEN_ONLY; Demo Mode = TWAI_MODE_NO_ACK)
ESP32 Firmware (921600 8N1, fixed 34-char ASCII lines: $F, $E, $S + XOR checksum)
  │
  ▼  CP2102 USB-UART (10C4:EA60) ──► /dev/ttyUSB0 (or socat PTY)
cartap.ko (Line Discipline 29: N_DEVELOPMENT, MODULE_ALIAS_LDISC(29))
  ├──► SocketCAN netdev `can0` (statically CAN_CTRLMODE_LISTENONLY; drops all TX)
  │      ├──► candump / cansniffer (standard tools, unprivileged CAN_RAW)
  │      └──► dashboard/server.py ──► browser dashboard (polls /api/state) + 6 Toyota Car Systems
  └──► /proc/cartap/blackbox (256-frame ring buffer, survives USB unplug)
```

> The OLED display extra was removed to keep the project focused on the read path. The original zip still holds it.

---

## Key Kernel Features (What Separates `cartap.ko` from Userspace)

1. **Automatic Background Start (`udev` + `systemd` + `MODULE_ALIAS_LDISC(29)`):**
   Plugging in `10c4:ea60` starts `cartap@ttyUSB0.service`, attaches line discipline `29` (`ldattach -d -s 921600 29`), auto-loads `cartap.ko`, and brings `can0` `UP` with no manual commands. `ldattach` sleeps at `0%` CPU while the kernel parses every byte.
2. **1-Second Silence Watchdog (`timer_setup` + `timer_container_of`):**
   If no valid line arrives for `watchdog_ms` (`1000 ms` default), the kernel timer switches `can0` to `NO-CARRIER`, emits a CAN error frame (`CAN_ERR_CRTL_UNSPEC`), increments `watchdog_trips`, and logs to `dmesg`. Recovery is automatic when lines resume.
3. **True CAN Error States & RX Overflow (`$S` + `can_change_state`):**
   ESP32 status heartbeats (`$S`, every `500 ms` or on state/drop change) drive real SocketCAN state transitions (`ERROR-ACTIVE`, `ERROR-WARNING`, `ERROR-PASSIVE`, `BUS-OFF`) and emit `CAN_ERR_CRTL_RX_OVERFLOW` error frames + `rx_missed_errors`.
4. **Per-Reason `ethtool -S can0` Rejection Counters (10 Counters):**
   `rx_frames_ok`, `rx_status_ok`, `err_checksum`, `err_dlc_or_id`, `err_format`, `err_short_or_prefix`, `err_too_long`, `err_uart_flag`, `watchdog_trips`, `esp32_dropped_frames`.
5. **Persistent `/proc/cartap/blackbox` Ring Buffer:**
   Stores the last 256 received frames (`ktime_get_real()`, CAN ID, DLC, 8 bytes) under `spin_lock_irqsave`, surviving reader crashes and USB unplug until `rmmod cartap` (`0444` desk / `0400` real car).

### Honest Engineering Limits
- `cartap.ko` does **not** make CarTap faster than a userspace reader; throughput is bounded by the `921600` baud serial link (`~2,700` lines/sec).
- `ldattach` remains a user-space process holding the TTY fd open (sleeping at `0%` CPU while kernel `receive_buf` handles all parsing).
- Inside VirtualBox, **Devices → USB** pass-through of `10C4:EA60` is manual; everything inside Linux afterward is automatic.

---

## Repository Layout

```text
├── firmware/
│   ├── platformio.ini              # Offline ESP32 PlatformIO build (921600 baud, zero external libs)
│   ├── include/
│   │   ├── cartap_wire.h           # 34-char $F/$E/$S XOR line encoder
│   │   └── toyota_scenes.h         # 5 Toyota demo scenes + bit-exact CAN encoders
│   ├── src/main.cpp                # Auto Car/Demo mode (GPIO32), TWAI, BOOT scene switch, LEDs
│   └── test/test_firmware_host.c   # Host C11 unit tests for wire format & Toyota bit packing
├── module/
│   ├── cartap_proto.h              # Shared kernel/userspace 34-char protocol parser
│   ├── cartap.c                    # Linux 7.0 line-discipline SocketCAN driver + /proc + ethtool
│   ├── Makefile                    # Out-of-tree Kbuild Makefile (clean under W=1)
│   ├── test_proto.c                # Host C11 unit tests for all parse states & error classes
│   ├── udev/99-cartap.rules        # CP2102 (10c4:ea60) udev -> systemd trigger
│   ├── systemd/cartap@.service     # ldattach 29 + ip link set can0 up service unit
│   └── install_autostart.sh        # Installs cartap.ko, depmod, udev rule & systemd unit
├── feed/
│   ├── car_physics.py              # Simple car model (speed, gear, RPM) & Toyota CAN bit-packer
│   └── feed.py                     # Interactive cockpit (--interactive), --broken, --silence, --state, --read
├── scripts/
│   ├── record_car.sh               # Sets blackbox_mode=0400 & records candump -l can0
│   ├── replay_car.sh               # Replays .log onto vcan0 via canplayer
│   └── vm_verify.sh                # One-command Ubuntu 26.04 (Linux 7.0) full verification suite
├── dashboard/
│   ├── dbc/
│   │   ├── toyota_corolla_opendbc.dbc  # Clean-room Toyota DBC (all 10 demo IDs + AirCon + extended)
│   │   └── car_systems.py          # Small stdlib DBC decoder + 6-system classifier
│   ├── server.py                   # Stdlib HTTP server: web page, GET /api/state, POST /api/control
│   └── web/{index.html,style.css,app.js}  # Automotive dark-cluster UI + live sniffer
├── docs/
│   ├── presentation.html           # 100% offline interactive slide deck & live visualizers
│   └── DEMO_RUNBOOK.md             # 10-minute Wed 23 Dec 2026 script, backup plan & Q&A
└── tests/
    ├── test_wire_and_dbc.py        # Wire XOR, physics, DBC round-trip & C vector tests
    ├── test_dashboard_server.py    # Static files, /api/state, /api/control and bad-input tests
    └── test_deliverables_static.py # Deliverable completeness & static integrity checks
```

---

## Windows checks

Run from the project root with GCC, Python 3 and PlatformIO on PATH. The ESP32 build needs the espressif32 platform and Arduino framework cached for offline use.

```powershell
gcc -std=c11 -Wall -Wextra -Werror -O2 module/test_proto.c -o "$env:TEMP\test_proto.exe"
& "$env:TEMP\test_proto.exe"
gcc -std=c11 -Wall -Wextra -Werror -O2 -Ifirmware/include firmware/test/test_firmware_host.c -o "$env:TEMP\test_firmware.exe"
& "$env:TEMP\test_firmware.exe"
python -m unittest discover -s tests -v
pio run -d firmware
```

For a desk board, confirm the CP2102 port with `pio device list`. Upload only to the intended board using `pio run -d firmware -t upload --upload-port COMx` with its actual port.

---

## Ubuntu 26.04 VM (Linux 7.0) Setup & Verification

1. **Install prerequisites** (inside Ubuntu 26.04 VM — **do not** install VirtualBox CD Guest Additions on kernel 7.0; use `virtualbox-guest-utils`):
   ```bash
   sudo apt update
   sudo apt install -y build-essential linux-headers-$(uname -r) can-utils ethtool socat util-linux-extra python3
   ```
2. **Run the automated end-to-end VM verification suite** (checks `W=1` build, `test_proto`, `can0`, listen-only `cansend` drop, `ethtool -S`, `$S` state transition, 1 s `NO-CARRIER` watchdog, unplug teardown, and `/proc/cartap/blackbox`):
   ```bash
   for script in scripts/*.sh module/install_autostart.sh; do bash -n "$script" || break; done
   sudo bash scripts/vm_verify.sh
   ```
3. **Install automatic plug-and-play background start (`udev` + `systemd`):**
   ```bash
   sudo bash module/install_autostart.sh
   ```
   Then pass the ESP32 USB device into VirtualBox via **Devices → USB → Silicon Labs CP2102** and inspect:
   ```bash
   ip -d -s link show can0
   candump -e can0
   ethtool -S can0
   cat /proc/cartap/blackbox
   ```

---

## Dashboard Preview & Interactive Simulator

- **Standalone browser preview (works on Windows or Linux with zero hardware):**
  ```bash
  python dashboard/server.py --sim --port 8080
  ```
  Open `http://127.0.0.1:8080` and drive the simulated car from the UI or keyboard.
- **Live Linux SocketCAN dashboard (`can0` or `vcan0`):**
  ```bash
  python3 dashboard/server.py --iface can0 --port 8080
  ```
- **Interactive keyboard simulator feeding `cartap.ko` over `socat` PTYs:**
  ```bash
  # Start with the board disconnected and no can0. The VM suite unloads its driver.
  make -C module
  sudo modprobe -a can can_raw can_dev
  test -d /sys/module/cartap || sudo insmod module/cartap.ko
  sudo python3 feed/feed.py --auto-attach --interactive
  ```
- **Interactive presentation & live visualizers (100% offline):**
  Open `docs/presentation.html` in any browser. Follow `docs/DEMO_RUNBOOK.md` for the 10-minute presentation flow.

---

## Hardware & Real-Car Safety Checklist

1. **Desk Mode:** Shield MODE switch in **Position 1**, `120 Ω` resistor across OBD pins 6 & 14, no 12 V applied.
2. **Real Car Mode:**
   - **Remove** the `120 Ω` desk resistor before plugging into a car OBD-II port.
   - **Tape over the 5 V pin** of the USB-A cable (data & GND only) and run the laptop on battery so car 5 V cannot back-feed into the laptop USB port.
   - `GPIO32` (`INPUT` mode, external `1 MΩ / 270 kΩ` divider) detects `>= 1200 mV` (`~5.6 V` battery) and locks the ESP32 into `TWAI_MODE_LISTEN_ONLY`.
   - `cartap.ko` locks `can0` to `CAN_CTRLMODE_LISTENONLY` (cannot transmit, even as `root`).
   - Record real car traffic with `sudo bash scripts/record_car.sh` (`blackbox_mode=0400`).
