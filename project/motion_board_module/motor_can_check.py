#!/usr/bin/env python3
"""MB-04 四腿馬達通訊檢查（運動板）。

只送一種命令：CAN_CMD_GET_CONFIG（讀內部參數，不致能、不產生扭力）。
  送出  CAN ID = (24 << 5) | 關節ID          → 0x302、0x303、0x304，DLC 0
  回覆  CAN ID = (24 << 5) | (關節ID + 0x10) → 0x312、0x313、0x314，DLC 8
        Byte0–1 內部參數、Byte2 關節 ID、Byte3 CAN 逾時（ms）、
        Byte4–5 電流環頻寬（Hz）、Byte6–7 電流上限（0–65535 對應 0–40 A）
        多位元組欄位是 big-endian（2026-12-10 實機：Byte6–7 = B3 32 → 28.00 A）
四個介面 can1–can4 各查關節 ID 2、3、4，共 12 顆。

前置條件：MB-03 PASS（can1–can4 已啟用）；機器狗架高、急停可及；
Rust 馬達控制程式沒有在執行。
只用 Python 標準函式庫（socket.AF_CAN），不需要 can-utils、不需要 sudo。

檢查項目：
  E1 送出前監聽   can1–can4 只收不送 1 秒；有任何資料 → FAIL，且不送任何訊框
  （確認）        列出 12 個訊框，輸入 y 才送；否則 SKIP（--yes 跳過確認）
  E2 回覆         12 顆都在同一介面收到 0x31x、DLC 8 → PASS
                  沒回覆、DLC 不對、回覆出現在別的介面 → FAIL
  E3 設定內容     Byte2 ≠ 查詢的 ID → FAIL；其餘欄位只記錄
                  同一關節 ID 在四條腿的設定不一致 → WARN
                  （不同關節 ID 之間本來就可能不同，例如 ID4 的內部參數）

總判定：有 FAIL → FAIL；E3 為 WARN → WARN；未確認送出 → SKIP；其餘 PASS。
結束代碼：PASS/WARN 為 0，FAIL 為 1，SKIP 為 2。

用法：
  python3 motor_can_check.py
  python3 motor_can_check.py --yes --timeout-ms 100 --listen-sec 1
  python3 motor_can_check.py --no-save
"""

import argparse
import datetime as dt
import json
import select
import socket
import struct
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent

CAN_IFACES = ["can1", "can2", "can3", "can4"]
JOINT_IDS = [2, 3, 4]
CMD_GET_CONFIG = 24
REPLY_OFFSET = 0x10
REPLY_DLC = 8
CURRENT_FULL_SCALE_A = 40.0

CAN_FRAME_FMT = "=IB3x8s"            # struct can_frame
CAN_FRAME_SIZE = struct.calcsize(CAN_FRAME_FMT)
CAN_EFF_FLAG = 0x80000000
CAN_RTR_FLAG = 0x40000000
CAN_ERR_FLAG = 0x20000000
CAN_SFF_MASK = 0x000007FF

Result = Tuple[str, str, str]  # (status, summary, detail)
Frame = Tuple[str, float, int, int, bytes]  # (iface, t, can_id, dlc, data)


def req_id(joint: int) -> int:
    return (CMD_GET_CONFIG << 5) | joint


def rep_id(joint: int) -> int:
    return (CMD_GET_CONFIG << 5) | (joint + REPLY_OFFSET)


def fmt_frame(f: Frame) -> str:
    iface, _t, cid, dlc, data = f
    return f"{iface} {cid:03X} [{dlc}] {data[:dlc].hex(' ').upper()}"


# ------------------------------------------------------------------ CAN io ---

def open_sockets() -> Tuple[Dict[str, socket.socket], List[str]]:
    socks, errors = {}, []
    for i in CAN_IFACES:
        try:
            s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
            s.bind((i,))
            s.setblocking(False)
            socks[i] = s
        except OSError as e:
            errors.append(f"{i}: {e}")
    return socks, errors


def recv_until(socks: Dict[str, socket.socket], deadline: float) -> List[Frame]:
    """收四個介面的訊框直到 deadline；只收，不送。"""
    by_fd = {s.fileno(): i for i, s in socks.items()}
    out: List[Frame] = []
    while True:
        remain = deadline - time.monotonic()
        if remain <= 0:
            return out
        ready, _, _ = select.select(list(socks.values()), [], [], remain)
        for s in ready:
            try:
                raw = s.recv(CAN_FRAME_SIZE)
            except BlockingIOError:
                continue
            if len(raw) < CAN_FRAME_SIZE:
                continue
            cid, dlc, data = struct.unpack(CAN_FRAME_FMT, raw)
            out.append((by_fd[s.fileno()], time.monotonic(), cid, dlc, data))


