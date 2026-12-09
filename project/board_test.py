#!/usr/bin/env python3
"""
AGX SOM Board Unified Verification Tool
=======================================
Splits the 12 EVT board test items into:
  - Auto   (--auto)  : Fully automated checks (no human interaction required)
  - Manual (--manual): Guided hardware-in-the-loop checks (visual/measurement/plug-in)
  - All    (--all)   : Run Auto first, then Manual (default)

Usage on AGX SOM board:
  sudo python3 board_test.py --auto
  sudo python3 board_test.py --manual
  sudo python3 board_test.py --all --board-sn EVT-001
  sudo python3 board_test.py --only wifi,bluetooth,pps
  sudo python3 board_test.py --auto --lidar-host-ip <destination IP> --lidar-ip <LiDAR IP>
  python3 board_test.py --list
"""

import argparse
import datetime
import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable, List, Optional, Tuple


# ============================================================
# Constants (aligned with EVT AGX SOM board configuration)
# ============================================================

SCRIPT_DIR = Path(__file__).resolve().parent

ETH_INTERFACES = ["enP5p1s0f0", "enP5p1s0f1", "enP5p1s0f2", "enP5p1s0f3"]
WIFI_DEFAULT_IF = "wlP1p1s0"

SIM_CONNECTION = "FN990-SIM"
SIM_MODEM_DEV = "cdc-wdm0"
SIM_WWAN_IF = "wwan0"
SIM_PING_IP = "8.8.8.8"
SIM_HTTPS_URL = "https://www.google.com"

GPS_DEV = "/dev/ttyTHS1"
PPS_DEV = "/dev/pps1"

USB_SENSOR_BOARD_VIDPID = "1164:50a1"  # YUAN High-Tech USB Virtual COM
USB_MIC_VIDPID = "0d8c:0147"           # C-Media USB Advanced Audio Device

ULTRASONIC_PORT = "/dev/ttyACM0"
ULTRASONIC_BAUD = 9600

# MCU I2C bridge check (bus, addresses and registers are defined in that script)
I2C_TEST_SCRIPT = SCRIPT_DIR / "i2c" / "i2c.py"

# PWM LEDs: (name, sysfs chip, connector pin). Numbering follows led/led2_gui.py.
LED_CHANNELS = [
    ("LED 1 (Front)", "/sys/class/pwm/pwmchip3", "K57 / Pin 13 / PWM8"),
    ("LED 2 (Rear)",  "/sys/class/pwm/pwmchip0", "H52 / Pin 15 / PWM1"),
]

# Livox Mid-360 LiDAR. Power is owned by lidar-power.service (package
# livox-mid360-power). The test below is read-only: it never requests a GPIO
# line and never sends anything to the LiDAR. GPIO35 (PH.00, buzzer) is not used.
LIDAR_SERVICE = "lidar-power.service"
LIDAR_GPIO_DEBUGFS = "/sys/kernel/debug/gpio"
LIDAR_GPIO_EXPECT = {
    "PBB.00": ("out", "hi"),   # GPIO09, J30 pin 32
    "PBB.01": ("out", "lo"),   # GPIO08, J30 pin 16 (low = LiDAR powered)
}
LIDAR_GPIO_NAMES = {"PBB.00": "GPIO09", "PBB.01": "GPIO08"}
LIDAR_STATUS_PORT = 56201
LIDAR_STATUS_WAIT_S = 6.0      # the LiDAR pushes its status once per second
LIDAR_STATES = {
    1: "SAMPLING", 2: "IDLE", 4: "ERROR", 5: "SELFCHECK",
    6: "MOTOR_STARTUP", 8: "UPGRADE", 9: "READY",
}



# ============================================================
# Result & Logging Utilities
# ============================================================

@dataclass
class TestResult:
    name: str
    category: str       # "auto" or "manual"
    status: str         # "PASS", "FAIL", "WARN", "SKIP"
    duration_s: float
    summary: str
    details: str = ""


class Logger:
    def __init__(self, log_path: Path):
        self.log_path = log_path
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._fp = open(self.log_path, "a", encoding="utf-8")

    def log(self, msg: str = "", to_stdout: bool = True):
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"[{ts}] {msg}" if msg else ""
        self._fp.write(line + "\n")
        self._fp.flush()
        if to_stdout:
            print(msg, flush=True)

    def raw(self, text: str):
        if text:
            self._fp.write(text.rstrip("\n") + "\n")
            self._fp.flush()

    def close(self):
        self._fp.close()


