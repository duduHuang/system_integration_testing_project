#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# chrony setup for GNSS time: NMEA (gpsd SHM 0) + PPS /dev/pps1 (offline)
#
# Makes /etc/chrony/chrony.conf contain exactly one of each line:
#   refclock SHM 0 offset 0.0 delay 0.8 refid NMEA
#   refclock PPS /dev/pps1 lock NMEA refid PPS
# disables systemd-timesyncd, enables chrony at boot and restarts it.
#
# No network access: chrony must already be installed
# (offline_setup.sh step 1/7 installs it from offline_pkgs/deb).
# offline_setup.sh runs this script as its step 4/7.
#
# The file is only rewritten when its content changes; the previous
# version is then kept as chrony.conf.bak.<timestamp>.
#
# Usage:
#   sudo bash setup_chrony_pps.sh
#
# Exit code: 0 = configured, 1 = failed (reason printed as [ERROR]).
# ============================================================

CHRONY_CONF="/etc/chrony/chrony.conf"
BACKUP_SUFFIX="$(date +%Y%m%d_%H%M%S)"

LINE1='refclock SHM 0 offset 0.0 delay 0.8 refid NMEA'
LINE2='refclock PPS /dev/pps1 lock NMEA refid PPS'

log() {
    printf '  [chrony] %s\n' "$*"
}

die() {
    echo "  [ERROR] $*" >&2
    exit 1
}

if [[ $EUID -ne 0 ]]; then
    die "Please run with sudo: sudo bash $0"
fi

if [[ ! -f "$CHRONY_CONF" ]]; then
    die "$CHRONY_CONF not found (chrony not installed? run offline_setup.sh)"
fi

systemctl disable --now systemd-timesyncd 2>/dev/null || true

# Build the new content: drop any existing SHM 0 / PPS /dev/pps1 refclock lines
# and trailing blank lines, then append the two wanted lines.
TMP="$(mktemp)"
sed \
    -e '/^[[:space:]]*refclock[[:space:]]\+SHM[[:space:]]\+0\([[:space:]]\|$\)/d' \
    -e '/^[[:space:]]*refclock[[:space:]]\+PPS[[:space:]]\+\/dev\/pps1\([[:space:]]\|$\)/d' \
    "$CHRONY_CONF" > "$TMP"
while [[ -s "$TMP" ]] && [[ -z "$(tail -n 1 "$TMP")" ]]; do
    sed -i '$d' "$TMP"
done
printf '\n%s\n%s\n' "$LINE1" "$LINE2" >> "$TMP"

if cmp -s "$TMP" "$CHRONY_CONF"; then
    log "Unchanged: $CHRONY_CONF"
    rm -f "$TMP"
else
    cp -a "$CHRONY_CONF" "${CHRONY_CONF}.bak.${BACKUP_SUFFIX}"
    log "Backup   : ${CHRONY_CONF}.bak.${BACKUP_SUFFIX}"
    cat "$TMP" > "$CHRONY_CONF"      # keep the original owner and mode
    rm -f "$TMP"
    log "Written  : $CHRONY_CONF"
fi

SHM_COUNT="$(grep -Ec '^[[:space:]]*refclock[[:space:]]+SHM[[:space:]]+0([[:space:]]|$)' "$CHRONY_CONF" || true)"
PPS_COUNT="$(grep -Ec '^[[:space:]]*refclock[[:space:]]+PPS[[:space:]]+/dev/pps1([[:space:]]|$)' "$CHRONY_CONF" || true)"
if [[ "$SHM_COUNT" -ne 1 || "$PPS_COUNT" -ne 1 ]]; then
    die "refclock configuration is not unique (SHM 0: $SHM_COUNT, PPS: $PPS_COUNT)"
fi

systemctl enable chrony >/dev/null 2>&1 || true
systemctl restart chrony || die "Could not restart chrony"

log "chrony: enabled=$(systemctl is-enabled chrony 2>/dev/null || true) active=$(systemctl is-active chrony 2>/dev/null || true)"
log "Done. Check lock state after a GNSS fix: chronyc sources -v"