def is_std_data(cid: int) -> bool:
    return not (cid & (CAN_EFF_FLAG | CAN_RTR_FLAG | CAN_ERR_FLAG))


# ----------------------------------------------------------------- checks ---

def check_listen(socks: Dict[str, socket.socket], sec: float) -> Result:
    frames = recv_until(socks, time.monotonic() + sec)
    if frames:
        shown = "\n".join(fmt_frame(f) for f in frames[:20])
        more = f"\n... ({len(frames)} frames total)" if len(frames) > 20 else ""
        return ("FAIL", f"{len(frames)} frame(s) seen in {sec:g}s before sending: another program "
                "is using the bus; nothing was sent", shown + more)
    return "PASS", f"bus quiet for {sec:g}s on {', '.join(CAN_IFACES)}", ""


def run_queries(socks: Dict[str, socket.socket], timeout_s: float
                ) -> Tuple[Dict[Tuple[str, int], Optional[Frame]], List[str], List[Frame]]:
    """逐一送 GET_CONFIG；回傳 (每顆的回覆, 錯誤, 所有非預期訊框)。"""
    replies: Dict[Tuple[str, int], Optional[Frame]] = {}
    errors: List[str] = []
    stray: List[Frame] = []
    for iface in CAN_IFACES:
        for joint in JOINT_IDS:
            frame = struct.pack(CAN_FRAME_FMT, req_id(joint), 0, b"")
            try:
                socks[iface].send(frame)
            except OSError as e:
                errors.append(f"{iface} send {req_id(joint):03X} failed: {e}")
                replies[(iface, joint)] = None
                continue
            # 固定等滿整個視窗，才看得到同 ID 回覆出現在別的介面（接線交叉）
            got = recv_until(socks, time.monotonic() + timeout_s)
            hit = None
            for f in got:
                f_if, _t, cid, _dlc, _data = f
                if is_std_data(cid) and (cid & CAN_SFF_MASK) == rep_id(joint) and f_if == iface and hit is None:
                    hit = f
                else:
                    stray.append(f)
            replies[(iface, joint)] = hit
    return replies, errors, stray


def check_replies(replies, errors: List[str], stray: List[Frame]) -> Result:
    lines, problems = [], list(errors)
    for iface in CAN_IFACES:
        for joint in JOINT_IDS:
            f = replies.get((iface, joint))
            tag = f"{iface} ID{joint} {req_id(joint):03X}->{rep_id(joint):03X}"
            if f is None:
                lines.append(f"{tag}: no reply")
                problems.append(f"{iface} ID{joint} no reply")
            else:
                lines.append(f"{tag}: {fmt_frame(f)}")
                if f[3] != REPLY_DLC:
                    problems.append(f"{iface} ID{joint} DLC={f[3]}")
    expected_reply_ids = {rep_id(j) for j in JOINT_IDS}
    for f in stray:
        lines.append(f"unexpected: {fmt_frame(f)}")
        if is_std_data(f[2]) and (f[2] & CAN_SFF_MASK) in expected_reply_ids:
            problems.append(f"reply {f[2] & CAN_SFF_MASK:03X} seen on {f[0]} (wrong interface / duplicate)")
    detail = "\n".join(lines)
    ok = sum(1 for v in replies.values() if v is not None)
    total = len(CAN_IFACES) * len(JOINT_IDS)
    if problems:
        return "FAIL", f"{ok}/{total} replied; " + "; ".join(problems), detail
    return "PASS", f"{ok}/{total} motors replied on the expected interface (DLC {REPLY_DLC})", detail


def decode(data: bytes) -> Dict[str, object]:
    be = lambda a, b: (data[a] << 8) | data[b]  # noqa: E731
    return {
        "internal_hex": data[0:2].hex().upper(),
        "joint_id": data[2],
        "can_timeout_ms": data[3],
        "bw_hz": be(4, 5),
        "ilim_raw": be(6, 7),
    }


