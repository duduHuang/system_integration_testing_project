#!/usr/bin/env python3
"""
AGX SOM Driver & Environment Health Check
=========================================
Fast read-only check (a few seconds; the first run after a GStreamer plugin
change is slower while gst-inspect-1.0 rebuilds its registry) that separates "missing driver / package / service"
from "hardware failure" before running board verification tests.

Usage:
  python3 check_env.py
  sudo python3 check_env.py
"""

import argparse
import importlib
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Tuple


EXPECTED_KERNEL = "5.15.185-tegra"
ETH_INTERFACES = ["enP5p1s0f0", "enP5p1s0f1", "enP5p1s0f2", "enP5p1s0f3"]

# TechNexion AR0234 (TEVS) GMSL cameras, installed by camera/install_camera.sh.
# MAX96724 behind I2C mux 0x73 channel 1: tevs@39 = link A (front), tevs@3c = link D (rear).
CAM_DT_PATH = "bus@0/i2c@3180000/tca9545@73/i2c@1"
CAM_MODULES = ["max_serdes_all_tn", "max96724_tn", "max96717_tn", "tevs"]
CAM_DTBO = "/boot/tn-ar0234.dtbo"
CAM_RULE = "/etc/udev/rules.d/98-technexion-gmsl-links.rules"
CAMERAS = [("front", "0039", "tevs@39"), ("rear", "003c", "tevs@3c")]
CAM_FIX = "執行 sudo bash camera/install_camera.sh（或 offline_setup.sh），再斷電重開（不要用 reboot）"

# CLI tools used by check_env.py / board_test.py, and the package that provides each.
# usbutils, pciutils and bluez are NOT in offline_pkgs/deb: they come with the image.
CLI_TOOLS = [("lsusb", "usbutils"), ("lspci", "pciutils"), ("nmcli", "network-manager"),
             ("bluetoothctl", "bluez"), ("curl", "curl")]
SIM_CONNECTION = "FN990-SIM"

# Hardware JPEG path of the camera stream tool (camera/stream, --encoder nvjpeg).
GST_PKG = "nvidia-l4t-gstreamer"
GST_BASE_PKG = "nvidia-l4t-multimedia"   # GST_PKG must be the same version as this
GST_ELEMENTS = ["nvvidconv", "nvjpegenc"]


@dataclass
class CheckItem:
    group: str
    item: str
    status: str   # OK, WARN, MISSING
    detail: str
    fix_hint: str = ""


def run_cmd(cmd: List[str], timeout: int = 5) -> Tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def fail_reason(rc: int, err: str = "") -> str:
    """Short text for a failed run_cmd(): tells 'not installed' and 'timeout' apart from other errors."""
    if rc == 127:
        return "指令不存在"
    if rc == 124:
        return "逾時"
    first = (err.strip().splitlines() or [""])[0][:80]
    return f"rc={rc}" + (f": {first}" if first else "")


USB_SYSFS = Path("/sys/bus/usb/devices")


def usb_ids() -> set:
    """Return the 'vid:pid' (lower case) of every USB device, read from sysfs.

    lsusb is not used here: on this board it takes about 4.6 s, so it hit the
    5 s timeout and every USB device was reported as absent.
    """
    ids = set()
    for vid_file in USB_SYSFS.glob("*/idVendor"):
        vid = read_text(str(vid_file)).strip().lower()
        pid = read_text(str(vid_file.with_name("idProduct"))).strip().lower()
        if vid and pid:
            ids.add(f"{vid}:{pid}")
    return ids


def color(status: str) -> str:
    if not sys.stdout.isatty():
        return status
    c = {"OK": "\033[92mOK\033[0m", "WARN": "\033[93mWARN\033[0m", "MISSING": "\033[91mMISSING\033[0m"}
    return c.get(status, status)


