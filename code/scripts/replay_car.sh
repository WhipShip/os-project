#!/usr/bin/env bash
set -euo pipefail

# CarTap offline CAN replay helper.
# Sets up vcan0 if needed and replays a candump -L log file via canplayer.

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <logfile.log> [vcan_iface] [--loop]" >&2
    exit 1
fi

LOG_FILE="$1"
IFACE="vcan0"
LOOP_FLAG=""

shift
for arg in "$@"; do
    if [[ "${arg}" == "--loop" ]]; then
        LOOP_FLAG="-l i"
    else
        IFACE="${arg}"
    fi
done

if [[ ! -f "${LOG_FILE}" ]]; then
    echo "Error: log file not found: ${LOG_FILE}" >&2
    exit 1
fi

if ! ip link show "${IFACE}" >/dev/null 2>&1; then
    echo "Creating virtual CAN interface ${IFACE}..."
    modprobe vcan
    ip link add dev "${IFACE}" type vcan
fi

ip link set up "${IFACE}"

echo "Replaying ${LOG_FILE} onto ${IFACE} (mapping can0 -> ${IFACE})..."
# shellcheck disable=SC2086
exec canplayer ${LOOP_FLAG} -I "${LOG_FILE}" "${IFACE}=can0"
