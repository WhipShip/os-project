#!/usr/bin/env bash
set -uo pipefail

# CarTap Ubuntu 26.04 (Linux 7.0) Automated End-to-End Verification Script.
# Must be run as root (sudo bash scripts/vm_verify.sh).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MODULE_DIR="${REPO_ROOT}/module"
FEED_PY="${REPO_ROOT}/feed/feed.py"
TMP_DIR="$(mktemp -d /tmp/cartap_verify.XXXXXX)" || exit 1
module_loaded=0

SOCAT_PID=""
LDATTACH_PID=""
PTY_HOLD_FD=""
PASS_COUNT=0
FAIL_COUNT=0

disconnect() {
    local pid
    # Keep stderr open for later checks when closing the simulator descriptor.
    if [[ -n "$PTY_HOLD_FD" ]]; then
        exec {PTY_HOLD_FD}>&-
        PTY_HOLD_FD=""
    fi
    for pid in "$LDATTACH_PID" "$SOCAT_PID"; do
        [[ -n "$pid" ]] || continue
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    done
    LDATTACH_PID=""
    SOCAT_PID=""
}

cleanup() {
    disconnect
    rm -rf "$TMP_DIR"
    if (( module_loaded )) && ! rmmod cartap; then
        fail "Could not unload cartap"
        exit 1
    fi
}
trap cleanup EXIT

pass() {
    echo "[PASS] $1"
    PASS_COUNT=$((PASS_COUNT + 1))
}

fail() {
    echo "[FAIL] $1"
    FAIL_COUNT=$((FAIL_COUNT + 1))
}

ethtool_stat() {
    local key="$1"
    ethtool -S can0 2>/dev/null | awk -v k="$key" '$1 == k":" { print $2 }'
}

if [[ $EUID -ne 0 ]]; then
    echo "Please run as root: sudo bash scripts/vm_verify.sh" >&2
    exit 1
fi

for cmd in make gcc socat ldattach ip ethtool candump cansend python3 timeout; do
    if ! command -v "${cmd}" >/dev/null 2>&1; then
        echo "Missing required command: ${cmd}" >&2
        exit 1
    fi
done

if [[ -d /sys/class/net/can0 ]]; then
    echo "can0 is already in use. Disconnect the live device before testing." >&2
    exit 1
fi

echo "=== CarTap Linux 7.0 Verification Suite ==="
echo "Kernel: $(uname -r)"

# 1. Build cartap.ko with W=1
echo "--- Check 1: Build cartap.ko (W=1) ---"
if make -C "${MODULE_DIR}" clean >/dev/null 2>&1 && make -C "${MODULE_DIR}" W=1; then
    pass "cartap.ko built with W=1"
else
    fail "cartap.ko W=1 build failed"
    exit 1
fi

# 2. Build and run test_proto.c
echo "--- Check 2: Build and run module/test_proto.c ---"
if gcc -std=c11 -Wall -Wextra -Werror -O2 "${MODULE_DIR}/test_proto.c" -o "${TMP_DIR}/test_proto" && "${TMP_DIR}/test_proto"; then
    pass "test_proto compiled and passed"
else
    fail "test_proto failed"
fi

# 3. Load cartap.ko & check /proc/cartap/blackbox
echo "--- Check 3: Load cartap.ko and verify procfs ---"
if [[ -d /sys/module/cartap ]]; then
    rmmod cartap || exit 1
fi
modprobe -a can can_raw can_dev || exit 1
insmod "${MODULE_DIR}/cartap.ko" watchdog_ms=1000 || exit 1
module_loaded=1
if [[ -e /proc/cartap/blackbox ]]; then
    pass "cartap.ko loaded; /proc/cartap/blackbox present"
else
    fail "/proc/cartap/blackbox missing"
    exit 1
fi

# 4. Attach virtual serial PTY via socat + ldattach -> can0 (LISTEN-ONLY)
echo "--- Check 4: socat + ldattach -> can0 LISTEN-ONLY ---"
# Stable names avoid parsing socat's diagnostic output.
PTY_SIM="$TMP_DIR/sim"
PTY_KERN="$TMP_DIR/kernel"
socat "pty,raw,echo=0,link=$PTY_SIM" "pty,raw,echo=0,link=$PTY_KERN" &
SOCAT_PID=$!
for _ in {1..30}; do
    [[ -c "$PTY_SIM" && -c "$PTY_KERN" ]] && break
    sleep 0.1