def get_loaded_modules() -> set:
    mods = set()
    p = Path("/proc/modules")
    if p.exists():
        for line in p.read_text().splitlines():
            parts = line.split()
            if parts:
                mods.add(parts[0])
    return mods


def driver_present(name: str, mods: set) -> bool:
    """True if a kernel driver is available, whether loaded as a module or built in.

    Built-in drivers (CONFIG_...=y, e.g. snd_usb_audio on JetPack) never appear in
    /proc/modules, so also check the driver's sysfs entries.
    """
    if name in mods:
        return True
    if Path(f"/sys/module/{name}").is_dir():
        return True
    usb_drivers = Path("/sys/bus/usb/drivers")
    return any((usb_drivers / n).is_dir() for n in {name, name.replace("_", "-")})


def pci_driver_in_use(lspci_nnk: str, vid_did: str) -> str:
    """Return the 'Kernel driver in use' of the PCI device vid:did in `lspci -nnk` output, or ''."""
    in_dev = False
    for line in lspci_nnk.splitlines():
        if line and not line[0].isspace():          # a new device block starts
            in_dev = f"[{vid_did}]" in line.lower()
        elif in_dev and "kernel driver in use:" in line.lower():
            return line.split(":", 1)[1].strip()
    return ""


def is_service_enabled(name: str) -> bool:
    rc, out, _ = run_cmd(["systemctl", "is-enabled", name])
    return rc == 0 and out.strip() == "enabled"


