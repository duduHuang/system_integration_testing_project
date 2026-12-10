#!/usr/bin/env python3
"""MB-02 CAN 轉接器辨識（運動板，只讀）。

確認兩個 Innodisk EMUC USB 轉 CAN 轉接器都被系統正確辨識。

只讀 /sys、/proc、/dev/serial/by-path 連結與 motor_can/script_cfgs 設定檔，
並在有 lsusb 時附上 `lsusb -d 196d:f001` 的輸出。
不開啟、不寫入任何 /dev/ttyACM*；不載入模組、不啟停 emucd_64、
不設定任何網路介面、不收發 CAN。不需要 sudo。

檢查項目：
  C1 USB 裝置數        196d:f001 剛好 2 個                      否則 FAIL
  C2 by-path 連結      兩個 by-path 都存在、各指到不同的 ttyACM*   否則 FAIL
  C3 驅動              兩個 tty 綁 cdc_acm，上層 USB 是 196d:f001  否則 FAIL
  C4 編號對應          script_cfgs/dev_*.sh 的 ttyACM 對應與
                       by-path 對應一致                          否則 WARN
  C5 參考資訊          emuc2socketcan 模組、emucd_64、can1–can4    只記錄（INFO）
  C6 驅動安裝          emuc2socketcan.ko 已裝在目前 kernel 的
                       /lib/modules 下、已列入 modules.dep、
                       vermagic 與 kernel 版本相符；
                       emucd_64 存在且可執行                      否則 FAIL
                       （只讀檔案內容，不載入模組、不執行 emucd_64）

總判定：C1–C3、C6 有 FAIL → FAIL；C4 為 WARN → WARN；其餘 PASS。
結束代碼：PASS/WARN 為 0，FAIL 為 1。

用法：
  python3 can_adapter_check.py
  python3 can_adapter_check.py --log-dir /path/to/logs
  python3 can_adapter_check.py --no-save
  python3 can_adapter_check.py --emucd /path/to/emucd_64
"""

import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
CFG_DIR = SCRIPT_DIR / "motor_can" / "script_cfgs"

USB_VID = "196d"
USB_PID = "f001"
EXPECTED_ADAPTERS = 2

# 與 innodisk_can_rename_start.sh 的預設值一致：用實體 USB 路徑區分兩個轉接器，
# 因為兩個轉接器回報的序號相同，by-id 與 ttyACM 編號都不可靠。
BY_PATH_DIR = "/dev/serial/by-path"
BY_PATH_MAP = [
    ("platform-3610000.usb-usb-0:2:1.0", ["can1", "can4"]),
    ("platform-3610000.usb-usb-0:3:1.0", ["can2", "can3"]),
]
EXPECTED_DRIVER = "cdc_acm"
CAN_IFACES = ["can1", "can2", "can3", "can4"]

MODULE_NAME = "emuc2socketcan"
# emucd_64 的候選位置：與 innodisk_can_rename_start.sh / motor_can/start.sh 的搜尋順序一致。
# 用 --emucd 指定時只看指定的路徑。
EMUCD_CANDIDATES = [
    SCRIPT_DIR / "emucd_64",
    SCRIPT_DIR / "utility" / "emucd_64",
    SCRIPT_DIR / "motor_can" / "emucd_64",
    SCRIPT_DIR / "motor_can" / "utility" / "emucd_64",
]

Result = Tuple[str, str, str]  # (status, summary, detail)


# ---------------------------------------------------------------- helpers ---

def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def usb_ancestor(sys_path: str) -> Optional[str]:
    """從 sysfs 路徑往上找第一個有 idVendor 的 USB 裝置目錄。"""
    p = os.path.realpath(sys_path)
    while p and p != "/":
        if os.path.isfile(os.path.join(p, "idVendor")):
            return p
        p = os.path.dirname(p)
    return None


def usb_id(dev_dir: str) -> str:
    vid = read_text(os.path.join(dev_dir, "idVendor")) or "????"
    pid = read_text(os.path.join(dev_dir, "idProduct")) or "????"
    return f"{vid}:{pid}"