done
if [[ ! -c "$PTY_SIM" || ! -c "$PTY_KERN" ]]; then
    fail "socat failed to allocate PTY pair"
    exit 1
fi

ldattach -d -s 921600 29 "$PTY_KERN" >"$TMP_DIR/ldattach.log" 2>&1 &
LDATTACH_PID=$!
for _ in {1..30}; do
    [[ -d /sys/class/net/can0 ]] && break
    sleep 0.1
done
if ! ip link set can0 up || ! ip -details link show can0 | grep -q LISTEN-ONLY; then
    cat "$TMP_DIR/ldattach.log" >&2
    fail "can0 failed to come UP in LISTEN-ONLY"
    exit 1
fi
pass "can0 registered and UP in LISTEN-ONLY"

# 5. SocketCAN can reject a write before the driver sees it.
echo "--- Check 5: Listen-only cansend rejection ---"
stats=/sys/class/net/can0/statistics
if ! read -r packets_before < "$stats/tx_packets" ||
   ! read -r drops_before < "$stats/tx_dropped"; then
    fail "Cannot verify listen-only mode and TX counters"
    exit 1
fi
send_rc=0
send_msg="$(LC_ALL=C cansend can0 123#DEADBEEF 2>&1)" || send_rc=$?
sleep 0.1
if ! read -r packets_after < "$stats/tx_packets" ||
   ! read -r drops_after < "$stats/tx_dropped"; then
    fail "Cannot read TX counters after cansend"
elif (( packets_after != packets_before )); then
    fail "Unexpected TX packets ($packets_before -> $packets_after)"
elif (( send_rc == 1 )) && [[ "$send_msg" == "write: Permission denied" ]]; then
    pass "SocketCAN rejected the listen-only write (TX packets unchanged)"
elif (( send_rc == 0 && drops_after == drops_before + 1 )); then
    pass "Driver dropped the frame (tx_dropped: $drops_before -> $drops_after)"
else
    fail "Unexpected cansend result (exit $send_rc, $send_msg, drops $drops_before -> $drops_after)"
fi

# 6. candump frame delivery check
echo "--- Check 6: Live feed.py accelerate -> candump can0 ---"
# Keep one persistent RW fd on PTY_SIM across Checks 6-10 so socat does not
# close on EIO when each short-lived feed.py exits. Never read from PTY_HOLD_FD.
exec {PTY_HOLD_FD}<>"${PTY_SIM}"
RX_BEFORE="$(ethtool_stat rx_frames_ok)"
timeout 5 candump -n 20 can0 >"${TMP_DIR}/candump.txt" &
CANDUMP_PID=$!
python3 "${FEED_PY}" --port "${PTY_SIM}" --scene accelerate --duration 1.2
dump_rc=0
wait "$CANDUMP_PID" || dump_rc=$?
RX_AFTER="$(ethtool_stat rx_frames_ok)"
if (( dump_rc == 0 )) && [[ "${RX_AFTER:-0}" -gt "${RX_BEFORE:-0}" ]] && grep -qE "can0\s+(0B4|1C4|230)" "${TMP_DIR}/candump.txt"; then
    pass "candump received Toyota CAN frames (rx_frames_ok: ${RX_BEFORE} -> ${RX_AFTER})"
else
    fail "candump did not receive expected Toyota frames (rx_frames_ok: ${RX_BEFORE} -> ${RX_AFTER})"
fi

# 7. --broken malformed frame ethtool -S check
echo "--- Check 7: feed.py --broken -> exact ethtool -S increments ---"
counters=(err_checksum err_dlc_or_id err_format err_short_or_prefix err_too_long)
declare -A before
for key in "${counters[@]}"; do
    before[$key]="$(ethtool_stat "$key")"
done

python3 "$FEED_PY" --port "$PTY_SIM" --broken
sleep 0.2
mismatches=()
for key in "${counters[@]}"; do
    after="$(ethtool_stat "$key")"
    if [[ -z "${before[$key]}" || -z "$after" ]] || (( after - before[$key] != 2 )); then
        mismatches+=("$key: ${before[$key]} -> $after")
    fi