def read_text(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def pkg_version(name: str) -> str:
    """Return the installed version of a .deb package, or '' when it is not installed."""
    rc, out, _ = run_cmd(["dpkg-query", "-W", "-f=${Status}\t${Version}", name])
    status, _, version = out.partition("\t")
    return version.strip() if rc == 0 and "install ok installed" in status else ""


def is_service_active(name: str) -> bool:
    rc, out, _ = run_cmd(["systemctl", "is-active", name])
    return rc == 0 and out.strip() == "active"


def extlinux_default_overlays(text: str) -> Tuple[str, str]:
    """Return (DEFAULT label, OVERLAYS value of that LABEL block) from extlinux.conf text."""
    default, blocks, cur = "", {}, None
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if parts[0] == "DEFAULT" and len(parts) > 1 and not default:
            default = parts[1]
        elif parts[0] == "LABEL" and len(parts) > 1:
            cur = parts[1]
            blocks[cur] = ""
        elif parts[0] == "OVERLAYS" and cur is not None and len(parts) > 1:
            blocks[cur] = " ".join(parts[1:])
    return default, blocks.get(default, "")


def camera_link_status(pos: str, addr: str, node: str) -> Tuple[str, str]:
    """Check /dev/cam-<pos>: ('ok' | 'absent' | 'wrong', detail)."""
    link = Path(f"/dev/cam-{pos}")
    if not link.exists():
        return "absent", f"/dev/cam-{pos} missing"
    dev = link.resolve()
    name = read_text(f"/sys/class/video4linux/{dev.name}/name").strip()
    if not name.endswith(f"-{addr}"):
        return "wrong", f"/dev/cam-{pos} -> {dev.name} is '{name}', expected *-{addr}"
    of_node = str(Path(f"/sys/bus/i2c/devices/{name.split()[-1]}/of_node").resolve())
    if of_node != f"/sys/firmware/devicetree/base/{CAM_DT_PATH}/{node}":
        return "wrong", f"/dev/cam-{pos} ({name}) device-tree node is {of_node}, expected .../{node}"
    return "ok", f"cam-{pos}->{dev.name}"


def run_all_checks() -> List[CheckItem]:
    results: List[CheckItem] = []
    mods = get_loaded_modules()

    usb_devs = usb_ids()

    rc_pci, lspci_out, lspci_err = run_cmd(["lspci", "-nnk"], timeout=10)
    lspci_low = lspci_out.lower() if rc_pci == 0 else ""

    # When the device list itself could not be read, the checks below cannot tell
    # "device absent" from "list unavailable": say so instead of reporting the
    # hardware as not found.
    usb_note = "" if USB_SYSFS.is_dir() else f" [{USB_SYSFS} 不存在，USB 裝置無法判斷]"
    pci_note = "" if rc_pci == 0 else f" [lspci -nnk 失敗（{fail_reason(rc_pci, lspci_err)}），PCIe 裝置無法判斷]"

    # 0. CLI tools used by this script and board_test.py
    tools_missing = [f"{tool}({pkg})" for tool, pkg in CLI_TOOLS if shutil.which(tool) is None]
    if not tools_missing:
        results.append(CheckItem("System", "CLI tools", "OK", ", ".join(t for t, _ in CLI_TOOLS)))
    else:
        results.append(CheckItem(
            "System", "CLI tools", "MISSING",
            "Missing: " + ", ".join(tools_missing),
            "nmcli、curl 由 sudo bash offline_setup.sh 安裝；usbutils、pciutils、bluez 不在離線包內，需另外取得 .deb",
        ))

    # 1. Kernel
    krel = platform.release()
    if krel == EXPECTED_KERNEL:
        results.append(CheckItem("System", "Kernel version", "OK", krel))
    else:
        # The vendor BT driver (hci_uart.ko) only exists for EXPECTED_KERNEL, so a
        # different kernel means Bluetooth cannot work: MISSING, not WARN.
        results.append(CheckItem(
            "System", "Kernel version", "MISSING",
            f"{krel} (expected {EXPECTED_KERNEL}: vendor hci_uart.ko only exists for that kernel)",
            "刷入 kernel 5.15.185-tegra 的 JetPack 映像檔，或向模組廠商取得對應 kernel 的驅動",
        ))

    # 2. Wi-Fi (Realtek 10ec:b852 driven by the vendor we310k6 driver)
    # Note: the device name in lspci is "RTL8852BE ...", so matching that text says
    # nothing about which driver is bound. Check the bound driver explicitly.
    wifi_pci = "10ec:b852" in lspci_low
    wifi_if = Path("/sys/class/net/wlP1p1s0").exists() or bool(list(Path("/sys/class/net").glob("wl*")))
    wifi_fw = Path("/lib/firmware/TXPWR_LMT.txt").exists()
    wifi_mod = "we310k6" in mods
    wifi_drv = pci_driver_in_use(lspci_out if rc_pci == 0 else "", "10ec:b852")
    wifi_drv_ok = bool(wifi_drv) and not wifi_drv.startswith("rtw89")   # rtw89_* = in-kernel driver, not vendor
    if wifi_pci and wifi_if and wifi_mod and wifi_drv_ok and wifi_fw:
        results.append(CheckItem("Wi-Fi", "PCIe + we310k6 + Interface", "OK", f"10ec:b852 bound to {wifi_drv}, we310k6 loaded, TXPWR tables present"))
    elif rc_pci != 0:
        results.append(CheckItem("Wi-Fi", "PCIe + we310k6 + Interface", "MISSING",
                                 f"we310k6_loaded={wifi_mod}, iface={wifi_if}, TXPWR_fw={wifi_fw}{pci_note}",
                                 "確認 lspci -nnk 能正常執行後再重新檢查（指令不存在時需安裝 pciutils）"))
    elif not wifi_pci:
        results.append(CheckItem("Wi-Fi", "PCIe + we310k6 + Interface", "MISSING", "PCIe 10ec:b852 not detected", "檢查 Wi-Fi/BT 模組是否插妥"))
    else:
        results.append(CheckItem(
            "Wi-Fi", "PCIe + we310k6 + Interface", "MISSING",
            f"we310k6_loaded={wifi_mod}, driver_in_use={wifi_drv or 'none'}, iface={wifi_if}, TXPWR_fw={wifi_fw}",
            "執行 sudo bash offline_setup.sh 並重開機",
        ))

    # 3. Bluetooth (hci_uart + rtl8852bs fw + telit_bt.service + hci0)
    bt_mod = "hci_uart" in mods
    bt_fw = Path("/lib/firmware/rtlbt/rtl8852bs_fw").exists() and Path("/lib/firmware/rtlbt/rtl8852bs_config").exists()
    bt_telit = is_service_active("telit_bt.service")
    bt_svc = is_service_active("bluetooth.service")
    bt_hci = bool(list(Path("/sys/class/bluetooth").glob("hci*"))) if Path("/sys/class/bluetooth").exists() else False
    bt_attach = os.access("/usr/sbin/rtk_hciattach", os.X_OK)
    rc_rs, rs_out, _ = run_cmd(["systemctl", "show", "telit_bt.service", "-p", "Restart", "--value"])
    bt_restart = rc_rs == 0 and rs_out.strip() == "on-failure"

    if bt_mod and bt_fw and bt_telit and bt_svc and bt_hci and bt_attach and bt_restart:
        results.append(CheckItem("Bluetooth", "hci_uart + FW + telit_bt + hci0", "OK", "All BT driver/firmware/services ready, telit_bt Restart=on-failure"))
    else:
        missing_parts = []
        if not bt_mod: missing_parts.append("hci_uart.ko")
        if not bt_fw: missing_parts.append("rtl8852bs_fw/config")
        if not bt_attach: missing_parts.append("/usr/sbin/rtk_hciattach")
        if not bt_telit: missing_parts.append("telit_bt.service")
        if not bt_restart: missing_parts.append(f"telit_bt Restart=on-failure (now: {rs_out.strip() or 'unknown'})")
        if not bt_svc: missing_parts.append("bluetooth.service")
        if not bt_hci: missing_parts.append("/sys/class/bluetooth/hci*")
        results.append(CheckItem(
            "Bluetooth", "hci_uart + FW + telit_bt + hci0", "MISSING",
            "Missing: " + ", ".join(missing_parts),
            "執行 sudo bash offline_setup.sh 並重開機",
        ))

    # 3b. Bluetooth audio (A2DP/AVRCP enabled in bluetoothd + PulseAudio BT module)
    bt_dropin = "/lib/systemd/system/bluetooth.service.d/nv-bluetooth-service.conf"
    dropin_text = read_text(bt_dropin)
    exec_lines = [ln.strip() for ln in dropin_text.splitlines()
                  if ln.strip().startswith("ExecStart=") and "bluetoothd" in ln]
    bt_audio_on = bool(exec_lines) and not any(
        any(p in (ln.split("--noplugin=", 1)[1].split() or [""])[0] for p in ("audio", "a2dp", "avrcp"))
        for ln in exec_lines if "--noplugin=" in ln
    )
    rc_pa, pa_out, _ = run_cmd(["dpkg-query", "-W", "-f=${Status}", "pulseaudio-module-bluetooth"])
    pa_bt = rc_pa == 0 and "install ok installed" in pa_out
    if bt_audio_on and pa_bt:
        results.append(CheckItem("Bluetooth", "Audio (A2DP/AVRCP)", "OK", "bluetoothd audio plugins enabled + pulseaudio-module-bluetooth"))
    else:
        missing_parts = []
        if not bt_audio_on:
            missing_parts.append(f"audio plugins disabled in {bt_dropin}" if dropin_text else f"{bt_dropin} missing")
        if not pa_bt:
            missing_parts.append("pulseaudio-module-bluetooth")
        results.append(CheckItem(
            "Bluetooth", "Audio (A2DP/AVRCP)", "MISSING",
            "Missing: " + ", ".join(missing_parts),
            "執行 sudo bash offline_setup.sh 並重開機",
        ))

    # 4. Ethernet (4-Port Intel I350 / igb)
    eth_missing = []
    eth_bad_drv = []
    for iface in ETH_INTERFACES:
        p = Path(f"/sys/class/net/{iface}")
        if not p.exists():
            eth_missing.append(iface)
        else:
            drv = (p / "device/driver").resolve().name if (p / "device/driver").exists() else "none"
            if drv != "igb":
                eth_bad_drv.append(f"{iface}({drv})")
    if not eth_missing and not eth_bad_drv:
        results.append(CheckItem("Ethernet", "Intel I350 4-port (igb)", "OK", "enP5p1s0f0~f3 all bound to igb"))
    else:
        results.append(CheckItem(
            "Ethernet", "Intel I350 4-port (igb)", "MISSING",
            f"missing={eth_missing}, bad_drv={eth_bad_drv}",
            "檢查 PCIe Intel I350 驅動 igb 或硬體",
        ))

    # 5. SIM / 5G Modem (FN990 / qmi_wwan + option + NetworkManager)
    sim_usb = "1bc7:1070" in usb_devs
    sim_drv = driver_present("qmi_wwan", mods) and driver_present("option", mods)
    sim_dev = Path("/dev/cdc-wdm0").exists()
    nm_ok = is_service_active("NetworkManager")
    # board_test.py brings the modem up with 'nmcli connection up FN990-SIM'.
    rc_con, con_out, _ = run_cmd(["nmcli", "-t", "-f", "NAME", "connection", "show"])
    sim_profile = rc_con == 0 and SIM_CONNECTION in con_out.splitlines()
    if sim_usb and sim_drv and sim_dev and nm_ok and sim_profile:
        results.append(CheckItem("SIM (FN990)", "qmi_wwan + option + cdc-wdm0", "OK",
                                 f"Modem USB & drivers & NetworkManager ready, {SIM_CONNECTION} profile exists"))
    else:
        results.append(CheckItem(
            "SIM (FN990)", "qmi_wwan + option + cdc-wdm0",
            "MISSING" if not nm_ok or not sim_drv or not sim_profile else "WARN",
            f"usb(1bc7:1070)={sim_usb}, drv(qmi_wwan/option)={sim_drv}, cdc-wdm0={sim_dev}, NM={nm_ok}, "
            f"profile({SIM_CONNECTION})={sim_profile}{usb_note}",
            "確認 FN990 模組已插上並執行 sudo bash offline_setup.sh",
        ))

    # 6. GPS & PPS (ttyTHS1, pps1, gpsd, chrony)
    gps_dev = Path("/dev/ttyTHS1").exists()
    pps_dev = Path("/dev/pps1").exists()
    gpsd_ok = is_service_active("gpsd.service")
    chrony_ok = is_service_active("chrony.service") or is_service_active("chrony")
    gps_tools = shutil.which("gpspipe") is not None and shutil.which("chronyc") is not None
    # gpsd must run all the time (not only on socket activation): chrony reads its SHM.
    gpsd_boot = is_service_enabled("gpsd.service")
    gpsd_default = read_text("/etc/default/gpsd")
    gpsd_cfg = ('DEVICES="/dev/ttyTHS1"' in gpsd_default
                and "38400" in read_text("/etc/systemd/system/gpsd.service.d/override.conf"))
    chrony_conf = read_text("/etc/chrony/chrony.conf")
    chrony_cfg = all(
        any(ln.split()[:3] == want for ln in chrony_conf.splitlines() if ln.strip() and not ln.lstrip().startswith("#"))
        for want in (["refclock", "SHM", "0"], ["refclock", "PPS", "/dev/pps1"])
    )

    if gps_dev and pps_dev and gpsd_ok and gpsd_boot and gpsd_cfg and chrony_ok and chrony_cfg and gps_tools:
        results.append(CheckItem("GPS / PPS", "ttyTHS1 + pps1 + gpsd + chrony", "OK", "Devices, services, config & CLI tools ready"))
    else:
        results.append(CheckItem(
            "GPS / PPS", "ttyTHS1 + pps1 + gpsd + chrony", "MISSING",
            f"ttyTHS1={gps_dev}, pps1={pps_dev}, gpsd_active={gpsd_ok}, gpsd_enabled={gpsd_boot}, "
            f"gpsd_cfg(ttyTHS1@38400)={gpsd_cfg}, chrony_active={chrony_ok}, "
            f"chrony_cfg(SHM0+PPS)={chrony_cfg}, tools={gps_tools}",
            "執行 sudo bash offline_setup.sh 設定 gpsd 與 chrony",
        ))

    # 7. USB Sensor Board & Ultrasonic (1164:50a1 / cdc_acm / ttyACM0)
    sb_usb = "1164:50a1" in usb_devs
    sb_drv = driver_present("cdc_acm", mods)
    sb_dev = Path("/dev/ttyACM0").exists()
    if sb_usb and sb_drv and sb_dev:
        results.append(CheckItem("USB Sensor", "1164:50a1 + cdc_acm + ttyACM0", "OK", "YUAN Virtual COM ready"))
    else:
        results.append(CheckItem(
            "USB Sensor", "1164:50a1 + cdc_acm + ttyACM0", "WARN" if not sb_usb else "MISSING",
            f"usb(1164:50a1)={sb_usb}, cdc_acm={sb_drv}, ttyACM0={sb_dev}{usb_note}",
            "確認 USB Sensor Board 已接上治具",
        ))

    # 8. USB MIC (0d8c:0147 / snd_usb_audio / arecord)
    mic_usb = "0d8c:0147" in usb_devs
    mic_drv = driver_present("snd_usb_audio", mods)
    mic_cli = shutil.which("arecord") is not None
    if mic_usb and mic_drv and mic_cli:
        results.append(CheckItem("USB MIC", "0d8c:0147 + snd_usb_audio + arecord", "OK", "C-Media USB Audio ready"))
    else:
        results.append(CheckItem(
            "USB MIC", "0d8c:0147 + snd_usb_audio + arecord", "WARN" if not mic_usb else "MISSING",
            f"usb(0d8c:0147)={mic_usb}, snd_usb_audio={mic_drv}, arecord={mic_cli}{usb_note}",
            "確認 USB MIC 已插入（若缺 arecord 需裝 alsa-utils）",
        ))

    # 9. I2C / LED PWM
    # (LiDAR power GPIOs are handled by the boot script; GPIO35 = PH.00 drives the
    #  buzzer and must not be touched, so it is no longer checked here.)
    # LED numbering follows led/led2_gui.py and board_test.py (LED_CHANNELS).
    i2c_ok = Path("/dev/i2c-1").exists()
    pwm_chips = [("pwmchip3", "LED 1 Front"), ("pwmchip0", "LED 2 Rear")]
    pwm_state = {chip: Path(f"/sys/class/pwm/{chip}").exists() for chip, _ in pwm_chips}
    pwm_detail = ", ".join(f"{chip}({label})={pwm_state[chip]}" for chip, label in pwm_chips)

    if i2c_ok and all(pwm_state.values()):
        results.append(CheckItem(
            "Low-Level", "I2C-1 + LED PWM", "OK",
            "/dev/i2c-1, pwmchip3 (LED 1 Front), pwmchip0 (LED 2 Rear) OK",
        ))
    else:
        results.append(CheckItem(
            "Low-Level", "I2C-1 + LED PWM", "MISSING",
            f"i2c-1={i2c_ok}, {pwm_detail}",
            "確認 device-tree / pinmux 已啟用 I2C-1 與兩個 LED 的 PWM（pwmchip3、pwmchip0）",
        ))

    # 10. Python packages (gpiod v2, smbus2, serial)
    # board_test.py runs as root (sudo). A package installed with 'pip --user' (e.g. by
    # legacy/1_install_pip_gpiod.sh) imports fine for that user but is invisible to root.
    py_missing = []
    for mod_name, pkg_name in [("gpiod", "gpiod"), ("smbus2", "smbus2"), ("serial", "pyserial")]:
        try:
            m = importlib.import_module(mod_name)
            if mod_name == "gpiod" and not hasattr(m, "request_lines"):
                py_missing.append("gpiod(need v2.x)")
            elif "/.local/lib/" in (getattr(m, "__file__", "") or ""):
                py_missing.append(f"{pkg_name}(user-site only, root cannot import)")
        except ImportError:
            py_missing.append(pkg_name)

    if not py_missing:
        results.append(CheckItem("Python", "gpiod(v2) + smbus2 + pyserial", "OK", "All Python packages importable"))
    else:
        results.append(CheckItem(
            "Python", "gpiod(v2) + smbus2 + pyserial", "MISSING",
            "Missing: " + ", ".join(py_missing),
            "執行 sudo bash offline_setup.sh 離線安裝 whl 套件",
        ))

    # 11. Camera driver (TechNexion AR0234 / TEVS): modules, boot overlay, udev rule, tools
    cam_mods_missing = [m for m in CAM_MODULES if m not in mods]
    cam_overlay_active = Path(f"/proc/device-tree/{CAM_DT_PATH}/tevs@39").is_dir()
    boot_default, boot_overlays = extlinux_default_overlays(read_text("/boot/extlinux/extlinux.conf"))
    cam_boot_ok = CAM_DTBO in boot_overlays.replace(",", " ").split() and Path(CAM_DTBO).exists()
    cam_rule = Path(CAM_RULE).exists()
    cam_v4l2 = shutil.which("v4l2-ctl") is not None
    cam_sdk = shutil.which("vizion-ctl") is not None
    if not cam_mods_missing and cam_overlay_active and cam_boot_ok and cam_rule and cam_v4l2 and cam_sdk:
        results.append(CheckItem("Camera", "TEVS driver + overlay + udev + SDK", "OK",
                                 f"4 modules loaded, overlay active (boot entry {boot_default}), udev rule, v4l2-ctl, vizion-ctl"))
    else:
        missing_parts = []
        if cam_mods_missing: missing_parts.append("modules " + "/".join(cam_mods_missing))
        if not cam_boot_ok: missing_parts.append(f"DEFAULT boot entry '{boot_default or '?'}' has no OVERLAYS {CAM_DTBO}")
        if not cam_overlay_active: missing_parts.append("overlay not active in running device tree")
        if not cam_rule: missing_parts.append(CAM_RULE)
        if not cam_v4l2: missing_parts.append("v4l2-ctl")
        if not cam_sdk: missing_parts.append("vizion-ctl")
        results.append(CheckItem("Camera", "TEVS driver + overlay + udev + SDK", "MISSING",
                                 "Missing: " + ", ".join(missing_parts), CAM_FIX))

    # 12. Stable camera links (/dev/cam-front, /dev/cam-rear) point at the right camera
    cam_states = [camera_link_status(*c) for c in CAMERAS]
    cam_detail = "; ".join(d for _, d in cam_states)
    if all(s == "ok" for s, _ in cam_states):
        results.append(CheckItem("Camera", "/dev/cam-front + /dev/cam-rear", "OK", cam_detail))
    elif not cam_overlay_active or not cam_rule or any(s == "wrong" for s, _ in cam_states):
        results.append(CheckItem("Camera", "/dev/cam-front + /dev/cam-rear", "MISSING", cam_detail, CAM_FIX))
    else:
        # Driver and rule are in place but a camera did not register: cable / power / camera.
        results.append(CheckItem("Camera", "/dev/cam-front + /dev/cam-rear", "WARN", cam_detail,
                                 "驅動已生效但相機沒註冊：檢查 GMSL 線材與相機供電，再看 sudo dmesg | grep -i tevs"))

    # 13. Camera stream hardware JPEG: nvidia-l4t-gstreamer (nvvidconv + nvjpegenc)
    # Not needed by camera_v4l2.py; needed by camera/stream --encoder nvjpeg.
    gst_ver = pkg_version(GST_PKG)
    gst_base_ver = pkg_version(GST_BASE_PKG)
    gst_elem_missing = []
    for elem in GST_ELEMENTS:
        # --exists also checks that the plugin version is at least the GStreamer core
        # version (1.20 here) unless --atleast-version is given. The NVIDIA plugins report
        # their own version 1.2.3, so a plain --exists returns 1 although they load fine
        # (confirmed on arc6n0-syr, 2026-12-08).
        rc_gst, _, gst_err = run_cmd(
            ["gst-inspect-1.0", "--exists", "--atleast-version=0.0.1", elem], timeout=20)
        if rc_gst != 0:
            # rc=1 without a message means gst-inspect-1.0 ran and did not find the element.
            gst_elem_missing.append(f"{elem}({fail_reason(rc_gst, gst_err)})")
    if gst_ver and gst_ver == gst_base_ver and not gst_elem_missing:
        results.append(CheckItem("Camera", "Stream encoder (nvjpeg)", "OK",
                                 f"{GST_PKG} {gst_ver}, " + " + ".join(GST_ELEMENTS)))
    else:
        missing_parts = []
        if not gst_ver:
            missing_parts.append(f"{GST_PKG} not installed")
        elif gst_ver != gst_base_ver:
            missing_parts.append(f"{GST_PKG} {gst_ver} != {GST_BASE_PKG} {gst_base_ver or 'not installed'}")
        if gst_elem_missing:
            missing_parts.append("GStreamer element " + ", ".join(gst_elem_missing))
        results.append(CheckItem(
            "Camera", "Stream encoder (nvjpeg)", "MISSING",
            "Missing: " + ", ".join(missing_parts),
            "執行 sudo bash offline_setup.sh；套件已裝、版本相同卻找不到外掛時，見 docs/PACKAGE_nvidia-l4t-gstreamer.md",
        ))

    return results


def print_report(results: List[CheckItem]) -> int:
    print("=" * 84)
    print("AGX SOM Driver & Environment Health Check")
    print("=" * 84)
    if os.geteuid() != 0:
        print("  [WARN] 未以 sudo 執行：部分需要 root 權限的檢查可能誤判為 MISSING。")
        print("         請改用: sudo python3 check_env.py")
        print("-" * 84)
    missing_cnt = 0
    warn_cnt = 0
    for r in results:
        if r.status == "MISSING":
            missing_cnt += 1
        elif r.status == "WARN":
            warn_cnt += 1
        print(f"  {r.group:<12} {r.item:<34} [{color(r.status):<7}]  {r.detail}")
        if r.fix_hint and r.status != "OK":
            print(f"               -> 建議處理: {r.fix_hint}")

    print("-" * 84)
    ok_cnt = len(results) - missing_cnt - warn_cnt
    print(f"SUMMARY: OK={ok_cnt}  WARN={warn_cnt}  MISSING={missing_cnt}")
    print("=" * 84)
    return 1 if missing_cnt > 0 else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="AGX SOM Driver & Environment Health Check")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args()

    results = run_all_checks()
    if args.json:
        missing_cnt = sum(1 for r in results if r.status == "MISSING")
        warn_cnt = sum(1 for r in results if r.status == "WARN")
        ok_cnt = len(results) - missing_cnt - warn_cnt
        payload = {
            "summary": {"ok": ok_cnt, "warn": warn_cnt, "missing": missing_cnt},
            "items": [asdict(r) for r in results],
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 1 if missing_cnt > 0 else 0

    return print_report(results)


if __name__ == "__main__":
    sys.exit(main())