def find_adapters() -> List[Dict[str, str]]:
    found = []
    for d in sorted(glob.glob("/sys/bus/usb/devices/*")):
        name = os.path.basename(d)
        if ":" in name:  # 介面目錄，不是裝置
            continue
        vid = read_text(os.path.join(d, "idVendor"))
        pid = read_text(os.path.join(d, "idProduct"))
        if (vid or "").lower() == USB_VID and (pid or "").lower() == USB_PID:
            found.append({
                "sysfs": name,
                "manufacturer": read_text(os.path.join(d, "manufacturer")) or "",
                "product": read_text(os.path.join(d, "product")) or "",
                "serial": read_text(os.path.join(d, "serial")) or "",
                "speed": read_text(os.path.join(d, "speed")) or "",
            })
    return found


def lsusb_output() -> str:
    if not shutil.which("lsusb"):
        return "(lsusb not found)"
    try:
        r = subprocess.run(["lsusb", "-d", f"{USB_VID}:{USB_PID}"],
                           capture_output=True, text=True, timeout=5)
        return (r.stdout + r.stderr).strip() or f"(lsusb rc={r.returncode}, no output)"
    except (OSError, subprocess.SubprocessError) as e:
        return f"(lsusb failed: {e})"


def resolve_by_path() -> Dict[str, Optional[str]]:
    """by-path 名稱 -> ttyACM 名稱（不存在則 None）。"""
    out = {}
    for name, _ in BY_PATH_MAP:
        link = os.path.join(BY_PATH_DIR, name)
        out[name] = os.path.basename(os.path.realpath(link)) if os.path.exists(link) else None
    return out


# ----------------------------------------------------------------- checks ---

def check_usb() -> Result:
    adapters = find_adapters()
    lines = [f"sysfs {a['sysfs']}: {a['manufacturer']} / {a['product']} "
             f"serial={a['serial']} speed={a['speed']}Mbps" for a in adapters]
    lines.append("lsusb -d %s:%s:" % (USB_VID, USB_PID))
    lines.append(lsusb_output())
    detail = "\n".join(lines)
    n = len(adapters)
    if n == EXPECTED_ADAPTERS:
        return "PASS", f"{n} x {USB_VID}:{USB_PID} found ({', '.join(a['sysfs'] for a in adapters)})", detail
    return "FAIL", f"Expected {EXPECTED_ADAPTERS} x {USB_VID}:{USB_PID}, found {n}", detail


def check_by_path(mapping: Dict[str, Optional[str]]) -> Result:
    lines = []
    if os.path.isdir(BY_PATH_DIR):
        lines.append(f"{BY_PATH_DIR}: " + ", ".join(sorted(os.listdir(BY_PATH_DIR))))
    else:
        lines.append(f"{BY_PATH_DIR}: (directory missing)")
    problems = []
    for name, tty in mapping.items():
        lines.append(f"{name} -> {tty or '(missing)'}")
        if tty is None:
            problems.append(f"{name} missing")
        elif not tty.startswith("ttyACM"):
            problems.append(f"{name} -> {tty} is not ttyACM*")
    ttys = [t for t in mapping.values() if t]
    if len(ttys) == len(mapping) and len(set(ttys)) != len(ttys):
        problems.append("both by-path links point to the same tty")
    detail = "\n".join(lines)
    if problems:
        return "FAIL", "; ".join(problems), detail
    summary = ", ".join(f"usb-0:{n.split('usb-0:')[1].split(':')[0]}->{t}" for n, t in mapping.items())
    return "PASS", summary, detail


def check_driver(mapping: Dict[str, Optional[str]]) -> Result:
    ttys = [(n, t) for n, t in mapping.items() if t]
    if len(ttys) != len(mapping):
        return "FAIL", "by-path link missing; cannot check driver", ""
    lines, problems = [], []
    for name, tty in ttys:
        dev = f"/sys/class/tty/{tty}/device"
        drv_link = os.path.join(dev, "driver")
        driver = os.path.basename(os.path.realpath(drv_link)) if os.path.exists(drv_link) else None
        parent = usb_ancestor(dev) if os.path.exists(dev) else None
        pid = usb_id(parent) if parent else None
        lines.append(f"{tty}: driver={driver or '(none)'} usb={os.path.basename(parent) if parent else '(none)'} id={pid or '(none)'}")
        if driver != EXPECTED_DRIVER:
            problems.append(f"{tty} driver={driver or 'none'}")
        if pid is None or pid.lower() != f"{USB_VID}:{USB_PID}":
            problems.append(f"{tty} parent USB id={pid or 'none'}")
    detail = "\n".join(lines)
    if problems:
        return "FAIL", "; ".join(problems), detail
    return "PASS", f"{', '.join(t for _, t in ttys)} bound to {EXPECTED_DRIVER}", detail


