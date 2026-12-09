#!/usr/bin/env bash
# ==============================================================================
# AGX SOM Fully-Offline Environment Setup Script
# ==============================================================================
# Installs all required APT (.deb) & Python (.whl) packages from ./offline_pkgs/
# without internet access, configures gpsd (/dev/ttyTHS1) and chrony (/dev/pps1) via gps/*.sh,
# NetworkManager (FN990-SIM), the we310k6 Wi-Fi/BT driver, the TechNexion
# AR0234 camera driver + /dev/cam-* links (camera/install_camera.sh), the
# NVIDIA GStreamer plugins for the camera stream tool (nvidia-l4t-gstreamer),
# the LiDAR boot power service (livox-mid360-power -> lidar-power.service),
# and runs check_env.py at the end.
#
# Requires Ubuntu 22.04 (JetPack 6) with kernel 5.15.185-tegra: the offline
# packages and the prebuilt vendor drivers only match that combination.
#
# Usage on AGX SOM:
#   sudo bash offline_setup.sh
#   sudo bash offline_setup.sh --force   # force reinstall .deb/.whl
#
# Exit codes:
#   0  setup finished, no failures, check_env.py all OK
#   1  failures (listed in the summary at the end)
#   2  setup finished without failures, but a power cycle is required for new
#      drivers; afterwards run
#        sudo python3 check_env.py
#      (check_env.py results before the power cycle are not final)
#
# Do NOT use 'reboot' (it triggers the buzzer): sync && sudo poweroff, switch the
# robot off with the battery key, wait 10+ seconds, then power on.
# ==============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEB_DIR="${SCRIPT_DIR}/offline_pkgs/deb"
WHL_DIR="${SCRIPT_DIR}/offline_pkgs/whl"
TARGET_USER="${SUDO_USER:-syncrobotic}"
FORCE_INSTALL=0
EXPECTED_UBUNTU="22.04"
EXPECTED_KERNEL="5.15.185-tegra"
FAILURES=()

if [[ "${1:-}" == "--force" ]]; then
    FORCE_INSTALL=1
fi

if [[ "${EUID}" -ne 0 ]]; then
    echo "[ERROR] Please run with sudo: sudo bash $0" >&2
    exit 1
fi

log() {
    printf '\n[%s] %s\n' "$(date '+%H:%M:%S')" "$*"
}

# Record a failure and keep going, so one problem does not hide the others.
# All failures are listed at the end and make the script exit with 1.
fail() {
    echo "  [FAIL] $*" >&2
    FAILURES+=("$*")
}

pkg_installed() {
    dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "install ok installed"
}

# ------------------------------------------------------------------------------
# 0. Preflight: OS and kernel version
# ------------------------------------------------------------------------------
log "[0/7] Checking OS and kernel version"

OS_VERSION="$(. /etc/os-release 2>/dev/null && echo "${VERSION_ID:-unknown}")"
KREL="$(uname -r)"
echo "  Ubuntu : ${OS_VERSION} (expected ${EXPECTED_UBUNTU})"
echo "  Kernel : ${KREL} (expected ${EXPECTED_KERNEL})"
if [[ -f /etc/nv_tegra_release ]]; then
    echo "  L4T    : $(head -n1 /etc/nv_tegra_release)"
fi

PREFLIGHT_OK=1
if [[ "$OS_VERSION" != "$EXPECTED_UBUNTU" ]]; then
    echo "[ERROR] Ubuntu ${OS_VERSION} is not supported: the offline .deb/.whl packages are for Ubuntu ${EXPECTED_UBUNTU} (Python 3.10)." >&2
    PREFLIGHT_OK=0
fi
if [[ "$KREL" != "$EXPECTED_KERNEL" ]]; then
    echo "[ERROR] Kernel ${KREL} is not supported: the vendor BT driver hci_uart.ko is only built for ${EXPECTED_KERNEL}." >&2
    PREFLIGHT_OK=0
fi
if [[ "$PREFLIGHT_OK" -ne 1 ]]; then
    echo "        Nothing was changed. Flash the expected JetPack image or get matching drivers from the vendor." >&2
    exit 1
fi

# ------------------------------------------------------------------------------
# 1. Offline APT (.deb) packages
# ------------------------------------------------------------------------------
log "[1/7] Checking required system packages (offline .deb)"

