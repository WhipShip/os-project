"""Pure-stdlib Toyota Corolla vehicle physics and CAN frame encoders.

Implements:
- Exact 34-character ASCII wire protocol helpers ($F, $E, $S) matching
  the validation order in module/cartap_proto.h.
- A deliberately simple car model: throttle speeds up, brake slows down,
  a speed table picks the automatic gear and RPM follows speed and gear.
  It only has to produce believable numbers for the demo.
- Toyota CAN encoders for the dashboard DBC.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

SCENES: tuple[str, ...] = ("idle", "accelerate", "brake", "turn", "doors")

_HEX_UPPER = frozenset("0123456789ABCDEF")

_GEAR_CAN_VALUE: dict[str, int] = {
    "D": 0,
    "S": 1,
    "N": 8,
    "R": 16,
    "P": 32,
}

# Speeds (km/h) at which the automatic gearbox moves up one gear.
_UPSHIFT_KPH: tuple[float, ...] = (20.0, 40.0, 65.0, 95.0, 130.0)


def _clamp(val: float, lo: float, hi: float) -> float:
    if not math.isfinite(val):
        return lo
    return lo if val < lo else (hi if val > hi else val)


def compute_xor(body: str | bytes | bytearray) -> int:
    """Compute byte-wise XOR over the 29-byte body slice (indices 1..29)."""
    if isinstance(body, str):
        raw = body.encode("latin-1")
    else:
        raw = bytes(body)
    acc = 0
    for b in raw:
        acc ^= b
    return acc & 0xFF


def format_wire_frame(
    frame_type: str,
    can_id: int,
    dlc: int,
    data_bytes: bytes | bytearray | list[int] | tuple[int, ...],
) -> str:
    """Format a 34-character $F or $E wire line with uppercase hex and XOR."""
    if frame_type not in ("F", "E"):
        raise ValueError(f"Unsupported frame_type {frame_type!r}; expected 'F' or 'E'")
    if frame_type == "F" and not (0 <= can_id <= 0x7FF):
        raise ValueError(f"Standard 11-bit CAN ID out of range: {can_id:#x}")
    if frame_type == "E" and not (0 <= can_id <= 0x1FFFFFFF):
        raise ValueError(f"Extended 29-bit CAN ID out of range: {can_id:#x}")
    if not (0 <= dlc <= 8):
        raise ValueError(f"Invalid DLC {dlc}; expected 0..8")

    raw = bytes(int(b) & 0xFF for b in data_bytes)
    padded = bytearray(8)
    copy_len = min(dlc, len(raw))
    padded[:copy_len] = raw[:copy_len]

    data_hex = padded.hex().upper()
    body = f"{frame_type},{can_id:08X},{dlc:1X},{data_hex}"
    csum = compute_xor(body)
    return f"${body},{csum:02X}\n"


def format_status_line(drops: int, can_state: int) -> str:
    """Format a 34-character $S status heartbeat wire line."""
    if not (0 <= can_state <= 3):
        raise ValueError(f"Invalid CAN state {can_state}; expected 0..3")
    body = f"S,{drops & 0xFFFFFFFF:08X},{can_state:1X},0000000000000000"
    csum = compute_xor(body)
    return f"${body},{csum:02X}\n"


def _is_upper_hex(text: str) -> bool:
    return all(ch in _HEX_UPPER for ch in text)


def parse_wire_line(line: str | bytes | bytearray) -> tuple[str, dict[str, Any] | None]:
    """Parse one 34-char wire line using exact SPEC.md Section 3 precedence.

    Precedence:
    1. Length > 33 before '\\n' -> CARTAP_ERR_TOO_LONG
    2. Length != 33 before '\\n' or buf[0] != '$' -> CARTAP_ERR_SHORT_OR_PREFIX
    3. Commas at 2,11,13,30; valid type in {F,E,S}; uppercase hex -> CARTAP_ERR_FORMAT
    4. XOR(1..29) == hex(31..32) -> CARTAP_ERR_CHECKSUM
    5. ID / DLC / state bounds -> CARTAP_ERR_DLC_OR_ID
    """
    if isinstance(line, (bytes, bytearray)):
        text = bytes(line).decode("latin-1")
    else:
        text = line

    if text.endswith("\n"):
        raw = text[:-1]
    else:
        raw = text

    # 1. Too long
    if len(raw) > 33:
        return ("CARTAP_ERR_TOO_LONG", None)

    # 2. Short or missing '$' prefix
    if len(raw) != 33 or raw[0] != "$":
        return ("CARTAP_ERR_SHORT_OR_PREFIX", None)

    # 3. Delimiters, frame type, strict uppercase hex
    if raw[2] != "," or raw[11] != "," or raw[13] != "," or raw[30] != ",":
        return ("CARTAP_ERR_FORMAT", None)

    ftype = raw[1]
    if ftype not in ("F", "E", "S"):
        return ("CARTAP_ERR_FORMAT", None)

    id_str = raw[3:11]
    len_str = raw[12]
    data_str = raw[14:30]
    csum_str = raw[31:33]

    if not (
        _is_upper_hex(id_str)
        and _is_upper_hex(len_str)
        and _is_upper_hex(data_str)
        and _is_upper_hex(csum_str)
    ):
        return ("CARTAP_ERR_FORMAT", None)

    # 4. XOR checksum
    expected_xor = compute_xor(raw[1:30])
    actual_xor = int(csum_str, 16)
    if expected_xor != actual_xor:
        return ("CARTAP_ERR_CHECKSUM", None)

    # 5. Range checks
    id_val = int(id_str, 16)
    l_val = int(len_str, 16)
    data_bytes = bytes.fromhex(data_str)

    if ftype == "F":
        if id_val > 0x7FF or l_val > 8:
            return ("CARTAP_ERR_DLC_OR_ID", None)
        return (
            "CARTAP_OK_FRAME",
            {
                "type": "F",
                "id": id_val,
                "extended": False,
                "dlc": l_val,
                "data": data_bytes[:l_val],
                "raw_data": data_bytes,
            },
        )

    if ftype == "E":
        if id_val > 0x1FFFFFFF or l_val > 8:
            return ("CARTAP_ERR_DLC_OR_ID", None)
        return (
            "CARTAP_OK_FRAME",
            {
                "type": "E",
                "id": id_val,
                "extended": True,
                "dlc": l_val,
                "data": data_bytes[:l_val],
                "raw_data": data_bytes,
            },
        )

    # ftype == "S" (the only type left after the checks above)
    if l_val > 3:
        return ("CARTAP_ERR_DLC_OR_ID", None)
    return (
        "CARTAP_OK_STATUS",
        {
            "type": "S",
            "drops": id_val,
            "can_state": l_val,
        },
    )


@dataclass
class CarPhysics:
    """Simple simulated Toyota Corolla and its CAN frame encoders."""

    speed_kph: float = 0.0
    rpm: float = 750.0
    engine_running: bool = True
    throttle: float = 0.0
    brake: float = 0.0
    brake_force_n: float = 0.0
    brake_pressed: bool = False
    gear: str = "P"
    auto_gear: int = 1
    econ_on: bool = False
    steer_angle: float = 0.0
    steer_rate: float = 0.0
    blinker: str = "none"
    blinker_button: bool = False
    hazards: bool = False
    door_fl: bool = False
    door_fr: bool = False
    door_rl: bool = False
    door_rr: bool = False
    door_locked: bool = True
    lock_changed: bool = False
    locked_via_keyfob: bool = False
    parking_brake: bool = True
    seatbelt_unlatched: bool = False
    meter_dimmed: bool = False
    climate_setpoint: int = 22
    ac_on: bool = True

    wheel_fr: float = 0.0
    wheel_fl: float = 0.0
    wheel_rr: float = 0.0
    wheel_rl: float = 0.0
    wheel_fault_fr: bool = False
    wheel_fault_fl: bool = False
    wheel_fault_rr: bool = False
    wheel_fault_rl: bool = False

    active_scene: str = "idle"
    scene_elapsed: float = 0.0
    speed_encoder: int = 0

    _unknown_accum: float = field(default=1.0, repr=False)
    _unknown_seq: int = field(default=0, repr=False)

    def trigger_scene(self, scene: str) -> None:
        """Activate one of the 5 preset scenes: idle, accelerate, brake, turn, doors."""
        if scene not in SCENES:
            raise ValueError(f"Unknown scene {scene!r}; expected one of {SCENES}")
        self.active_scene = scene
        self.scene_elapsed = 0.0

        self.parking_brake = scene in ("idle", "doors")
        self.gear = "P" if self.parking_brake else "D"
        self.throttle = self.brake = 0.0
        self.hazards = self.door_fl = scene == "doors"
        self.door_fr = self.door_rl = self.door_rr = False

        if scene in ("idle", "accelerate"):
            self.blinker = "none"
            self.door_locked = True
            self.seatbelt_unlatched = False

        if scene == "idle":
            self.steer_angle = self.steer_rate = 0.0
            self.speed_kph = 0.0
            self.rpm = 750.0
        elif scene == "accelerate":
            self.throttle = 0.78
        elif scene == "brake":
            self.brake = 0.85
            if self.speed_kph < 30.0:
                self.speed_kph = 85.0
        elif scene == "turn":
            self.throttle = 0.28
            if self.speed_kph < 20.0:
                self.speed_kph = 45.0
        elif scene == "doors":
            self.speed_kph = 0.0
            self.door_locked = False
            self.lock_changed = True
            self.seatbelt_unlatched = True

        self._update_derived_states()

    def set_control(self, **kwargs: Any) -> None:
        """Apply manual driving control overrides cleanly."""
        self.active_scene = "manual"
        if "gear" in kwargs:
            g = str(kwargs["gear"]).upper()
            if g in _GEAR_CAN_VALUE:
                self.gear = g
                if g == "P":
                    self.parking_brake = True
        if "throttle" in kwargs:
            v = float(kwargs["throttle"])
            self.throttle = _clamp(v if math.isfinite(v) else 0.0, 0.0, 1.0)
        if "brake" in kwargs:
            v = float(kwargs["brake"])
            self.brake = _clamp(v if math.isfinite(v) else 0.0, 0.0, 1.0)
        if "steer_angle" in kwargs:
            v = float(kwargs["steer_angle"])
            self.steer_angle = _clamp(v if math.isfinite(v) else 0.0, -500.0, 500.0)
        if "blinker" in kwargs:
            b = str(kwargs["blinker"]).lower()
            if b in ("none", "left", "right"):
                self.blinker = b
                self.blinker_button = b != "none"
        if "door_locked" in kwargs:
            new_lock = bool(kwargs["door_locked"])
            self.lock_changed = new_lock != self.door_locked
            self.door_locked = new_lock
        for attr in (
            "door_fl", "door_fr", "door_rl", "door_rr", "hazards", "parking_brake",
            "seatbelt_unlatched", "ac_on", "econ_on", "engine_running",
        ):
            if attr in kwargs:
                setattr(self, attr, bool(kwargs[attr]))
        if "climate_setpoint" in kwargs:
            val = int(kwargs["climate_setpoint"])
            self.climate_setpoint = val if val in (0, 55, 57) else int(_clamp(val, 5, 33))
        self._update_derived_states()

    def _apply_scene_profile(self, dt: float) -> None:
        t = self.scene_elapsed
        if self.active_scene == "idle":
            self.throttle = 0.0
            self.brake = 0.0
            self.steer_angle *= max(0.0, 1.0 - 4.0 * dt)
        elif self.active_scene == "accelerate":
            self.gear = "D"
            self.parking_brake = False
            self.brake = 0.0
            self.throttle = 0.80 if self.speed_kph < 115.0 else 0.0
            self.steer_angle *= max(0.0, 1.0 - 4.0 * dt)
        elif self.active_scene == "brake":
            self.gear = "D"
            self.parking_brake = False
            self.throttle = 0.0
            self.brake = 0.85
            if t > 5.0 and self.speed_kph < 0.5:
                # Restart braking pass if held in brake scene for long demo
                self.speed_kph = 85.0
                self.scene_elapsed = 0.0
        elif self.active_scene == "turn":
            self.gear = "D"
            self.parking_brake = False
            self.brake = 0.0
            self.throttle = 0.28 if self.speed_kph < 45.0 else 0.08
            self.steer_angle = 300.0 * math.sin(1.25 * t)
            if self.steer_angle > 35.0:
                self.blinker = "right"
            elif self.steer_angle < -35.0:
                self.blinker = "left"
            else:
                self.blinker = "none"
        elif self.active_scene == "doors":
            self.gear = "P"
            self.parking_brake = True
            self.throttle = 0.0
            self.brake = 0.0
            self.hazards = True
            self.seatbelt_unlatched = True
            phase = int(t) % 5
            self.door_fl = phase in (0, 4)
            self.door_fr = phase in (1, 4)
            self.door_rl = phase in (2, 4)
            self.door_rr = phase in (3, 4)
            self.door_locked = False

    def _update_derived_states(self) -> None:
        self.brake_pressed = self.brake > 0.05
        self.brake_force_n = round(self.brake * 8500.0, 1)

        # In a turn the outer wheels roll a little faster than the inner ones.
        # Positive steer_angle = right turn, so the left wheels are outside.
        diff = _clamp(self.steer_angle / 500.0, -1.0, 1.0) * 0.05 * self.speed_kph
        self.wheel_fl = max(0.0, self.speed_kph + diff)
        self.wheel_rl = max(0.0, self.speed_kph + diff * 0.8)
        self.wheel_fr = max(0.0, self.speed_kph - diff)
        self.wheel_rr = max(0.0, self.speed_kph - diff * 0.8)

    def step(self, dt: float) -> None:
        """Advance the simulated car by dt seconds."""
        if not math.isfinite(dt) or dt <= 0.0:
            return
        dt = min(dt, 0.2)
        self.scene_elapsed += dt
        self._unknown_accum += dt

        prev_steer = self.steer_angle
        if self.active_scene in SCENES:
            self._apply_scene_profile(dt)
        self.steer_rate = _clamp((self.steer_angle - prev_steer) / dt, -2000.0, 2000.0)

        # Speed in km/h: throttle adds up to 12 km/h per second, the brake removes
        # up to 30, rolling drag 1, and park or the handbrake hold the car still.
        can_drive = self.engine_running and self.gear in ("D", "S", "R")
        accel = self.throttle * 12.0 if can_drive else 0.0
        decel = self.brake * 30.0 + 1.0
        if self.parking_brake or self.gear == "P":
            decel += 20.0
        max_speed = 40.0 if self.gear == "R" else 210.0
        self.speed_kph = _clamp(self.speed_kph + (accel - decel) * dt, 0.0, max_speed)

        # Automatic gearbox: one gear up for every speed limit passed.
        self.auto_gear = 1
        if self.gear in ("D", "S"):
            self.auto_gear += sum(1 for limit in _UPSHIFT_KPH if self.speed_kph >= limit)

        # Engine RPM: idle, plus road speed divided by the gear, plus throttle.
        if not self.engine_running:
            target_rpm = 0.0
        elif self.gear in ("P", "N"):
            target_rpm = 750.0 + self.throttle * 3000.0
        else:
            target_rpm = 800.0 + self.speed_kph * 90.0 / self.auto_gear + self.throttle * 800.0
        target_rpm = min(target_rpm, 6500.0)
        self.rpm += (target_rpm - self.rpm) * min(1.0, 10.0 * dt)

        # ENCODER byte in the SPEED message: a counter that moves while driving.
        if self.speed_kph > 0.0:
            self.speed_encoder = (self.speed_encoder + 1) & 0xFF

        self._update_derived_states()

    def encode_steer(self) -> tuple[int, int, bytes]:
        """ID 37 (0x025) STEER_ANGLE_SENSOR, DLC 8."""
        data = bytearray(8)
        raw_angle = int(round(_clamp(self.steer_angle, -500.0, 500.0) / 1.5))
        raw_angle = max(-2048, min(2047, raw_angle))
        residual = _clamp(self.steer_angle - raw_angle * 1.5, -0.7, 0.7)
        raw_frac = max(-7, min(7, int(round(residual / 0.1))))
        raw_rate = max(-2000, min(2000, int(round(self.steer_rate))))

        angle_u = raw_angle & 0xFFF
        frac_u = raw_frac & 0xF
        rate_u = raw_rate & 0xFFF

        data[0] = (angle_u >> 8) & 0x0F
        data[1] = angle_u & 0xFF
        data[4] = ((frac_u & 0x0F) << 4) | ((rate_u >> 8) & 0x0F)
        data[5] = rate_u & 0xFF
        return (37, 8, bytes(data))

    def encode_brake(self) -> tuple[int, int, bytes]:
        """ID 166 (0x0A6) BRAKE, DLC 8."""
        data = bytearray(8)
        data[0] = int(round(_clamp(self.brake * 255.0, 0.0, 255.0))) & 0xFF
        data[2] = int(round(_clamp(self.brake_force_n / 40.0, 0.0, 255.0))) & 0xFF
        return (166, 8, bytes(data))

    def encode_wheel_speeds(self) -> tuple[int, int, bytes]:
        """ID 170 (0x0AA) WHEEL_SPEEDS, DLC 8."""
        data = bytearray(8)
        wheels = (
            (self.wheel_fault_fr, self.wheel_fr),
            (self.wheel_fault_fl, self.wheel_fl),
            (self.wheel_fault_rr, self.wheel_rr),
            (self.wheel_fault_rl, self.wheel_rl),
        )
        for idx, (fault, kph) in enumerate(wheels):
            raw = int(round((_clamp(kph, 0.0, 250.0) + 67.67) * 100.0))
            raw = max(0, min(0x7FFF, raw))
            b = idx * 2
            data[b] = ((1 if fault else 0) << 7) | ((raw >> 8) & 0x7F)
            data[b + 1] = raw & 0xFF
        return (170, 8, bytes(data))

    def encode_speed(self) -> tuple[int, int, bytes]:
        """ID 180 (0x0B4) SPEED, DLC 8 with Toyota checksum byte 7."""
        data = bytearray(8)
        data[4] = self.speed_encoder & 0xFF
        raw_speed = int(round(_clamp(self.speed_kph, 0.0, 250.0) * 100.0))
        raw_speed = max(0, min(0xFFFF, raw_speed))
        data[5] = (raw_speed >> 8) & 0xFF
        data[6] = raw_speed & 0xFF
        data[7] = (0xB4 + 8 + sum(data[:7])) & 0xFF
        return (180, 8, bytes(data))

    def encode_rpm(self) -> tuple[int, int, bytes]:
        """ID 452 (0x1C4) ENGINE_RPM, DLC 8."""
        data = bytearray(8)
        raw_rpm = int(round(self.rpm / 0.78125))
        raw_rpm = max(-32768, min(32767, raw_rpm))
        rpm_u = raw_rpm & 0xFFFF
        data[0] = (rpm_u >> 8) & 0xFF
        data[1] = rpm_u & 0xFF
        data[3] = 0x08 if self.engine_running else 0x00
        return (452, 8, bytes(data))

    def encode_brake2(self) -> tuple[int, int, bytes]:
        """ID 560 (0x230) BRAKE_2, DLC 7 (exact)."""
        data = bytearray(7)
        data[3] = 0x04 if self.brake_pressed else 0x00
        return (560, 7, bytes(data))

    def encode_climate(self) -> tuple[int, int, bytes]:
        """ID 898 (0x382) AIR_CONDITIONER, DLC 8."""
        data = bytearray(8)
        data[0] = self.climate_setpoint & 0x3F
        ac_state = 12 if self.ac_on else 20
        data[6] = ac_state & 0x7F
        return (898, 8, bytes(data))

    def encode_gear(self) -> tuple[int, int, bytes]:
        """ID 956 (0x3BC) GEAR_PACKET, DLC 8."""
        data = bytearray(8)
        gear_val = _GEAR_CAN_VALUE.get(self.gear, 32)
        sport_on = 1 if self.gear == "S" else 0
        drive_engaged = 1 if self.gear in ("D", "S", "R") else 0

        data[0] = (sport_on & 0x01) << 2
        data[1] = gear_val & 0x3F
        data[4] = ((self.auto_gear & 0x07) << 4) | ((sport_on & 0x01) << 1)
        data[5] = ((drive_engaged & 0x01) << 7) | (1 if self.econ_on else 0)
        return (956, 8, bytes(data))

    def encode_blinkers(self) -> tuple[int, int, bytes]:
        """ID 1556 (0x614) BLINKERS_STATE, DLC 8."""
        data = bytearray(8)
        turn_map = {"none": 3, "right": 2, "left": 1}
        turn_val = turn_map.get(self.blinker, 3)
        data[1] = 0x80 if self.blinker_button else 0x00
        data[3] = ((turn_val & 0x03) << 4) | (0x08 if self.hazards else 0x00)
        return (1556, 8, bytes(data))

    def encode_body(self) -> tuple[int, int, bytes]:
        """ID 1568 (0x620) BODY_CONTROL_STATE, DLC 8."""
        data = bytearray(8)
        data[4] = 0x40 if self.meter_dimmed else 0x00
        data[5] = (
            (0x04 if self.door_rl else 0)
            | (0x08 if self.door_rr else 0)
            | (0x10 if self.door_fr else 0)
            | (0x20 if self.door_fl else 0)
        )
        data[7] = (0x10 if self.parking_brake else 0) | (
            0x40 if self.seatbelt_unlatched else 0
        )
        return (1568, 8, bytes(data))

    def encode_door_locks(self) -> tuple[int, int, bytes]:
        """ID 1592 (0x638) DOOR_LOCKS, DLC 8."""
        data = bytearray(8)
        data[1] = 0x80 if self.lock_changed else 0x00
        unlocked_bit = 0x00 if self.door_locked else 0x10
        fob_bit = 0x80 if self.locked_via_keyfob else 0x00
        data[2] = unlocked_bit | fob_bit
        return (1592, 8, bytes(data))

    def encode_unknown(self) -> tuple[int, int, bytes]:
        """ID 1793 (0x701) periodic synthetic unmapped frame, DLC 8."""
        self._unknown_seq = (self._unknown_seq + 1) & 0xFF
        data = bytes(
            [
                0xCA,
                0x7A,
                0x00,
                self._unknown_seq,
                int(self.speed_kph) & 0xFF,
                (int(self.rpm) >> 4) & 0xFF,
                _GEAR_CAN_VALUE.get(self.gear, 32) & 0xFF,
                0x01,
            ]
        )
        return (0x701, 8, data)

    def encode_all_frames(
        self, include_unknown: bool | None = None
    ) -> list[tuple[int, int, bytes]]:
        """Encode all Toyota CAN frames (plus 0x701 at ~1 Hz or when requested)."""
        frames: list[tuple[int, int, bytes]] = [
            self.encode_steer(),
            self.encode_brake(),
            self.encode_wheel_speeds(),
            self.encode_speed(),
            self.encode_rpm(),
            self.encode_brake2(),
            self.encode_climate(),
            self.encode_gear(),
            self.encode_blinkers(),
            self.encode_body(),
            self.encode_door_locks(),
        ]
        if include_unknown is True:
            frames.append(self.encode_unknown())
        elif include_unknown is None and self._unknown_accum >= 1.0:
            self._unknown_accum = 0.0
            frames.append(self.encode_unknown())
        return frames