def parse_cfg(path: Path) -> Dict[str, str]:
    vals = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return vals
    for key in ("enable", "dev_name", "socket_name"):
        m = re.search(rf'^\s*{key}=("([^"]*)"|(\S+))', text, re.M)
        if m:
            vals[key] = m.group(2) if m.group(2) is not None else m.group(3)
    return vals


def check_mapping(mapping: Dict[str, Optional[str]]) -> Result:
    if not all(mapping.values()):
        return "SKIP", "by-path link missing; cannot compare", ""
    tty_to_ifaces = {mapping[n]: ifs for n, ifs in BY_PATH_MAP}
    cfgs = sorted(CFG_DIR.glob("dev_*.sh"))
    if not cfgs:
        return "WARN", f"No dev_*.sh found in {CFG_DIR}", ""
    lines, problems = [], []
    for c in cfgs:
        v = parse_cfg(c)
        if v.get("enable", "1") == "0":
            lines.append(f"{c.name}: disabled")
            continue
        dev = os.path.basename(v.get("dev_name", ""))
        socks = v.get("socket_name", "").split()
        expected = tty_to_ifaces.get(dev)
        lines.append(f"{c.name}: {dev} -> {' '.join(socks)} ; by-path says {dev} -> "
                     f"{' '.join(expected) if expected else '(not a CAN adapter)'}")
        if expected is None or sorted(socks) != sorted(expected):
            problems.append(f"{c.name} maps {dev} to {' '.join(socks)}")
    detail = "\n".join(lines)
    if problems:
        return "WARN", "motor_can/start.sh mapping differs from by-path: " + "; ".join(problems), detail
    return "PASS", "script_cfgs ttyACM mapping matches by-path mapping", detail


def check_info() -> Result:
    mod = os.path.isdir("/sys/module/emuc2socketcan")
    procs = []
    for comm_path in glob.glob("/proc/[0-9]*/comm"):
        if read_text(comm_path) == "emucd_64":
            procs.append(comm_path.split("/")[2])
    ifaces = []
    for i in CAN_IFACES:
        state = read_text(f"/sys/class/net/{i}/operstate")
        ifaces.append(f"{i}={state if state is not None else 'absent'}")
    summary = (f"emuc2socketcan={'loaded' if mod else 'not loaded'}, "
               f"emucd_64={len(procs)} proc, {' '.join(ifaces)}")
    detail = f"emucd_64 pids: {', '.join(sorted(procs, key=int)) or '(none)'}"
    return "INFO", summary, detail