done
if (( ${#mismatches[@]} == 0 )); then
    pass "ethtool -S counters incremented by exact +2 across all 5 error classes"
else
    fail "Expected +2 for each counter. Got ${mismatches[*]}"
fi

# 8. $S state transition (--state 2 ERROR-PASSIVE) & drops
echo "--- Check 8: \$S ERROR-PASSIVE state transition & drop delta ---"
DROPS_BEFORE="$(ethtool_stat esp32_dropped_frames)"
python3 "${FEED_PY}" --port "${PTY_SIM}" --state 2 --drops 3
sleep 0.15
DROPS_AFTER="$(ethtool_stat esp32_dropped_frames)"
if ip -details link show can0 | grep -q "ERROR-PASSIVE" && [[ $((DROPS_AFTER - DROPS_BEFORE)) -eq 3 ]]; then
    pass "\$S state 2 -> ERROR-PASSIVE and esp32_dropped_frames +3"
else
    fail "\$S state transition failed (drops delta=$((DROPS_AFTER - DROPS_BEFORE)))"
fi
python3 "${FEED_PY}" --port "${PTY_SIM}" --state 0 --drops 3
sleep 0.1

# 9. Silence watchdog (1 s) trip & recovery
echo "--- Check 9: 1 s silence watchdog NO-CARRIER trip & recovery ---"
WD_BEFORE="$(ethtool_stat watchdog_trips)"
python3 "${FEED_PY}" --port "${PTY_SIM}" --state 0 --drops 3
sleep 1.35
WD_AFTER="$(ethtool_stat watchdog_trips)"
CARRIER_TRIPPED=0
if ip link show can0 | grep -q "NO-CARRIER"; then
    CARRIER_TRIPPED=1
fi
python3 "${FEED_PY}" --port "${PTY_SIM}" --state 0 --drops 3
sleep 0.15
CARRIER_RECOVERED=0
if ! ip link show can0 | grep -q "NO-CARRIER"; then
    CARRIER_RECOVERED=1
fi
if [[ "${CARRIER_TRIPPED}" -eq 1 ]] && [[ "${CARRIER_RECOVERED}" -eq 1 ]] && [[ "${WD_AFTER}" -gt "${WD_BEFORE}" ]]; then
    pass "Watchdog tripped NO-CARRIER (trips ${WD_BEFORE} -> ${WD_AFTER}) and recovered on valid line"
else
    fail "Watchdog check failed (tripped=${CARRIER_TRIPPED}, recovered=${CARRIER_RECOVERED}, trips=${WD_BEFORE}->${WD_AFTER})"
fi

# 10. Clean unplug teardown & /proc/cartap/blackbox persistence
echo "--- Check 10: Clean unplug teardown & persistent /proc/cartap/blackbox ---"
disconnect

UNPLUG_OK=0
for _ in $(seq 1 30); do
    if ! ip link show can0 >/dev/null 2>&1; then
        UNPLUG_OK=1
        break
    fi
    sleep 0.1
done

BB_LINES=0
BB_HAS_FRAMES=0
if [[ -r /proc/cartap/blackbox ]]; then
    BB_LINES="$(wc -l < /proc/cartap/blackbox)"
    if grep -qiE '0*b4|0*1c4|0*25' /proc/cartap/blackbox; then
        BB_HAS_FRAMES=1
    fi
fi
if [[ "${UNPLUG_OK}" -eq 1 ]] && [[ "${BB_LINES}" -gt 0 ]] && [[ "${BB_HAS_FRAMES}" -eq 1 ]]; then
    pass "can0 tore down cleanly on unplug and /proc/cartap/blackbox persisted (${BB_LINES} lines)"
else
    fail "Unplug teardown or blackbox persistence failed (unplug=${UNPLUG_OK}, blackbox_lines=${BB_LINES}, has_frames=${BB_HAS_FRAMES})"
fi

# 11. Python unittest suite
if [[ -d "${REPO_ROOT}/tests" ]]; then
    echo "--- Check 11: Python unittest suite ---"
    if python3 -m unittest discover -s "${REPO_ROOT}/tests" -v; then
        pass "Python unittest suite passed"
    else
        fail "Python unittest suite failed"
    fi
fi

echo ""
echo "============================================"
echo "CarTap Verification Summary: PASS=${PASS_COUNT} FAIL=${FAIL_COUNT}"
echo "============================================"

if [[ "${FAIL_COUNT}" -ne 0 ]]; then
    exit 1
fi
exit 0
