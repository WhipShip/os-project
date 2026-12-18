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

## Auto-connect: plug in and it starts by itself

Steps 3 and 4 attach the driver by hand, so after an unplug you must repeat them. The project's background-start feature does it automatically: whenever the ESP32's USB chip appears, Linux attaches the driver and brings `can0` up with no command typed.

### Install it (once)

```bash
cd ~/os-project/code
sudo pkill ldattach
sudo rmmod cartap
sudo bash module/install_autostart.sh
```

The first two lines remove any manual setup (errors like "not currently loaded" are fine). The installer then:

| Step | What it installs | Why |
|---|---|---|
| 1 | Builds `cartap.ko` | Same as step 2 |
| 2 | Copies it to `/lib/modules/$(uname -r)/extra/` and runs `depmod` | Linux can now load the driver by itself, without `insmod` |
| 3 | `99-cartap.rules` into `/etc/udev/rules.d/` | **udev** is the Linux service that reacts to new devices. The rule says: when a serial device with USB ID `10c4:ea60` (the ESP32's CP2102 chip) is added, start `cartap@<port>.service` |
| 3 | `cartap@.service` into `/etc/systemd/system/` | **systemd** runs that service: `ldattach 29` on the port, then `ip link set can0 up`. When the device is removed, the service stops |
| 3 | `/etc/modules-load.d/cartap.conf` | Loads the driver at every boot |
| 4 | Reloads udev and systemd, and replays an "add" event for serial ports | A board that is already plugged in starts now, without a replug |
| 5 | Loads the driver | Ready immediately, no reboot |

### Let VirtualBox pass the board by itself

Without this, every replug goes to Windows and you must pick it again under **Devices → USB**.

**VM Settings → USB → Add filter** (USB icon with the green plus) **→ Silicon Labs CP2102 → OK**.

### Check it

With the board plugged in, right after the installer:

```bash
ip -details link show can0
```

`can0` should exist, `UP` and `LISTEN-ONLY`, with no extra command. Then unplug the ESP32, wait 2 seconds, plug it back in and type only:

```bash
ip -details link show can0
systemctl list-units 'cartap@*' --no-pager
```

`can0` is back, and one `cartap@ttyUSBN.service` shows `active running`. The dashboard reconnects by itself (it retries every 0.5 s) and the banner turns green again.

**Notes:**
- The port number can change after a replug (`ttyUSB0`, then `ttyUSB1`) when the old one was still in use. The rule works for any number. Check with `ls /dev/ttyUSB*`.
- While auto-connect is installed, skip steps 3 and 4: the driver is already loaded and the service already holds the port.
- After changing `module/cartap.c`, run the installer again so the installed copy of the driver is updated.

### If can0 does not come back

```bash
ls /dev/ttyUSB*
journalctl -u 'cartap@*' -b --no-pager | tail -20
```

If no `/dev/ttyUSB*` exists, the board went to Windows: add the USB filter above. If it exists, the journal shows which step of the service failed. To start the service for a board that is already plugged in: `sudo udevadm trigger --action=add --subsystem-match=tty`.

### Remove it

```bash
sudo bash module/install_autostart.sh --uninstall
```

Removes the rule, the service, the installed driver and the boot-time load, and unloads the driver. Steps 3 and 4 then work by hand again.

## If something fails

| Message | Fix |
|---|---|
| `Address already in use` when starting the dashboard | An old dashboard is still running: `pkill -f dashboard/server.py` |
| `Device "can0" does not exist` | Step 4 did not run or `ldattach` stopped. Check `/dev/ttyUSB0` exists, then repeat step 4 |
| `rmmod: Module cartap is in use` | `ldattach` is still running: `sudo pkill ldattach` first |
| `insmod: File exists` or `ldattach` fails with the board plugged in | Auto-connect is installed and already did it: check `ip link show can0` |
| Banner amber (Virtual cable) | `feed.py` is attached instead of the board. Press Esc in `feed.py`, then repeat step 4 |