def read_vermagic(ko_path: str) -> Optional[str]:
    """從 .ko 檔的 modinfo 區段讀 vermagic 字串（只讀檔案，不載入模組）。"""
    try:
        with open(ko_path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    i = data.find(b"vermagic=")
    if i < 0:
        return None
    j = data.find(b"\0", i)
    return data[i + len(b"vermagic="):j if j > 0 else None].decode("ascii", "replace").strip()


def check_install(emucd_override: Optional[str]) -> Result:
    release = os.uname().release
    mod_root = f"/lib/modules/{release}"
    lines, problems = [f"kernel release: {release}"], []

    # 1. .ko 安裝位置（motor_can/start.sh 放在 kernel/drivers/net/can/，但任何子目錄都接受）
    kos = []
    for root, _dirs, files in os.walk(mod_root):
        for fn in files:
            if fn == f"{MODULE_NAME}.ko" or fn.startswith(f"{MODULE_NAME}.ko."):
                kos.append(os.path.join(root, fn))
    if not kos:
        problems.append(f"{MODULE_NAME}.ko not installed under {mod_root}")
        lines.append(f"{MODULE_NAME}.ko: (not found under {mod_root})")
    for ko in sorted(kos):
        vm = read_vermagic(ko) if ko.endswith(".ko") else None
        lines.append(f"{ko}: vermagic={vm if vm is not None else '(unreadable/compressed)'}")
        if not vm or vm.split()[0] != release:
            problems.append(f"vermagic mismatch ({vm or 'unreadable'} vs {release})")

    # 2. depmod 是否已登記（modprobe 依賴 modules.dep）
    dep = read_text(os.path.join(mod_root, "modules.dep")) or ""
    in_dep = any(line.split(":")[0].endswith((f"/{MODULE_NAME}.ko", f"/{MODULE_NAME}.ko.xz",
                                              f"/{MODULE_NAME}.ko.gz", f"/{MODULE_NAME}.ko.zst"))
                 for line in dep.splitlines())
    lines.append(f"modules.dep lists {MODULE_NAME}: {'yes' if in_dep else 'no'}")
    if kos and not in_dep:
        problems.append("not in modules.dep (depmod not run)")

    # 3. emucd_64
    cands = [Path(emucd_override)] if emucd_override else EMUCD_CANDIDATES
    found_exec = None
    for c in cands:
        if c.is_file():
            ok = os.access(str(c), os.X_OK)
            lines.append(f"{c}: exists, executable={'yes' if ok else 'no'}")
            if ok and found_exec is None:
                found_exec = c
        else:
            lines.append(f"{c}: (missing)")
    if found_exec is None:
        problems.append("emucd_64 not found or not executable")

    detail = "\n".join(lines)
    if problems:
        return "FAIL", "; ".join(problems), detail
    return "PASS", f"{MODULE_NAME}.ko installed for {release}, emucd_64 at {found_exec}", detail


# ------------------------------------------------------------------- main ---

def main() -> int:
    ap = argparse.ArgumentParser(description="MB-02 Innodisk CAN adapter identification (read-only)")
    ap.add_argument("--log-dir", default=str(SCRIPT_DIR / "test_logs"),
                    help="directory for .log and .json (default: ./test_logs next to this script)")
    ap.add_argument("--no-save", action="store_true", help="print only, do not write log/json")
    ap.add_argument("--emucd", default=None, help="path to emucd_64 (default: search next to this script)")
    args = ap.parse_args()

    mapping = resolve_by_path()
    items = [
        ("C1_usb", check_usb()),
        ("C2_by_path", check_by_path(mapping)),
        ("C3_driver", check_driver(mapping)),
        ("C4_mapping", check_mapping(mapping)),
        ("C5_info", check_info()),
        ("C6_install", check_install(args.emucd)),
    ]

    statuses = {k: r[0] for k, r in items}
    if any(statuses[k] == "FAIL" for k in ("C1_usb", "C2_by_path", "C3_driver", "C6_install")):
        overall = "FAIL"
    elif statuses["C4_mapping"] in ("WARN", "SKIP"):
        overall = "WARN"
    else:
        overall = "PASS"

    now = dt.datetime.now()
    lines = [f"MB-02 CAN adapter check  host={socket.gethostname()}  {now.isoformat(timespec='seconds')}"]
    for key, (st, summ, det) in items:
        lines.append(f"[{st:4}] {key}: {summ}")
        for d in det.splitlines():
            lines.append(f"        {d}")
    lines.append(f"OVERALL: {overall}")
    text = "\n".join(lines)
    print(text)

    if not args.no_save:
        log_dir = Path(args.log_dir)
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            stem = log_dir / f"can_adapter_check_{now.strftime('%Y%m%d_%H%M%S')}"
            stem.with_suffix(".log").write_text(text + "\n", encoding="utf-8")
            report = {
                "item": "MB-02",
                "host": socket.gethostname(),
                "time": now.isoformat(timespec="seconds"),
                "overall": overall,
                "checks": [{"name": k, "status": s, "summary": m, "detail": d} for k, (s, m, d) in items],
            }
            stem.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                                 encoding="utf-8")
            print(f"Saved: {stem}.log / .json")
        except OSError as e:
            print(f"(could not save log: {e})", file=sys.stderr)

    return 1 if overall == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
