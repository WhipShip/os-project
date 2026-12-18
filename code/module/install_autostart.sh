#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KVER="$(uname -r)"
EXTRA_DIR="/lib/modules/${KVER}/extra"
UDEV_DEST="/etc/udev/rules.d/99-cartap.rules"
SYSTEMD_DEST="/etc/systemd/system/cartap@.service"
MODLOAD_DEST="/etc/modules-load.d/cartap.conf"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: please run as root (sudo $0)" >&2
    exit 1
fi

if [[ "${1:-}" == "--uninstall" ]]; then
    systemctl stop 'cartap@*.service' 2>/dev/null || true
    rm -f "${UDEV_DEST}" "${SYSTEMD_DEST}" "${MODLOAD_DEST}" "${EXTRA_DIR}/cartap.ko"
    depmod -a
    udevadm control --reload-rules
    systemctl daemon-reload
    if lsmod | grep -q '^cartap '; then
        rmmod cartap || true
    fi
    echo "CarTap autostart uninstalled."
    exit 0
fi

echo "[1/5] Building cartap.ko (W=1)..."
make -C "${SCRIPT_DIR}" W=1

echo "[2/5] Installing kernel module to ${EXTRA_DIR}/cartap.ko..."
install -d "${EXTRA_DIR}"
install -m 0644 "${SCRIPT_DIR}/cartap.ko" "${EXTRA_DIR}/cartap.ko"
depmod -a

echo "[3/5] Installing udev rule and systemd template unit..."
install -m 0644 "${SCRIPT_DIR}/udev/99-cartap.rules" "${UDEV_DEST}"
install -m 0644 "${SCRIPT_DIR}/systemd/cartap@.service" "${SYSTEMD_DEST}"
echo "cartap" > "${MODLOAD_DEST}"

echo "[4/5] Reloading udev and systemd..."
udevadm control --reload-rules
udevadm trigger --action=add --subsystem-match=tty
systemctl daemon-reload

echo "[5/5] Loading cartap module..."
modprobe cartap

echo "CarTap autostart installed successfully."
