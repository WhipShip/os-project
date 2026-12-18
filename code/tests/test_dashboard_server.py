"""Tests for the dashboard server: static files, /api/state and /api/control."""

import json
from pathlib import Path
import struct
import sys
import time
import unittest
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dashboard.server import CarTapDashboardServer, parse_raw_can_frame  # noqa: E402


def _get(url: str):
    with urllib.request.urlopen(url, timeout=3.0) as resp:
        return resp.status, resp.read()


def _post(url: str, payload) -> tuple:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, None


def _wait_for(base: str, check, seconds: float = 3.0):
    """Poll /api/state until check(state) is true; return the last state."""
    end = time.monotonic() + seconds
    state = None
    while time.monotonic() < end:
        state = json.loads(_get(f"{base}/api/state")[1])
        if check(state):
            return state
        time.sleep(0.1)
    return state


class TestDashboardServer(unittest.TestCase):
    def _start(self, sim_mode: bool) -> str:
        server = CarTapDashboardServer(host="127.0.0.1", port=0, sim_mode=sim_mode, iface="cartap_test0")
        server.start()
        self.addCleanup(server.stop)
        return f"http://127.0.0.1:{server.bound_port}"

    def test_static_files(self):
        base = self._start(sim_mode=True)
        status, html = _get(f"{base}/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", html.lower())
        for asset in ("/style.css", "/app.js"):
            status, body = _get(f"{base}{asset}")
            self.assertEqual(status, 200)
            self.assertGreater(len(body.strip()), 20, f"{asset} returned an empty body")
        with self.assertRaises(urllib.error.HTTPError):
            _get(f"{base}/../server.py")

    def test_sim_scene_and_controls(self):
        base = self._start(sim_mode=True)
        state = json.loads(_get(f"{base}/api/state")[1])
        self.assertTrue(state["sim_mode"])

        status, _ = _post(f"{base}/api/control", {"type": "scene", "scene": "accelerate"})
        self.assertEqual(status, 200)
        state = _wait_for(base, lambda s: s["vehicle"]["speed_kph"] > 2.0 and s["vehicle"]["rpm"] > 1000.0)
        self.assertGreater(state["vehicle"]["speed_kph"], 2.0, "accelerate scene should move the car")
        self.assertGreater(state["total_frames"], 0)

        status, _ = _post(
            f"{base}/api/control",
            {"type": "control", "gear": "D", "parking_brake": False, "throttle": 0.85, "steer": -0.42},
        )
        self.assertEqual(status, 200)
        state = _wait_for(base, lambda s: s["vehicle"]["steer_angle"] < -50.0 and s["vehicle"]["gear"] == "D")
        self.assertLess(state["vehicle"]["steer_angle"], -50.0)
        self.assertEqual(state["vehicle"]["gear"], "D")

    def test_bad_commands_are_rejected(self):
        base = self._start(sim_mode=True)
        for bad in (b"not json", b"[1, 2]", {"type": "scene", "scene": "flying"},
                    {"type": "control", "throttle": "fast"}, {"type": "launch"}):
            status, _ = _post(f"{base}/api/control", bad)
            self.assertEqual(status, 400, f"expected 400 for {bad!r}")
        status, _ = _post(f"{base}/api/control", b'{"type": "control", "throttle": NaN}')
        self.assertEqual(status, 400)
        # The server keeps working after bad input.
        self.assertEqual(_get(f"{base}/api/state")[0], 200)

    def test_live_mode_refuses_controls(self):
        base = self._start(sim_mode=False)
        state = json.loads(_get(f"{base}/api/state")[1])
        self.assertFalse(state["sim_mode"])
        self.assertEqual(state["iface"], "cartap_test0")
        status, _ = _post(f"{base}/api/control", {"type": "scene", "scene": "accelerate"})
        self.assertEqual(status, 403)

    def test_source_is_reported(self):
        base = self._start(sim_mode=True)
        state = json.loads(_get(f"{base}/api/state")[1])
        self.assertEqual(state["source"]["kind"], "sim")
        base = self._start(sim_mode=False)
        state = json.loads(_get(f"{base}/api/state")[1])
        self.assertIn(state["source"]["kind"], ("esp32", "virtual", "serial", "none", "unknown"))

    def test_parse_raw_can_frame(self):
        frame = struct.pack("=IB3x8s", 0x1C4, 8, bytes.fromhex("07D0120000000000"))
        self.assertEqual(parse_raw_can_frame(frame), (0x1C4, 8, bytes.fromhex("07D0120000000000")))
        ext = struct.pack("=IB3x8s", 0x80000000 | 0x18DAF110, 3, b"\x01\x02\x03" + b"\x00" * 5)
        self.assertEqual(parse_raw_can_frame(ext), (0x18DAF110, 3, b"\x01\x02\x03"))
        error_frame = struct.pack("=IB3x8s", 0x20000000 | 0x4, 8, b"\x00" * 8)
        self.assertIsNone(parse_raw_can_frame(error_frame))


if __name__ == "__main__":
    unittest.main()
