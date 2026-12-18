# Run CarTap with the ESP32

Load the driver, attach it to the ESP32 and show the data on the dashboard. Run everything inside the Ubuntu VM.

You need:
- The ESP32 flashed and on the OBD shield (120 Ω across OBD pins 6–14, MODE switch in position 1, no 12 V).
- The project cloned to `~/os-project`. One time only: `git clone --depth 1 https://github.com/WhipShip/os-project.git ~/os-project`.

## 1. Give the board to the VM

In the VirtualBox window: **Devices → USB → Silicon Labs CP2102**.

```bash
ls /dev/ttyUSB*
```

The ESP32's USB chip (CP2102) appears in Linux as a serial port. `/dev/ttyUSB0` must exist before anything else works. If nothing prints, the board is not passed to the VM, or Windows still has the port open (close any serial monitor there).

## 2. Build the driver

```bash
cd ~/os-project/code
make -C module
```

Compiles `module/cartap.c` into the kernel module `module/cartap.ko` against the VM's running kernel. Only needed once, or after the driver's code changes.

## 3. Load the driver

```bash
sudo modprobe -a can can_raw can_dev
sudo insmod module/cartap.ko
```

- `modprobe` loads Linux's own CAN support, which our driver needs: `can` (the CAN network layer), `can_raw` (lets programs such as `candump` and the dashboard open CAN sockets) and `can_dev` (helper functions our driver calls).
- `insmod` loads our driver. It registers itself as line discipline 29, a handler for bytes arriving on a serial port, and creates `/proc/cartap/blackbox`. No `can0` exists yet.

If `insmod` says `File exists`, the driver is already loaded. Continue.

## 4. Attach the driver to the board

```bash
sudo ldattach -d -s 921600 29 /dev/ttyUSB0 &
sleep 1
sudo ip link set can0 up
```

- `ldattach` tells Linux to use line discipline 29 (our driver) on `/dev/ttyUSB0` at 921600 baud. Our driver then creates `can0`. From now on, every byte from the ESP32 goes into the kernel, where the driver turns each 34-character line into a CAN frame. `ldattach` only keeps the port open and sleeps. The `&` runs it in the background.
- `ip link set can0 up` turns `can0` on, so frames start flowing to programs.

## 5. Check it

```bash
ip -details -statistics link show can0
```

Look for `LISTEN-ONLY` (nothing can be sent to the car), `state ERROR-ACTIVE` (healthy) and `RX packets` rising when you run it again.

## 6. Open the dashboard

In a second terminal:

```bash
cd ~/os-project/code
python3 dashboard/server.py --iface can0
```

Open `http://127.0.0.1:8080` in Firefox inside the VM. The server reads `can0` like any normal program (no `sudo`) and decodes the frames into gauges.

The **DATA SOURCE** banner must be green: **ESP32 board over USB** · `/dev/ttyUSB0 → cartap.ko → can0`. Press **BOOT** on the ESP32 to change scene (idle, accelerate, brake, turn, doors) and watch the gauges follow.

## Stop

```bash
sudo pkill ldattach
sudo rmmod cartap
```

- Stopping `ldattach` detaches the driver from the port, and `can0` disappears.
- `rmmod` unloads the driver. Read `tail -5 /proc/cartap/blackbox` before this if you want to show the last frames, because unloading clears them.

Stop the dashboard with Ctrl+C in its terminal.

## If something fails

| Message | Fix |
|---|---|
| `Address already in use` when starting the dashboard | An old dashboard is still running: `pkill -f dashboard/server.py` |
| `Device "can0" does not exist` | Step 4 did not run or `ldattach` stopped. Check `/dev/ttyUSB0` exists, then repeat step 4 |
| `rmmod: Module cartap is in use` | `ldattach` is still running: `sudo pkill ldattach` first |
| Banner amber (Virtual cable) | `feed.py` is attached instead of the board. Press Esc in `feed.py`, then repeat step 4 |