def run_cmd(
    cmd: List[str],
    timeout: int = 15,
    check: bool = False,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=check,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"Command not found: {cmd[0]}"
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode("utf-8", errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
        return 124, out, err + f"\n[TIMEOUT after {timeout}s]"


def ask_yes_no_skip(prompt: str) -> str:
    """Returns 'PASS', 'FAIL', or 'SKIP'."""
    while True:
        try:
            ans = input(f"{prompt} [y=PASS / n=FAIL / s=SKIP]: ").strip().lower()
        except EOFError:
            return "SKIP"
        if ans in ("y", "yes", "p", "pass"):
            return "PASS"
        if ans in ("n", "no", "f", "fail"):
            return "FAIL"
        if ans in ("s", "skip"):
            return "SKIP"
        print("請輸入 y、n 或 s。")


def color_status(status: str) -> str:
    if not sys.stdout.isatty():
        return status
    colors = {
        "PASS": "\033[92mPASS\033[0m",
        "FAIL": "\033[91mFAIL\033[0m",
        "WARN": "\033[93mWARN\033[0m",
        "SKIP": "\033[90mSKIP\033[0m",
    }
    return colors.get(status, status)


# ============================================================
# AUTO TESTS (No Human Interaction)
# ============================================================

def test_wifi(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    # Find Wi-Fi interface
    iface = WIFI_DEFAULT_IF
    net_dir = Path("/sys/class/net")
    if not (net_dir / iface).exists():
        wl_candidates = sorted(p.name for p in net_dir.glob("wl*")) if net_dir.exists() else []
        if not wl_candidates:
            return "FAIL", "No Wi-Fi interface found", "Neither wlP1p1s0 nor wl* exists under /sys/class/net"
        iface = wl_candidates[0]
    details.append(f"Interface: {iface}")

    # Check rfkill
    rc, out, _ = run_cmd(["rfkill", "list", "wifi"], timeout=5)
    details.append(out.strip())
    if "Soft blocked: yes" in out or "Hard blocked: yes" in out:
        return "FAIL", f"{iface} is blocked by rfkill", "\n".join(details)

    # Trigger rescan (ignore non-zero if scan already running)
    run_cmd(["nmcli", "device", "wifi", "rescan", "ifname", iface], timeout=10)
    time.sleep(2)

    rc, out, err = run_cmd(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "ifname", iface], timeout=15)
    details.append(out.strip() or err.strip())
    if rc != 0:
        return "FAIL", f"nmcli wifi scan failed (rc={rc})", "\n".join(details)

    ssids = [line.split(":")[0] for line in out.splitlines() if line.strip() and line.split(":")[0]]
    unique_ssids = sorted(set(ssids))
    if not unique_ssids:
        return "FAIL", f"{iface} up, but 0 SSIDs scanned", "\n".join(details)

    return "PASS", f"{iface} scanned {len(unique_ssids)} SSID(s)", "\n".join(details)


def test_bluetooth(args, logger: Logger) -> Tuple[str, str, str]:
    details = []

    rc_bt, out_bt, _ = run_cmd(["systemctl", "is-active", "bluetooth"], timeout=5)
    rc_tl, out_tl, _ = run_cmd(["systemctl", "is-active", "telit_bt.service"], timeout=5)
    details.append(f"bluetooth.service: {out_bt.strip()}, telit_bt.service: {out_tl.strip()}")

    if rc_bt != 0:
        return "FAIL", "bluetooth.service is not active", "\n".join(details)

    rc, show_out, err = run_cmd(["bluetoothctl", "show"], timeout=8)
    details.append(show_out.strip() or err.strip())
    if rc != 0 or "No default controller available" in show_out or "Controller" not in show_out:
        return "FAIL", "No Bluetooth controller available (check telit_bt.service / hci_uart)", "\n".join(details)

    ctrl_match = re.search(r"Controller\s+([0-9A-Fa-f:]{17})", show_out)
    ctrl_mac = ctrl_match.group(1) if ctrl_match else "unknown"

    if "Powered: no" in show_out:
        run_cmd(["bluetoothctl", "power", "on"], timeout=5)
        time.sleep(1)

    # Scan for 8 seconds
    rc_scan, scan_out, scan_err = run_cmd(["bluetoothctl", "--timeout", "8", "scan", "on"], timeout=15)
    details.append(scan_out.strip() or scan_err.strip())

    rc_dev, dev_out, _ = run_cmd(["bluetoothctl", "devices"], timeout=5)
    details.append("Known devices:\n" + dev_out.strip())

    found_in_scan = re.findall(r"Device\s+([0-9A-Fa-f:]{17})", scan_out)
    found_total = set(found_in_scan) | set(re.findall(r"Device\s+([0-9A-Fa-f:]{17})", dev_out))

    if found_total:
        return "PASS", f"Controller {ctrl_mac} OK, found {len(found_total)} BT device(s)", "\n".join(details)
    return "WARN", f"Controller {ctrl_mac} OK, but 0 nearby BT devices scanned", "\n".join(details)


def test_sim(args, logger: Logger) -> Tuple[str, str, str]:
    details = []

    # Check modem device state
    rc, state_out, err = run_cmd(["nmcli", "-g", "GENERAL.STATE", "device", "show", SIM_MODEM_DEV], timeout=8)
    state = state_out.strip()
    details.append(f"Modem {SIM_MODEM_DEV} state: {state or err.strip()}")

    if "connected" not in state:
        # Try bringing up connection profile
        rc_up, up_out, up_err = run_cmd(["nmcli", "connection", "up", SIM_CONNECTION], timeout=25)
        details.append(f"nmcli up {SIM_CONNECTION}: rc={rc_up} {up_out.strip()} {up_err.strip()}")

    # Wait up to 15s for WWAN IPv4
    ip_addr = ""
    for _ in range(15):
        rc_ip, ip_out, _ = run_cmd(["ip", "-4", "-o", "addr", "show", "dev", SIM_WWAN_IF], timeout=5)
        if rc_ip == 0 and ip_out.strip():
            parts = ip_out.strip().split()
            if len(parts) >= 4:
                ip_addr = parts[3]
                break
        time.sleep(1)

    if not ip_addr:
        return "FAIL", f"No IPv4 address on {SIM_WWAN_IF}", "\n".join(details)
    details.append(f"{SIM_WWAN_IF} IPv4: {ip_addr}")

    # Ping 8.8.8.8 via wwan0
    rc_ping, ping_out, ping_err = run_cmd(["ping", "-I", SIM_WWAN_IF, "-c", "3", "-W", "3", SIM_PING_IP], timeout=15)
    details.append(ping_out.strip() or ping_err.strip())
    ping_ok = (rc_ping == 0)

    # HTTPS check via wwan0
    rc_curl, http_code, curl_err = run_cmd(
        [
            "curl", "--interface", SIM_WWAN_IF,
            "--silent", "--show-error", "--location",
            "--output", "/dev/null", "--write-out", "%{http_code}",
            "--connect-timeout", "10", "--max-time", "15",
            SIM_HTTPS_URL,
        ],
        timeout=20,
    )
    http_code = http_code.strip()
    details.append(f"HTTPS {SIM_HTTPS_URL}: rc={rc_curl}, HTTP={http_code}, err={curl_err.strip()}")
    https_ok = (rc_curl == 0 and re.fullmatch(r"[23]\d\d", http_code) is not None)

    if ping_ok and https_ok:
        return "PASS", f"{SIM_WWAN_IF}={ip_addr}, ping {SIM_PING_IP} OK, HTTPS {http_code}", "\n".join(details)
    if ping_ok or https_ok:
        return "WARN", f"{SIM_WWAN_IF}={ip_addr} (ping={ping_ok}, HTTPS={http_code})", "\n".join(details)
    return "FAIL", f"{SIM_WWAN_IF}={ip_addr}, but external ping & HTTPS failed", "\n".join(details)


def test_gps(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    if not Path(GPS_DEV).exists():
        return "FAIL", f"GNSS device {GPS_DEV} not found", ""

    rc_svc, svc_out, _ = run_cmd(["systemctl", "is-active", "gpsd.service"], timeout=5)
    details.append(f"gpsd.service: {svc_out.strip()}")
    if rc_svc != 0:
        return "FAIL", "gpsd.service is not active", "\n".join(details)

    # Non-interactive NMEA capture via gpspipe
    rc, out, err = run_cmd(["gpspipe", "-r", "-n", "20"], timeout=12)
    details.append(out.strip() or err.strip())

    nmea_lines = [ln for ln in out.splitlines() if ln.startswith("$G") or ln.startswith("$P")]
    if not nmea_lines:
        return "FAIL", "No NMEA sentences received from gpspipe", "\n".join(details)

    # Check if any GGA/RMC indicates a valid fix
    has_fix = False
    for ln in nmea_lines:
        if re.match(r"^\$G[NP]RMC,", ln):
            fields = ln.split(",")
            if len(fields) > 2 and fields[2] == "A":
                has_fix = True
        elif re.match(r"^\$G[NP]GGA,", ln):
            fields = ln.split(",")
            if len(fields) > 6 and fields[6] in ("1", "2", "4", "5"):
                has_fix = True

    fix_str = "3D/2D Fix OK" if has_fix else "NMEA OK (no satellite fix yet - indoor?)"
    return "PASS", f"Received {len(nmea_lines)} NMEA sentences ({fix_str})", "\n".join(details)


def test_pps(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    if not Path(PPS_DEV).exists():
        return "FAIL", f"PPS device {PPS_DEV} not found", ""

    rc_svc, svc_out, _ = run_cmd(["systemctl", "is-active", "chrony"], timeout=5)
    details.append(f"chrony.service: {svc_out.strip()}")
    if rc_svc != 0:
        return "FAIL", "chrony service is not active", "\n".join(details)

    rc_src, src_out, src_err = run_cmd(["chronyc", "sources"], timeout=8)
    rc_trk, trk_out, trk_err = run_cmd(["chronyc", "tracking"], timeout=8)
    details.append("=== chronyc sources ===\n" + (src_out.strip() or src_err.strip()))
    details.append("=== chronyc tracking ===\n" + (trk_out.strip() or trk_err.strip()))

    if rc_src != 0 or rc_trk != 0:
        return "FAIL", "chronyc query failed", "\n".join(details)

    pps_line = ""
    for line in src_out.splitlines():
        if re.search(r"\bPPS\b", line):
            pps_line = line.strip()
            break

    if not pps_line:
        return "FAIL", "PPS refclock not found in chronyc sources", "\n".join(details)

    # Example: "#* PPS                           0   4    17    13  -5028ns[  -63us] +/- 8186ns"
    parts = pps_line.split()
    state_flag = parts[0] if len(parts) > 0 else ""
    reach = parts[4] if len(parts) > 4 else "0"
    locked = (state_flag == "#*") or ("(PPS)" in trk_out)

    if reach == "0":
        return "FAIL", f"PPS source present but Reach=0 ({pps_line})", "\n".join(details)
    if locked:
        return "PASS", f"PPS locked ({state_flag}, Reach={reach})", "\n".join(details)
    return "WARN", f"PPS receiving pulses (Reach={reach}), not yet selected as primary refclock ({state_flag})", "\n".join(details)


def test_usb_sensor_board(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    rc, out, err = run_cmd(["lsusb"], timeout=10)
    details.append(out.strip() or err.strip())
    if rc != 0:
        return "FAIL", "lsusb command failed", "\n".join(details)

    if USB_SENSOR_BOARD_VIDPID.lower() not in out.lower():
        return "FAIL", f"USB sensor board ({USB_SENSOR_BOARD_VIDPID}) not found in lsusb", "\n".join(details)

    acm_devs = sorted(str(p) for p in Path("/dev").glob("ttyACM*"))
    details.append(f"Detected ttyACM devices: {acm_devs}")
    if not acm_devs:
        return "FAIL", f"USB {USB_SENSOR_BOARD_VIDPID} found, but no /dev/ttyACM* created", "\n".join(details)

    return "PASS", f"USB {USB_SENSOR_BOARD_VIDPID} OK, ports: {', '.join(acm_devs)}", "\n".join(details)


def test_i2c(args, logger: Logger) -> Tuple[str, str, str]:
    """MCU I2C bridge register readback. The check itself lives in i2c/i2c.py."""
    if not I2C_TEST_SCRIPT.exists():
        return "FAIL", f"{I2C_TEST_SCRIPT} not found", ""

    rc, out, err = run_cmd(
        [sys.executable, str(I2C_TEST_SCRIPT), "--bus-target", args.i2c_bus_target],
        timeout=15,
    )
    details = "\n".join(s for s in (out.strip(), err.strip()) if s)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    last = lines[-1] if lines else ""

    if rc == 0 and last.startswith("[PASS]"):
        return "PASS", last[len("[PASS]"):].strip(), details
    if last.startswith("[FAIL]"):
        return "FAIL", last[len("[FAIL]"):].strip(), details
    if rc == 124:
        return "FAIL", f"{I2C_TEST_SCRIPT.name} timed out", details
    return "FAIL", f"{I2C_TEST_SCRIPT.name} exited with rc={rc} without a [PASS]/[FAIL] line", details


def test_ethernet_auto(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    missing = []
    linked = []

    for iface in ETH_INTERFACES:
        net_path = Path(f"/sys/class/net/{iface}")
        if not net_path.exists():
            missing.append(iface)
            details.append(f"{iface}: MISSING")
            continue

        driver_link = net_path / "device/driver"
        driver = driver_link.resolve().name if driver_link.exists() else "unknown"
        carrier = (net_path / "carrier").read_text().strip() if (net_path / "carrier").exists() else "0"
        try:
            speed = (net_path / "speed").read_text().strip()
        except OSError:
            speed = "-1"

        rc_ip, ip_out, _ = run_cmd(["ip", "-4", "-br", "addr", "show", "dev", iface], timeout=5)
        ip_str = ip_out.strip() if rc_ip == 0 else ""
        details.append(f"{iface}: driver={driver}, carrier={carrier}, speed={speed}Mb/s | {ip_str}")

        if carrier == "1":
            linked.append(f"{iface}({speed}M)")

    if missing:
        return "FAIL", f"Missing Ethernet interfaces: {', '.join(missing)}", "\n".join(details)
    if not linked:
        return "WARN", "All 4 I350 interfaces present, but 0 ports currently linked", "\n".join(details)
    return "PASS", f"All 4 I350 ports present; linked: {', '.join(linked)}", "\n".join(details)


def test_usb_mic_auto(args, logger: Logger) -> Tuple[str, str, str]:
    details = []
    rc_usb, usb_out, _ = run_cmd(["lsusb"], timeout=10)
    details.append("=== lsusb ===\n" + usb_out.strip())
    usb_found = USB_MIC_VIDPID.lower() in usb_out.lower()

    rc_rec, rec_out, rec_err = run_cmd(["arecord", "-l"], timeout=5)
    details.append("=== arecord -l ===\n" + (rec_out.strip() or rec_err.strip()))
    alsa_found = (rc_rec == 0) and ("card " in rec_out.lower()) and (
        "usb" in rec_out.lower() or "c-media" in rec_out.lower() or "audio" in rec_out.lower()
    )

    if usb_found and alsa_found:
        return "PASS", f"USB MIC ({USB_MIC_VIDPID}) enumerated + ALSA capture device ready", "\n".join(details)
    if usb_found:
        return "WARN", f"USB MIC ({USB_MIC_VIDPID}) found in lsusb, but no ALSA capture card in arecord -l", "\n".join(details)
    return "FAIL", f"USB MIC ({USB_MIC_VIDPID}) not found in lsusb", "\n".join(details)


def _read_ultrasonic_frame(ser) -> Optional[Tuple[int, bool, bytes]]:
    while True:
        b = ser.read(1)
        if not b:
            return None
        if b[0] == 0xFF:
            break
    rest = ser.read(3)
    if len(rest) != 3:
        return None
    frame = bytes([0xFF]) + rest
    checksum_calc = (frame[0] + frame[1] + frame[2]) & 0xFF
    dist_mm = (frame[1] << 8) | frame[2]
    return dist_mm, (frame[3] == checksum_calc), frame


def test_ultrasonic_auto(args, logger: Logger) -> Tuple[str, str, str]:
    if not Path(ULTRASONIC_PORT).exists():
        return "FAIL", f"Serial port {ULTRASONIC_PORT} not found", ""

    try:
        import serial
    except ImportError:
        return "FAIL", "Python package 'pyserial' is not installed", ""

    valid_dists = []
    bad_checksum = 0
    try:
        with serial.Serial(ULTRASONIC_PORT, ULTRASONIC_BAUD, timeout=0.5) as ser:
            ser.reset_input_buffer()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and len(valid_dists) < 10:
                res = _read_ultrasonic_frame(ser)
                if res is None:
                    continue
                dist_mm, ok, _ = res
                if ok:
                    valid_dists.append(dist_mm)
                else:
                    bad_checksum += 1
    except Exception as e:
        return "FAIL", f"Failed reading {ULTRASONIC_PORT}: {e}", ""

    details = f"Valid frames: {len(valid_dists)}, bad checksum: {bad_checksum}, samples(mm): {valid_dists[:10]}"
    if len(valid_dists) >= 3:
        avg = sum(valid_dists) / len(valid_dists)
        return "PASS", f"{ULTRASONIC_PORT} OK, {len(valid_dists)} valid frames (avg={avg:.0f} mm)", details
    return "FAIL", f"Too few valid ultrasonic frames ({len(valid_dists)}) on {ULTRASONIC_PORT}", details


def _parse_lidar_status(packet: bytes) -> Optional[Tuple[int, List[int]]]:
    """Work state and non-zero HMS codes from a Livox status push (cmd 0x0102), else None."""
    if len(packet) < 28 or packet[0] != 0xAA:
        return None
    if struct.unpack_from("<H", packet, 8)[0] != 0x0102:
        return None
    count = struct.unpack_from("<H", packet, 24)[0]
    offset = 28
    fields = {}
    for _ in range(count):
        if offset + 4 > len(packet):
            return None
        key, size = struct.unpack_from("<HH", packet, offset)
        start = offset + 4
        offset = start + size
        if offset > len(packet):
            return None
        fields[key] = packet[start:offset]
    state = fields.get(0x8006, b"")
    hms = fields.get(0x8011, b"")
    if len(state) != 1 or len(hms) != 32:
        return None
    return state[0], [c for c in struct.unpack("<8I", hms) if c]


def test_lidar(args, logger: Logger) -> Tuple[str, str, str]:
    """LiDAR power service, GPIO08/GPIO09 levels and one status push. Read-only."""
    details = []
    warns = []

    # 1. Power service: enabled at boot and running now.
    _, en_out, _ = run_cmd(["systemctl", "is-enabled", LIDAR_SERVICE], timeout=5)
    _, ac_out, _ = run_cmd(["systemctl", "is-active", LIDAR_SERVICE], timeout=5)
    enabled = en_out.strip() or "unknown"
    active = ac_out.strip() or "unknown"
    details.append(f"{LIDAR_SERVICE}: enabled={enabled}, active={active}")
    if active != "active":
        return "FAIL", f"{LIDAR_SERVICE} is not running ({active}); LiDAR power is not controlled", "\n".join(details)
    if enabled != "enabled":
        warns.append(f"service not enabled at boot ({enabled})")

    # 2. GPIO levels from debugfs. Reading this file does not request the lines.
    try:
        gpio_text = Path(LIDAR_GPIO_DEBUGFS).read_text()
    except OSError as e:
        gpio_text = ""
        details.append(f"{LIDAR_GPIO_DEBUGFS}: {e}")
        warns.append("GPIO levels not readable (run with sudo)")
    if gpio_text:
        found = {}
        for m in re.finditer(r"\((PBB\.0[01])\s*\|([^)]*)\)\s+(in|out)\s+(hi|lo)", gpio_text):
            found[m.group(1)] = (m.group(2).strip(), m.group(3), m.group(4))
        bad = []
        for line_name, (exp_dir, exp_lvl) in LIDAR_GPIO_EXPECT.items():
            label = f"{LIDAR_GPIO_NAMES[line_name]}({line_name})"
            if line_name not in found:
                details.append(f"{label}: not held by any consumer, level unknown")
                bad.append(f"{label} not held")
                continue
            consumer, direction, level = found[line_name]
            details.append(f"{label}: consumer={consumer}, {direction} {level} (expected {exp_dir} {exp_lvl})")
            if (direction, level) != (exp_dir, exp_lvl):
                bad.append(f"{label}={direction} {level}, expected {exp_dir} {exp_lvl}")
        if bad:
            return "FAIL", "LiDAR power GPIO state wrong: " + "; ".join(bad), "\n".join(details)

    # 3. Is the status port already used (e.g. livox_ros_driver2 in a container)?
    rc_ss, ss_out, _ = run_cmd(["ss", "-ulpnH"], timeout=5)
    users = [ln.strip() for ln in ss_out.splitlines() if f":{LIDAR_STATUS_PORT} " in ln] if rc_ss == 0 else []
    if users:
        details.append(f"UDP {LIDAR_STATUS_PORT} already in use:\n" + "\n".join(users))
        m = re.search(r'users:\(\("([^"]+)"', users[0])
        owner = m.group(1) if m else "another process"
        return ("WARN", f"LiDAR power OK; UDP {LIDAR_STATUS_PORT} is used by {owner}, status not checked",
                "\n".join(details))

    # 4. Listen for a status push. Receive only; nothing is sent to the LiDAR.
    #    --lidar-host-ip = the destination IP stored in the LiDAR, --lidar-ip = the LiDAR's own IP
    #    (lidar/lidar_flow.md section 3.2). Without them: listen on every address, accept any source.
    host_ip = (getattr(args, "lidar_host_ip", "") or "").strip()
    lidar_ip = (getattr(args, "lidar_ip", "") or "").strip()
    bind_ip = host_ip or "0.0.0.0"
    details.append(f"Listening on {bind_ip}:{LIDAR_STATUS_PORT}, accepted source: {lidar_ip or 'any'}")
    if not host_ip or not lidar_ip:
        details.append("--lidar-host-ip / --lidar-ip not both given: the two IPs were not checked")
    last = None
    source = ""
    other_sources = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((bind_ip, LIDAR_STATUS_PORT))
            deadline = time.monotonic() + LIDAR_STATUS_WAIT_S
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                sock.settimeout(remaining)
                try:
                    packet, (src, _) = sock.recvfrom(65535)
                except socket.timeout:
                    break
                status = _parse_lidar_status(packet)
                if status is None:
                    continue
                if lidar_ip and src != lidar_ip:
                    other_sources.add(src)
                    continue
                last, source = status, src
                if status[0] == 1 and not status[1]:
                    break
    except OSError as e:
        details.append(f"UDP {bind_ip}:{LIDAR_STATUS_PORT} bind/receive error: {e}")
        hint = f"; is {host_ip} on the LiDAR port? (lidar/lidar_flow.md section 3.3)" if host_ip else ""
        return "FAIL", f"Cannot listen on UDP {bind_ip}:{LIDAR_STATUS_PORT}: {e}{hint}", "\n".join(details)

    if last is None and other_sources:
        seen = ", ".join(sorted(other_sources))
        details.append(f"Status pushes came from {seen}, none from {lidar_ip}")
        return ("FAIL",
                f"LiDAR status came from {seen}, not from --lidar-ip {lidar_ip}; "
                "redo lidar/lidar_flow.md section 3.2",
                "\n".join(details))

    if last is None:
        details.append(f"No status push on UDP {LIDAR_STATUS_PORT} within {LIDAR_STATUS_WAIT_S:.0f}s")
        return ("FAIL",
                f"LiDAR powered but no status received in {LIDAR_STATUS_WAIT_S:.0f}s; "
                "check cable and that the LiDAR destination IP is on its port (lidar/lidar_flow.md section 3)",
                "\n".join(details))

    state, hms = last
    state_name = LIDAR_STATES.get(state, f"UNKNOWN({state})")
    codes = [f"0x{c:08x}" for c in hms]
    details.append(f"Status from {source}: state={state_name}, hms={codes}")
    if state != 1 or hms:
        return "FAIL", f"LiDAR {source} state={state_name}, hms={codes}", "\n".join(details)
    if warns:
        return "WARN", f"LiDAR {source} SAMPLING, no HMS codes; " + "; ".join(warns), "\n".join(details)
    return "PASS", f"LiDAR {source} powered (GPIO09 hi, GPIO08 lo), SAMPLING, no HMS codes", "\n".join(details)


# ============================================================
# MANUAL / INTERACTIVE TESTS (Guided Hardware-in-the-Loop)
# ============================================================

def test_led_manual(args, logger: Logger) -> Tuple[str, str, str]:
    """Both PWM LEDs, one after the other; the operator confirms each one."""
    led_script = SCRIPT_DIR / "led" / "led_ctrl.py"
    if not led_script.exists():
        return "FAIL", f"Helper script not found: {led_script}", ""

    print("\n--- [MANUAL] LED PWM 亮度測試（共 2 顆）---")
    print("每顆 LED 依序切換亮度：0% → 30% → 100% → 0%，請目視確認是哪一顆在變化。")

    details = []
    verdicts = []
    for led_name, chip, pin in LED_CHANNELS:
        print(f"\n[{led_name}] {pin} / {Path(chip).name}")
        details.append(f"=== {led_name} ({pin}, {chip}) ===")
        if not Path(chip).exists():
            details.append(f"{chip} does not exist")
            print(f"  -> {chip} 不存在，此顆判定 FAIL")
            verdicts.append((led_name, "FAIL"))
            continue

        input(f"請看著 {led_name}，準備好後按 Enter 開始...")
        failed_at = None
        for pct, hold_s in [(0, 0.8), (30, 1.5), (100, 1.5), (0, 0.5)]:
            print(f"  -> 設定 {led_name} 亮度: {pct}%")
            rc, out, err = run_cmd(
                [sys.executable, str(led_script), str(pct), "--chip", chip], timeout=5
            )
            details.append(f"brightness={pct}%: rc={rc} {out.strip()} {err.strip()}")
            if rc != 0:
                failed_at = pct
                break
            time.sleep(hold_s)

        if failed_at is not None:
            print(f"  -> led_ctrl.py 在 {failed_at}% 失敗（需要 sudo？），此顆判定 FAIL")
            verdicts.append((led_name, "FAIL"))
            continue

        verdict = ask_yes_no_skip(f"{led_name} 是否正常依序亮暗變化 (滅 → 微亮 → 全亮 → 滅)？")
        details.append(f"Operator visual check: {verdict}")
        verdicts.append((led_name, verdict))

    summary = ", ".join(f"{name}={v}" for name, v in verdicts)
    results = {v for _, v in verdicts}
    if "FAIL" in results:
        status = "FAIL"
    elif results == {"PASS"}:
        status = "PASS"
    elif results == {"SKIP"}:
        status = "SKIP"
    else:
        status = "WARN"     # one LED confirmed, the other skipped
    return status, summary, "\n".join(details)


def test_ultrasonic_manual(args, logger: Logger) -> Tuple[str, str, str]:
    if not Path(ULTRASONIC_PORT).exists():
        return "FAIL", f"Serial port {ULTRASONIC_PORT} not found", ""

    try:
        import serial
    except ImportError:
        return "FAIL", "Python package 'pyserial' is not installed", ""

    print("\n--- [MANUAL] 超音波距離變化測試 ---")
    print("請在 15 秒內用手或擋板靠近再移開超音波感測器 (變化 >= 150 mm 自動通過)...")

    min_mm, max_mm = 10**9, -1
    samples = 0
    try:
        with serial.Serial(ULTRASONIC_PORT, ULTRASONIC_BAUD, timeout=0.5) as ser:
            ser.reset_input_buffer()
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                res = _read_ultrasonic_frame(ser)
                if res is None:
                    continue
                dist_mm, ok, _ = res
                if not ok:
                    continue
                samples += 1
                min_mm = min(min_mm, dist_mm)
                max_mm = max(max_mm, dist_mm)
                delta = max_mm - min_mm
                print(f"\r  目前距離: {dist_mm:4d} mm | 範圍: {min_mm}~{max_mm} mm (變化={delta} mm)", end="", flush=True)
                if samples >= 5 and delta >= 150:
                    print()
                    return "PASS", f"Ultrasonic delta={delta} mm ({min_mm}~{max_mm} mm)", f"samples={samples}"
    except KeyboardInterrupt:
        print()
        return "SKIP", "Skipped by operator", ""
    except Exception as e:
        print()
        return "FAIL", f"Ultrasonic read error: {e}", ""

    print()
    if samples == 0:
        return "FAIL", "No valid ultrasonic frames received", ""
    return "FAIL", f"Distance delta too small ({max_mm - min_mm} mm < 150 mm)", f"min={min_mm}, max={max_mm}, samples={samples}"


def _find_usb_mic_alsa_device() -> Optional[str]:
    rc, out, _ = run_cmd(["arecord", "-l"], timeout=5)
    if rc != 0:
        return None
    for line in out.splitlines():
        m = re.match(r"card\s+(\d+):.*device\s+(\d+):", line, re.IGNORECASE)
        if m and ("usb" in line.lower() or "c-media" in line.lower() or "audio" in line.lower()):
            return f"plughw:{m.group(1)},{m.group(2)}"
    return None


def test_usb_mic_manual(args, logger: Logger) -> Tuple[str, str, str]:
    print("\n--- [MANUAL] USB MIC 實際收音測試 ---")
    alsa_dev = _find_usb_mic_alsa_device()
    if not alsa_dev:
        return "FAIL", "No USB ALSA capture device found in arecord -l", ""

    print(f"偵測到錄音裝置: {alsa_dev}")
    input("按下 Enter 後將錄音 3 秒，請對麥克風說話或拍手...")

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        wav_path = tf.name

    try:
        rc, out, err = run_cmd(
            ["arecord", "-D", alsa_dev, "-f", "S16_LE", "-r", "16000", "-c", "1", "-d", "3", wav_path],
            timeout=10,
        )
        if rc != 0:
            return "FAIL", f"arecord failed on {alsa_dev} (rc={rc})", out + "\n" + err

        with wave.open(wav_path, "rb") as wf:
            raw = wf.readframes(wf.getnframes())

        sample_count = len(raw) // 2
        if sample_count == 0:
            return "FAIL", "Recorded 0 audio samples", ""

        samples = struct.unpack(f"<{sample_count}h", raw)
        peak = max(abs(s) for s in samples)
        rms = math.sqrt(sum(s * s for s in samples) / sample_count)
        detail = f"device={alsa_dev}, samples={sample_count}, peak={peak}, rms={rms:.1f}"
        print(f"  錄音分析結果: Peak={peak} / 32767, RMS={rms:.1f}")

        if peak >= 1500 or rms >= 200:
            return "PASS", f"USB MIC captured audio (Peak={peak}, RMS={rms:.1f})", detail
        return "FAIL", f"Audio level too low (Peak={peak}, RMS={rms:.1f}) - mic muted or dead?", detail
    finally:
        try:
            os.remove(wav_path)
        except OSError:
            pass


def test_ethernet_manual(args, logger: Logger) -> Tuple[str, str, str]:
    print("\n--- [MANUAL] 4-Port RJ45 Ethernet 逐孔連線測試 ---")
    print("已連線的網孔會自動通過；未連線的網孔請依提示插入網路線 (按 Ctrl+C 可跳過單孔)。")

    port_results = {}
    details = []

    for iface in ETH_INTERFACES:
        net_path = Path(f"/sys/class/net/{iface}")
        if not net_path.exists():
            port_results[iface] = "MISSING"
            details.append(f"{iface}: MISSING")
            continue

        def read_link():
            c = (net_path / "carrier").read_text().strip() if (net_path / "carrier").exists() else "0"
            try:
                sp = (net_path / "speed").read_text().strip()
            except OSError:
                sp = "-1"
            return c == "1", sp

        up, speed = read_link()
        if up:
            print(f"  [OK] {iface}: 已連線 ({speed} Mb/s)")
            port_results[iface] = f"OK({speed}M)"
            details.append(f"{iface}: already linked ({speed}Mb/s)")
            continue

        print(f"  -> 請將網路線插入 {iface} (等待 30 秒，按 Ctrl+C 跳過此孔)...", end="", flush=True)
        deadline = time.monotonic() + 30.0
        detected = False
        try:
            while time.monotonic() < deadline:
                up, speed = read_link()
                if up:
                    print(f" 偵測到連線 ({speed} Mb/s) [OK]")
                    port_results[iface] = f"OK({speed}M)"
                    details.append(f"{iface}: linked ({speed}Mb/s)")
                    detected = True
                    break
                time.sleep(0.5)
        except KeyboardInterrupt:
            print(" [SKIP]")
            port_results[iface] = "SKIP"
            details.append(f"{iface}: skipped by operator")
            continue

        if not detected:
            print(" [TIMEOUT]")
            port_results[iface] = "FAIL(no-link)"
            details.append(f"{iface}: no link within 30s")

    summary = ", ".join(f"{k}={v}" for k, v in port_results.items())
    if all(v.startswith("OK") for v in port_results.values()):
        return "PASS", f"All 4 RJ45 ports linked: {summary}", "\n".join(details)
    if any(v.startswith("FAIL") or v == "MISSING" for v in port_results.values()):
        return "FAIL", summary, "\n".join(details)
    return "WARN", f"Incomplete (some ports skipped): {summary}", "\n".join(details)


# ============================================================
# Test Registry & Runner
# ============================================================

TESTS: List[Tuple[str, str, str, Callable]] = [
    # (name, category, description, function)
    ("wifi",             "auto",   "Wi-Fi interface & SSID scan",               test_wifi),
    ("bluetooth",        "auto",   "Bluetooth controller & device scan",        test_bluetooth),
    ("sim",              "auto",   "FN990 SIM wwan0 IP / ping / HTTPS",         test_sim),
    ("gps",              "auto",   "GNSS /dev/ttyTHS1 & gpspipe NMEA",          test_gps),
    ("pps",              "auto",   "PPS /dev/pps1 & chrony lock status",        test_pps),
    ("usb_sensor_board", "auto",   "USB sensor board (1164:50a1) & ttyACM",     test_usb_sensor_board),
    ("i2c",              "auto",   "MCU I2C bridge (0x44) register readback",   test_i2c),
    ("ethernet_auto",    "auto",   "Intel I350 4-port presence & active link",  test_ethernet_auto),
    ("usb_mic_auto",     "auto",   "USB MIC (0d8c:0147) & ALSA enumeration",    test_usb_mic_auto),
    ("ultrasonic_auto",  "auto",   "Ultrasonic /dev/ttyACM0 valid frames",      test_ultrasonic_auto),
    ("lidar",            "auto",   "LiDAR power service, GPIO08/09 & status",   test_lidar),
    ("led",              "manual", "PWM LED 1 (Front) & LED 2 (Rear) visual",   test_led_manual),
    ("ultrasonic_manual","manual", "Ultrasonic obstacle distance delta check",  test_ultrasonic_manual),
    ("usb_mic_manual",   "manual", "USB MIC 3s audio recording RMS check",      test_usb_mic_manual),
    ("ethernet_manual",  "manual", "4-Port RJ45 plug-in link check",            test_ethernet_manual),
]


def parse_args():
    p = argparse.ArgumentParser(description="AGX SOM Board Unified Verification Tool")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--auto", action="store_true", help="Run automated tests only (no human interaction)")
    mode.add_argument("--manual", action="store_true", help="Run interactive/manual tests only")
    mode.add_argument("--all", action="store_true", help="Run auto tests first, then manual tests (default)")
    mode.add_argument("--check-env", action="store_true", help="Run fast driver/firmware/service/package health check and exit")
    p.add_argument("--list", action="store_true", help="List all available test items and exit")
    p.add_argument("--only", type=str, default="", help="Comma-separated test names to run")
    p.add_argument("--skip", type=str, default="", help="Comma-separated test names to skip")
    p.add_argument("--board-sn", type=str, default="AGX-SOM", help="Board serial number / label for report")
    p.add_argument("--log-dir", type=str, default=str(SCRIPT_DIR / "test_logs"), help="Directory for logs & JSON reports")
    p.add_argument("--i2c-bus-target", choices=["c0", "air"], default="c0", help="MCU I2C bridge downstream bus (default: c0)")
    p.add_argument("--lidar-host-ip", type=str, default="",
                   help="lidar item: destination IP stored in the LiDAR (must be on the LiDAR port); "
                        "default: listen on every address")
    p.add_argument("--lidar-ip", type=str, default="",
                   help="lidar item: the LiDAR's own IP, only status from this source is accepted; "
                        "default: accept any source")
    p.add_argument("--json-stdout",action="store_true", help="Print machine-readable JSON result to stdout")
    return p.parse_args()


def main():
    args = parse_args()

    if args.check_env:
        env_script = SCRIPT_DIR / "check_env.py"
        if not env_script.exists():
            print(f"[ERROR] {env_script} not found.")
            return 1
        return subprocess.run([sys.executable, str(env_script)]).returncode

    if args.list:
        print(f"{'NAME':<20} {'MODE':<8} DESCRIPTION")
        print("-" * 68)
        for name, cat, desc, _ in TESTS:
            print(f"{name:<20} {cat:<8} {desc}")
        return 0

    if os.geteuid() != 0:
        print("[WARN] 建議使用 sudo 執行（SIM / LED PWM / GPIO / I2C 可能需要 root 權限）。", flush=True)

    only_set = {x.strip() for x in args.only.split(",") if x.strip()}
    skip_set = {x.strip() for x in args.skip.split(",") if x.strip()}

    selected = []
    for item in TESTS:
        name, cat, _, _ = item
        if only_set:
            if name not in only_set:
                continue
        else:
            if args.auto and cat != "auto":
                continue
            if args.manual and cat != "manual":
                continue
        if name in skip_set:
            continue
        selected.append(item)

    if not selected:
        print("No tests selected. Use --list to see valid test names.")
        return 1

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_dir = Path(args.log_dir)
    log_path = log_dir / f"board_test_{args.board_sn}_{ts}.log"
    json_path = log_dir / f"board_test_{args.board_sn}_{ts}.json"
    logger = Logger(log_path)

    mode_str = "AUTO" if args.auto else ("MANUAL" if args.manual else "ALL")
    logger.log("=" * 68)
    logger.log(f"AGX SOM Board Verification | SN: {args.board_sn} | Mode: {mode_str}")
    logger.log(f"Log file : {log_path}")
    logger.log("=" * 68)

    results: List[TestResult] = []

    for idx, (name, cat, desc, fn) in enumerate(selected, 1):
        logger.log(f"\n[{idx}/{len(selected)}] ({cat.upper()}) {name} - {desc}")
        t0 = time.monotonic()
        try:
            status, summary, details = fn(args, logger)
        except Exception as e:
            status, summary, details = "FAIL", f"Unhandled exception: {e}", ""
        dt = time.monotonic() - t0

        res = TestResult(name=name, category=cat, status=status, duration_s=round(dt, 2), summary=summary, details=details)
        results.append(res)

        logger.raw(details)
        logger.log(f"  => [{status}] ({dt:.1f}s) {summary}", to_stdout=False)
        print(f"  => [{color_status(status)}] ({dt:.1f}s) {summary}", flush=True)

    # Summary table
    logger.log("\n" + "=" * 68)
    logger.log("FINAL SUMMARY")
    logger.log("-" * 68)
    counts = {"PASS": 0, "FAIL": 0, "WARN": 0, "SKIP": 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
        line = f"  {r.name:<18} [{r.category:<6}]  {r.status:<4}  {r.summary}"
        logger.log(line, to_stdout=False)
        print(f"  {r.name:<18} [{r.category:<6}]  {color_status(r.status):<4}  {r.summary}")

    logger.log("-" * 68)
    logger.log(f"PASS={counts['PASS']}  FAIL={counts['FAIL']}  WARN={counts['WARN']}  SKIP={counts['SKIP']}")
    logger.log(f"Log  : {log_path}")
    logger.log(f"JSON : {json_path}")
    logger.log("=" * 68)
    logger.close()

    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump(
            {
                "board_sn": args.board_sn,
                "timestamp": ts,
                "mode": mode_str,
                "counts": counts,
                "results": [asdict(r) for r in results],
            },
            jf,
            indent=2,
            ensure_ascii=False,
        )

    if args.json_stdout:
        print("===JSON_BEGIN===")
        print(json.dumps(
            {
                "board_sn": args.board_sn,
                "timestamp": ts,
                "mode": mode_str,
                "counts": counts,
                "results": [asdict(r) for r in results],
            },
            ensure_ascii=False,
        ))
        print("===JSON_END===")

    return 1 if counts["FAIL"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
