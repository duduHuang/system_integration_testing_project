#!/usr/bin/env bash
# Configure CAN0 at 500 kbit/s and launch the BMS monitor GUI.
# Default: keep can0 UP on exit. Use --down-on-exit to bring it DOWN.

set -Eeuo pipefail
ORIGINAL_ARGS=("$@")
CAN_IF="can0"
CAN_BITRATE="500000"
DOWN_ON_EXIT=0
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
MONITOR_SCRIPT="${SCRIPT_DIR}/bms_can0_monitor.py"

usage() {
    echo "Usage: $0 [--down-on-exit] [path/to/monitor.py]"
    echo "Default monitor: ${SCRIPT_DIR}/bms_can0_monitor.py"
}

while (($#)); do
    case "$1" in
        --down-on-exit) DOWN_ON_EXIT=1; shift ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "[ERROR] Unknown option: $1" >&2; usage >&2; exit 2 ;;
        *) MONITOR_SCRIPT="$1"; shift ;;
    esac
done

if [[ ! -f "$MONITOR_SCRIPT" ]]; then
    echo "[ERROR] Monitor script not found: $MONITOR_SCRIPT" >&2
    echo "Put bms_can0_monitor.py beside this script or pass its path." >&2
    exit 2
fi
command -v ip >/dev/null || { echo "[ERROR] ip command missing (install iproute2)." >&2; exit 2; }
command -v python3 >/dev/null || { echo "[ERROR] python3 not found." >&2; exit 2; }

# The monitor opens a raw CAN socket (CAP_NET_RAW required).
if [[ "$EUID" -ne 0 ]]; then
    command -v sudo >/dev/null || { echo "[ERROR] sudo is required." >&2; exit 1; }
    echo "[INFO] Re-running with sudo (preserving GUI environment)..."
    exec sudo -E bash "$0" "${ORIGINAL_ARGS[@]}"
fi

cleanup() {
    local rc=$?
    trap - EXIT
    if [[ "$DOWN_ON_EXIT" -eq 1 ]]; then
        echo "[INFO] Bringing ${CAN_IF} DOWN..."
        ip link set "$CAN_IF" down || true
    else
        echo "[INFO] ${CAN_IF} remains UP."
    fi
    exit "$rc"
}
trap cleanup EXIT

echo "========================================"
echo " BMS CAN0 Monitor"
echo " Interface : ${CAN_IF}"
echo " Bitrate   : ${CAN_BITRATE}"
echo " Monitor   : ${MONITOR_SCRIPT}"
echo "========================================"

if ! ip link show "$CAN_IF" >/dev/null 2>&1; then
    echo "[ERROR] Interface ${CAN_IF} does not exist. Check CAN adapter/driver." >&2
    exit 1
fi

echo "[1/3] Configure CAN bitrate..."
ip link set "$CAN_IF" down
ip link set "$CAN_IF" type can bitrate "$CAN_BITRATE"
ip link set "$CAN_IF" up

echo "[2/3] CAN interface:"
ip -details link show "$CAN_IF"

echo "[3/3] Launch battery monitor..."
echo "[INFO] Close the GUI or press Ctrl+C to stop."
# The Python monitor's close/atexit handler sends EXT ID 0x86 (STOP).
set +e
python3 "$MONITOR_SCRIPT"
monitor_rc=$?
set -e

echo "[INFO] Monitor exited with code ${monitor_rc}."
exit "$monitor_rc"
