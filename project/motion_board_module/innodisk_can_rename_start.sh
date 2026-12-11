#!/usr/bin/env bash
set -euo pipefail

ORIG_STTY=""
if [[ -t 0 ]] && command -v stty >/dev/null 2>&1; then
  ORIG_STTY="$(stty -g 2>/dev/null || true)"
fi

restore_tty() {
  local rc=$?
  if [[ -t 0 ]] && command -v stty >/dev/null 2>&1; then
    if [[ -n "$ORIG_STTY" ]]; then
      stty "$ORIG_STTY" 2>/dev/null || stty sane echo 2>/dev/null || true
    else
      stty sane echo 2>/dev/null || true
    fi
  fi
  return "$rc"
}
trap restore_tty EXIT INT TERM

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# emucd_64 location: G2_INNODISK_DIR if set; otherwise next to this script, else motor_can/
# (same search order as can_adapter_check.py).
if [[ -n "${G2_INNODISK_DIR:-}" ]]; then
  ROOT_DIR="$G2_INNODISK_DIR"
elif [[ -e "$SCRIPT_DIR/emucd_64" || -e "$SCRIPT_DIR/utility/emucd_64" ]]; then
  ROOT_DIR="$SCRIPT_DIR"
elif [[ -d "$SCRIPT_DIR/motor_can" ]]; then
  ROOT_DIR="$SCRIPT_DIR/motor_can"
else
  ROOT_DIR="$SCRIPT_DIR"
fi
UTILITY_DIR="${G2_INNODISK_UTILITY_DIR:-$ROOT_DIR}"
export LD_LIBRARY_PATH="$UTILITY_DIR:${UTILITY_DIR}/utility:${LD_LIBRARY_PATH:-}"

if [[ $EUID -eq 0 ]]; then
  SUDO=()
else
  SUDO=(sudo)
fi

EMUC_BIN="${G2_INNODISK_EMUCD_BIN:-$UTILITY_DIR/emucd_64}"
if [[ ! -x "$EMUC_BIN" && -x "$ROOT_DIR/utility/emucd_64" ]]; then
  EMUC_BIN="$ROOT_DIR/utility/emucd_64"
fi

build_utility_if_needed() {
  # emucd_64 present but without its execute bit (source synced from a Windows-edited tree): make would report
  # "Nothing to be done", so restore the bit instead of rebuilding.
  local bin
  for bin in "$EMUC_BIN" "$ROOT_DIR/utility/emucd_64" "$ROOT_DIR/emucd_64"; do
    if [[ -f "$bin" && ! -x "$bin" ]]; then
      echo "[innodisk-v4.3] $bin lost its execute bit; restoring."
      "${SUDO[@]}" chmod +x "$bin" || true
    fi
  done
  if [[ ! -x "$EMUC_BIN" && -x "$ROOT_DIR/utility/emucd_64" ]]; then
    EMUC_BIN="$ROOT_DIR/utility/emucd_64"
  fi
  if [[ -x "$EMUC_BIN" ]]; then
    return 0
  fi

  if [[ -d "$ROOT_DIR/utility" ]]; then
    echo "[innodisk-v4.3] emucd_64 not found; building utility..."
    make -C "$ROOT_DIR/utility"
    if [[ -x "$ROOT_DIR/utility/emucd_64" ]]; then
      EMUC_BIN="$ROOT_DIR/utility/emucd_64"
    elif [[ -x "$ROOT_DIR/emucd_64" ]]; then
      EMUC_BIN="$ROOT_DIR/emucd_64"
    fi
  fi

  if [[ ! -x "$EMUC_BIN" ]]; then
    echo "[innodisk-v4.3] missing emucd_64. Build the utility first: make -C $ROOT_DIR/utility" >&2
    return 1
  fi
}

resolve_tty() {
  local dev="$1"
  local resolved

  if [[ -e "$dev" ]]; then
    resolved="$(readlink -f "$dev")"
  elif [[ -e "/dev/$dev" ]]; then
    resolved="$(readlink -f "/dev/$dev")"
  else
    echo "[innodisk-v4.3] missing device: $dev" >&2
    return 1
  fi

  basename "$resolved"
}

wait_netdev() {
  local ifname="$1"
  local deadline=$((SECONDS + G2_INNODISK_NETDEV_WAIT_SEC))

  while ! ip link show "$ifname" >/dev/null 2>&1; do
    if (( SECONDS >= deadline )); then
      echo "[innodisk-v4.3] timeout waiting for $ifname" >&2
      ip -d link show type can >&2 || true
      return 1
    fi
    sleep 0.2
  done
}

start_device() {
  local dev="$1"
  local if0="$2"
  local if1="$3"
  local tty

  tty="$(resolve_tty "$dev")"
  echo "[innodisk-v4.3] start $dev -> /dev/$tty as $if0 $if1"
  "${SUDO[@]}" "$EMUC_BIN" \
    -f"${G2_INNODISK_FD_MODE}" \
    -s"${G2_INNODISK_BAUDRATE}" \
    -d"${G2_INNODISK_DATARATE}" \
    -e"${G2_INNODISK_ERROR_TYPE}" \
    "$tty" "$if0" "$if1"
}

