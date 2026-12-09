#!/bin/bash

# ============================================================
# FN990 SIM Card Connectivity Test
# Jetson Ubuntu 22.04 / NetworkManager
# ============================================================

set -o pipefail

CONNECTION="FN990-SIM"
APN="internet"
MODEM_DEVICE="cdc-wdm0"
WWAN_IF="wwan0"

TEST_HOST="www.google.com"
TEST_IP="8.8.8.8"

LOG_DIR="./sim_test_logs"
mkdir -p "$LOG_DIR"

LOG_FILE="${LOG_DIR}/sim_test_$(date +%Y%m%d_%H%M%S).log"

PASS_COUNT=0
FAIL_COUNT=0
WARN_COUNT=0

# ------------------------------------------------------------
# Logging
# ------------------------------------------------------------

log()
{
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" | tee -a "$LOG_FILE"
}

pass()
{
    PASS_COUNT=$((PASS_COUNT + 1))
    log "[PASS] $*"
}

fail()
{
    FAIL_COUNT=$((FAIL_COUNT + 1))
    log "[FAIL] $*"
}

warn()
{
    WARN_COUNT=$((WARN_COUNT + 1))
    log "[WARN] $*"
}

section()
{
    log ""
    log "========== $* =========="
}

# ------------------------------------------------------------
# Check root
# ------------------------------------------------------------

if [ "$EUID" -ne 0 ]; then
    echo "Please run with sudo:"
    echo "sudo $0"
    exit 1
fi

log "=========================================="
log " FN990 SIM Card Connectivity Test"
log "=========================================="
log "Connection : $CONNECTION"
log "APN        : $APN"
log "Modem      : $MODEM_DEVICE"
log "Interface  : $WWAN_IF"
log "Log file   : $LOG_FILE"

# ------------------------------------------------------------
# 1. Update package list
# ------------------------------------------------------------

section "[1/7] Updating package list"

if apt-get update >> "$LOG_FILE" 2>&1; then
    pass "APT update"
else
    warn "APT update failed"
fi

# ------------------------------------------------------------
# 2. Install required packages
# ------------------------------------------------------------

section "[2/7] Installing required packages"

if apt-get install -y network-manager libqmi-utils udhcpc curl \
    >> "$LOG_FILE" 2>&1; then
    pass "Required packages installed"
else
    fail "Package installation failed"
    exit 1
fi

# ------------------------------------------------------------
# 3. Start NetworkManager
# ------------------------------------------------------------

section "[3/7] Starting NetworkManager"

systemctl enable NetworkManager >> "$LOG_FILE" 2>&1
systemctl start NetworkManager >> "$LOG_FILE" 2>&1

if systemctl is-active --quiet NetworkManager; then
    pass "NetworkManager is running"
else
    fail "NetworkManager is not running"
    exit 1
fi

# ------------------------------------------------------------
# 4. Check / create connection profile
# ------------------------------------------------------------

section "[4/7] Checking connection profile"

if ! nmcli -t -f NAME connection show | grep -Fxq "$CONNECTION"; then

    log "Creating connection profile..."

    if nmcli connection add \
        type gsm \
        ifname "$MODEM_DEVICE" \
        con-name "$CONNECTION" \
        gsm.apn "$APN" \
        ipv4.method auto \
        ipv6.method disabled \
        >> "$LOG_FILE" 2>&1; then

        pass "Connection profile created"
    else
        fail "Cannot create connection profile"
        exit 1
    fi
else
    pass "Connection profile exists"
fi

# ------------------------------------------------------------
# 5. Configure and activate SIM connection
# ------------------------------------------------------------

section "[5/7] Configuring SIM connection"

nmcli connection modify "$CONNECTION" \
    gsm.apn "$APN" \
    ipv4.method auto \
    ipv6.method disabled \
    connection.autoconnect yes

nmcli connection show "$CONNECTION" >> "$LOG_FILE" 2>&1

log "Activating $CONNECTION ..."

if nmcli connection up "$CONNECTION" \
    >> "$LOG_FILE" 2>&1; then
    pass "SIM connection activated"
else
    fail "SIM connection activation failed"
fi

# Wait for WWAN interface and IPv4 address
log "Waiting for WWAN IPv4 address..."

IP_ADDR=""

for i in $(seq 1 30); do
    IP_ADDR=$(ip -4 -o addr show dev "$WWAN_IF" 2>/dev/null \
        | awk '{print $4}' | head -n 1)

    if [ -n "$IP_ADDR" ]; then
        break
    fi

    sleep 1
done

if [ -n "$IP_ADDR" ]; then
    pass "WWAN IPv4 address: $IP_ADDR"
else
    fail "WWAN IPv4 address not assigned"
fi

# ------------------------------------------------------------
# 6. Network status
# ------------------------------------------------------------

section "[6/7] Network status"

log "NetworkManager Device Status:"
nmcli device status 2>&1 | tee -a "$LOG_FILE"

log "Modem Device:"
nmcli device show "$MODEM_DEVICE" 2>&1 | tee -a "$LOG_FILE"

log "WWAN Interface:"
ip addr show dev "$WWAN_IF" 2>&1 | tee -a "$LOG_FILE"

