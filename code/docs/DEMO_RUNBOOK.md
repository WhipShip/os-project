# CarTap Demo Runbook — Wednesday 23 December 2026 (~10 Minutes)

> **Session Goal:** Show a reliable, end-to-end Linux 7.0 SocketCAN driver (`cartap.ko`) running in an Ubuntu 26.04 VirtualBox VM on Ezzat's laptop, turning live ESP32 OBD-II frames into a standard read-only `can0` interface while demonstrating all 5 kernel-level features.

---

## 1. Pre-Flight Checklist (15 Minutes Before Demo)

### Hardware Checklist (Desk Demo Mode)
- [ ] **ESP32 DevKit V1** seated firmly on the **UGE-ONE OBD-II CAN shield**.
- [ ] **Shield MODE switch** set to **Position 1** (away from the `SN65HVD230` chip — normal mode so the transceiver can both send and receive in Demo Mode).
- [ ] **120 Ω termination resistor** installed across OBD-II **Pin 6 (`CAN_H`)** and **Pin 14 (`CAN_L`)** for the desk bus. *(Remove before plugging into a real car!)*
- [ ] **No 12 V supply connected** (`GPIO32` reads `0 mV`, so firmware boots in **Demo Mode** using `TWAI_MODE_NO_ACK` self-test).
- [ ] **Data-capable micro-USB cable** connected from ESP32 CP2102 (`10C4:EA60`) to the laptop (verify it is not a charge-only cable).

### Real-Car Safety Checklist (Only if Recording a Real Vehicle — Never Needed in Lab)
- [ ] **Remove** the 120 Ω desk resistor across OBD pins 6 and 14.
- [ ] **Tape over the USB 5 V pin (Pin 1)** on the USB-A cable (data D+/D- and GND stay connected) so the car's DC-DC 5 V regulator cannot back-feed into the laptop's USB port, and run the laptop on battery.
- [ ] Verify `GPIO32` battery divider detects 12 V (`>= 1200 mV` at pin) so ESP32 locks permanently into `TWAI_MODE_LISTEN_ONLY` (no ACK bits).
- [ ] Use `sudo bash scripts/record_car.sh` so `/proc/cartap/blackbox` is set to mode `0400` (root-only privacy).

### Ubuntu 26.04 VM Setup Check
- [ ] **Do NOT** have the VirtualBox CD Guest Additions installed (use distro `virtualbox-guest-utils` on Linux 7.0).
- [ ] Install and verify `cartap.ko` autostart before walking in:
  ```bash
  cd ~/car-tap   # or your cloned repo path inside the VM
  sudo bash module/install_autostart.sh
  ```
- [ ] Start with the ESP32 **unplugged** so Feature 1 (Background Start) works live in front of the instructor.
- [ ] Confirm VirtualBox **Devices → USB** menu has `Silicon Labs CP2102 USB to UART Bridge Controller [0100]` ready to click.
- [ ] Arrange **3 clean terminal windows** + **1 browser window** (`http://127.0.0.1:8080`):
  - **Terminal 1 (Watch / Status):** `watch -n 0.5 "ip -d -s link show can0; echo '---'; ethtool -S can0"`
  - **Terminal 2 (CAN / Kernel Output):** `candump -e can0` (after plug-in) and `dmesg -w`
  - **Terminal 3 (Commands & Fault Demo):** Dashboard server, `cansend`, `feed.py`, `/proc/cartap/*`

---

## 2. Minute-by-Minute 10-Minute Lab Script

### 0:00 – 1:00 | Plain-Language Intro & Hardware Setup
- **What to say:**
  > "CarTap lets Linux read a car's internal network (CAN bus) through an ESP32 and an OBD-II shield. Instead of writing a custom Python script that monopolizes the USB serial port, we wrote a Linux kernel driver (`cartap.ko`) that turns the incoming USB stream into a real Linux CAN network interface called `can0`. Any standard Linux CAN tool works without changing a single line of its code."
- **Point to hardware:** Show the ESP32 seated on the OBD-II shield, the 120 Ω desk resistor, and `BOOT` button (`GPIO0`) used to cycle the 5 built-in Toyota driving scenes (`Idle`, `Accelerate`, `Brake`, `Turn + Blinker`, `Doors Open`).

---

### 1:00 – 2:15 | Feature 1: Automatic Background Start (`udev` + `systemd` + `ldattach`)
- **Action:** Show that **zero** `cartap` processes or `can0` interfaces exist yet:
  ```bash
  ip link show can0 || echo "can0 not present yet"
  ```
