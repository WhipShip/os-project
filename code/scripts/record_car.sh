#!/usr/bin/env bash
set -euo pipefail

# CarTap real-car recording helper.
# Enforces /proc/cartap/blackbox privacy mode 0400 and captures candump -L log.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MODULE_KO="${REPO_ROOT}/module/cartap.ko"
OUT_DIR="${REPO_ROOT}/recordings"
mkdir -p "${OUT_DIR}"

OUT_FILE="${1:-${OUT_DIR}/car_$(date +%Y%m%d_%H%M%S).log}"
IFACE="${2:-can0}"

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root (e.g. sudo bash scripts/record_car.sh)" >&2
    exit 1
fi

CARTAP_UNITS=()
if command -v systemctl >/dev/null 2>&1; then
    mapfile -t CARTAP_UNITS < <(systemctl list-units --type=service --all --no-legend 'cartap@*.service' 2>/dev/null | awk '{print $1}')
fi

if lsmod | grep -q '^cartap\b'; then
    if [[ -e /proc/cartap/blackbox ]]; then
        MODE="$(stat -c '%a' /proc/cartap/blackbox)"
        if [[ "${MODE}" != "400" ]]; then
            echo "Reloading cartap.ko with blackbox_mode=0400 for real-car privacy (was ${MODE})..."
            for unit in "${CARTAP_UNITS[@]}"; do
                systemctl stop "${unit}" 2>/dev/null || true
            done
            pkill -f "ldattach.*29" 2>/dev/null || true
            sleep 0.2
            rmmod cartap
            insmod "${MODULE_KO}" blackbox_mode=0400
            for unit in "${CARTAP_UNITS[@]}"; do
                systemctl start "${unit}" 2>/dev/null || true
            done
        fi
    fi
else
    if [[ -f "${MODULE_KO}" ]]; then
        echo "Loading cartap.ko with blackbox_mode=0400..."
        insmod "${MODULE_KO}" blackbox_mode=0400
    else
        echo "Error: cartap module not loaded and ${MODULE_KO} not found." >&2
        exit 1
    fi
fi

# Wait up to 4 s for systemd cartap@.service / ldattach to bring up can0
for _ in $(seq 1 40); do
    if ip link show "${IFACE}" >/dev/null 2>&1; then
        break
    fi
    sleep 0.1
done

if ! ip link show "${IFACE}" >/dev/null 2>&1; then
    echo "Error: CAN interface ${IFACE} not found. Attach ESP32 / ldattach first." >&2
    exit 1
fi

ip link set "${IFACE}" up 2>/dev/null || true
if ! ip -details link show "${IFACE}" | grep -q "LISTEN-ONLY"; then
    echo "WARNING: ${IFACE} does not report LISTEN-ONLY!" >&2
    exit 1
fi

echo "Recording ${IFACE} (LISTEN-ONLY, blackbox mode 0400) -> ${OUT_FILE}"
echo "Press Ctrl-C to stop recording."
candump -L "${IFACE}" | tee "${OUT_FILE}"