run_can_test() {
  local dump_pid=""
  local iface can_id

  if ! command -v cansend >/dev/null 2>&1 || ! command -v candump >/dev/null 2>&1; then
    echo "[innodisk-v4.3] cansend or candump not found; skip CAN test." >&2
    return 1
  fi

  echo "[innodisk-v4.3] starting candump any (watching for 302..304 and 312..314)..."
  candump -t a any > "${G2_INNODISK_TEST_LOG}" 2>&1 &
  dump_pid=$!
  sleep 0.4

  for iface in "$MAP_A0" "$MAP_A1" "$MAP_B0" "$MAP_B1"; do
    for can_id in 302 303 304; do
      echo "[innodisk-v4.3] cansend $iface ${can_id}#"
      cansend "$iface" "${can_id}#"
      sleep "${G2_INNODISK_TEST_DELAY}"
    done
  done

  sleep "${G2_INNODISK_TEST_WAIT}"
  kill "$dump_pid" 2>/dev/null || true
  wait "$dump_pid" 2>/dev/null || true

  echo "[innodisk-v4.3] candump output (log: ${G2_INNODISK_TEST_LOG}):"
  cat "${G2_INNODISK_TEST_LOG}"
}

G2_INNODISK_BAUDRATE="${G2_INNODISK_BAUDRATE:-9}"      # 9 = 1Mbps
G2_INNODISK_DATARATE="${G2_INNODISK_DATARATE:-4}"      # ignored when FD off
G2_INNODISK_FD_MODE="${G2_INNODISK_FD_MODE:-0}"        # 0 = CAN2.0B
G2_INNODISK_ERROR_TYPE="${G2_INNODISK_ERROR_TYPE:-0}"  # EMUC_DIS_ALL
G2_INNODISK_NETDEV_WAIT_SEC="${G2_INNODISK_NETDEV_WAIT_SEC:-8}"

# Keep these defaults tied to physical USB paths. Do not use /dev/serial/by-id:
# two Innodisk modules report the same ID_SERIAL and by-id symlinks collide.
G2_INNODISK_DEV_A="${G2_INNODISK_DEV_A:-/dev/serial/by-path/platform-3610000.usb-usb-0:2:1.0}"
G2_INNODISK_DEV_B="${G2_INNODISK_DEV_B:-/dev/serial/by-path/platform-3610000.usb-usb-0:3:1.0}"

# Verified G2.3 leg mapping. The Rust controller expects:
# can1=RR, can2=RF, can3=LF, can4=LR.
G2_INNODISK_MAP_A="${G2_INNODISK_MAP_A:-can1 can4}"
G2_INNODISK_MAP_B="${G2_INNODISK_MAP_B:-can2 can3}"

read -r MAP_A0 MAP_A1 <<< "$G2_INNODISK_MAP_A"
read -r MAP_B0 MAP_B1 <<< "$G2_INNODISK_MAP_B"
if [[ -z "${MAP_A0:-}" || -z "${MAP_A1:-}" || -z "${MAP_B0:-}" || -z "${MAP_B1:-}" ]]; then
  echo "[innodisk-v4.3] G2_INNODISK_MAP_A and G2_INNODISK_MAP_B must each contain two interface names." >&2
  exit 1
fi

build_utility_if_needed

for dep in can can_raw can_bcm can_dev emuc2socketcan; do
  "${SUDO[@]}" modprobe "$dep" >/dev/null 2>&1 || true
done

echo "[innodisk-v4.3] stopping old emucd_64 and CAN netdevs..."
"${SUDO[@]}" pkill -2 -f emucd_64 2>/dev/null || true
sleep 1
"${SUDO[@]}" pkill -9 -f emucd_64 2>/dev/null || true

for ifname in can1 can2 can3 can4 canfd0 canfd1 canfd2 canfd3 emuccan0 emuccan1 emuccan2 emuccan3 \
  "$MAP_A0" "$MAP_A1" "$MAP_B0" "$MAP_B1"; do
  [[ -n "$ifname" ]] || continue
  "${SUDO[@]}" ip link set "$ifname" down 2>/dev/null || true
  "${SUDO[@]}" ip link del "$ifname" 2>/dev/null || true
done

start_device "$G2_INNODISK_DEV_A" "$MAP_A0" "$MAP_A1"
start_device "$G2_INNODISK_DEV_B" "$MAP_B0" "$MAP_B1"

for ifname in "$MAP_A0" "$MAP_A1" "$MAP_B0" "$MAP_B1"; do
  wait_netdev "$ifname"
  "${SUDO[@]}" ip link set "$ifname" txqueuelen 1000 || true
  "${SUDO[@]}" tc qdisc replace dev "$ifname" root pfifo || true
  "${SUDO[@]}" ip link set "$ifname" up
done

echo "[innodisk-v4.3] CAN interfaces are up:"
for ifname in "$MAP_A0" "$MAP_A1" "$MAP_B0" "$MAP_B1"; do
  ip -d link show "$ifname"
done

# G2_INNODISK_RUN_TEST=1 ./innodisk_can_rename_start.sh
# G2_INNODISK_RUN_TEST=1 G2_INNODISK_TEST_WAIT=2.5 ./innodisk_can_rename_start.sh
if [[ "${G2_INNODISK_RUN_TEST:-0}" == "1" ]]; then
  run_can_test
fi