- **Action:** Plug in the ESP32 USB cable and pass it to the VM via VirtualBox **Devices → USB → CP2102**. *(Explain honestly: VirtualBox USB pass-through is manual; everything inside Linux after that is automatic.)*
- **Run in Terminal 3:**
  ```bash
  ip link show can0
  ps -o pid,stat,%cpu,cmd -C ldattach
  ```
- **What to point out:**
  - `udev` matched USB ID `10c4:ea60` and started `cartap@ttyUSB0.service`.
  - `ldattach` requested line discipline `29` (`N_DEVELOPMENT`), which triggered `MODULE_ALIAS_LDISC(29)` to load `cartap.ko` automatically and bring `can0` **UP** at `921600` baud.
  - `ldattach` is in `S` (sleeping) state at **0.0% CPU** — it only holds the serial port open while all parsing happens inside the kernel's `receive_buf` callback.

---

### 2:15 – 3:45 | Real Driver Proof: Multiple Readers + Dashboard + Scene Switching
- **Action:** Launch the local dashboard in Terminal 3 (backgrounded or separate tab) and `candump` in Terminal 2 **at the same time**:
  ```bash
  # Terminal 2
  candump can0

  # Terminal 3
  python3 dashboard/server.py --iface can0 --port 8080
  ```
- **Open Browser:** `http://127.0.0.1:8080` next to Terminal 2 (`candump can0`).
- **Action:** Press the ESP32 **`BOOT` (`GPIO0`)** button to step through the 5 Toyota scenes (`Idle → Accelerate → Brake → Turn → Doors`).
- **What to say:**
  > "Notice both `candump` and the browser dashboard are receiving every single frame at the exact same time. On raw `/dev/ttyUSB0`, two readers steal bytes from each other and both get broken lines. Because `cartap.ko` registers `can0`, Linux's SocketCAN layer copies every frame to every `CAN_RAW` socket—and regular users can read `can0` without `sudo`."
- **Point to Dashboard:** Show the gauges, 6 car systems (`Engine`, `Gearbox`, `Brakes`, `Steering`, `Body`, `Climate`, plus `Unknown`), and the live Hz table with changing-byte highlights.

---

### 3:45 – 4:45 | Read-Only `can0`
- **Action:** Prove `can0` cannot transmit onto the car bus, even as `root`:
  ```bash
  ip -details -statistics link show can0
  cansend can0 123#DEADBEEF
  ip -details -statistics link show can0
  ```
- **What to point out:** Check that `can0` shows `LISTEN-ONLY` and that the TX packet count stays unchanged. Ubuntu 7.0 can reject the write with `write: Permission denied` before it reaches the driver. In that case `tx_dropped` stays unchanged. If the driver handles the drop, `tx_dropped` increases by one.

---

### 4:45 – 5:45 | Feature 2: 1-Second Silence Watchdog
- **Action:** Keep `candump -e can0` visible in Terminal 2 and `ip link show can0` in Terminal 1.
- **Action:** Hold down the ESP32 **`EN` (Reset)** button for ~2 seconds, then release it.
- **Run/Observe:**
  ```bash
  ip link show can0
  dmesg | tail -n 5
  ```
- **What to point out:**
  - Within **1000 ms** (`watchdog_ms=1000`), the kernel timer (`timer_setup` / `timer_container_of`) fires with zero user polling.
  - `can0` switches to `NO-CARRIER`, `candump -e` receives a CAN error frame (`CAN_ERR_CRTL_UNSPEC`), `ethtool -S can0` increments `watchdog_trips`, and `dmesg` logs `silence watchdog expired (1000 ms)`.
  - Releasing `EN` immediately restarts `$F`/`$S` traffic and clears `NO-CARRIER` automatically.

---

### 5:45 – 7:00 | Features 3 & 4: CAN Error States + `ethtool -S can0` Rejection Counters
*(Quickly stop `cartap@ttyUSB0` or test on a `socat` PTY so we can inject exact controlled faults with `feed.py` alongside the live driver!)*

