#!/usr/bin/env python3
"""MB-03 馬達 CAN 介面啟用檢查（運動板，只讀）。

先由使用者手動啟動（機器狗架高、馬達有電）：
    bash innodisk_can_rename_start.sh          # 腳本內部會用 sudo；不要加 G2_INNODISK_RUN_TEST=1
    （emucd_64 預設找腳本旁邊，找不到時用 motor_can/；也可用 G2_INNODISK_DIR 指定。
     過程中出現一次 "Killed" 是 pkill 舊的 emucd_64 造成，無害。）
再執行本程式確認 can1–can4 都已正確啟用。測完介面保持啟用，留給 MB-04。

本程式只讀 /sys、/proc 與 `ip -d -j link show` 的輸出；
不送訊框、不執行 candump/cansend、不改任何介面設定，不需要 sudo。

檢查項目：
  D1 介面存在     can1–can4 都存在且是 CAN 介面（type 280）          否則 FAIL
  D2 介面啟用     四個介面的 IFF_UP 旗標都有設                         否則 FAIL
  D3 速率與狀態   bitrate 1000000、state ERROR-ACTIVE               速率不對或 BUS-OFF → FAIL
                                                                  ERROR-WARNING/PASSIVE、
                                                                  未回報 bitrate → WARN
                  驅動完全不提供 CAN 細節（emuc2socketcan 即是如此）   → INFO，不影響判定，
                                                                  速率與模式改由 D4 的 -s9 -f0 確認
  D4 emucd_64     2 個 emucd_64 在跑；USB 埠 2 的 tty → can1 can4、
                  埠 3 的 tty → can2 can3；參數 -f0（CAN2.0B）-s9（1 Mbps）否則 FAIL
  D5 錯誤計數     rx_errors、tx_errors、berr-counter 都是 0           否則 WARN
  D6 收包         取樣 3 秒內 rx_packets 增加量                        只記錄（INFO）

總判定：D1–D4 有 FAIL → FAIL；D3、D5 有 WARN → WARN；其餘 PASS。
結束代碼：PASS/WARN 為 0，FAIL 為 1。

用法：
  python3 can_iface_check.py
  python3 can_iface_check.py --sample-sec 5 --log-dir /path/to/logs
  python3 can_iface_check.py --no-save
"""

import argparse
import datetime as dt
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent

CAN_IFACES = ["can1", "can2", "can3", "can4"]
ARPHRD_CAN = "280"
IFF_UP = 0x1
EXPECTED_BITRATE = 1000000
EXPECTED_FD_ARG = "-f0"      # CAN2.0B
EXPECTED_BAUD_ARG = "-s9"    # 1 Mbps

# 與 innodisk_can_rename_start.sh 的預設值一致（同 can_adapter_check.py）。
BY_PATH_DIR = "/dev/serial/by-path"
BY_PATH_MAP = [
    ("platform-3610000.usb-usb-0:2:1.0", ["can1", "can4"]),
    ("platform-3610000.usb-usb-0:3:1.0", ["can2", "can3"]),
]

Result = Tuple[str, str, str]  # (status, summary, detail)


