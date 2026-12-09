#!/usr/bin/env bash
set -euo pipefail

CHRONY_CONF="/etc/chrony/chrony.conf"
BACKUP_SUFFIX="$(date +%Y%m%d_%H%M%S)"

LINE1='refclock SHM 0 offset 0.0 delay 0.8 refid NMEA'
LINE2='refclock PPS /dev/pps1 lock NMEA refid PPS'

if [[ $EUID -ne 0 ]]; then
    echo "Please run this script with sudo:"
    echo "  sudo $0"
    exit 1
fi

echo "== Install chrony if needed =="
if ! dpkg-query -W -f='${Status}' chrony 2>/dev/null | grep -q 'install ok installed'; then
    echo "chrony is not installed. Installing..."
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y chrony
else
    echo "chrony is already installed."
fi

if [[ ! -f "$CHRONY_CONF" ]]; then
    echo "ERROR: $CHRONY_CONF does not exist after chrony installation."
    exit 1
fi

echo
echo "== Disable systemd-timesyncd =="
systemctl disable --now systemd-timesyncd 2>/dev/null || true

echo
echo "== Back up chrony config =="
BACKUP="${CHRONY_CONF}.bak.${BACKUP_SUFFIX}"
cp -a "$CHRONY_CONF" "$BACKUP"
echo "Backup created: $BACKUP"

echo
echo "== Configure PPS/NMEA refclocks =="

sed -i \
    -e '/^[[:space:]]*refclock[[:space:]]\+SHM[[:space:]]\+0\([[:space:]]\|$\)/d' \
    -e '/^[[:space:]]*refclock[[:space:]]\+PPS[[:space:]]\+\/dev\/pps1\([[:space:]]\|$\)/d' \
    "$CHRONY_CONF"

while [[ -s "$CHRONY_CONF" ]] && [[ -z "$(tail -n 1 "$CHRONY_CONF")" ]]; do
    sed -i '$d' "$CHRONY_CONF"
done

printf '\n%s\n%s\n' "$LINE1" "$LINE2" >> "$CHRONY_CONF"

echo "Configured: $LINE1"
echo "Configured: $LINE2"

echo
echo "== Verify unique refclock entries =="
SHM_COUNT="$(grep -Ec '^[[:space:]]*refclock[[:space:]]+SHM[[:space:]]+0([[:space:]]|$)' "$CHRONY_CONF" || true)"
PPS_COUNT="$(grep -Ec '^[[:space:]]*refclock[[:space:]]+PPS[[:space:]]+/dev/pps1([[:space:]]|$)' "$CHRONY_CONF" || true)"

if [[ "$SHM_COUNT" -ne 1 || "$PPS_COUNT" -ne 1 ]]; then
    echo "ERROR: refclock configuration is not unique."
    echo "SHM 0 entries : $SHM_COUNT"
    echo "PPS entries   : $PPS_COUNT"
    exit 1
fi

grep -nE '^[[:space:]]*refclock[[:space:]]+(SHM[[:space:]]+0|PPS[[:space:]]+/dev/pps1)([[:space:]]|$)' "$CHRONY_CONF"

echo
echo "== Restart gpsd if installed =="
if systemctl list-unit-files gpsd.service >/dev/null 2>&1; then
    systemctl restart gpsd.socket 2>/dev/null || true
    systemctl restart gpsd.service 2>/dev/null || true
    echo "gpsd restart requested."
else
    echo "gpsd service not found; skipping."
fi

echo
echo "== Restart chrony =="
systemctl restart chrony

echo
echo "== Wait for initial refclock samples =="
sleep 20

echo
echo "== Verification =="
systemctl --no-pager --full status chrony || true

echo
echo "chronyc sources -v:"
chronyc sources -v || true

echo
echo "chronyc sourcestats -v:"
chronyc sourcestats -v || true

echo
echo "chronyc tracking:"
chronyc tracking || true

echo
echo "Done."
