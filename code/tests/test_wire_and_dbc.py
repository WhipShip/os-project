"""Tests for the wire format, the C/Python agreement, the DBC decoder and the simulated car."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.dbc.car_systems import SimpleDBC, classify_system, decode_frame  # noqa: E402
from feed.car_physics import (  # noqa: E402
    CarPhysics,
    compute_xor,
    format_status_line,
    format_wire_frame,
    parse_wire_line,
)

DBC_PATH = REPO_ROOT / "dashboard" / "dbc" / "toyota_corolla_opendbc.dbc"


def find_gcc():
    return shutil.which("gcc")


def ref_xor(body: str) -> int:
    acc = 0
    for b in body.encode("ascii"):
        acc ^= b
    return acc


def ref_wire(frame_type: str, can_id: int, dlc: int, data: bytes) -> str:
    padded = bytes(data[:dlc]).ljust(8, b"\x00")
    body = f"{frame_type},{can_id:08X},{dlc:X},{padded.hex().upper()}"
    return f"${body},{ref_xor(body):02X}\n"


def _set_scene(phys: CarPhysics, scene: str):
    if hasattr(phys, "trigger_scene"):
        phys.trigger_scene(scene)
    elif hasattr(phys, "set_scene"):
        phys.set_scene(scene)
    else:
        phys.active_scene = scene


def _val_matches(actual, expected_num, expected_label=None):
    if isinstance(actual, str):
        if expected_label is not None and actual == expected_label:
            return True
        try:
            return float(actual) == float(expected_num)
        except ValueError:
            return False
    return abs(float(actual) - float(expected_num)) <= 1e-3


def _decode_by_id(dbc: SimpleDBC, frames):
    decoded = {}
    raw_map = {}
    for can_id, dlc, data in frames:
        raw_map[can_id] = (dlc, bytes(data))
        if can_id != 1793:
            decoded[can_id] = dbc.decode_message(can_id, bytes(data))
    return decoded, raw_map


class TestWireProtocol(unittest.TestCase):
    def test_spec_reference_frame_and_xor(self):
        body = "F,000001C4,8,07D0120000000000"
        xor_out = compute_xor(body)
        if isinstance(xor_out, str):
            self.assertEqual(xor_out, "54")
        else:
            self.assertEqual(int(xor_out), 0x54)

        data = bytes.fromhex("07D0120000000000")
        line = format_wire_frame("F", 0x1C4, 8, data)
        self.assertEqual(line, "$F,000001C4,8,07D0120000000000,54\n")
        self.assertEqual(len(line), 34)

    def test_extended_and_dlc7_and_status_wire_formats(self):
        # Extended 29-bit frame
        ext_data = bytes.fromhex("02010D00AA550102")
        ext_line = format_wire_frame("E", 0x18DAF110, 8, ext_data)
        self.assertEqual(ext_line, ref_wire("E", 0x18DAF110, 8, ext_data))
        self.assertEqual(len(ext_line), 34)

        # DLC=7 (BRAKE_2 ID 560 = 0x230): byte 7 must be padded 00
        brk2 = bytes([0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00, 0xFF])
        brk2_line = format_wire_frame("F", 560, 7, brk2)
        self.assertEqual(brk2_line, ref_wire("F", 560, 7, brk2[:7]))
        self.assertTrue(brk2_line.endswith("00," + brk2_line[-3:]))
        self.assertEqual(len(brk2_line), 34)

        # Status frame $S
        s_line = format_status_line(5, 2)
        self.assertEqual(s_line, ref_wire("S", 5, 2, b"\x00" * 8))
        self.assertEqual(len(s_line), 34)

    def test_python_wire_parser_precedence(self):
        self.assertEqual(parse_wire_line("X?TOO_LONG_LINE_OVER_33_CHARS_LONG_999\n")[0], "CARTAP_ERR_TOO_LONG")
        self.assertEqual(parse_wire_line("X,bad\n")[0], "CARTAP_ERR_SHORT_OR_PREFIX")
        self.assertEqual(parse_wire_line("XF,000001C4,8,07D0120000000000,54\n")[0], "CARTAP_ERR_SHORT_OR_PREFIX")
        self.assertEqual(parse_wire_line("$F,000001c4,8,07D0120000000000,00\n")[0], "CARTAP_ERR_FORMAT")
        self.assertEqual(parse_wire_line("$F;000001C4,8,07D0120000000000,00\n")[0], "CARTAP_ERR_FORMAT")
        self.assertEqual(parse_wire_line("$F,00000800,8,07D0120000000000,00\n")[0], "CARTAP_ERR_CHECKSUM")
        bad_id_line = ref_wire("F", 0x800, 8, b"\x00" * 8)
        self.assertEqual(parse_wire_line(bad_id_line)[0], "CARTAP_ERR_DLC_OR_ID")
        ok_status, st_info = parse_wire_line(format_status_line(7, 2))
        self.assertEqual(ok_status, "CARTAP_OK_STATUS")
        self.assertEqual(st_info["drops"], 7)
        self.assertEqual(st_info["can_state"], 2)

    def test_c_proto_precedence_and_firmware_wire_crosscheck(self):
        gcc = find_gcc()
        if not gcc:
            self.skipTest("gcc not found on host; skipping C wire cross-check")

        cartap_proto = REPO_ROOT / "module" / "cartap_proto.h"
        cartap_wire = REPO_ROOT / "firmware" / "include" / "cartap_wire.h"
        if not cartap_proto.is_file() or not cartap_wire.is_file():
            self.skipTest("C headers not yet present")

        fw_shim = r"""