# pulseaudio-module-bluetooth is needed by the vendor Wi-Fi/BT installer in step 6
# (BT audio). It must be installed here, otherwise that installer runs apt-get.
#
# nvidia-l4t-gstreamer provides the nvvidconv / nvjpegenc GStreamer plugins used
# by the camera stream tool (hardware JPEG). It must be the same version as the
# installed nvidia-l4t-multimedia, see docs/PACKAGE_nvidia-l4t-gstreamer.md.
#
# livox-mid360-power installs lidar-power.service, which powers the Livox Mid-360
# at every boot (GPIO08 = PBB.01, GPIO09 = PBB.00; it never touches GPIO35). The
# service runs as the 'syncrobotic' account and the package's postinst fails
# without that account, so the .deb is left out when the account does not exist.
# Installing it restarts the service: the LiDAR is power-cycled once.
LIDAR_PKG="livox-mid360-power"
LIDAR_SVC="lidar-power.service"
LIDAR_USER="syncrobotic"
REQUIRED_PKGS=(gpsd gpsd-clients chrony network-manager libqmi-utils udhcpc curl gpiod python3-pip
               pulseaudio-module-bluetooth nvidia-l4t-gstreamer "$LIDAR_PKG")
GST_PKG_SKIPPED=0
LIDAR_PKG_SKIPPED=0
DPKG_RAN=0

# lidar-power.service runs gpiofind and opens /dev/gpiochip* as LIDAR_USER. Those
# devices are root:gpio 0660 (60-jetson-gpio-common.rules), so the account must
# be in the 'gpio' group, otherwise the service fails with "Permission denied".
# Do this before dpkg, because installing the package starts the service.
if id "$LIDAR_USER" >/dev/null 2>&1; then
    if id -nG "$LIDAR_USER" | tr ' ' '\n' | grep -qx gpio; then
        echo "  Account '${LIDAR_USER}' is in group 'gpio'."
    elif ! getent group gpio >/dev/null 2>&1; then
        fail "group 'gpio' does not exist: ${LIDAR_SVC} cannot open /dev/gpiochip* as '${LIDAR_USER}'"
    elif usermod -aG gpio "$LIDAR_USER"; then
        echo "  Added account '${LIDAR_USER}' to group 'gpio' (log out and in again for interactive shells)."
    else
        fail "could not add '${LIDAR_USER}' to group 'gpio': ${LIDAR_SVC} will fail with Permission denied"
    fi
fi
MISSING_PKGS=()
for pkg in "${REQUIRED_PKGS[@]}"; do
    if ! pkg_installed "$pkg"; then
        MISSING_PKGS+=("$pkg")
    fi
done

if [[ "${#MISSING_PKGS[@]}" -eq 0 && "$FORCE_INSTALL" -eq 0 ]]; then
    echo "  All required system packages are already installed. Skipping dpkg."
