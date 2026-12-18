"""CarTap dashboard server.

Reads CAN frames from a SocketCAN interface (default can0), decodes them with
the Toyota DBC and serves a web page that asks for the latest state ten times
a second.

Modes:
- Live (default, ``--iface can0``): a background thread reads raw CAN frames
  from Linux with a plain ``AF_CAN`` socket, the same way candump does.
- Simulation (``--sim``): a background thread runs ``feed.car_physics.CarPhysics``
  instead, and the browser controls (scenes, pedals, steering) are accepted.
  This mode bypasses the kernel driver, so it is never kernel evidence.

HTTP routes:
- ``GET /`` and the other files in ``web/``
- ``GET /api/state``: latest decoded telemetry as JSON
- ``POST /api/control``: one simulation command (refused with 403 in live mode)

Standard library only.
"""

from __future__ import annotations

import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import socket
import struct
import sys
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

# Ensure repo root is importable when invoked directly as `python dashboard/server.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.dbc.car_systems import (  # noqa: E402
    SYSTEMS,
    SimpleDBC,
    decode_frame,
    load_default_dbc,
)


WEB_DIR = Path(__file__).resolve().parent / "web"
CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}

# Linux SocketCAN constants (identical across Linux architectures)
CAN_EFF_FLAG = 0x80000000
CAN_RTR_FLAG = 0x40000000
CAN_ERR_FLAG = 0x20000000
CAN_FRAME_FMT = "=IB3x8s"  # struct can_frame: can_id (u32), can_dlc (u8), pad[3], data[8]
CAN_FRAME_SIZE = struct.calcsize(CAN_FRAME_FMT)


CORNERS = ("fl", "fr", "rl", "rr")
GEAR_CODE_TO_STR = {
    32: "P",
    16: "R",
    8: "N",
    0: "D",
    1: "S",
}
TURN_CODE_TO_STR = {
    3: "none",
    2: "right",
    1: "left",
}


def parse_raw_can_frame(raw_bytes: bytes) -> Optional[Tuple[int, int, bytes]]:
    """Unpack a 16-byte Linux struct can_frame.

    Returns ``None`` for SocketCAN error frames (``CAN_ERR_FLAG``) or RTR
    frames (``CAN_RTR_FLAG``), and returns ``(clean_can_id, dlc, data)``
    with ``CAN_EFF_FLAG``/``CAN_RTR_FLAG`` masked cleanly.
    """
    if len(raw_bytes) < CAN_FRAME_SIZE:
        return None
    raw_id, dlc, data8 = struct.unpack(CAN_FRAME_FMT, raw_bytes[:CAN_FRAME_SIZE])
    if raw_id & CAN_ERR_FLAG:
        return None
    if raw_id & CAN_RTR_FLAG:
        return None
    is_eff = bool(raw_id & CAN_EFF_FLAG)
    clean_id = (raw_id & 0x1FFFFFFF) if is_eff else (raw_id & 0x7FF)
    clean_dlc = max(0, min(8, int(dlc)))
    return clean_id, clean_dlc, bytes(data8[:clean_dlc])