def check_config(replies) -> Result:
    lines, fails = [], []
    configs = {}
    for iface in CAN_IFACES:
        for joint in JOINT_IDS:
            f = replies.get((iface, joint))
            if f is None or f[3] < REPLY_DLC:
                continue
            d = decode(f[4])
            amps = d["ilim_raw"] * CURRENT_FULL_SCALE_A / 65535
            lines.append(f"{iface} ID{joint}: id={d['joint_id']} internal=0x{d['internal_hex']} "
                         f"timeout={d['can_timeout_ms']}ms bw={d['bw_hz']}Hz "
                         f"ilim={d['ilim_raw']}({amps:.2f}A)")
            if d["joint_id"] != joint:
                fails.append(f"{iface} ID{joint} reports joint id {d['joint_id']}")
            configs[(iface, joint)] = f[4][0:2] + f[4][3:8]
    detail = "\n".join(lines)
    if not configs:
        return "SKIP", "no replies to decode", detail
    if fails:
        return "FAIL", "; ".join(fails), detail
    # 同一關節 ID 跨四條腿比對；不同關節 ID 之間允許不同
    differ = []
    for joint in JOINT_IDS:
        groups: Dict[bytes, List[str]] = {}
        for (iface, j), v in configs.items():
            if j == joint:
                groups.setdefault(v, []).append(iface)
        if len(groups) > 1:
            differ.append(f"ID{joint}")
            detail += f"\nID{joint} config groups:\n" + "\n".join(
                f"  {v.hex(' ').upper()}: {', '.join(ifs)}" for v, ifs in groups.items())
    if differ:
        return "WARN", f"joint ids OK; config differs between legs for {', '.join(differ)}", detail
    return "PASS", f"joint ids OK; each joint ID has the same config on all legs ({len(configs)} motors)", detail


# ------------------------------------------------------------------- main ---

def confirm(assume_yes: bool) -> bool:
    print("將送出以下 12 個 GET_CONFIG 訊框（DLC 0，不致能、不產生扭力）：")
    for iface in CAN_IFACES:
        print(f"  {iface}: " + "  ".join(f"{req_id(j):03X}#" for j in JOINT_IDS))
    if assume_yes:
        print("(--yes) 不詢問，直接送出")
        return True
    try:
        ans = input("確認機器狗已架高、急停可及，輸入 y 送出：").strip().lower()
    except EOFError:
        return False
    return ans == "y"


def main() -> int:
    ap = argparse.ArgumentParser(description="MB-04 motor CAN check (GET_CONFIG only)")
    ap.add_argument("--yes", action="store_true", help="send without asking for confirmation")
    ap.add_argument("--timeout-ms", type=float, default=100.0, help="reply window per query (default 100)")
    ap.add_argument("--listen-sec", type=float, default=1.0, help="pre-send listen time (default 1)")
    ap.add_argument("--log-dir", default=str(SCRIPT_DIR / "test_logs"),
                    help="directory for .log and .json (default: ./test_logs next to this script)")
    ap.add_argument("--no-save", action="store_true", help="print only, do not write log/json")
    args = ap.parse_args()

    if not hasattr(socket, "AF_CAN"):
        print("This Python has no socket.AF_CAN (Linux only).", file=sys.stderr)
        return 1

    items: List[Tuple[str, Result]] = []
    socks, open_err = open_sockets()
    if open_err:
        items.append(("E0_open", ("FAIL", "cannot open CAN sockets: " + "; ".join(open_err), "")))
    else:
        e1 = check_listen(socks, args.listen_sec)
        items.append(("E1_listen", e1))
        if e1[0] != "PASS":
            items.append(("E2_replies", ("SKIP", "not sent (E1 failed)", "")))
            items.append(("E3_config", ("SKIP", "not sent (E1 failed)", "")))
        elif not confirm(args.yes):
            items.append(("E2_replies", ("SKIP", "not confirmed; nothing sent", "")))
            items.append(("E3_config", ("SKIP", "not confirmed; nothing sent", "")))
        else:
            replies, errors, stray = run_queries(socks, args.timeout_ms / 1000.0)
            items.append(("E2_replies", check_replies(replies, errors, stray)))
            items.append(("E3_config", check_config(replies)))
    for s in socks.values():
        s.close()

    st = [r[0] for _, r in items]
    if "FAIL" in st:
        overall = "FAIL"
    elif any(k == "E2_replies" and r[0] == "SKIP" for k, r in items):
        overall = "SKIP"
    elif "WARN" in st:
        overall = "WARN"
    else:
        overall = "PASS"

    now = dt.datetime.now()
    lines = [f"MB-04 motor CAN check  host={socket.gethostname()}  {now.isoformat(timespec='seconds')}"]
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
            stem = log_dir / f"motor_can_check_{now.strftime('%Y%m%d_%H%M%S')}"
            stem.with_suffix(".log").write_text(text + "\n", encoding="utf-8")
            report = {
                "item": "MB-04",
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

    return {"FAIL": 1, "SKIP": 2}.get(overall, 0)


if __name__ == "__main__":
    sys.exit(main())
