#!/bin/bash
# Run on the ARC6N0-SYR target: sudo bash set_syr_i350_static_ip.sh
# Persistent IPv4 configuration; f0/f3 are not modified.
set -euo pipefail
export LC_ALL=C

if [ "${EUID}" -ne 0 ]; then
    echo "Run as root: sudo bash $0" >&2
    exit 1
fi
for command_name in nmcli ip; do
    if ! command -v "${command_name}" >/dev/null 2>&1; then
        echo "Required command not found: ${command_name}" >&2
        exit 1
    fi
done
if [ "$(nmcli -t -f RUNNING general)" != "running" ]; then
    echo "NetworkManager is not running. Start it before running this script." >&2
    exit 1
fi

# Check both interfaces before changing either connection.
for iface in enP5p1s0f1 enP5p1s0f2; do
    if [ ! -d "/sys/class/net/${iface}" ]; then
        echo "Interface not found: ${iface}. Check the actual interface names with: ip -br link" >&2
        exit 1
    fi
    if [ "$(nmcli -g GENERAL.NM-MANAGED device show "${iface}")" != "yes" ]; then
        echo "NetworkManager does not manage ${iface}; check its configuration first." >&2
        exit 1
    fi
done

echo "Setting persistent static IPv4 addresses; activating them may interrupt SSH on f1/f2."

# Save both profiles before activating either interface.
while read -r iface address uuid; do
    if ! nmcli connection show uuid "${uuid}" >/dev/null 2>&1; then
        # Some nmcli versions reject connection.uuid even during "add".
        # Load a native keyfile instead, keeping the UUID used by the BSP.
        connections_dir=/etc/NetworkManager/system-connections
        install -d -m 755 "${connections_dir}"
        profile="${connections_dir}/syr-${iface}.nmconnection"
        profile_tmp=$(mktemp "${connections_dir}/.syr-${iface}.XXXXXX")
        cat > "${profile_tmp}" <<EOF
[connection]
id=syr-${iface}
uuid=${uuid}
type=ethernet
interface-name=${iface}
autoconnect=false

[ethernet]

[ipv4]
method=manual
address1=${address}
never-default=true

[ipv6]
method=auto
never-default=true
EOF
        chown root:root "${profile_tmp}"
        chmod 600 "${profile_tmp}"
        mv -f "${profile_tmp}" "${profile}"
        nmcli connection load "${profile}"
    fi
    nmcli connection modify uuid "${uuid}" \
        connection.interface-name "${iface}" \
        connection.autoconnect yes connection.autoconnect-priority 999 \
        ipv4.method manual ipv4.addresses "${address}" \
        ipv4.gateway "" ipv4.dns "" ipv4.dns-search "" ipv4.routes "" \
        ipv4.never-default yes \
        ipv6.method auto ipv6.never-default yes
    echo "Saved ${iface}: ${address} (no IPv4 gateway or DNS)"
done <<'EOF'
enP5p1s0f1 192.168.1.100/24 782fa995-d14e-4b28-933b-874df4e00b01
enP5p1s0f2 192.168.10.100/24 782fa995-d14e-4b28-933b-874df4e00b02
EOF

activation_failed=0
while read -r iface uuid; do
    if [ "$(nmcli -g WIRED-PROPERTIES.CARRIER device show "${iface}")" = "off" ]; then
        echo "${iface}: no carrier; saved profile will autoconnect when the link is available."
        continue
    fi
    if ! nmcli --wait 15 connection up uuid "${uuid}" ifname "${iface}"; then
        echo "${iface}: profile saved, but activation failed. Check: nmcli device show ${iface}" >&2
        activation_failed=1
    fi
done <<'EOF'
enP5p1s0f1 782fa995-d14e-4b28-933b-874df4e00b01
enP5p1s0f2 782fa995-d14e-4b28-933b-874df4e00b02
EOF

echo
echo "Current IPv4 addresses:"
ip -4 -br address show dev enP5p1s0f1
ip -4 -br address show dev enP5p1s0f2
echo "Profiles persist across reboots. f0/f3 configuration was not modified."
exit "${activation_failed}"
