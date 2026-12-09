#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# Jetson GNSS / gpsd setup (offline)
#
# Default configuration:
#   User       : syncrobotic
#   GNSS device: /dev/ttyTHS1
#   Baudrate   : 38400
#
# Writes /etc/default/gpsd and the systemd drop-in
#   /etc/systemd/system/gpsd.service.d/override.conf
# (the same as 'sudo systemctl edit gpsd.service'), enables gpsd
# at boot and restarts it.
#
# No network access: gpsd and gpsd-clients must already be installed
# (offline_setup.sh step 1/7 installs them from offline_pkgs/deb).
# offline_setup.sh runs this script as its step 3/7.
#
# A file is only rewritten when its content changes; the previous
# version is then kept as <file>.bak.<timestamp>.
#
# Usage:
#   sudo bash setup_gpsd_ttyTHS1.sh
#
# Optional overrides:
#   sudo GNSS_USER=syncrobotic \
#        GNSS_DEV=/dev/ttyTHS1 \
#        GNSS_BAUD=38400 \
#        bash setup_gpsd_ttyTHS1.sh
#
# Exit code: 0 = configured, 1 = failed (reason printed as [ERROR]).
# ============================================================

GNSS_USER="${GNSS_USER:-syncrobotic}"
GNSS_DEV="${GNSS_DEV:-/dev/ttyTHS1}"
GNSS_BAUD="${GNSS_BAUD:-38400}"

GPSD_DEFAULT="/etc/default/gpsd"
GPSD_DROPIN_DIR="/etc/systemd/system/gpsd.service.d"
GPSD_OVERRIDE="${GPSD_DROPIN_DIR}/override.conf"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"

log() {
    printf '  [gpsd] %s\n' "$*"
}

die() {
    echo "  [ERROR] $*" >&2
    exit 1
}

# Install NEW as TARGET only when the content differs; back up the old file first.
install_if_changed() {
    local new="$1" target="$2"
    if [[ -f "$target" ]] && cmp -s "$new" "$target"; then
        log "Unchanged: ${target}"
        rm -f "$new"
        return 0
    fi
    if [[ -f "$target" ]]; then
        cp -a "$target" "${target}.bak.${TIMESTAMP}"
        log "Backup   : ${target}.bak.${TIMESTAMP}"
    fi
    install -m 0644 "$new" "$target"
    rm -f "$new"
    log "Written  : ${target}"
}

if [[ "${EUID}" -ne 0 ]]; then
    die "Please run with sudo: sudo bash $0"
fi

# ------------------------------------------------------------
# 1. Packages must already be installed (no apt: the board is offline)
# ------------------------------------------------------------
for pkg in gpsd gpsd-clients; do
    if ! dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
        die "Package not installed: ${pkg} (run offline_setup.sh, it installs the offline .deb)"
    fi
done

# /dev/ttyTHS1 -> dev-ttyTHS1.device
DEVICE_UNIT="$(systemd-escape --path --suffix=device "${GNSS_DEV}")"
log "User=${GNSS_USER}  device=${GNSS_DEV}  baud=${GNSS_BAUD}  unit=${DEVICE_UNIT}"

# ------------------------------------------------------------
# 2. Serial access for the user
# ------------------------------------------------------------
if id "${GNSS_USER}" >/dev/null 2>&1; then
    usermod -a -G dialout "${GNSS_USER}"
    log "User ${GNSS_USER} is in group dialout (log out and in again for interactive shells)"
else
    log "[WARN] User does not exist, dialout group not changed: ${GNSS_USER}"
fi

# ------------------------------------------------------------
# 3. /etc/default/gpsd
# ------------------------------------------------------------
TMP="$(mktemp)"
cat > "$TMP" <<EOT
# Configured by gps/setup_gpsd_ttyTHS1.sh
DEVICES="${GNSS_DEV}"
GPSD_OPTIONS="-n"
USBAUTO="false"
START_DAEMON="true"
EOT
install_if_changed "$TMP" "${GPSD_DEFAULT}"

# ------------------------------------------------------------
# 4. gpsd.service drop-in: wait for the device, set the baud rate first
# ------------------------------------------------------------
mkdir -p "${GPSD_DROPIN_DIR}"
TMP="$(mktemp)"
cat > "$TMP" <<EOT
[Unit]
Requires=${DEVICE_UNIT}
After=${DEVICE_UNIT}

[Service]
ExecStartPre=/bin/stty -F ${GNSS_DEV} ${GNSS_BAUD} cs8 -cstopb -parenb -ixon -ixoff -crtscts
EOT
install_if_changed "$TMP" "${GPSD_OVERRIDE}"

# ------------------------------------------------------------
# 5. Enable at boot and restart
# ------------------------------------------------------------
systemctl daemon-reload
systemctl enable gpsd.socket >/dev/null 2>&1 || true
# Also start gpsd at boot. With only the socket enabled, gpsd runs only while a
# client is connected, but chrony reads NMEA time from gpsd's SHM continuously.
if ! systemctl enable gpsd.service >/dev/null 2>&1; then
    die "Could not enable gpsd.service at boot"
fi
systemctl restart gpsd.socket || die "Could not restart gpsd.socket"
# May fail if the device is not ready yet; check_env.py reports the final state.
if ! systemctl restart gpsd.service; then
    log "[WARN] gpsd.service did not start now (is ${GNSS_DEV} present?)"
fi

log "gpsd.service: enabled=$(systemctl is-enabled gpsd.service 2>/dev/null || true) active=$(systemctl is-active gpsd.service 2>/dev/null || true)"
if [[ ! -e "${GNSS_DEV}" ]]; then
    log "[WARN] ${GNSS_DEV} does not currently exist"
fi
log "Done. Raw data test: gpspipe -r -n 20"
