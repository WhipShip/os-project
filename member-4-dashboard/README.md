# 4 | From CAN bytes to gauges and a presentation

> **Your files:** [video](video.mp4) (about 2 min) · [visual guide](guide.html) (download and open in a browser) · [agent handoff](agent-handoff.md) · [full code](../code)

[Team rehearsal](../code/docs/team/README.md) · [Agent handoff](agent-handoff.md)

**You make the driver's output understandable.** Your server reads the same interface as `candump`. It converts numeric fields into measurements, keeps the latest values and sends a live view to browsers. Your strongest proof is a raw frame and the corresponding dashboard value on the same screen.

## Decode a measurement by hand

Start with the sample passed from 1 to 2. The ID is hexadecimal `1C4`, decimal 452. In [the DBC](../code/dashboard/dbc/toyota_corolla_opendbc.dbc), a text file describing how to read CAN payloads, search for `BO_ 452` and the following `SG_ RPM`. The RPM signal uses the first two bytes, high byte first. The raw value is `7 × 256 + 208 = 2000`. Multiply by 0.78125 to get **1,562.5 RPM**. This is a known test vector. A changing live scene will show different values.

```bash
python3 -c 'from dashboard.dbc.car_systems import decode_frame; print(decode_frame(452,bytes.fromhex("07D0120000000000")))'
```

Look for `ENGINE_RPM`, `Engine` and `1562.5`. Then find ID 560 in the DBC. Its length is seven even though member 1 prints eight padded bytes on the serial link.

## Follow the code

1. In [server.py](../code/dashboard/server.py), `CarTapDashboardServer.start` chooses a source. Live mode opens a Linux CAN socket on the interface, the same way `candump` does. Simulation generates frames inside the server. Both feed `TelemetryStore.ingest_frame`.
2. In [car_systems.py](../code/dashboard/dbc/car_systems.py), `DBCSignal.extract_raw` extracts bits. `decode` applies scale and offset. `decode_frame` returns signals, labels and a category. Find the ID mapping for Engine, Brakes, Steering, Gearbox, Body and Climate. Leave unmapped data visible under Unknown.

The **DATA SOURCE** banner under the header shows where can0's data comes from. Green `ESP32 board over USB` means the driver is attached to `/dev/ttyUSB*`. Amber `Virtual cable (feed.py)` means it is attached to a virtual serial port (`/dev/pts/*`). Red `Simulated in the dashboard (no driver)` means `--sim`, which never counts as kernel evidence. The server finds this from the `ldattach` process (`detect_source` in `server.py`) and checks again every second.
3. Back in `server.py`, `_update_vehicle` updates the gauge values. `snapshot` contains `sim_mode`, `iface`, `total_frames`, `vehicle`, `systems` and `frames`. The browser asks for it ten times a second with `GET /api/state`, and the server answers with that JSON.
4. Follow `poll` → `renderTelemetry` → `updateGauge` in [app.js](../code/dashboard/web/app.js). Match element IDs in [index.html](../code/dashboard/web/index.html). Layout belongs in [style.css](../code/dashboard/web/style.css). Browser controls go to `POST /api/control` and only work in simulation. In live mode the server answers 403, so a live dashboard can never write frames to the vehicle.

## Test in two stages

**Stage 1 · independent practice.** Run from the project root. These commands use the supplied decoder and in-process simulation.

```bash
python3 -m unittest -v tests.test_wire_and_dbc.TestDBCAndCarPhysics tests.test_dashboard_server
python3 dashboard/server.py --sim
```

Open [localhost](http://127.0.0.1:8080/) on the same machine. Select accelerate, brake, turn and doors in order. Check the relevant gauge, brake indicator, steering and door display. Check the frame table as well. Try the steering arrows and release them. Stop this server with Ctrl+C to free port 8080.

**Stage 2 · integration.** Have 3 start Terminal A. Have 2 show `candump can0`. Run `python3 dashboard/server.py --iface can0` in C and reopen the page inside Ubuntu. Open [http://127.0.0.1:8080/api/state](http://127.0.0.1:8080/api/state) in a second tab and refresh it a few times. Confirm `sim_mode` is false, `iface` is `can0` and `total_frames` rises. Ask 1 to switch scenes. Stopping `candump` should leave the dashboard updating.

| Symptom | First check | Next owner |
|---|---|---|
| No data in either reader | Interface up, feed running and RX counters increasing | 3 then 2 |
| Raw frames visible but no gauge | Match ID, byte length, byte order and DBC factor | 4 with 1 |
| JSON correct but display stale | Inspect browser errors, element IDs and rendering | 4 |
| UI moves without the driver | Inspect `sim_mode` and server command | 4 |

## Present the proof

Open [the offline slides](../code/docs/presentation.html) before the demo. Use the packet diagram, wire example and black-box view as supporting illustrations. Use [the team clock](../code/docs/team/README.md#ten-minutes-at-the-desk) for equal speaking time and [the runbook](../code/docs/DEMO_RUNBOOK.md) for extra commands. Have each teammate approve their technical claim. Rehearse twice, including one run using virtual serial.

**Deliver** a decoded example, a live screenshot showing source and changing data, the test summary and a timed speaking order. Explain why the DBC stays outside Linux. A different vehicle can use a new decoder without replacing the transport driver.