- **Action:** Attach `feed.py` using `--auto-attach` (or stop ESP32 service and attach to `socat` PTY):
  ```bash
  # Stop ESP32 service cleanly first if reusing can0
  sudo systemctl stop cartap@ttyUSB0.service

  # Terminal 2: watch error frames + counters
  candump -e can0
  ```
  In Terminal 3, either use `feed.py --auto-attach --interactive` directly (recommended — keeps the `socat` PTY open across faults using hotkeys `F2`, `F1`, `F3`), OR start a `socat` pair and **keep the simulator PTY fd open** (`exec 3<>/dev/pts/5`) so `socat` does not receive `EIO` and exit when the first `feed.py` command finishes:
  ```bash
  # Option A (Recommended): one interactive session handles Features 2, 3, and 4 via hotkeys
  sudo python3 feed/feed.py --auto-attach --interactive
  # Press F2 to cycle CAN error states (0 -> 1 -> 2 -> 3), F1 for --broken burst, F3 for 1.5s silence

  # Option B: manual socat pair with an anchor fd so socat stays alive between commands
  socat -d -d pty,raw,echo=0 pty,raw,echo=0
  # Note the two PTYs printed, e.g., /dev/pts/4 and /dev/pts/5
  sudo ldattach -s 921600 29 /dev/pts/4
  sudo ip link set can0 up
  exec 3<>/dev/pts/5   # hold simulator PTY open across sequential feed.py calls
  ```
- **Feature 3 (CAN Error States & RX Overflow):**
  ```bash
  # Using Option A: press F2 twice to reach state 2 (ERROR-PASSIVE)
  # Or using Option B (while fd 3 holds /dev/pts/5 open):
  python3 feed/feed.py --port /dev/pts/5 --state 2 --drops 3
  ip -d -s link show can0
  candump -e can0
  ```
  - Show `state ERROR-PASSIVE` in `ip -d -s link show can0`, `rx_missed_errors` rising by `3`, and `candump -e` decoding both the `can_change_state()` controller error-passive frame and the `CAN_ERR_CRTL_RX_OVERFLOW` frame.
- **Feature 4 (`ethtool -S can0` Per-Reason Counters):**
  ```bash
  # Using Option A: press F1 to inject the 10-line --broken burst
  # Or using Option B (while fd 3 holds /dev/pts/5 open):
  python3 feed/feed.py --port /dev/pts/5 --broken
  ethtool -S can0
  # When finished with Option B, close fd 3 cleanly:
  exec 3>&-
  ```
  - Point out the exact per-reason counters rising deterministically: `err_checksum`, `err_dlc_or_id`, `err_format`, `err_short_or_prefix`, `err_too_long`, `watchdog_trips`, `esp32_dropped_frames`.

---

### 7:00 – 8:15 | Feature 5 & Unplug Resilience: Persistent `/proc/cartap/blackbox`
- **Action:** Re-plug the real ESP32 (or kill `ldattach` / pull the USB cable mid-stream while `candump` is running).
- **Show clean teardown:**
  ```bash
  ip link show can0 || echo "can0 cleanly removed — zero kernel panic, no stale port"
  ```
- **Show persistent Black Box:**
  ```bash
  ls -l /proc/cartap/blackbox
  cat /proc/cartap/blackbox | tail -n 15
  ```
- **What to point out:**
  - Even with the ESP32 unplugged and `candump` + Dashboard closed, the last 256 frames (with `ktime_get_real()` timestamps, CAN ID, DLC, and 8 hex bytes) remain safely inside the kernel ring buffer (`spin_lock_irqsave`) until `rmmod cartap`.
  - On the desk, mode is `0444`; in a real car (`scripts/record_car.sh`), mode is `0400` (root-only privacy).
- **Re-plug ESP32** (or re-pass via VirtualBox Devices → USB): `can0` returns automatically!

---

### 8:15 – 10:00 | Wrap-Up, Automated Verification Mention & Q&A
- Mention that the entire kernel lifecycle (`W=1` build, `test_proto`, `can0`, `cansend` drop, `ethtool -S`, `$S` state transition, 1 s `NO-CARRIER` watchdog, unplug, and `/proc/cartap/blackbox`) is also verified in one command by `sudo bash scripts/vm_verify.sh`.
- Invite instructor questions (use Section 4 Q&A crib sheet below).

---

## 3. Backup Plan (If Hardware / USB Pass-Through Fails)

If the ESP32 USB cable, VirtualBox USB pass-through, or shield has any issue in the lab:
1. Run the **Live Interactive Keyboard Car Physics Simulator** over `socat` virtual serial ports—everything in the kernel module (`cartap.ko`, `can0`, `candump`, `ethtool -S`, watchdog, blackbox, and the live HTML5 Dashboard) runs identically:
   ```bash
   # Terminal 1, with no existing can0. Run the build before the demo.
   make -C module
   sudo modprobe -a can can_raw can_dev
   test -d /sys/module/cartap || sudo insmod module/cartap.ko
   sudo python3 feed/feed.py --auto-attach --interactive
   ```