log "Routing Table:"
ip -4 route 2>&1 | tee -a "$LOG_FILE"

log "Active Connection:"
nmcli connection show --active "$CONNECTION" \
    2>&1 | tee -a "$LOG_FILE"

# Verify modem state
MODEM_STATE=$(nmcli -g GENERAL.STATE device show "$MODEM_DEVICE" \
    2>/dev/null | head -n 1)

if [[ "$MODEM_STATE" == *connected* ]]; then
    pass "Modem device connected"
else
    warn "Modem state: ${MODEM_STATE:-unknown}"
fi

# Verify IP
if [ -n "$IP_ADDR" ]; then
    pass "WWAN IPv4 address assigned"
else
    fail "WWAN has no IPv4 address"
fi

# Verify default route
DEFAULT_ROUTE=$(ip -4 route show default 2>/dev/null)

if echo "$DEFAULT_ROUTE" | grep -q "dev $WWAN_IF"; then
    pass "WWAN default route exists"
    log "$DEFAULT_ROUTE"
else
    fail "WWAN default route not found"
    log "Current default route: ${DEFAULT_ROUTE:-none}"
fi

# Get gateway
GATEWAY=$(ip -4 route show default dev "$WWAN_IF" \
    | awk '/default/ {print $3; exit}')

# Get DNS from active connection
DNS_LIST=$(nmcli -g IP4.DNS connection show --active "$CONNECTION" \
    2>/dev/null | grep -E '^[0-9]+\.' || true)

DNS_SERVER=$(echo "$DNS_LIST" | head -n 1)

log "WWAN Gateway: ${GATEWAY:-none}"
log "WWAN DNS: ${DNS_LIST:-none}"

# ------------------------------------------------------------
# 7. Internet connectivity tests
# ------------------------------------------------------------

section "[7/7] Internet connectivity tests"

# Test 1: Gateway
if [ -n "$GATEWAY" ]; then
    if ping -I "$WWAN_IF" -c 3 -W 3 "$GATEWAY" \
        >> "$LOG_FILE" 2>&1; then
        pass "Gateway ping ($GATEWAY)"
    else
        warn "Gateway ping failed (ICMP may be blocked)"
    fi
else
    warn "Gateway unavailable; skip gateway ping"
fi

# Test 2: External IPv4
if [ -n "$IP_ADDR" ]; then
    if ping -I "$WWAN_IF" -c 3 -W 3 "$TEST_IP" \
        >> "$LOG_FILE" 2>&1; then
        pass "External IPv4 ping ($TEST_IP)"
    else
        warn "External IPv4 ping failed"
    fi
else
    warn "No WWAN IP; skip external ping"
fi

# Test 3: DNS resolution
if [ -n "$DNS_SERVER" ]; then
    log "Testing DNS server: $DNS_SERVER"

    if command -v nslookup >/dev/null 2>&1; then
        if timeout 10 nslookup "$TEST_HOST" "$DNS_SERVER" \
            >> "$LOG_FILE" 2>&1; then
            pass "DNS resolution via $DNS_SERVER"
        else
            fail "DNS resolution failed"
        fi
    elif command -v busybox >/dev/null 2>&1; then
        if timeout 10 busybox nslookup "$TEST_HOST" "$DNS_SERVER" \
            >> "$LOG_FILE" 2>&1; then
            pass "DNS resolution via $DNS_SERVER"
        else
            fail "DNS resolution failed"
        fi
    else
        warn "No nslookup utility; DNS test skipped"
    fi
else
    warn "No WWAN DNS server found; DNS test skipped"
fi

# Test 4: HTTPS using WWAN interface
if [ -n "$IP_ADDR" ]; then
    HTTP_CODE=$(curl \
        --interface "$WWAN_IF" \
        --silent \
        --show-error \
        --location \
        --output /dev/null \
        --write-out '%{http_code}' \
        --connect-timeout 10 \
        --max-time 20 \
        "https://$TEST_HOST" 2>> "$LOG_FILE")

    CURL_RC=$?

    if [ "$CURL_RC" -eq 0 ] && \
       [[ "$HTTP_CODE" =~ ^[0-9]{3}$ ]]; then
        pass "HTTPS via WWAN (HTTP $HTTP_CODE)"
    else
        fail "HTTPS via WWAN failed (curl=$CURL_RC, HTTP=${HTTP_CODE:-none})"
    fi
else
    warn "No WWAN IP; HTTPS test skipped"
fi

# ------------------------------------------------------------
# Final summary
# ------------------------------------------------------------

section "FINAL TEST SUMMARY"

log "PASS : $PASS_COUNT"
log "FAIL : $FAIL_COUNT"
log "WARN : $WARN_COUNT"

log "------------------------------------------"

if [ -n "$IP_ADDR" ] && \
   echo "$DEFAULT_ROUTE" | grep -q "dev $WWAN_IF" && \
   [ "$FAIL_COUNT" -eq 0 ]; then

    log "[SUCCESS] FN990 SIM and Internet connectivity test passed"
    RESULT=0
else
    log "[INCOMPLETE] SIM or Internet connectivity test needs attention"
    RESULT=1
fi

log "Log file: $LOG_FILE"
log "=========================================="

exit "$RESULT"