def read_text(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def read_int(path: str) -> Optional[int]:
    t = read_text(path)
    try:
        return int(t, 0) if t is not None else None
    except ValueError:
        return None


def ip_details(iface: str) -> Tuple[Optional[dict], str]:
    """回傳 (`ip -d -j link show <iface>` 的 JSON 物件, 錯誤訊息)。"""
    if not shutil.which("ip"):
        return None, "ip command not found"
    try:
        r = subprocess.run(["ip", "-d", "-j", "link", "show", iface],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        return None, f"ip failed: {e}"
    if r.returncode != 0:
        return None, (r.stderr or r.stdout).strip() or f"ip rc={r.returncode}"
    try:
        data = json.loads(r.stdout)
        return (data[0] if data else None), ""
    except (ValueError, IndexError) as e:
        return None, f"cannot parse ip json: {e}"


# ----------------------------------------------------------------- checks ---

def check_exist() -> Result:
    lines, problems = [], []
    for i in CAN_IFACES:
        t = read_text(f"/sys/class/net/{i}/type")
        lines.append(f"{i}: type={t if t is not None else '(absent)'}")
        if t is None:
            problems.append(f"{i} absent")
        elif t != ARPHRD_CAN:
            problems.append(f"{i} type={t} (not CAN)")
    if problems:
        return "FAIL", "; ".join(problems), "\n".join(lines)
    return "PASS", "can1-can4 present (CAN type)", "\n".join(lines)


def check_up() -> Result:
    lines, down = [], []
    for i in CAN_IFACES:
        flags = read_int(f"/sys/class/net/{i}/flags")
        oper = read_text(f"/sys/class/net/{i}/operstate")
        up = flags is not None and bool(flags & IFF_UP)
        lines.append(f"{i}: flags={hex(flags) if flags is not None else '(absent)'} "
                     f"up={'yes' if up else 'no'} operstate={oper}")
        if not up:
            down.append(i)
    if down:
        return "FAIL", f"not UP: {', '.join(down)}", "\n".join(lines)
    return "PASS", "can1-can4 all UP", "\n".join(lines)


def check_bitrate_state(ip_info: Dict[str, Tuple[Optional[dict], str]]) -> Result:
    # emuc2socketcan 建立的介面在 `ip -d link` 裡沒有任何 CAN linkinfo（沒有 bitrate、state）。
    # 四個介面都如此時，這一項查不到東西，改判 INFO；速率與模式由 D4 的 emucd_64 參數確認。
    objs = [ip_info[i][0] for i in CAN_IFACES]
    if all(o is not None for o in objs) and not any((o.get("linkinfo") or {}).get("info_data")
                                                     for o in objs):
        detail = "\n".join(f"{i}: kind={(o.get('linkinfo') or {}).get('info_kind')} (no CAN details)"
                           for i, o in zip(CAN_IFACES, objs))
        return "INFO", "driver does not report bitrate/state; rate and mode checked by D4", detail
    lines, fails, warns = [], [], []
    for i in CAN_IFACES:
        obj, err = ip_info[i]
        if obj is None:
            lines.append(f"{i}: {err}")
            warns.append(f"{i} no ip details")
            continue
        li = obj.get("linkinfo", {})
        data = li.get("info_data", {}) or {}
        bitrate = (data.get("bittiming") or {}).get("bitrate")
        state = data.get("state")
        lines.append(f"{i}: kind={li.get('info_kind')} bitrate={bitrate} state={state} "
                     f"ctrlmode={data.get('ctrlmode')}")
        if bitrate is None:
            warns.append(f"{i} bitrate not reported")
        elif int(bitrate) != EXPECTED_BITRATE:
            fails.append(f"{i} bitrate={bitrate}")
        if state is None:
            warns.append(f"{i} state not reported")
        elif state == "BUS-OFF":
            fails.append(f"{i} BUS-OFF")
        elif state != "ERROR-ACTIVE":
            warns.append(f"{i} {state}")
    detail = "\n".join(lines)
    if fails:
        return "FAIL", "; ".join(fails + warns), detail
    if warns:
        return "WARN", "; ".join(warns), detail
    return "PASS", f"can1-can4 {EXPECTED_BITRATE} bps, ERROR-ACTIVE", detail


def check_emucd() -> Result:
    # 期望：by-path 解析出的 tty → 介面組
    expected = {}
    lines = []
    for name, ifs in BY_PATH_MAP:
        link = os.path.join(BY_PATH_DIR, name)
        tty = os.path.basename(os.path.realpath(link)) if os.path.exists(link) else None
        lines.append(f"by-path {name} -> {tty or '(missing)'} ; expect {' '.join(ifs)}")
        if tty:
            expected[tty] = ifs
    procs = []
    for comm in glob.glob("/proc/[0-9]*/comm"):
        if read_text(comm) != "emucd_64":
            continue
        pid = comm.split("/")[2]
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
        except OSError:
            argv = []
        procs.append((pid, argv))
    problems = []
    if len(expected) != len(BY_PATH_MAP):
        problems.append("by-path link missing")
    if len(procs) != len(BY_PATH_MAP):
        problems.append(f"expected {len(BY_PATH_MAP)} emucd_64, found {len(procs)}")
    seen = set()
    for pid, argv in sorted(procs, key=lambda p: int(p[0])):
        lines.append(f"pid {pid}: {' '.join(argv) or '(cmdline unreadable)'}")
        opts = [a for a in argv[1:] if a.startswith("-")]
        pos = [a for a in argv[1:] if not a.startswith("-")]
        if not pos:
            problems.append(f"pid {pid}: cannot read arguments")
            continue
        tty = os.path.basename(pos[0])
        ifs = pos[1:3]
        seen.add(tty)
        want = expected.get(tty)
        if want is None:
            problems.append(f"pid {pid}: {tty} is not one of the by-path adapters")
        elif ifs != want:
            problems.append(f"pid {pid}: {tty} -> {' '.join(ifs)}, expected {' '.join(want)}")
        if EXPECTED_FD_ARG not in opts:
            problems.append(f"pid {pid}: no {EXPECTED_FD_ARG} (CAN2.0B)")
        if EXPECTED_BAUD_ARG not in opts:
            problems.append(f"pid {pid}: no {EXPECTED_BAUD_ARG} (1 Mbps)")
    for tty in expected:
        if procs and tty not in seen:
            problems.append(f"no emucd_64 for {tty}")
    detail = "\n".join(lines)
    if problems:
        return "FAIL", "; ".join(problems), detail
    summary = (", ".join(f"{t}->{' '.join(v)}" for t, v in expected.items())
               + f" ({EXPECTED_FD_ARG} {EXPECTED_BAUD_ARG})")
    return "PASS", summary, detail


def check_errors(ip_info: Dict[str, Tuple[Optional[dict], str]]) -> Result:
    lines, nonzero = [], []
    for i in CAN_IFACES:
        rx_e = read_int(f"/sys/class/net/{i}/statistics/rx_errors")
        tx_e = read_int(f"/sys/class/net/{i}/statistics/tx_errors")
        obj, _ = ip_info[i]
        berr = ((obj or {}).get("linkinfo", {}).get("info_data", {}) or {}).get("berr_counter") or {}
        b_tx, b_rx = berr.get("tx"), berr.get("rx")
        lines.append(f"{i}: rx_errors={rx_e} tx_errors={tx_e} berr tx={b_tx} rx={b_rx}")
        if any(v for v in (rx_e, tx_e, b_tx, b_rx) if isinstance(v, int)):
            nonzero.append(i)
    detail = "\n".join(lines)
    if nonzero:
        return "WARN", f"non-zero error counters on {', '.join(nonzero)}", detail
    return "PASS", "all error counters 0", detail


def check_rx(sample_sec: float) -> Result:
    before = {i: read_int(f"/sys/class/net/{i}/statistics/rx_packets") for i in CAN_IFACES}
    time.sleep(sample_sec)
    after = {i: read_int(f"/sys/class/net/{i}/statistics/rx_packets") for i in CAN_IFACES}
    parts = []
    for i in CAN_IFACES:
        b, a = before[i], after[i]
        parts.append(f"{i}=+{a - b}" if a is not None and b is not None else f"{i}=n/a")
    return "INFO", f"rx_packets in {sample_sec:g}s: " + " ".join(parts), ""


# ------------------------------------------------------------------- main ---

def main() -> int:
    ap = argparse.ArgumentParser(description="MB-03 motor CAN interface check (read-only)")
    ap.add_argument("--log-dir", default=str(SCRIPT_DIR / "test_logs"),
                    help="directory for .log and .json (default: ./test_logs next to this script)")
    ap.add_argument("--no-save", action="store_true", help="print only, do not write log/json")
    ap.add_argument("--sample-sec", type=float, default=3.0, help="rx_packets sampling time (default 3)")
    args = ap.parse_args()

    ip_info = {i: ip_details(i) for i in CAN_IFACES}
    items = [
        ("D1_exist", check_exist()),
        ("D2_up", check_up()),
        ("D3_bitrate_state", check_bitrate_state(ip_info)),
        ("D4_emucd", check_emucd()),
        ("D5_errors", check_errors(ip_info)),
        ("D6_rx", check_rx(args.sample_sec)),
    ]

    st = {k: r[0] for k, r in items}
    if any(st[k] == "FAIL" for k in ("D1_exist", "D2_up", "D3_bitrate_state", "D4_emucd")):
        overall = "FAIL"
    elif st["D3_bitrate_state"] == "WARN" or st["D5_errors"] == "WARN":
        overall = "WARN"
    else:
        overall = "PASS"

    now = dt.datetime.now()
    lines = [f"MB-03 CAN interface check  host={socket.gethostname()}  {now.isoformat(timespec='seconds')}"]
    for key, (s, summ, det) in items:
        lines.append(f"[{s:4}] {key}: {summ}")
        for d in det.splitlines():
            lines.append(f"        {d}")
    lines.append(f"OVERALL: {overall}")
    text = "\n".join(lines)
    print(text)

    if not args.no_save:
        log_dir = Path(args.log_dir)
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            stem = log_dir / f"can_iface_check_{now.strftime('%Y%m%d_%H%M%S')}"
            stem.with_suffix(".log").write_text(text + "\n", encoding="utf-8")
            report = {
                "item": "MB-03",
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
