# 1 | From the ESP32 to one serial line

> **Your files:** [video](video.mp4) (about 2 min) · [visual guide](guide.html) (download and open in a browser) · [agent handoff](agent-handoff.md) · [full code](../code)

[Team rehearsal](../code/docs/team/README.md) · [Agent handoff](agent-handoff.md)

**Your job is to make the source predictable.** A CAN frame is a short message with a numeric identifier and up to eight data bytes in this project. The USB adapter carries a stream of bytes. Your firmware turns every frame into a fixed-size text line so Linux can find where each message ends. You also maintain the matching Python encoders so the lab can proceed without a board.

## Trace the code in this order

1. In [main.cpp](../code/firmware/src/main.cpp), start at `setup()`. Serial runs at 921600 baud. The averaged voltage at GPIO32 selects the initial mode. At or above 1200 mV at the pin, the firmware requests listen-only operation. Below it, the isolated desk demo uses the ESP32 CAN controller, called TWAI, with no acknowledgement required. A mode LED alone cannot prove the controller started.
2. Read `loop()`. In demo mode the firmware samples the pin every 100 ms. Three consecutive high readings latch car mode until reset. `pollBootButton` debounces the BOOT key so one press advances one scene. Desk scenes are idle, accelerate, brake, turn and doors.
3. In [toyota_scenes.h](../code/firmware/include/toyota_scenes.h), trace `cartap_scene_step` → `cartap_encode_rpm`. One changes values with time. The other packs the current RPM into bytes. In [car_physics.py](../code/feed/car_physics.py), find `encode_rpm`. Compare both encoders using the same value, since the two simulations need not produce the same time history.
4. Return to `stepAndSendDemoFrames`. It emits core frames every 20 ms, braking and gear every other tick, body and climate every tenth tick. `sendDemoCanFrame` requests self-reception. `drainTwaiRx` skips remote requests and sends received data through [cartap_wire.h](../code/firmware/include/cartap_wire.h).
5. `pollStatusAndEmit` sends health information on change or every 500 ms. It adds missed and overrun counts. Member 2 interprets the cumulative count and state. A quiet bus can still have a healthy serial link.

## Explain this line without notes

```text
$F,000001C4,8,07D0120000000000,54
```

| Field | Meaning |
|---|---|
| `$F` | Standard 11-bit identifier. `$E` carries an extended 29-bit identifier. |
| `000001C4` | Eight uppercase hexadecimal digits. This is 452 decimal, the engine RPM message. |
| `8` | Number of useful data bytes, called DLC. For ID 560 it is 7 and the last printed byte is zero padding. |
| `07D0120000000000` | Eight bytes printed as pairs of digits. `07 D0` represents 2000 raw units. |
| `54` | XOR of ASCII positions 1 through 29, including internal commas. The dollar sign, final comma, checksum and newline are excluded. |

There are 33 printable characters plus LF. The 35th storage byte terminates the C string and stays in memory. For `$S`, the ID field carries cumulative drops and the DLC slot carries state 0–3.

## Do the work

Run from the project root on Ubuntu. These checks use the PC compiler and require no board.

```bash
gcc -std=c11 -Wall -Wextra -Werror -O2 -Ifirmware/include firmware/test/test_firmware_host.c -o /tmp/ct-firmware
/tmp/ct-firmware
python3 -m unittest -v tests.test_wire_and_dbc.TestWireProtocol
python3 -c 'from feed.car_physics import format_wire_frame; print(repr(format_wire_frame("F",452,8,bytes.fromhex("07D0120000000000"))))'
```

Expect `ALL TESTS PASSED`, four passing wire tests and the sample ending in `54\n`. For mismatches compare ID and DLC first, then the 16 payload digits, then the XOR. A correct XOR can still cover incorrectly packed data.

On the machine with PlatformIO, run `pio run -d firmware`. Keep the build size summary. A compiled image proves it builds. For the supervised bench test, use the prepared isolated desk setup. Identify the intended board with `pio device list`, use the [upload instructions](../code/README.md#windows-checks) if flashing is needed, then close the monitor before handing USB to the VM. Have member 3 attach it. With member 2 watching `candump can0`, press BOOT once per scene and ask 4 to confirm braking, steering and doors. Record which scenes were physically observed. Never demonstrate transmit tests on a vehicle.

## What you hand over

- Give 2 the exact line and expected frame ID, DLC and bytes. Ask 3 for a matching serial capture if the parser rejects it.
- Give 4 the raw RPM calculation. If the payload agrees and the gauge does not, check scaling together.
- Bring the firmware build result and a five-row scene checklist. Mark hardware observations pending until actually seen.

**Likely question** — Why send a status line when no frame arrives? It lets the driver distinguish a quiet vehicle from a silent adapter. The watchdog sees valid status lines even when the car sends no new data.
