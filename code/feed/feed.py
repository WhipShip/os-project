#!/usr/bin/env python3
"""CarTap feed: plays the ESP32's part over a virtual serial cable.

Linux only (Ubuntu 26.04 VM). It writes 34-character lines into a serial
endpoint so the real cartap.ko driver receives them, and can inject faults
(--broken, --silence, --state) or read a real ESP32's lines (--read).
Uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# Allow running directly as `python feed/feed.py` from any working directory
_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from feed.car_physics import (  # noqa: E402
    SCENES,
    CarPhysics,
    compute_xor,
    format_status_line,
    format_wire_frame,
    parse_wire_line,
)

import termios
import tty

CAN_STATE_NAMES = {
    0: "ERROR-ACTIVE",
    1: "ERROR-WARNING",
    2: "ERROR-PASSIVE",
    3: "BUS-OFF",
}


def build_broken_burst() -> list[tuple[str, str]]:
    """Return exact deterministic 10-line malformed burst for driver counter checks.

    Returns list of (expected_counter_name, raw_wire_line):
    - 2x err_checksum
    - 2x err_dlc_or_id (valid XOR so precedence reaches step 5 range check)
    - 2x err_format
    - 2x err_short_or_prefix
    - 2x err_too_long
    """
    bad_id_body = "F,00000800,8,0000000000000000"
    bad_dlc_body = "F,000001C4,9,0000000000000000"
    bad_id_line = f"${bad_id_body},{compute_xor(bad_id_body):02X}\n"
    bad_dlc_line = f"${bad_dlc_body},{compute_xor(bad_dlc_body):02X}\n"

    return [
        ("err_checksum", "$F,000001C4,8,07D0120000000000,FF\n"),
        ("err_checksum", "$S,00000000,0,0000000000000000,00\n"),
        ("err_dlc_or_id", bad_id_line),
        ("err_dlc_or_id", bad_dlc_line),
        ("err_format", "$F,000001c4,8,07D0120000000000,54\n"),
        ("err_format", "$X,000001C4,8,07D0120000000000,42\n"),
        ("err_short_or_prefix", "$F,000001C4,8,07D0\n"),
        ("err_short_or_prefix", "XF,000001C4,8,07D0120000000000,54\n"),
        ("err_too_long", "$F,000001C4,8,07D0120000000000,54AABB\n"),
        ("err_too_long", "$F,000001C4,8,07D0120000000000,5400000000\n"),
    ]


class SerialPort:
    """A serial device, one end of a virtual serial pair, or stdout ("-")."""

    def __init__(self, path: str | None, baud: int = 921600) -> None:
        self.path = path
        self._fd: int | None = None
        if path is None or path == "-":
            return  # print lines to the terminal instead
        flags = os.O_RDWR | os.O_NOCTTY
        if not Path(path).exists():
            flags |= os.O_CREAT
        self._fd = os.open(path, flags, 0o666)
        if os.isatty(self._fd):
            self._configure_posix_tty(self._fd, baud)

    @staticmethod
    def _configure_posix_tty(fd: int, baud: int) -> None:
        """Raw bytes (no echo, no line editing, no CR/LF changes) at the given speed."""
        tty.setraw(fd)
        speed = getattr(termios, f"B{baud}", None)
        if speed is not None:
            attrs = termios.tcgetattr(fd)
            attrs[4] = attrs[5] = speed
            termios.tcsetattr(fd, termios.TCSANOW, attrs)

    def write_line(self, line: str) -> None:
        if self._fd is None:
            sys.stdout.write(line)
            sys.stdout.flush()
            return
        view = memoryview(line.encode("ascii"))
        while view:
            written = os.write(self._fd, view)
            if written <= 0:
                break
            view = view[written:]

    def read_chunk(self, size: int = 256) -> bytes:
        if self._fd is None:
            return b""
        rlist, _, _ = select.select([self._fd], [], [], 0.05)
        if not rlist:
            return b""
        return os.read(self._fd, size)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


class AutoAttachSession:
    """Manages socat PTY pair + ldattach N_DEVELOPMENT (29) on Linux."""

    def __init__(self, baud: int = 921600) -> None:
        self.baud = baud
        self.socat_proc: subprocess.Popen[str] | None = None
        self.ldattach_proc: subprocess.Popen[str] | None = None
        self.sim_pty: str | None = None
        self.kern_pty: str | None = None

    def start(self) -> str:
        if shutil.which("socat") is None:
            raise RuntimeError("socat not found in PATH")
        ldattach_bin = shutil.which("ldattach")
        if not ldattach_bin:
            raise RuntimeError("ldattach missing from PATH (install util-linux-extra on Ubuntu)")

        self.socat_proc = subprocess.Popen(
            ["socat", "-d", "-d", "pty,raw,echo=0", "pty,raw,echo=0"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert self.socat_proc.stderr is not None

        ptys: list[str] = []
        deadline = time.monotonic() + 5.0
        while len(ptys) < 2 and time.monotonic() < deadline:
            line = self.socat_proc.stderr.readline()
            if not line:
                if self.socat_proc.poll() is not None:
                    break
                continue
            m = re.search(r"PTY is (/dev/\S+)", line)
            if m:
                ptys.append(m.group(1))

        if len(ptys) < 2:
            self.stop()
            raise RuntimeError("Failed to create socat PTY pair")

        self.sim_pty, self.kern_pty = ptys[0], ptys[1]
        self.ldattach_proc = subprocess.Popen(
            [ldattach_bin, "-d", "-s", str(self.baud), "29", self.kern_pty],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )

        # Wait briefly for can0 registration and bring up if possible
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if Path("/sys/class/net/can0").exists():
                subprocess.run(
                    ["ip", "link", "set", "can0", "up"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
                break
            time.sleep(0.1)

        return self.sim_pty

    def stop(self) -> None:
        for proc in (self.ldattach_proc, self.socat_proc):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self.ldattach_proc = None
        self.socat_proc = None


class _KeyReader:
    """Reads single key presses (including F1-F3) without waiting for Enter."""

    def __init__(self) -> None:
        self._old_termios = None

    def __enter__(self) -> "_KeyReader":
        if sys.stdin.isatty():
            fd = sys.stdin.fileno()
            self._old_termios = termios.tcgetattr(fd)
            tty.setcbreak(fd)
        return self

    def __exit__(self, *args: object) -> None:
        if self._old_termios is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_termios)
            self._old_termios = None

    def poll_key(self) -> str | None:
        if not sys.stdin.isatty():
            return None
        rlist, _, _ = select.select([sys.stdin], [], [], 0.0)
        if not rlist:
            return None
        ch = os.read(sys.stdin.fileno(), 1).decode("latin-1")
        if ch != "\x1b":
            return ch
        # F1-F3 arrive as an escape character followed by a short sequence
        seq = ""
        for _ in range(5):
            r2, _, _ = select.select([sys.stdin], [], [], 0.01)
            if not r2:
                break
            seq += os.read(sys.stdin.fileno(), 1).decode("latin-1")
        if not seq:
            return "ESC"
        if seq in ("OP", "[11~"):
            return "F1"
        if seq in ("OQ", "[12~"):
            return "F2"
        if seq in ("OR", "[13~"):
            return "F3"
        return None


def _emit_physics_tick(
    transport: SerialPort,
    physics: CarPhysics,
    include_unknown: bool | None = None,
) -> None:
    for can_id, dlc, data in physics.encode_all_frames(include_unknown=include_unknown):
        transport.write_line(format_wire_frame("F", can_id, dlc, data))


def run_broken(transport: SerialPort) -> int:
    """Emit the 10-line malformed burst and print expected ethtool -S increments."""
    burst = build_broken_burst()
    expected: dict[str, int] = {}
    for counter, line in burst:
        transport.write_line(line)
        expected[counter] = expected.get(counter, 0) + 1
        time.sleep(0.005)

    sys.stderr.write("Sent 10 malformed wire lines. Expected `ethtool -S can0` increments:\n")
    for k in (
        "err_checksum",
        "err_dlc_or_id",
        "err_format",
        "err_short_or_prefix",
        "err_too_long",
    ):
        sys.stderr.write(f"  {k}: +{expected.get(k, 0)}\n")
    return 0


def run_scene(
    transport: SerialPort,
    scene: str,
    duration: float | None,
    state_override: int | None,
    drops_override: int,
) -> int:
    physics = CarPhysics()
    scene_idx = 0
    physics.trigger_scene(SCENES[0] if scene == "cycle" else scene)

    dt = 0.02
    start = time.monotonic()
    last_status = -1.0
    last_cycle = start
    can_state = 0 if state_override is None else state_override

    while True:
        now = time.monotonic()
        if duration is not None and (now - start) >= duration:
            break

        if scene == "cycle" and (now - last_cycle) >= 6.0:
            scene_idx = (scene_idx + 1) % len(SCENES)
            physics.trigger_scene(SCENES[scene_idx])
            last_cycle = now

        physics.step(dt)
        _emit_physics_tick(transport, physics)

        if last_status < 0.0 or (now - last_status) >= 0.5:
            transport.write_line(format_status_line(drops_override, can_state))
            last_status = now

        elapsed_step = time.monotonic() - now
        if elapsed_step < dt:
            time.sleep(dt - elapsed_step)

    return 0


def run_silence(
    transport: SerialPort,
    silence_sec: float,
    state: int,
    drops: int,
) -> int:
    physics = CarPhysics()
    physics.trigger_scene("idle")
    # Arm watchdog with valid traffic
    transport.write_line(format_status_line(drops, state))
    _emit_physics_tick(transport, physics, include_unknown=False)
    time.sleep(0.05)

    sys.stderr.write(f"Pausing serial output for {silence_sec:.2f} s...\n")
    time.sleep(max(0.0, silence_sec))

    # Resume valid traffic to recover carrier
    transport.write_line(format_status_line(drops, state))
    _emit_physics_tick(transport, physics, include_unknown=False)
    sys.stderr.write("Resumed serial output.\n")
    return 0


def run_interactive(
    transport: SerialPort,
    initial_state: int = 0,
    initial_drops: int = 0,
) -> int:
    physics = CarPhysics()
    physics.trigger_scene("idle")
    can_state = initial_state
    drops = initial_drops
    dt = 0.02
    last_status = -1.0
    last_hud = 0.0
    last_throttle_key = 0.0
    last_brake_key = 0.0
    last_steer_key = 0.0
    notice = "Ready"

    print(
        "\nCarTap Live Interactive Cockpit (50 Hz)\n"
        "  W/S: Throttle/Brake  A/D: Steer  Q/E/H: Left/Right/Hazards\n"
        "  P/R/N/G: Gear (G toggles D/S)  Space: Handbrake  1-4: Doors  L: Lock  B: Belt\n"
        "  5-9: Scenes (5=idle 6=accel 7=brake 8=turn 9=doors)\n"
        "  F1: Broken burst  F2: Cycle CAN state  F3: 1.5s Silence  ESC/Ctrl-C: Quit\n",
        flush=True,
    )

    with _KeyReader() as keys:
        while True:
            now = time.monotonic()
            key = keys.poll_key()
            if key is not None:
                key = key.upper()
                if key in ("ESC", "\x03"):
                    break
                if key in ("W", "UP"):
                    physics.set_control(
                        throttle=min(1.0, physics.throttle + 0.18),
                        brake=0.0,
                    )
                    last_throttle_key = now
                elif key in ("S", "DOWN"):
                    physics.set_control(
                        brake=min(1.0, physics.brake + 0.25),
                        throttle=0.0,
                    )
                    last_brake_key = now
                elif key in ("A", "LEFT"):
                    physics.set_control(steer_angle=physics.steer_angle - 30.0)
                    last_steer_key = now
                elif key in ("D", "RIGHT"):
                    physics.set_control(steer_angle=physics.steer_angle + 30.0)
                    last_steer_key = now
                elif key in ("Q", "E"):
                    direction = "left" if key == "Q" else "right"
                    physics.set_control(blinker="none" if physics.blinker == direction else direction)
                elif key == "H":
                    physics.set_control(hazards=not physics.hazards)
                elif key in ("P", "N"):
                    physics.set_control(gear=key)
                elif key == "R":
                    physics.set_control(gear="R", parking_brake=False)
                elif key == "G":
                    nxt_g = "S" if physics.gear == "D" else "D"
                    physics.set_control(gear=nxt_g, parking_brake=False)
                elif key == " ":
                    physics.set_control(parking_brake=not physics.parking_brake)
                elif key == "1":
                    physics.set_control(door_fl=not physics.door_fl)
                elif key == "2":
                    physics.set_control(door_fr=not physics.door_fr)
                elif key == "3":
                    physics.set_control(door_rl=not physics.door_rl)
                elif key == "4":
                    physics.set_control(door_rr=not physics.door_rr)
                elif key == "L":
                    physics.set_control(door_locked=not physics.door_locked)
                elif key == "B":
                    physics.set_control(seatbelt_unlatched=not physics.seatbelt_unlatched)
                elif key in ("5", "6", "7", "8", "9"):
                    sc = SCENES[int(key) - 5]
                    physics.trigger_scene(sc)
                    notice = f"Scene -> {sc}"
                elif key == "F1":
                    run_broken(transport)
                    notice = "Sent F1 broken burst (10 malformed lines)"
                elif key == "F2":
                    can_state = (can_state + 1) % 4
                    transport.write_line(format_status_line(drops, can_state))
                    notice = f"F2 CAN state -> {can_state} ({CAN_STATE_NAMES[can_state]})"
                elif key == "F3":
                    notice = "F3 1.5s silence..."
                    sys.stdout.write(f"\r{notice:<78}\n")
                    sys.stdout.flush()
                    time.sleep(1.5)
                    transport.write_line(format_status_line(drops, can_state))
                    notice = "F3 resumed after 1.5s silence"

            # Gentle key decay in manual mode
            if physics.active_scene == "manual":
                if (now - last_throttle_key) > 0.25 and physics.throttle > 0.0:
                    physics.throttle = max(0.0, physics.throttle - 0.8 * dt)
                if (now - last_brake_key) > 0.25 and physics.brake > 0.0:
                    physics.brake = max(0.0, physics.brake - 1.5 * dt)
                if (now - last_steer_key) > 0.30 and abs(physics.steer_angle) > 0.5:
                    physics.steer_angle *= max(0.0, 1.0 - 2.5 * dt)

            physics.step(dt)
            _emit_physics_tick(transport, physics)

            if last_status < 0.0 or (now - last_status) >= 0.5:
                transport.write_line(format_status_line(drops, can_state))
                last_status = now

            if (now - last_hud) >= 0.1:
                doors = (
                    ("FL" if physics.door_fl else "--")
                    + ("FR" if physics.door_fr else "--")
                    + ("RL" if physics.door_rl else "--")
                    + ("RR" if physics.door_rr else "--")
                )
                hud = (
                    f"SPD:{physics.speed_kph:5.1f}km/h  RPM:{physics.rpm:4.0f}  "
                    f"G:{physics.gear}{physics.auto_gear if physics.gear in ('D','S') else ' '}  "
                    f"STR:{physics.steer_angle:+5.0f}deg  "
                    f"BRK:{int(physics.brake*100):3d}%  "
                    f"DRS:[{doors}]  ST:{can_state}  {notice}"
                )
                sys.stdout.write(f"\r{hud[:110]:<110}")
                sys.stdout.flush()
                last_hud = now

            step_elapsed = time.monotonic() - now
            if step_elapsed < dt:
                time.sleep(dt - step_elapsed)

    sys.stdout.write("\n")
    return 0


def run_reader(port: str, baud: int, duration: float | None) -> int:
    """Read live $F/$E/$S lines from ESP32 or PTY and display stats."""
    transport = SerialPort(port, baud=baud)
    frames_ok = 0
    status_ok = 0
    parse_errors = 0
    last_state = 0
    last_drops = 0
    seen_ids: dict[int, int] = {}
    buf = bytearray()
    start = time.monotonic()
    last_render = 0.0

    try:
        while True:
            now = time.monotonic()
            if duration is not None and (now - start) >= duration:
                break

            chunk = transport.read_chunk(512)
            if chunk:
                buf.extend(chunk)
                while b"\n" in buf:
                    nl_idx = buf.index(b"\n")
                    raw_line = bytes(buf[: nl_idx + 1])
                    del buf[: nl_idx + 1]
                    res, payload = parse_wire_line(raw_line)
                    if res == "CARTAP_OK_FRAME" and payload is not None:
                        frames_ok += 1
                        cid = int(payload["id"])
                        seen_ids[cid] = seen_ids.get(cid, 0) + 1
                    elif res == "CARTAP_OK_STATUS" and payload is not None:
                        status_ok += 1
                        last_state = int(payload["can_state"])
                        last_drops = int(payload["drops"])
                    else:
                        parse_errors += 1

            if (now - last_render) >= 0.25:
                last_render = now
                state_name = CAN_STATE_NAMES.get(last_state, str(last_state))
                id_summary = " ".join(f"{cid:03X}:{cnt}" for cid, cnt in sorted(seen_ids.items())[:8])
                sys.stdout.write(
                    f"\n--- CarTap Reader ({port}) ---\n"
                    f"Frames:{frames_ok}  Status:{status_ok} ({state_name}, drops={last_drops})  "
                    f"Errors:{parse_errors}\n"
                    f"IDs: {id_summary}\n"
                )
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        transport.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="CarTap live interactive car simulator, fault injector, and serial monitor."
    )
    p.add_argument("--port", help="Target serial port or virtual serial endpoint (e.g. /dev/pts/3)")
    p.add_argument("--baud", type=int, default=921600, help="Baud rate (default: 921600)")
    p.add_argument(
        "--interactive",
        action="store_true",
        help="Run live 50 Hz keyboard driving cockpit",
    )
    p.add_argument(
        "--auto-attach",
        action="store_true",
        help="On Linux, spawn socat PTY pair + ldattach N_DEVELOPMENT (29)",
    )
    p.add_argument(
        "--scene",
        choices=[*SCENES, "cycle"],
        help="Run a preset scene or cycle through all 5 scenes",
    )
    p.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Optional finite run duration in seconds",
    )
    p.add_argument(
        "--broken",
        action="store_true",
        help="Emit deterministic malformed frames to verify ethtool -S counters",
    )
    p.add_argument(
        "--silence",
        type=float,
        default=None,
        help="Pause serial output for <sec> seconds to test 1 s silence watchdog",
    )
    p.add_argument(
        "--state",
        type=int,
        choices=[0, 1, 2, 3],
        default=None,
        help="Emit $S CAN state (0=ACTIVE,1=WARN,2=PASSIVE,3=BUS-OFF)",
    )
    p.add_argument(
        "--drops",
        type=int,
        default=None,
        help="ESP32 drop counter value for $S status frames",
    )
    p.add_argument(
        "--read",
        metavar="PORT",
        help="Read live $F/$E/$S frames from ESP32/PTY and print stats",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.read:
        return run_reader(args.read, args.baud, args.duration)

    auto_session: AutoAttachSession | None = None
    transport: SerialPort | None = None

    def _sig_handler(signum: int, frame: object) -> None:
        raise KeyboardInterrupt()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        target_port = args.port
        if args.auto_attach:
            auto_session = AutoAttachSession(baud=args.baud)
            target_port = auto_session.start()
            sys.stderr.write(
                f"Auto-attached: sim_pty={target_port}, kern_pty={auto_session.kern_pty}\n"
            )

        transport = SerialPort(target_port, baud=args.baud)
        drops = args.drops or 0
        state = args.state or 0
        if args.broken:
            return run_broken(transport)
        if args.silence is not None:
            return run_silence(transport, args.silence, state, drops)
        if args.interactive:
            return run_interactive(transport, state, drops)
        if args.scene is None and (args.state is not None or args.drops is not None):
            transport.write_line(format_status_line(drops, state))
            return 0
        return run_scene(transport, args.scene or "idle", args.duration, state, drops)
    except KeyboardInterrupt:
        return 0
    finally:
        if transport is not None:
            transport.close()
        if auto_session is not None:
            auto_session.stop()


if __name__ == "__main__":
    raise SystemExit(main())