2. Controls inside `--interactive`:
   - `W` / `S` (or `Up` / `Down`): Throttle / Brake
   - `A` / `D` (or `Left` / `Right`): Steer Left / Right
   - `P` / `R` / `N` / `G`: Gear (`P` = Park, `R` = Reverse, `N` = Neutral, `G` = Toggle Drive/Sport `D`/`S`)
   - `Space`: Toggle Parking Brake (Handbrake)
   - `Q` / `E` / `H`: Left Blinker / Right Blinker / Hazard Lights
   - `1`–`4`: Toggle Doors (`FL/FR/RL/RR`), `L`: Lock, `B`: Seatbelt
   - `5`–`9`: Preset Toyota driving scenes (`5=idle`, `6=accelerate`, `7=brake`, `8=turn`, `9=doors`)
   - `F1`: Inject `--broken` fault burst (`ethtool -S` demo)
   - `F2`: Cycle `$S` CAN error states (`0 -> 1 -> 2 -> 3 -> 0`)
   - `F3`: Trigger 1.5 s silence (Watchdog `NO-CARRIER` demo)
3. In Terminal 2 & 3, run `candump -e can0` and `python3 dashboard/server.py --iface can0` as normal.
4. For dashboard-only preview without a Linux VM: `python3 dashboard/server.py --sim`.

---

## 4. Likely Q&A Crib Sheet (Honest, Signal-Level Answers)

| Question | Honest Answer |
|---|---|
| **"Why not just read `/dev/ttyUSB0` in Python? Isn't a kernel module unnecessary?"** | A Python script on `/dev/ttyUSB0` *can* read the bytes, and the module does **not** make CarTap faster. What the kernel module adds is: **(1)** multiple standard SocketCAN tools (`candump`, `cansniffer`, Dashboard) reading `can0` simultaneously without splitting bytes; **(2)** unprivileged `CAN_RAW` readers (`can0` needs no `dialout` group); **(3)** clean hot-unplug teardown; and **(4)** 5 kernel-only features: automatic `udev`+`systemd` background start, 1 s kernel watchdog (`NO-CARRIER`), true netdev CAN error states, `ethtool -S` parser counters, and a persistent `/proc/cartap/blackbox` surviving unplug. |
| **"Isn't `ldattach` still a user-space process?"** | Yes—honestly, Linux line disciplines only stay attached while a user file descriptor keeps the TTY open. `ldattach` sits in `S` (sleeping) at **0% CPU** doing zero I/O; the kernel TTY flip-buffer worker calls `cartap_receive_buf()` directly for every incoming byte. |
| **"Does the kernel module make CarTap faster?"** | No, and we never claim it does. Throughput is bounded by the `921600` baud UART link (`~2,700` 34-byte lines/sec). If a high-load car bus exceeds that, the ESP32 counts `rx_drops` and reports them in `$S` packets, which `cartap.ko` turns into `CAN_ERR_CRTL_RX_OVERFLOW` error frames. |
| **"Why did you invent a 34-char `$F` format instead of using Linux's built-in `slcan`?"** | Two reasons: **(1)** if we used `slcan` format, Linux's stock `slcan` driver could handle it and our module wouldn't be needed; **(2)** fixed 34-byte lines with mandatory delimiters, uppercase hex, and an explicit XOR checksum (`buf[1..29]`) let the parser reject boot noise/corrupted UART bytes deterministically and classify every failure in `ethtool -S`. |
| **"How do you know these CAN IDs match a 2014 Toyota Corolla?"** | Our DBC uses clean-room definitions matching `commaai/opendbc` (`_toyota_2017.dbc`), which officially targets 2017–19 Corollas. Many core Toyota IDs (`0x025` steer, `0x0AA` wheel speeds, `0x0B4` speed, `0x1C4` RPM, `0x3BC` gear, `0x620` doors) are shared across generations, but exact 2014 Corolla coverage is **unverified** until a listen-only recording is captured from the car. Unmatched IDs appear cleanly under `Unknown` (demonstrated by synthetic `0x701`). |
| **"How do you prevent race conditions on USB unplug while `receive_buf` or the watchdog runs?"** | Single-owner teardown: `.hangup` sets `closing = true` and calls `netif_carrier_off`/`netif_device_detach` without freeing `dev`; `.close` calls `timer_delete_sync(&ct->wd_timer)` (which waits for any running timer callback to finish), `unregister_candev(dev)`, and `free_candev(dev)`. A spinlock guards `closing` vs `mod_timer` in `receive_buf`. |