def detect_source() -> Dict[str, str]:
    """Find which serial port the driver is attached to, from the ldattach process.

    The driver itself only sees bytes on a serial port. ldattach is the process
    that attached line discipline 29 to that port, so its last argument names
    the port: /dev/ttyUSB* or /dev/ttyACM* is the ESP32's USB serial chip,
    /dev/pts/* is a virtual serial port made by socat (feed.py or the test script).
    """
    proc = Path("/proc")
    if not proc.is_dir():
        return {"kind": "unknown", "label": "Unknown (not Linux)", "port": ""}
    for pid_dir in proc.iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            args = (pid_dir / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        args = [a.decode("utf-8", "replace") for a in args if a]
        if not args or Path(args[0]).name != "ldattach" or "29" not in args:
            continue
        port = args[-1]
        try:
            real = str(Path(port).resolve())
        except OSError:
            real = port
        if real.startswith(("/dev/ttyUSB", "/dev/ttyACM")):
            return {"kind": "esp32", "label": "ESP32 board over USB", "port": real}
        if real.startswith("/dev/pts/"):
            return {"kind": "virtual", "label": "Virtual cable (feed.py)", "port": real}
        return {"kind": "serial", "label": "Serial port", "port": real}
    return {"kind": "none", "label": "No source attached to the driver", "port": ""}


class TelemetryStore:
    """Latest decoded frames, message rates and vehicle values (guarded by the server lock)."""

    def __init__(self, dbc: Optional[SimpleDBC] = None, sim_mode: bool = False, iface: str = "can0") -> None:
        self.dbc = dbc if dbc is not None else load_default_dbc()
        self.sim_mode = sim_mode
        self.iface = iface
        self.scene = "idle" if sim_mode else "live"
        self.can_state = "SIM" if sim_mode else "ACTIVE"
        self.error_frames_ignored = 0
        self.total_frames = 0
        self.source: Dict[str, str] = (
            {"kind": "sim", "label": "Simulated in the dashboard (no driver)", "port": ""}
            if sim_mode else detect_source()
        )
        self._source_checked = time.monotonic()

        self.vehicle: Dict[str, Any] = {
            "speed_kph": 0.0,
            "rpm": 0.0,
            "engine_running": False,
            "gear": "P",
            "sport_gear": 0,
            "sport_on": False,
            "econ_on": False,
            "steer_angle": 0.0,
            "steer_rate": 0.0,
            "brake_amount": 0,
            "brake_force": 0,
            "brake_pressed": False,
            "wheel_speeds": {"fl": 0.0, "fr": 0.0, "rl": 0.0, "rr": 0.0},
            "wheel_faults": {"fl": False, "fr": False, "rl": False, "rr": False},
            "doors": {"fl": False, "fr": False, "rl": False, "rr": False},
            "parking_brake": True,
            "seatbelt_unlatched": False,
            "meter_dimmed": False,
            "locked": True,
            "turn_signal": "none",
            "hazard": False,
            "climate_setpoint": 22,
            "ac_on": True,
            "ac_label": "22 C",
        }

        self._frames: Dict[int, Dict[str, Any]] = {}
        self._frame_times: Dict[int, Deque[float]] = {}
        self._system_times: Dict[str, Deque[float]] = {sys_name: deque() for sys_name in SYSTEMS}
        self._system_counts: Dict[str, int] = {sys_name: 0 for sys_name in SYSTEMS}
        self._system_last_seen: Dict[str, float] = {sys_name: 0.0 for sys_name in SYSTEMS}

    def ingest_frame(self, can_id: int, dlc: int, data: bytes, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        self.total_frames += 1

        decoded = decode_frame(can_id, data, dbc=self.dbc)
        sys_name = decoded["system"]
        msg_name = decoded["name"] or f"UNKNOWN_0x{can_id:03X}"
        signals = decoded["signals"]
        choices = decoded["choices"]

        self._system_counts[sys_name] = self._system_counts.get(sys_name, 0) + 1
        self._system_last_seen[sys_name] = ts
        sys_q = self._system_times.setdefault(sys_name, deque())
        sys_q.append(ts)

        prev = self._frames.get(can_id)
        padded = list(data[:8]) + [0] * max(0, 8 - len(data))
        prev_bytes = prev["bytes"] if prev else padded
        byte_heat = list(prev["byte_heat"]) if prev else [0.0] * 8
        for idx in range(8):
            if prev is not None and idx < dlc and padded[idx] != prev_bytes[idx]:
                byte_heat[idx] = ts

        id_q = self._frame_times.setdefault(can_id, deque())
        id_q.append(ts)

        self._frames[can_id] = {
            "id": can_id,
            "hex_id": f"0x{can_id:03X}",
            "name": msg_name,
            "system": sys_name,
            "dlc": dlc,
            "bytes": padded,
            "hex_bytes": [f"{padded[i]:02X}" if i < dlc else "--" for i in range(8)],
            "byte_heat": byte_heat,
            "signals": signals,
            "choices": choices,
            "count": (prev["count"] + 1) if prev else 1,
            "last_seen": ts,
        }

        self._update_vehicle(can_id, signals, choices)

    def _update_vehicle(self, can_id: int, sigs: Dict[str, Any], choices: Dict[str, str]) -> None:
        v = self.vehicle
        if can_id == 37:  # STEER_ANGLE_SENSOR
            ang = float(sigs.get("STEER_ANGLE", 0.0)) + float(sigs.get("STEER_FRACTION", 0.0))
            v["steer_angle"] = round(ang, 1)
            v["steer_rate"] = round(float(sigs.get("STEER_RATE", 0.0)), 1)
        elif can_id == 166:  # BRAKE
            v["brake_amount"] = int(sigs.get("BRAKE_AMOUNT", 0))
            v["brake_force"] = int(sigs.get("BRAKE_FORCE", 0))
        elif can_id == 170:  # WHEEL_SPEEDS
            v["wheel_speeds"] = {
                corner: round(float(sigs.get(f"WHEEL_SPEED_{corner.upper()}", 0.0)), 2)
                for corner in CORNERS
            }
            v["wheel_faults"] = {
                corner: bool(sigs.get(f"WHEEL_SPEED_{corner.upper()}_FAULT", 0))
                for corner in CORNERS
            }
        elif can_id == 180:  # SPEED
            v["speed_kph"] = round(float(sigs.get("SPEED", 0.0)), 2)
        elif can_id == 452:  # ENGINE_RPM
            v["rpm"] = round(float(sigs.get("RPM", 0.0)), 1)
            v["engine_running"] = bool(sigs.get("ENGINE_RUNNING", 0))
        elif can_id == 560:  # BRAKE_2
            v["brake_pressed"] = bool(sigs.get("BRAKE_PRESSED", 0))
        elif can_id == 898:  # AIR_CONDITIONER
            sp = int(sigs.get("CLIMATE_SET_POINT", 22))
            ac_state = int(sigs.get("AIR_CONDITIONER_STATE", 0))
            v["climate_setpoint"] = sp
            v["ac_on"] = (sp != 57) and (ac_state != 20)
            if "CLIMATE_SET_POINT" in choices:
                v["ac_label"] = choices["CLIMATE_SET_POINT"]
            elif not v["ac_on"]:
                v["ac_label"] = "OFF"
            else:
                v["ac_label"] = f"{sp} C"
        elif can_id == 956:  # GEAR_PACKET
            raw_gear = int(sigs.get("GEAR", 32))
            v["gear"] = choices.get("GEAR", GEAR_CODE_TO_STR.get(raw_gear, "P"))
            v["sport_on"] = bool(sigs.get("SPORT_ON", 0))
            v["sport_gear"] = int(sigs.get("SPORT_GEAR", 0)) if sigs.get("SPORT_GEAR_ON", 0) else 0
            v["econ_on"] = bool(sigs.get("ECON_ON", 0))
        elif can_id == 1556:  # BLINKERS_STATE
            raw_turn = int(sigs.get("TURN_SIGNALS", 3))
            v["turn_signal"] = choices.get("TURN_SIGNALS", TURN_CODE_TO_STR.get(raw_turn, "none"))
            v["hazard"] = bool(sigs.get("HAZARD_LIGHT", 0))
        elif can_id == 1568:  # BODY_CONTROL_STATE
            v["doors"] = {
                corner: bool(sigs.get(f"DOOR_OPEN_{corner.upper()}", 0))
                for corner in CORNERS
            }
            v["parking_brake"] = bool(sigs.get("PARKING_BRAKE", 0))
            v["seatbelt_unlatched"] = bool(sigs.get("SEATBELT_DRIVER_UNLATCHED", 0))
            v["meter_dimmed"] = bool(sigs.get("METER_DIMMED", 0))
        elif can_id == 1592:  # DOOR_LOCKS
            v["locked"] = (int(sigs.get("LOCK_STATUS", 0)) == 0)

    def _prune_window(self, q: Deque[float], now: float, window_s: float = 1.0) -> float:
        cutoff = now - window_s
        while q and q[0] < cutoff:
            q.popleft()
        return float(len(q)) / window_s

    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        ts = time.monotonic() if now is None else now
        if not self.sim_mode and time.monotonic() - self._source_checked >= 1.0:
            self.source = detect_source()  # re-check once a second
            self._source_checked = time.monotonic()
        systems_out: Dict[str, Any] = {}
        for sys_name in SYSTEMS:
            q = self._system_times[sys_name]
            hz = round(self._prune_window(q, ts), 1)
            last = self._system_last_seen.get(sys_name, 0.0)
            age_ms = int(round((ts - last) * 1000.0)) if last > 0 else None
            systems_out[sys_name] = {
                "count": self._system_counts.get(sys_name, 0),
                "hz": hz,
                "active": (age_ms is not None and age_ms < 600),
                "age_ms": age_ms,
            }

        frames_out: List[Dict[str, Any]] = []
        for can_id in sorted(self._frames):
            entry = self._frames[can_id]
            q = self._frame_times[can_id]
            hz = round(self._prune_window(q, ts), 1)
            hot_bytes = [
                (ts - h) < 0.45 if h > 0 else False
                for h in entry["byte_heat"]
            ]
            frames_out.append({
                "id": entry["id"],
                "hex_id": entry["hex_id"],
                "name": entry["name"],
                "system": entry["system"],
                "dlc": entry["dlc"],
                "hex_bytes": entry["hex_bytes"],
                "hot_bytes": hot_bytes,
                "signals": entry["signals"],
                "choices": entry["choices"],
                "count": entry["count"],
                "hz": hz,
            })

        return {
            "type": "telemetry",
            "sim_mode": self.sim_mode,
            "iface": self.iface,
            "scene": self.scene,
            "can_state": self.can_state,
            "source": self.source,
            "total_frames": self.total_frames,
            "error_frames_ignored": self.error_frames_ignored,
            "vehicle": self.vehicle,
            "systems": systems_out,
            "frames": frames_out,
        }


def _number(value: Any) -> float:
    """A finite number from a browser command, or ValueError."""
    if isinstance(value, bool):
        raise ValueError("expected a number")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError("expected a finite number")
    return num


def control_to_physics(cmd: Dict[str, Any]) -> Dict[str, Any]:
    """Translate the browser's control names into CarPhysics.set_control arguments."""
    kwargs: Dict[str, Any] = {}
    for key in ("throttle", "brake"):
        if key in cmd:
            kwargs[key] = _number(cmd[key])
    if "steer" in cmd:  # slider -1..1 -> steering wheel degrees
        kwargs["steer_angle"] = _number(cmd["steer"]) * 360.0
    if "climate_setpoint" in cmd:
        kwargs["climate_setpoint"] = int(_number(cmd["climate_setpoint"]))
    if "gear" in cmd:
        kwargs["gear"] = str(cmd["gear"])
    if "turn_signal" in cmd:
        kwargs["blinker"] = str(cmd["turn_signal"])
    if "hazard" in cmd:
        kwargs["hazards"] = bool(cmd["hazard"])
    if "locked" in cmd:
        kwargs["door_locked"] = bool(cmd["locked"])
    for key in ("parking_brake", "seatbelt_unlatched"):
        if key in cmd:
            kwargs[key] = bool(cmd[key])
    doors = cmd.get("doors")
    if isinstance(doors, dict):
        for corner, is_open in doors.items():
            if corner in CORNERS:
                kwargs[f"door_{corner}"] = bool(is_open)
    return kwargs


class CarTapDashboardServer:
    """One thread fills the TelemetryStore, another answers the browser."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8080,
        sim_mode: bool = False,
        iface: str = "can0",
        web_dir: Path = WEB_DIR,
    ) -> None:
        self.sim_mode = sim_mode
        self.iface = iface
        self.web_dir = web_dir.resolve()
        self.store = TelemetryStore(sim_mode=sim_mode, iface=iface)
        self.lock = threading.Lock()  # the reader thread and the web threads share the store
        self.physics: Any = None
        if sim_mode:
            from feed.car_physics import CarPhysics  # noqa: E402

            self.physics = CarPhysics()
            self._ingest_sim_frames()
        self._stop = threading.Event()
        self._httpd = ThreadingHTTPServer((host, port), _make_handler(self))
        self._httpd.daemon_threads = True

    @property
    def bound_port(self) -> int:
        return int(self._httpd.server_address[1])

    def start(self) -> None:
        reader = self._sim_loop if self.sim_mode else self._can_loop
        threading.Thread(target=reader, daemon=True).start()
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._httpd.shutdown()
        self._httpd.server_close()

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            return self.store.snapshot()

    def apply_command(self, cmd: Any) -> None:
        """Apply one browser command to the simulated car (ValueError if invalid)."""
        if not isinstance(cmd, dict):
            raise ValueError("command must be a JSON object")
        with self.lock:
            if cmd.get("type") == "scene":
                self.physics.trigger_scene(str(cmd.get("scene")))
            elif cmd.get("type") == "control":
                self.physics.set_control(**control_to_physics(cmd))
            else:
                raise ValueError("unknown command type")
            self.physics.step(0.02)
            self._ingest_sim_frames()

    def _ingest_sim_frames(self) -> None:
        """Send simulated frames through the same decoder as live CAN frames."""
        now = time.monotonic()
        self.store.scene = self.physics.active_scene
        for can_id, dlc, data in self.physics.encode_all_frames():
            self.store.ingest_frame(can_id, dlc, data, now=now)

    def _sim_loop(self) -> None:
        while not self._stop.is_set():
            with self.lock:
                self.physics.step(0.05)
                self._ingest_sim_frames()
            time.sleep(0.05)  # 20 Hz

    def _can_loop(self) -> None:
        """Read frames from the CAN interface; retry every 0.5 s while it is missing."""
        if not hasattr(socket, "AF_CAN"):
            self.store.can_state = "UNAVAILABLE"  # not Linux
            return
        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW) as sock:
                    sock.bind((self.iface,))
                    sock.settimeout(0.5)
                    self.store.can_state = "ACTIVE"
                    while not self._stop.is_set():
                        try:
                            raw = sock.recv(CAN_FRAME_SIZE)
                        except socket.timeout:
                            continue
                        parsed = parse_raw_can_frame(raw)
                        with self.lock:
                            if parsed is None:
                                self.store.error_frames_ignored += 1
                            else:
                                self.store.ingest_frame(*parsed)
            except OSError:  # interface missing or unplugged
                self.store.can_state = "DISCONNECTED"
                time.sleep(0.5)


def _make_handler(server: CarTapDashboardServer) -> type:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # keep the terminal quiet
            pass

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, obj: Any) -> None:
            self._send(status, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/api/state":
                self._send_json(200, server.snapshot())
                return
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            file = (server.web_dir / rel).resolve()
            if server.web_dir not in file.parents or not file.is_file():
                self._send(404, "text/plain; charset=utf-8", b"404 Not Found\n")
                return
            content_type = CONTENT_TYPES.get(file.suffix, "application/octet-stream")
            self._send(200, content_type, file.read_bytes())

        def do_POST(self) -> None:
            if self.path != "/api/control":
                self._send(404, "text/plain; charset=utf-8", b"404 Not Found\n")
                return
            if not server.sim_mode:
                self._send_json(403, {"error": "controls only work in --sim mode"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length > 65536:
                self._send_json(413, {"error": "command too large"})
                return
            try:
                server.apply_command(json.loads(self.rfile.read(length)))
            except (ValueError, TypeError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            self._send_json(200, server.snapshot())

    return Handler


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CarTap dashboard server")
    parser.add_argument("--iface", default="can0", help="SocketCAN interface name (e.g., can0, vcan0)")
    parser.add_argument("--sim", action="store_true", help="Simulate the car inside the server (no kernel)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    server = CarTapDashboardServer(host=args.host, port=args.port, sim_mode=args.sim, iface=args.iface)
    mode_desc = "SIMULATION" if args.sim else f"SocketCAN ({args.iface})"
    print(f"CarTap Dashboard starting on http://{args.host}:{server.bound_port} [{mode_desc}]")
    server.start()
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
