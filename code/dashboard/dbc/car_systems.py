"""Pure-stdlib Toyota DBC parser and Car-System classifier.

Reads the lines of a .dbc file that the demo needs (BO_ messages, SG_ signals
and VAL_ labels) and decodes CAN payloads into named values with the standard
library only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SYSTEMS: Tuple[str, ...] = (
    "Engine",
    "Gearbox",
    "Brakes",
    "Steering",
    "Body",
    "Climate",
    "Unknown",
)

DEFAULT_DBC_PATH: Path = Path(__file__).resolve().parent / "toyota_corolla_opendbc.dbc"

_CAN_ID_SYSTEM_MAP: Dict[int, str] = {
    # Steering
    36: "Steering",    # 0x024 KINEMATICS
    37: "Steering",    # 0x025 STEER_ANGLE_SENSOR
    608: "Steering",   # 0x260 STEER_TORQUE_SENSOR
    614: "Steering",   # 0x266 STEERING_IPAS
    1042: "Steering",  # 0x412 LKAS_HUD
    # Brakes
    166: "Brakes",     # 0x0A6 BRAKE
    170: "Brakes",     # 0x0AA WHEEL_SPEEDS
    560: "Brakes",     # 0x230 BRAKE_2
    951: "Brakes",     # 0x3B7 ESP_CONTROL
    # Engine
    180: "Engine",     # 0x0B4 SPEED
    353: "Engine",     # 0x161 DSU_SPEED
    452: "Engine",     # 0x1C4 ENGINE_RPM
    467: "Engine",     # 0x1D3 PCM_CRUISE_2
    581: "Engine",     # 0x245 GAS_PEDAL_HYBRID
    835: "Engine",     # 0x343 ACC_CONTROL
    921: "Engine",     # 0x399 PCM_CRUISE_SM
    # Gearbox
    295: "Gearbox",    # 0x127 GEAR_PACKET_HYBRID
    956: "Gearbox",    # 0x3BC GEAR_PACKET
    1005: "Gearbox",   # 0x3ED REVERSE_CAMERA_STATE
    # Climate
    898: "Climate",    # 0x382 AIR_CONDITIONER
    944: "Climate",    # 0x3B0 AIR_CONDITIONER_2
    # Body
    1552: "Body",      # 0x610 BODY_CONTROL_STATE_2
    1556: "Body",      # 0x614 BLINKERS_STATE
    1568: "Body",      # 0x620 BODY_CONTROL_STATE
    1570: "Body",      # 0x622 LIGHT_STALK
    1571: "Body",      # 0x623 CERTIFICATION_ECU
    1592: "Body",      # 0x638 DOOR_LOCKS
}

_BO_RE = re.compile(r"^BO_\s+(\d+)\s+([A-Za-z0-9_]+)\s*:\s*(\d+)\s+(\S+)")
_SG_RE = re.compile(
    r"^\s+SG_\s+([A-Za-z0-9_]+)(?:\s+(M|m\d+))?\s*:\s*"
    r"(\d+)\|(\d+)@([01])([+-])\s*"
    r"\(([^,]+),([^)]+)\)\s*"
    r"\[([^|]+)\|([^\]]+)\]\s*"
    r'"([^"]*)"\s*(.*)$'
)
_VAL_HEADER_RE = re.compile(r"^VAL_\s+(\d+)\s+([A-Za-z0-9_]+)\s+(.*?)\s*;?\s*$")
_VAL_PAIR_RE = re.compile(r'(-?\d+)\s+"([^"]*)"')


def _parse_number(token: str) -> float:
    val = float(token.strip())
    if val.is_integer():
        return int(val)
    return val


@dataclass
class DBCSignal:
    name: str
    start_bit: int
    length: int
    byte_order: int  # 0 = Motorola (big-endian), 1 = Intel (little-endian)
    is_signed: bool
    scale: float
    offset: float
    minimum: float
    maximum: float
    unit: str = ""
    choices: Dict[int, str] = field(default_factory=dict)

    def extract_raw(self, data: bytes) -> int:
        if self.length <= 0:
            return 0
        raw = 0
        bit = self.start_bit
        if self.byte_order == 0:
            # Motorola big-endian: start_bit is MSB, walk MSB -> LSB
            for _ in range(self.length):
                byte_idx = bit >> 3
                bit_in_byte = bit & 7
                b = (data[byte_idx] >> bit_in_byte) & 1 if byte_idx < len(data) else 0
                raw = (raw << 1) | b
                if bit_in_byte == 0:
                    bit = ((byte_idx + 1) << 3) + 7
                else:
                    bit -= 1
        else:
            # Intel little-endian: start_bit is LSB, walk LSB -> MSB
            for i in range(self.length):
                byte_idx = bit >> 3
                bit_in_byte = bit & 7
                b = (data[byte_idx] >> bit_in_byte) & 1 if byte_idx < len(data) else 0
                raw |= b << i
                bit += 1

        if self.is_signed and (raw & (1 << (self.length - 1))):
            raw -= 1 << self.length
        return raw

    def decode(self, data: bytes, decode_choices: bool = False) -> Any:
        raw = self.extract_raw(data)
        if decode_choices and raw in self.choices:
            return self.choices[raw]
        if self.scale == 1 and self.offset == 0:
            return int(raw)
        return raw * self.scale + self.offset


@dataclass
class DBCMessage:
    frame_id: int
    name: str
    dlc: int
    sender: str = "XXX"
    signals: List[DBCSignal] = field(default_factory=list)
    signal_map: Dict[str, DBCSignal] = field(default_factory=dict)

    def add_signal(self, sig: DBCSignal) -> None:
        self.signals.append(sig)
        self.signal_map[sig.name] = sig

    def decode(self, data: bytes, decode_choices: bool = False) -> Dict[str, Any]:
        return {
            sig.name: sig.decode(data, decode_choices=decode_choices)
            for sig in self.signals
        }


class SimpleDBC:
    """Small DBC parser and decoder."""

    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path: Optional[Path] = Path(path) if path is not None else None
        self.messages: Dict[int, DBCMessage] = {}
        self.messages_by_name: Dict[str, DBCMessage] = {}
        if self.path is not None:
            self.load_file(self.path)

    def load_file(self, path: Path | str) -> None:
        p = Path(path)
        self.path = p
        text = p.read_text(encoding="utf-8")
        self.parse_text(text)

    def parse_text(self, text: str) -> None:
        self.messages.clear()
        self.messages_by_name.clear()
        current_msg: Optional[DBCMessage] = None

        for raw_line in text.splitlines():
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue

            bo_match = _BO_RE.match(line)
            if bo_match:
                frame_id = int(bo_match.group(1))
                # Mask Vector extended-ID bit 0x80000000 if ever present
                clean_id = frame_id & 0x1FFFFFFF
                name = bo_match.group(2)
                dlc = int(bo_match.group(3))
                sender = bo_match.group(4)
                current_msg = DBCMessage(
                    frame_id=clean_id,
                    name=name,
                    dlc=dlc,
                    sender=sender,
                )
                self.messages[clean_id] = current_msg
                self.messages_by_name[name] = current_msg
                continue

            sg_match = _SG_RE.match(line)
            if sg_match and current_msg is not None:
                sig = DBCSignal(
                    name=sg_match.group(1),
                    start_bit=int(sg_match.group(3)),
                    length=int(sg_match.group(4)),
                    byte_order=int(sg_match.group(5)),
                    is_signed=(sg_match.group(6) == "-"),
                    scale=_parse_number(sg_match.group(7)),
                    offset=_parse_number(sg_match.group(8)),
                    minimum=_parse_number(sg_match.group(9)),
                    maximum=_parse_number(sg_match.group(10)),
                    unit=sg_match.group(11),
                )
                current_msg.add_signal(sig)
                continue

            if not line.startswith((" ", "\t")):
                current_msg = None

            val_match = _VAL_HEADER_RE.match(line.strip())
            if val_match:
                msg_id = int(val_match.group(1)) & 0x1FFFFFFF
                sig_name = val_match.group(2)
                pairs_blob = val_match.group(3)
                msg = self.messages.get(msg_id)
                if msg is not None and sig_name in msg.signal_map:
                    sig = msg.signal_map[sig_name]
                    for val_str, label in _VAL_PAIR_RE.findall(pairs_blob):
                        sig.choices[int(val_str)] = label

    def get_message_by_frame_id(self, can_id: int) -> Optional[DBCMessage]:
        return self.messages.get(can_id)

    def decode_message(
        self,
        can_id: int,
        data_bytes: bytes | bytearray | Iterable[int],
        decode_choices: bool = False,
    ) -> Dict[str, Any]:
        msg = self.messages.get(can_id)
        if msg is None:
            return {}
        data = bytes(data_bytes)
        return msg.decode(data, decode_choices=decode_choices)

    def decode_choices_map(
        self,
        can_id: int,
        data_bytes: bytes | bytearray | Iterable[int],
    ) -> Dict[str, str]:
        msg = self.messages.get(can_id)
        if msg is None:
            return {}
        data = bytes(data_bytes)
        out: Dict[str, str] = {}
        for sig in msg.signals:
            raw = sig.extract_raw(data)
            if raw in sig.choices:
                out[sig.name] = sig.choices[raw]
        return out


_DEFAULT_DBC: Optional[SimpleDBC] = None


def load_default_dbc() -> SimpleDBC:
    global _DEFAULT_DBC
    if _DEFAULT_DBC is None:
        _DEFAULT_DBC = SimpleDBC(DEFAULT_DBC_PATH)
    return _DEFAULT_DBC


def classify_system(can_id: int, msg_name: Optional[str] = None) -> str:
    """Classify a CAN frame ID (and optional DBC message name) into one of
    {"Engine", "Gearbox", "Brakes", "Steering", "Body", "Climate", "Unknown"}.
    """
    if can_id in _CAN_ID_SYSTEM_MAP:
        return _CAN_ID_SYSTEM_MAP[can_id]

    if msg_name is None:
        dbc = load_default_dbc()
        msg = dbc.get_message_by_frame_id(can_id)
        if msg is not None:
            msg_name = msg.name

    if msg_name:
        upper = msg_name.upper()
        if any(k in upper for k in ("BRAKE", "WHEEL_SPEED", "ESP", "ABS")):
            return "Brakes"
        if any(k in upper for k in ("STEER", "LKAS", "KINEMATICS")):
            return "Steering"
        if any(k in upper for k in ("GEAR", "TRANS", "REVERSE")):
            return "Gearbox"
        if any(k in upper for k in ("AIR_COND", "CLIMATE", "HVAC")):
            return "Climate"
        if any(k in upper for k in ("DOOR", "BLINKER", "BODY", "LIGHT", "LOCK", "CERTIFICATION")):
            return "Body"
        if any(k in upper for k in ("ENGINE", "RPM", "SPEED", "GAS", "CRUISE", "ACC")):
            return "Engine"

    return "Unknown"


def decode_frame(
    can_id: int,
    data_bytes: bytes | bytearray | Iterable[int],
    dbc: Optional[SimpleDBC] = None,
) -> Dict[str, Any]:
    """Decode a CAN frame using Toyota Corolla DBC definitions.

    Returns a dictionary containing:
    - ``can_id``: integer CAN ID
    - ``name``: DBC message name or ``None`` if unmapped
    - ``system``: car system string from ``SYSTEMS``
    - ``signals``: dict of decoded signal values (numeric)
    - ``choices``: dict of human-readable ``VAL_`` labels where applicable
    """
    db = dbc if dbc is not None else load_default_dbc()
    data = bytes(data_bytes)
    msg = db.get_message_by_frame_id(can_id)
    msg_name = msg.name if msg is not None else None
    signals = db.decode_message(can_id, data, decode_choices=False)
    choices = db.decode_choices_map(can_id, data)
    system = classify_system(can_id, msg_name=msg_name)
    return {
        "can_id": can_id,
        "name": msg_name,
        "system": system,
        "signals": signals,
        "choices": choices,
    }
