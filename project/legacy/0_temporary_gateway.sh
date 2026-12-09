#!/bin/bash
# Temporarily configure default gateway on Jetson.
# No NetworkManager profile changes are made.
# Usage:
#   sudo bash temporary_gateway.sh apply
#   sudo bash temporary_gateway.sh remove
#   sudo bash temporary_gateway.sh status

set -euo pipefail

IFACE="enP5p1s0f1"
GATEWAY="192.168.1.1"
METRIC="10"

if [[ $EUID -ne 0 ]]; then
    echo "Please run with sudo."
    exit 1
fi

case "${1:-apply}" in
    apply)
        if ! ip link show "$IFACE" >/dev/null 2>&1; then
            echo "ERROR: Interface $IFACE not found."
            exit 1
        fi

        # Verify that the gateway is reachable through this interface's subnet.
        if ! ip -4 route get "$GATEWAY" 2>/dev/null | grep -q "dev $IFACE"; then
            echo "ERROR: $GATEWAY is not routed through $IFACE."
            echo "Check the interface IP address and subnet."
            exit 1
        fi

        if ip -4 route show default | grep -Eq "^default via ${GATEWAY} dev ${IFACE} .*metric ${METRIC}([[:space:]]|$)|^default via ${GATEWAY} dev ${IFACE} metric ${METRIC}([[:space:]]|$)"; then
            echo "Temporary gateway already exists."
        else
            ip route add default via "$GATEWAY" dev "$IFACE" metric "$METRIC"
            echo "Temporary gateway added."
        fi
        ;;

    remove)
        ip route del default via "$GATEWAY" dev "$IFACE" metric "$METRIC" 2>/dev/null || true
        echo "Temporary gateway removed."
        ;;

    status)
        echo "Current default routes:"
        ip -4 route show default
        ;;

    *)
        echo "Usage: sudo bash $0 [apply|remove|status]"
        exit 1
        ;;
esac