else
    if [[ ! -d "$DEB_DIR" ]] || ! ls "$DEB_DIR"/*.deb >/dev/null 2>&1; then
        echo "[ERROR] Offline .deb directory not found or empty: $DEB_DIR" >&2
        exit 1
    fi
    # chrony and systemd-timesyncd conflict (both provide time-daemon). apt removes
    # systemd-timesyncd automatically when installing chrony, but 'dpkg -i' does not:
    # it refuses to install chrony at all. Remove it first, as apt would.
    if ! pkg_installed chrony && pkg_installed systemd-timesyncd \
       && ls "$DEB_DIR"/chrony_*.deb >/dev/null 2>&1; then
        echo "  Removing systemd-timesyncd (conflicts with chrony) ..."
        systemctl disable --now systemd-timesyncd 2>/dev/null || true
        if ! DEBIAN_FRONTEND=noninteractive dpkg -r systemd-timesyncd; then
            echo "  [WARN] Could not remove systemd-timesyncd; chrony will fail to install." >&2
        fi
    fi

    # Leave the nvidia-l4t-gstreamer .deb out when its version differs from the
    # installed nvidia-l4t-multimedia: the plugins call into the multimedia
    # libraries, so a mismatched pair may install but not run.
    MM_VER=""
    if pkg_installed nvidia-l4t-multimedia; then
        MM_VER="$(dpkg-query -W -f='${Version}' nvidia-l4t-multimedia 2>/dev/null || true)"
    fi
    DEB_FILES=()
    for deb in "$DEB_DIR"/*.deb; do
        if [[ "$(basename "$deb")" == nvidia-l4t-gstreamer_*.deb ]]; then
            GST_DEB_VER="$(dpkg-deb -f "$deb" Version 2>/dev/null || true)"
            if [[ -z "$MM_VER" || "$GST_DEB_VER" != "$MM_VER" ]]; then
                echo "  Skipping $(basename "$deb"): version ${GST_DEB_VER:-unknown}, nvidia-l4t-multimedia is ${MM_VER:-not installed}."
                if ! pkg_installed nvidia-l4t-gstreamer; then
                    GST_PKG_SKIPPED=1
                    fail "nvidia-l4t-gstreamer not installed: offline .deb is ${GST_DEB_VER:-unknown} but nvidia-l4t-multimedia is ${MM_VER:-not installed}; put the matching .deb into offline_pkgs/deb"
                fi
                continue
            fi
        fi
        if [[ "$(basename "$deb")" == "${LIDAR_PKG}"_*.deb ]] && ! id "$LIDAR_USER" >/dev/null 2>&1; then
            echo "  Skipping $(basename "$deb"): account '${LIDAR_USER}' does not exist."
            if ! pkg_installed "$LIDAR_PKG"; then
                LIDAR_PKG_SKIPPED=1
                fail "${LIDAR_PKG} not installed: ${LIDAR_SVC} runs as '${LIDAR_USER}' and that account does not exist; create/rename the account, then run this script again"
            fi
            continue
        fi
        DEB_FILES+=("$deb")
    done

    echo "  Installing offline .deb packages (missing: ${MISSING_PKGS[*]:-forced})..."
    DEBIAN_FRONTEND=noninteractive dpkg -i --skip-same-version "${DEB_FILES[@]}" || true
    DPKG_RAN=1
    if ! DEBIAN_FRONTEND=noninteractive dpkg --configure -a; then
        fail "dpkg --configure -a failed: a .deb in offline_pkgs/deb has unmet dependencies (see dpkg output above)"
    fi
fi

# Verify every required package really ended up installed (not just unpacked).
for pkg in "${REQUIRED_PKGS[@]}"; do
    # The version mismatch above was already reported with its reason.
    if [[ "$pkg" == nvidia-l4t-gstreamer && "$GST_PKG_SKIPPED" -eq 1 ]]; then
        continue
    fi
    if [[ "$pkg" == "$LIDAR_PKG" && "$LIDAR_PKG_SKIPPED" -eq 1 ]]; then
        continue
    fi
    if ! pkg_installed "$pkg"; then
        fail "APT package not installed: ${pkg}"
    fi
done

# LiDAR power service: must be enabled (starts at boot) and running now.
# Read-only check; it does not request or change any GPIO line.
if pkg_installed "$LIDAR_PKG"; then
    # A start that fails (e.g. no permission on /dev/gpiochip*) exits within a
    # second and is retried after 3 s, so wait before reading the state.
    if [[ "$DPKG_RAN" -eq 1 ]]; then
        sleep 2
    fi
    LIDAR_ENABLED="$(systemctl is-enabled "$LIDAR_SVC" 2>/dev/null || true)"
    LIDAR_ACTIVE="$(systemctl is-active "$LIDAR_SVC" 2>/dev/null || true)"
    # A service that gave up (3 failed starts in 60 s) stays 'failed' until it is
    # reset, e.g. when the account was not in group 'gpio' at boot. Try once more.
    # This starts the service, which drives GPIO08/GPIO09 and powers the LiDAR.
    if [[ "$LIDAR_ACTIVE" == "failed" ]]; then
        echo "  ${LIDAR_SVC} is in 'failed' state: resetting and starting it once (LiDAR will be powered) ..."
        systemctl reset-failed "$LIDAR_SVC" 2>/dev/null || true
        systemctl restart "$LIDAR_SVC" 2>/dev/null || true
        sleep 2
        LIDAR_ACTIVE="$(systemctl is-active "$LIDAR_SVC" 2>/dev/null || true)"
    fi
    echo "  ${LIDAR_SVC}: enabled=${LIDAR_ENABLED:-unknown} active=${LIDAR_ACTIVE:-unknown}"
    if [[ "$LIDAR_ENABLED" != "enabled" ]]; then
        fail "${LIDAR_SVC} is not enabled (${LIDAR_ENABLED:-unknown}): LiDAR will not be powered at boot"
    fi
    if [[ "$LIDAR_ACTIVE" != "active" ]]; then
        fail "${LIDAR_SVC} is not running (${LIDAR_ACTIVE:-unknown}): see 'journalctl -u ${LIDAR_SVC} -n 20'; check that '${LIDAR_USER}' can open /dev/gpiochip* and nothing else holds PBB.00/PBB.01"
    else
        journalctl -u "$LIDAR_SVC" -n 1 --no-pager -o cat 2>/dev/null | sed 's/^/  last log: /' || true
    fi
fi

# ------------------------------------------------------------------------------
# 2. Offline Python (.whl) packages (gpiod v2, smbus2, pyserial)
# ------------------------------------------------------------------------------
log "[2/7] Checking Python packages (offline .whl)"

NEED_PIP=0
if [[ "$FORCE_INSTALL" -eq 1 ]]; then
    NEED_PIP=1
else
    if ! python3 -c "import gpiod, smbus2, serial; assert hasattr(gpiod, 'request_lines')" >/dev/null 2>&1; then
        NEED_PIP=1
    fi
fi

if [[ "$NEED_PIP" -eq 0 ]]; then
    echo "  gpiod (v2), smbus2, pyserial are already installed. Skipping pip."
else
    if [[ ! -d "$WHL_DIR" ]] || ! ls "$WHL_DIR"/*.whl >/dev/null 2>&1; then
        echo "[ERROR] Offline .whl directory not found or empty: $WHL_DIR" >&2
        exit 1
    fi
    echo "  Installing gpiod, smbus2, pyserial from $WHL_DIR ..."
    if ! pip3 install --no-index --find-links="$WHL_DIR" --upgrade gpiod smbus2 pyserial; then
        fail "pip3 install from offline_pkgs/whl failed"
    fi
fi

# Verify as root, the same way board_test.py runs (sudo).
if ! python3 -c "import gpiod, smbus2, serial; assert hasattr(gpiod, 'request_lines')" >/dev/null 2>&1; then
    fail "Python packages not importable by root: need gpiod v2, smbus2, pyserial"
fi

# ------------------------------------------------------------------------------
# 3. Configure gpsd for /dev/ttyTHS1 @ 38400 (offline) -> gps/setup_gpsd_ttyTHS1.sh
# ------------------------------------------------------------------------------
log "[3/7] Configuring gpsd (/dev/ttyTHS1 @ 38400)"

GPSD_SETUP="${SCRIPT_DIR}/gps/setup_gpsd_ttyTHS1.sh"
if [[ -f "$GPSD_SETUP" ]]; then
    GNSS_USER="$TARGET_USER" GNSS_DEV=/dev/ttyTHS1 GNSS_BAUD=38400 bash "$GPSD_SETUP" \
        || fail "gpsd setup failed (gps/setup_gpsd_ttyTHS1.sh, see [ERROR] above)"
else
    fail "gps/setup_gpsd_ttyTHS1.sh not found; gpsd not configured"
fi

# ------------------------------------------------------------------------------
# 4. Configure chrony for NMEA SHM 0 + PPS /dev/pps1 (offline) -> gps/setup_chrony_pps.sh
# ------------------------------------------------------------------------------
log "[4/7] Configuring chrony (NMEA + /dev/pps1)"

CHRONY_SETUP="${SCRIPT_DIR}/gps/setup_chrony_pps.sh"
if [[ -f "$CHRONY_SETUP" ]]; then
    bash "$CHRONY_SETUP" \
        || fail "chrony setup failed (gps/setup_chrony_pps.sh, see [ERROR] above)"
else
    fail "gps/setup_chrony_pps.sh not found; chrony not configured"
fi

# ------------------------------------------------------------------------------
# 5. Ensure NetworkManager & FN990-SIM profile exist (offline)
# ------------------------------------------------------------------------------
log "[5/7] Ensuring NetworkManager & FN990-SIM profile"

systemctl enable NetworkManager >/dev/null 2>&1 || true
if ! systemctl start NetworkManager; then
    fail "Could not start NetworkManager"
elif ! nmcli -t -f NAME connection show | grep -Fxq "FN990-SIM"; then
    if nmcli connection add \
        type gsm \
        ifname cdc-wdm0 \
        con-name FN990-SIM \
        gsm.apn internet \
        ipv4.method auto \
        ipv6.method disabled \
        connection.autoconnect yes >/dev/null; then
        echo "  Created FN990-SIM connection profile."
    else
        fail "Could not create FN990-SIM connection profile"
    fi
else
    echo "  FN990-SIM connection profile already exists."
fi

# ------------------------------------------------------------------------------
# 6. Optional: Check Wi-Fi/BT we310k6 driver (telit_bt.service)
# ------------------------------------------------------------------------------
log "[6/7] Checking Wi-Fi/BT we310k6 driver (telit_bt.service)"

NEED_REBOOT=0
BT_DROPIN_DIR="/lib/systemd/system/bluetooth.service.d"
BT_DROPIN_CONF="${BT_DROPIN_DIR}/nv-bluetooth-service.conf"

# True when the installed system still has either vendor bug (see fixes below).
bt_vendor_bugs_present() {
    grep -q '^Restart-on-failure' /etc/systemd/system/telit_bt.service 2>/dev/null && return 0
    [[ ! -f "$BT_DROPIN_CONF" ]] && return 0
    grep -Eq '^ExecStart=.*--noplugin=[^[:space:]]*(audio|a2dp|avrcp)' "$BT_DROPIN_CONF" && return 0
    return 1
}

if systemctl is-active --quiet telit_bt.service && ls /sys/class/bluetooth/hci* >/dev/null 2>&1 \
   && ! bt_vendor_bugs_present; then
    echo "  telit_bt.service & Bluetooth HCI already active."
else
    BT_DIR=""
    if [[ -x "${SCRIPT_DIR}/bin_we310k6/1_install.sh" ]]; then
        BT_DIR="${SCRIPT_DIR}/bin_we310k6"
    elif [[ -f "${SCRIPT_DIR}/20261106_we310k6_v9_3.zip" ]]; then
        echo "  Extracting 20261106_we310k6_v9_3.zip ..."
        unzip -qo "${SCRIPT_DIR}/20261106_we310k6_v9_3.zip" -d "${SCRIPT_DIR}"
        [[ -x "${SCRIPT_DIR}/bin_we310k6/1_install.sh" ]] && BT_DIR="${SCRIPT_DIR}/bin_we310k6"
    fi

    if [[ -n "$BT_DIR" ]]; then
        # Fixes for two vendor bugs. Only the extracted copy in bin_we310k6/ is
        # changed; 20261106_we310k6_v9_3.zip itself is never modified.
        #
        # Fix 1: 1_install.sh copies the JetPack 6 bluetoothd drop-in from
        # ${uname -r}/bt/, but the package ships it at the top level, so it was
        # never installed and A2DP/AVRCP stayed disabled. Put it where the
        # script looks (the _default.conf is what 2_uninstall.sh restores).
        KREL="$(uname -r)"
        if [[ -d "${BT_DIR}/${KREL}" ]]; then
            mkdir -p "${BT_DIR}/${KREL}/bt"
            for f in nv-bluetooth-service.conf nv-bluetooth-service_default.conf; do
                if [[ -f "${BT_DIR}/${f}" ]]; then
                    cp -f "${BT_DIR}/${f}" "${BT_DIR}/${KREL}/bt/${f}"
                fi
            done
        fi
        # Without this directory, 'cp conf dir' would create a FILE named bluetooth.service.d.
        mkdir -p "$BT_DROPIN_DIR"

        # Fix 2: 'Restart-on-failure' is not valid systemd syntax and is ignored,
        # so telit_bt.service never restarted after a failure.
        sed -i 's/^Restart-on-failure[[:space:]]*$/Restart=on-failure/' "${BT_DIR}/telit_bt.service"

        echo "  Running ${BT_DIR}/1_install.sh ..."
        if (cd "$BT_DIR" && bash ./1_install.sh); then
            :
        else
            # Often 'systemctl status telit_bt' failing before the reboot; the files
            # are usually installed anyway. The checks below tell what is missing.
            echo "  [WARN] bin_we310k6/1_install.sh exited with rc=$?" >&2
        fi
        NEED_REBOOT=1

        # Verify what the vendor installer actually put on the system (valid before reboot).
        [[ -f "/lib/modules/${KREL}/kernel/drivers/net/wireless/we310k6.ko" ]] \
            || fail "Wi-Fi driver we310k6.ko not installed"
        [[ -f /lib/firmware/TXPWR_LMT.txt ]] \
            || fail "Wi-Fi TX power tables /lib/firmware/TXPWR_*.txt not installed"
        [[ -f "/lib/modules/${KREL}/kernel/drivers/bluetooth/hci_uart.ko" ]] \
            || fail "BT driver hci_uart.ko not installed"
        [[ -f /lib/firmware/rtlbt/rtl8852bs_fw && -f /lib/firmware/rtlbt/rtl8852bs_config ]] \
            || fail "BT firmware /lib/firmware/rtlbt/rtl8852bs_fw/_config not installed"
        [[ -x /usr/sbin/rtk_hciattach ]] \
            || fail "/usr/sbin/rtk_hciattach missing or not executable"
        systemctl is-enabled --quiet telit_bt.service 2>/dev/null \
            || fail "telit_bt.service is not enabled"
        if bt_vendor_bugs_present; then
            fail "Vendor BT bug still present (telit_bt Restart= line, or A2DP/AVRCP disabled in ${BT_DROPIN_CONF})"
        fi
    else
        fail "Wi-Fi/BT driver not installed: put 20261106_we310k6_v9_3.zip into ${SCRIPT_DIR}"
    fi
fi

# ------------------------------------------------------------------------------
# 7. Camera driver (TechNexion AR0234 / TEVS) & stable /dev/cam-* links
# ------------------------------------------------------------------------------
log "[7/7] Checking camera driver (TechNexion AR0234) & /dev/cam-* links"

CAM_SCRIPT="${SCRIPT_DIR}/camera/install_camera.sh"
CAM_DT_NODE="/proc/device-tree/bus@0/i2c@3180000/tca9545@73/i2c@1/tevs@39"
CAM_RULE="/etc/udev/rules.d/98-technexion-gmsl-links.rules"
CAM_NEED_POWERCYCLE=0

if [[ -d "$CAM_DT_NODE" ]] && grep -q '^tevs ' /proc/modules && [[ -f "$CAM_RULE" ]] \
   && command -v vizion-ctl >/dev/null 2>&1; then
    echo "  Camera driver, overlay, udev rule & VizionSDK already active."
elif [[ -f "$CAM_SCRIPT" ]]; then
    CAM_RC=0
    bash "$CAM_SCRIPT" || CAM_RC=$?
    case "$CAM_RC" in
        0) ;;
        2) NEED_REBOOT=1; CAM_NEED_POWERCYCLE=1 ;;
        *) fail "Camera driver install failed (see camera/install_camera.sh output above)" ;;
    esac
else
    fail "camera/install_camera.sh not found in ${SCRIPT_DIR}/camera"
fi

# ------------------------------------------------------------------------------
# Final Environment Check
# ------------------------------------------------------------------------------
echo ""
CHECK_ENV_RC=0
if [[ -f "${SCRIPT_DIR}/check_env.py" ]]; then
    python3 "${SCRIPT_DIR}/check_env.py" || CHECK_ENV_RC=$?
    if [[ "$NEED_REBOOT" -eq 1 ]]; then
        echo "  (Results above are from BEFORE the power cycle; Wi-Fi/BT and camera items are not final.)"
    elif [[ "$CHECK_ENV_RC" -ne 0 ]]; then
        fail "check_env.py reported MISSING item(s) (see the table above)"
    fi
else
    fail "check_env.py not found in ${SCRIPT_DIR}"
fi

echo ""
echo "=============================================================================="
if [[ "${#FAILURES[@]}" -gt 0 ]]; then
    echo "[RESULT] FAILED - ${#FAILURES[@]} problem(s):"
    for f in "${FAILURES[@]}"; do
        echo "  - $f"
    done
    if [[ "$NEED_REBOOT" -eq 1 ]]; then
        echo ""
        echo "A power cycle is also required for the newly installed driver(s)."
        echo "  (sync && sudo poweroff, battery key off, wait 10+ s, power on; do NOT use reboot)"
    fi
    echo "=============================================================================="
    exit 1
fi
if [[ "$NEED_REBOOT" -eq 1 ]]; then
    echo "[RESULT] Setup finished. POWER CYCLE REQUIRED for the new driver(s):"
    echo "    sync && sudo poweroff"
    echo "    then switch off with the battery key, wait 10+ seconds, power on"
    echo "    (do NOT use 'reboot': it triggers the buzzer)"
    echo "  then confirm with:"
    echo "    sudo python3 ${SCRIPT_DIR}/check_env.py"
    if [[ "$CAM_NEED_POWERCYCLE" -eq 1 ]]; then
        echo "    sudo bash ${CAM_SCRIPT} --verify"
        echo "    sudo bash ${CAM_SCRIPT} --configure-camera   # once per robot: AE/AWB/rotate-180 into camera memory"
    fi
    echo "=============================================================================="
    exit 2
fi
echo "[RESULT] OK - setup finished and check_env.py reports no MISSING items."
echo "=============================================================================="
exit 0