#include <stdint.h>
#include <stddef.h>
#include "cartap_wire.h"
void fw_format_frame(char out[35], char type, uint32_t id, uint8_t dlc, const uint8_t data[8]) {
    cartap_format_frame(out, type, id, dlc, data);
}
void fw_format_status(char out[35], uint32_t drops, uint8_t can_state) {
    cartap_format_status(out, drops, can_state);
}
"""
        c_src = r"""
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include "cartap_proto.h"

void fw_format_frame(char out[35], char type, uint32_t id, uint8_t dlc, const uint8_t data[8]);
void fw_format_status(char out[35], uint32_t drops, uint8_t can_state);

int main(void) {
    struct cartap_parsed_line p;
    /* 1. Exact spec vector via firmware formatter -> kernel parser */
    char fw_out[35];
    uint8_t d1[8] = {0x07, 0xD0, 0x12, 0, 0, 0, 0, 0};
    fw_format_frame(fw_out, 'F', 0x1C4, 8, d1);
    if (strcmp(fw_out, "$F,000001C4,8,07D0120000000000,54\n") != 0) {
        fprintf(stderr, "fw_out mismatch: %s\n", fw_out);
        return 1;
    }
    int r_ok = cartap_parse_line(fw_out, 33, &p);
    if (r_ok != CARTAP_OK_FRAME) { fprintf(stderr, "r_ok=%d\n", r_ok); return 2; }

    /* 2. Precedence: TOO_LONG beats prefix/format/checksum */
    const char *too_long = "X?BAD_TOO_LONG_LINE_WITH_GARBAGE_9999";
    if (cartap_parse_line(too_long, strlen(too_long), &p) != CARTAP_ERR_TOO_LONG) return 3;

    /* 3. Precedence: SHORT_OR_PREFIX (too short) beats format/checksum */
    const char *too_short = "X,bad";
    if (cartap_parse_line(too_short, strlen(too_short), &p) != CARTAP_ERR_SHORT_OR_PREFIX) return 4;

    /* 4. Precedence: SHORT_OR_PREFIX (bad prefix at len 33) beats format/checksum */
    const char *bad_prefix = "XF,000001C4,8,07D0120000000000,54";
    if (cartap_parse_line(bad_prefix, 33, &p) != CARTAP_ERR_SHORT_OR_PREFIX) return 5;

    /* 5. Precedence: FORMAT (lowercase hex + bad checksum) beats checksum */
    const char *bad_lower = "$F,000001c4,8,07D0120000000000,00";
    if (cartap_parse_line(bad_lower, 33, &p) != CARTAP_ERR_FORMAT) return 6;

    /* 6. Precedence: FORMAT (missing comma + bad checksum) beats checksum */
    const char *bad_comma = "$F;000001C4,8,07D0120000000000,00";
    if (cartap_parse_line(bad_comma, 33, &p) != CARTAP_ERR_FORMAT) return 7;

    /* 7. Precedence: CHECKSUM beats DLC_OR_ID (bad checksum + id > 0x7FF) */
    const char *bad_csum_and_id = "$F,00000800,8,07D0120000000000,00";
    if (cartap_parse_line(bad_csum_and_id, 33, &p) != CARTAP_ERR_CHECKSUM) return 8;

    /* 8. DLC_OR_ID: valid checksum, F id > 0x7FF */
    char bad_id_buf[35];
    fw_format_frame(bad_id_buf, 'F', 0x800, 8, d1);
    if (cartap_parse_line(bad_id_buf, 33, &p) != CARTAP_ERR_DLC_OR_ID) return 9;

    /* 9. DLC_OR_ID: valid checksum, E id > 0x1FFFFFFF */
    char bad_eid_buf[35];
    fw_format_frame(bad_eid_buf, 'E', 0x20000000U, 8, d1);
    if (cartap_parse_line(bad_eid_buf, 33, &p) != CARTAP_ERR_DLC_OR_ID) return 10;

    /* 10. DLC_OR_ID: valid checksum, S state > 3 */
    char bad_st_buf[35];
    uint8_t zeros[8] = {0};
    fw_format_frame(bad_st_buf, 'S', 12, 4, zeros);
    if (cartap_parse_line(bad_st_buf, 33, &p) != CARTAP_ERR_DLC_OR_ID) return 11;

    printf("C_WIRE_OK\n");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            src_path = Path(tmp) / "cross_check.c"
            fw_path = Path(tmp) / "fw_shim.c"
            exe_path = Path(tmp) / ("cross_check.exe" if os.name == "nt" else "cross_check")
            src_path.write_text(c_src, encoding="utf-8")
            fw_path.write_text(fw_shim, encoding="utf-8")
            compile_res = subprocess.run(
                [
                    gcc,
                    "-std=c11",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    str(REPO_ROOT / "module"),
                    "-I",
                    str(REPO_ROOT / "firmware" / "include"),
                    str(src_path),
                    str(fw_path),
                    "-o",
                    str(exe_path),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(compile_res.returncode, 0, f"gcc failed: {compile_res.stderr}")
            run_res = subprocess.run([str(exe_path)], capture_output=True, text=True)
            self.assertEqual(run_res.returncode, 0, f"C cross-check failed ({run_res.returncode}): {run_res.stderr}")
            self.assertIn("C_WIRE_OK", run_res.stdout)


class TestDBCAndCarPhysics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dbc = SimpleDBC(str(DBC_PATH))

    def test_classify_all_car_systems(self):
        expected = {
            180: "Engine",
            452: "Engine",
            956: "Gearbox",
            166: "Brakes",
            170: "Brakes",
            560: "Brakes",
            37: "Steering",
            1556: "Body",
            1568: "Body",
            1592: "Body",
            898: "Climate",
            1793: "Unknown",
        }
        for can_id, sys_name in expected.items():
            self.assertEqual(classify_system(can_id), sys_name, f"CAN ID {can_id} system mismatch")
        self.assertEqual(
            {classify_system(cid) for cid in expected.keys()},
            {"Engine", "Gearbox", "Brakes", "Steering", "Body", "Climate", "Unknown"},
        )

    def test_dbc_bit_vectors_all_11_toyota_ids_and_negative_signed(self):
        # Independent byte vectors constructed directly from SPEC.md Section 4
        # 1. ID 37 STEER_ANGLE_SENSOR: negative values (@0- 2's complement!)
        # STEER_ANGLE = -150.0 deg -> raw = -100 -> 12-bit 0xF9C
        # STEER_FRACTION = -0.3 deg -> raw = -3 -> 4-bit 0xD
        # STEER_RATE = -300 deg/s -> raw = -300 -> 12-bit 0xED4
        steer_neg = bytes([0x0F, 0x9C, 0x00, 0x00, 0xDE, 0xD4, 0x00, 0x00])
        dec_steer = self.dbc.decode_message(37, steer_neg)
        self.assertAlmostEqual(dec_steer["STEER_ANGLE"], -150.0, places=2)
        self.assertAlmostEqual(dec_steer["STEER_FRACTION"], -0.3, places=2)
        self.assertAlmostEqual(dec_steer["STEER_RATE"], -300.0, places=2)

        # Positive steering vector
        steer_pos = bytes([0x00, 0x64, 0x00, 0x00, 0x50, 0xFA, 0x00, 0x00])
        dec_steer_p = self.dbc.decode_message(37, steer_pos)
        self.assertAlmostEqual(dec_steer_p["STEER_ANGLE"], 150.0, places=2)
        self.assertAlmostEqual(dec_steer_p["STEER_FRACTION"], 0.5, places=2)
        self.assertAlmostEqual(dec_steer_p["STEER_RATE"], 250.0, places=2)

        # 2. ID 166 BRAKE: BRAKE_AMOUNT=180 (byte 0), BRAKE_FORCE=4800N -> raw 120 (byte 2)
        brake_bytes = bytes([180, 0, 120, 0, 0, 0, 0, 0])
        dec_brk = self.dbc.decode_message(166, brake_bytes)
        self.assertAlmostEqual(dec_brk["BRAKE_AMOUNT"], 180, places=2)
        self.assertAlmostEqual(dec_brk["BRAKE_FORCE"], 4800, places=2)

        # 3. ID 170 WHEEL_SPEEDS: 45.67 km/h -> raw = round((45.67 + 67.67)*100) = 11334 = 0x2C46
        ws_raw = 11334
        ws_bytes = bytes([
            (ws_raw >> 8) & 0x7F, ws_raw & 0xFF,
            0x80 | ((ws_raw >> 8) & 0x7F), ws_raw & 0xFF,  # FL fault=1
            (ws_raw >> 8) & 0x7F, ws_raw & 0xFF,
            (ws_raw >> 8) & 0x7F, ws_raw & 0xFF,
        ])
        dec_ws = self.dbc.decode_message(170, ws_bytes)
        self.assertAlmostEqual(dec_ws["WHEEL_SPEED_FR"], 45.67, places=2)
        self.assertEqual(int(dec_ws["WHEEL_SPEED_FR_FAULT"]), 0)
        self.assertAlmostEqual(dec_ws["WHEEL_SPEED_FL"], 45.67, places=2)
        self.assertEqual(int(dec_ws["WHEEL_SPEED_FL_FAULT"]), 1)

        # 4. ID 180 SPEED: 72.50 km/h -> raw 7250 = 0x1C52 in bytes 5..6, encoder=42 in byte 4
        spd_head = [0, 0, 0, 0, 42, 0x1C, 0x52]
        spd_csum = (0xB4 + 8 + sum(spd_head)) & 0xFF
        spd_bytes = bytes(spd_head + [spd_csum])
        dec_spd = self.dbc.decode_message(180, spd_bytes)
        self.assertAlmostEqual(dec_spd["SPEED"], 72.50, places=2)
        self.assertEqual(int(dec_spd["ENCODER"]), 42)
        self.assertEqual(int(dec_spd["CHECKSUM"]), spd_csum)

        # 5. ID 452 ENGINE_RPM: 2500 rpm -> raw 3200 = 0x0C80, ENGINE_RUNNING=1 (byte 3 bit 3 = 0x08)
        rpm_bytes = bytes([0x0C, 0x80, 0x00, 0x08, 0x00, 0x00, 0x00, 0x00])
        dec_rpm = self.dbc.decode_message(452, rpm_bytes)
        self.assertAlmostEqual(dec_rpm["RPM"], 2500.0, places=1)
        self.assertEqual(int(dec_rpm["ENGINE_RUNNING"]), 1)

        # 6. ID 560 BRAKE_2 (DLC=7): BRAKE_PRESSED=1 (byte 3 bit 2 = 0x04)
        brk2_bytes = bytes([0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00])
        dec_brk2 = self.dbc.decode_message(560, brk2_bytes)
        self.assertEqual(int(dec_brk2["BRAKE_PRESSED"]), 1)

        # 7. ID 898 AIR_CONDITIONER: CLIMATE_SET_POINT=22, AIR_CONDITIONER_STATE=1 (Intel bit 48)
        ac_bytes = bytes([22, 0, 0, 0, 0, 0, 1, 0])
        dec_ac = self.dbc.decode_message(898, ac_bytes)
        self.assertEqual(int(dec_ac["CLIMATE_SET_POINT"]), 22)
        self.assertEqual(int(dec_ac["AIR_CONDITIONER_STATE"]), 1)

        # 8. ID 956 GEAR_PACKET: GEAR=32 ("P"), SPORT_ON=1 (0x04), DRIVE_ENGAGED=0
        gear_bytes = bytes([0x04, 32, 0, 0, 0x32, 0x01, 0, 0])
        dec_gear = self.dbc.decode_message(956, gear_bytes)
        self.assertTrue(_val_matches(dec_gear["GEAR"], 32, "P"))
        self.assertEqual(int(dec_gear["SPORT_ON"]), 1)
        self.assertEqual(int(dec_gear["SPORT_GEAR"]), 3)
        self.assertEqual(int(dec_gear["ECON_ON"]), 1)

        # 9. ID 1556 BLINKERS_STATE: TURN_SIGNALS=1 ("left") -> (1 << 4) = 0x10, HAZARD_LIGHT=1 (0x08)
        blk_bytes = bytes([0, 0x80, 0, 0x18, 0, 0, 0, 0])
        dec_blk = self.dbc.decode_message(1556, blk_bytes)
        self.assertTrue(_val_matches(dec_blk["TURN_SIGNALS"], 1, "left"))
        self.assertEqual(int(dec_blk["HAZARD_LIGHT"]), 1)

        # 10. ID 1568 BODY_CONTROL_STATE: FL=0x20, RL=0x04, PARK=0x10, SEATBELT=0x40
        body_bytes = bytes([0, 0, 0, 0, 0x40, 0x24, 0, 0x50])
        dec_body = self.dbc.decode_message(1568, body_bytes)
        self.assertEqual(int(dec_body["DOOR_OPEN_FL"]), 1)
        self.assertEqual(int(dec_body["DOOR_OPEN_RL"]), 1)
        self.assertEqual(int(dec_body["DOOR_OPEN_FR"]), 0)
        self.assertEqual(int(dec_body["DOOR_OPEN_RR"]), 0)
        self.assertEqual(int(dec_body["PARKING_BRAKE"]), 1)
        self.assertEqual(int(dec_body["SEATBELT_DRIVER_UNLATCHED"]), 1)

        # 11. ID 1592 DOOR_LOCKS: LOCK_STATUS=1 ("unlocked" = 0x10), LOCKED_VIA_KEYFOB=1 (0x80)
        lock_bytes = bytes([0, 0x80, 0x90, 0, 0, 0, 0, 0])
        dec_lock = self.dbc.decode_message(1592, lock_bytes)
        self.assertTrue(_val_matches(dec_lock["LOCK_STATUS"], 1, "unlocked"))
        self.assertEqual(int(dec_lock["LOCKED_VIA_KEYFOB"]), 1)

        # Verify decode_frame() wrapper returns system & choices cleanly
        df_gear = decode_frame(956, gear_bytes, dbc=self.dbc)
        self.assertEqual(df_gear["system"], "Gearbox")
        self.assertEqual(df_gear["choices"].get("GEAR"), "P")
        df_unk = decode_frame(1793, b"\x11\x22\x33\x44\x55\x66\x77\x88", dbc=self.dbc)
        self.assertEqual(df_unk["system"], "Unknown")

    def test_car_physics_all_5_scenes_roundtrip(self):
        required_ids = {37, 166, 170, 180, 452, 560, 898, 956, 1556, 1568, 1592}

        # Scene 1: idle
        phys = CarPhysics()
        _set_scene(phys, "idle")
        for _ in range(50):
            phys.step(0.02)
        dec, raw = _decode_by_id(self.dbc, phys.encode_all_frames())
        self.assertTrue(required_ids.issubset(raw.keys()))
        self.assertEqual(raw[560][0], 7)
        self.assertLess(dec[180]["SPEED"], 2.0)
        self.assertGreater(dec[452]["RPM"], 500.0)
        self.assertEqual(int(dec[452]["ENGINE_RUNNING"]), 1)

        # Scene 2: accelerate
        phys = CarPhysics()
        _set_scene(phys, "accelerate")
        seen_unknown = False
        for _ in range(100):
            phys.step(0.02)
            for cid, _, _ in phys.encode_all_frames():
                if cid == 1793:
                    seen_unknown = True
        dec, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
        self.assertGreater(dec[180]["SPEED"], 15.0)
        self.assertGreater(dec[452]["RPM"], 1400.0)
        self.assertTrue(_val_matches(dec[956]["GEAR"], 0, "D"))
        self.assertTrue(seen_unknown, "Expected periodic 1793 (0x701) Unknown frame over 2s")

        # Scene 3: brake
        _set_scene(phys, "brake")
        dec_brk_start, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
        speed_before = dec_brk_start[180]["SPEED"]
        for _ in range(60):
            phys.step(0.02)
        dec_brk, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
        self.assertEqual(int(dec_brk[560]["BRAKE_PRESSED"]), 1)
        self.assertGreater(dec_brk[166]["BRAKE_AMOUNT"], 0)
        self.assertGreater(dec_brk[166]["BRAKE_FORCE"], 0)
        self.assertLess(dec_brk[180]["SPEED"], speed_before)

        # Scene 4: turn
        phys = CarPhysics()
        _set_scene(phys, "turn")
        max_abs_steer = 0.0
        saw_neg_steer = False
        saw_pos_steer = False
        saw_blinker = False
        for _ in range(120):
            phys.step(0.02)
            dec_t, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
            ang = float(dec_t[37]["STEER_ANGLE"])
            max_abs_steer = max(max_abs_steer, abs(ang))
            if ang < -5.0:
                saw_neg_steer = True
            if ang > 5.0:
                saw_pos_steer = True
            ts = dec_t[1556]["TURN_SIGNALS"]
            if _val_matches(ts, 1, "left") or _val_matches(ts, 2, "right"):
                saw_blinker = True
        self.assertGreater(max_abs_steer, 15.0)
        self.assertTrue(saw_pos_steer or saw_neg_steer)
        self.assertTrue(saw_blinker)

        # Scene 5: doors
        phys = CarPhysics()
        _set_scene(phys, "doors")
        for _ in range(30):
            phys.step(0.02)
        dec_d, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
        any_door = any(
            int(dec_d[1568][k]) == 1
            for k in ("DOOR_OPEN_FL", "DOOR_OPEN_FR", "DOOR_OPEN_RL", "DOOR_OPEN_RR")
        )
        self.assertTrue(any_door, "Expected at least one door open in 'doors' scene")

    def test_manual_controls_roundtrip(self):
        phys = CarPhysics()
        if hasattr(phys, "set_control"):
            phys.set_control(
                throttle=0.8,
                brake=0.0,
                steer_angle=-180.0,
                gear="D",
                blinker="left",
                door_fl=True,
                parking_brake=False,
            )
        elif hasattr(phys, "set_manual"):
            phys.set_manual(throttle=0.8, brake=0.0, steer=-180.0, gear="D", left_blinker=True, door_fl=True)
        else:
            phys.active_scene = "manual"
            phys.throttle = 0.8
            phys.brake = 0.0
            phys.steer_angle = -180.0
            phys.gear = "D"
            phys.blinker = "left"
            phys.door_fl = True

        for _ in range(50):
            phys.step(0.02)
        dec, _ = _decode_by_id(self.dbc, phys.encode_all_frames())
        self.assertTrue(_val_matches(dec[956]["GEAR"], 0, "D"))
        self.assertLess(float(dec[37]["STEER_ANGLE"]), -20.0)
        self.assertTrue(_val_matches(dec[1556]["TURN_SIGNALS"], 1, "left"))
        self.assertEqual(int(dec[1568]["DOOR_OPEN_FL"]), 1)


if __name__ == "__main__":
    unittest.main()
