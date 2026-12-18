"""Static integrity and deliverable completeness tests for CarTap."""

from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_TOKEN = "jamsession" + "1"

REQUIRED_FILES = [
    "README.md",
    "docs/presentation.html",
    "docs/DEMO_RUNBOOK.md",
    "scripts/record_car.sh",
    "scripts/replay_car.sh",
    "scripts/vm_verify.sh",
    "module/cartap.c",
    "module/cartap_proto.h",
    "module/Makefile",
    "module/test_proto.c",
    "module/udev/99-cartap.rules",
    "module/systemd/cartap@.service",
    "module/install_autostart.sh",
    "firmware/platformio.ini",
    "firmware/include/cartap_wire.h",
    "firmware/include/toyota_scenes.h",
    "firmware/src/main.cpp",
    "firmware/test/test_firmware_host.c",
    "feed/__init__.py",
    "feed/car_physics.py",
    "feed/feed.py",
    "dashboard/__init__.py",
    "dashboard/dbc/__init__.py",
    "dashboard/dbc/toyota_corolla_opendbc.dbc",
    "dashboard/dbc/car_systems.py",
    "dashboard/server.py",
    "dashboard/web/index.html",
    "dashboard/web/style.css",
    "dashboard/web/app.js",
]

SHELL_SCRIPTS = [
    "scripts/record_car.sh",
    "scripts/replay_car.sh",
    "scripts/vm_verify.sh",
    "module/install_autostart.sh",
]

REQUIRED_DEMO_DBC_IDS = (37, 166, 170, 180, 452, 560, 956, 1556, 1568, 1592)

TEXT_SUFFIXES = {
    ".c", ".h", ".cpp", ".py", ".sh", ".html", ".css", ".js",
    ".md", ".ini", ".dbc", ".rules", ".service", ".txt", "",
}


class TestDeliverablesStatic(unittest.TestCase):
    def test_clean_slate_no_forbidden_references(self):
        offenders = []
        skip_dirs = {".pio", "__pycache__", ".git", ".venv", "venv"}
        for path in REPO_ROOT.rglob("*"):
            if any(part in skip_dirs for part in path.parts):
                continue
            if not path.is_file():
                continue
            if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "Makefile":
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            if FORBIDDEN_TOKEN in content.lower():
                offenders.append(str(path.relative_to(REPO_ROOT)))
        self.assertEqual(
            offenders,
            [],
            f"Forbidden clean-slate reference found in: {offenders}",
        )

    def test_required_files_exist_and_non_empty(self):
        missing = []
        empty = []
        for rel in REQUIRED_FILES:
            p = REPO_ROOT / rel
            if not p.is_file():
                missing.append(rel)
            elif p.stat().st_size == 0:
                empty.append(rel)
        self.assertEqual(missing, [], f"Missing required files: {missing}")
        self.assertEqual(empty, [], f"Empty required files: {empty}")

    def test_shell_scripts_lf_and_valid(self):
        for rel in SHELL_SCRIPTS:
            p = REPO_ROOT / rel
            raw = p.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{rel} contains CRLF line endings")
            text = raw.decode("utf-8")
            lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            self.assertTrue(text.startswith("#!/"), f"{rel} must start with a shebang")
            self.assertGreater(len(lines), 0, f"{rel} contains no executable commands")

        if sys.platform.startswith("linux") and shutil.which("bash"):
            for rel in SHELL_SCRIPTS:
                res = subprocess.run(
                    ["bash", "-n", str(REPO_ROOT / rel)],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, f"bash -n failed on {rel}: {res.stderr}")

    def test_vm_verify_covers_required_checks(self):
        text = (REPO_ROOT / "scripts/vm_verify.sh").read_text(encoding="utf-8")
        expected_tokens = [
            "W=1",
            "cartap.ko",
            "test_proto",
            "can0",
            "cansend",
            "tx_dropped",
            "ethtool",
            "NO-CARRIER",
            "/proc/cartap/blackbox",
            "PASS",
            "FAIL",
        ]
        for tok in expected_tokens:
            self.assertIn(tok, text, f"vm_verify.sh missing expected check token: {tok}")

    def test_dbc_defines_all_required_toyota_ids(self):
        dbc_text = (REPO_ROOT / "dashboard/dbc/toyota_corolla_opendbc.dbc").read_text(encoding="utf-8")
        bo_matches = {
            int(m.group(1)): (m.group(2), int(m.group(3)))
            for m in re.finditer(r"^\s*BO_\s+(\d+)\s+([A-Za-z0-9_]+)\s*:\s*(\d+)\s+", dbc_text, re.MULTILINE)
        }
        for can_id in REQUIRED_DEMO_DBC_IDS:
            self.assertIn(can_id, bo_matches, f"DBC missing BO_ entry for CAN ID {can_id}")
        self.assertIn(898, bo_matches, "DBC missing BO_ entry for Climate CAN ID 898")
        self.assertEqual(bo_matches[560][1], 7, "BRAKE_2 (560) MUST have DLC=7 in DBC")

    def test_presentation_offline_and_complete(self):
        html = (REPO_ROOT / "docs/presentation.html").read_text(encoding="utf-8")
        lower = html.lower()
        # No external <script src="http..."> or <link href="http...">
        ext_scripts = re.findall(r"<script\b[^>]*\bsrc\s*=\s*[\"']https?://", lower)
        ext_links = re.findall(r"<link\b[^>]*\bhref\s*=\s*[\"']https?://", lower)
        self.assertEqual(ext_scripts, [], f"presentation.html has external script deps: {ext_scripts}")
        self.assertEqual(ext_links, [], f"presentation.html has external link deps: {ext_links}")

        required_topics = [
            ("udev / systemd background start", ["udev", "systemd", "ldattach"]),
            ("silence watchdog", ["watchdog"]),
            ("CAN error states / overflow", ["error_passive", "error-passive", "rx_overflow", "bus_off", "bus-off"]),
            ("ethtool -S counters", ["ethtool"]),
            ("blackbox persistence", ["/proc/cartap/blackbox", "blackbox"]),
        ]
        for label, keywords in required_topics:
            self.assertTrue(
                any(k in lower for k in keywords),
                f"presentation.html missing topic '{label}' (expected any of {keywords})",
            )

    def test_platformio_ini_offline_config(self):
        ini = (REPO_ROOT / "firmware/platformio.ini").read_text(encoding="utf-8")
        self.assertIn("921600", ini)
        self.assertNotIn("https://", ini)
        self.assertNotIn("http://", ini)


if __name__ == "__main__":
    unittest.main()
