#!/usr/bin/env python3
"""Livox Mid-360 系統整合驗證（只接收，不送任何封包給 LiDAR，不碰 GPIO）。

驗證的是「我們的系統能不能在 LiDAR 正常運作時，完整、可信地收到點雲與內建 IMU 資料」：
  - 狀態：全程 SAMPLING、HMS 故障碼全為 0
  - 點雲：CRC 正確、長度正確、同一幀內 udp_cnt 連續、依時間戳判斷沒有遺失封包、點速率達標
  - 合理：有回波的點比例、距離超出 0.1–70 m 的比例
  - IMU：速率達標、CRC 正確、靜止時加速度大小約 1 g
  - 證據：最後 1 秒點雲的俯視圖 PNG（±10 m）

前置條件（指令見同資料夾的 lidar_flow.md）：
  1. 供電由 lidar-power.service 負責（第 2 節）；不要用 lidar_pwr.py 手動通電
  2. 找出 <LiDAR IP> 和 <目的地 IP>（第 3.2 節）；每顆 LiDAR 不同，不可沿用別台的值
  3. <目的地 IP> 不在 LiDAR 接的埠上時加臨時 IP（第 3.3 節）

在感知板上執行（一般帳號，不需要 sudo）。--host-ip、--lidar-ip 必填，沒有預設值：

    python3 lidar_livox.py --host-ip <目的地 IP> --lidar-ip <LiDAR IP>     # 接收 30 秒，LiDAR 靜止
    python3 lidar_livox.py --host-ip <目的地 IP> --lidar-ip <LiDAR IP> --seconds 60
    python3 lidar_livox.py --host-ip <目的地 IP> --lidar-ip <LiDAR IP> --moving   # LiDAR 在動，跳過 IMU 靜止檢查

只使用 Python 標準函式庫。結束代碼：0 = PASS，1 = FAIL，2 = ERROR

依據：Livox Wiki「Livox LiDAR Communication Protocol–Mid360」v1.4.12（2026-09-21）
  點雲／IMU 標頭 36 bytes；data_type 0 = IMU（6×float，gyro rad/s、acc g），
  1 = 直角座標 32 位元（x/y/z int32 mm、反射率、tag，每包 96 點）；
  crc32 涵蓋 timestamp 與資料段，參數同標準 CRC-32（zlib）。
  Livox Mid-360 User Manual v1.2：200,000 點/秒、量測範圍 0.1–70 m。
  HMS 故障碼：Livox Wiki「Mid-360 HMS code」。
"""
import argparse
import collections
import datetime
import hashlib
import json
import math
import os
import platform
import select
import socket
import struct
import sys
import time
import uuid
import zlib
from pathlib import Path

SCRIPT_VERSION = "lidar-livox-1.4"

PORT_STATUS, PORT_POINTS, PORT_IMU = 56201, 56301, 56401

HEADER = struct.Struct("<BHHHHBBB12sIQ")       # 36 bytes
assert HEADER.size == 36
POINT = struct.Struct("<iiiBB")                # data_type 1：14 bytes
IMU = struct.Struct("<6f")                     # data_type 0：24 bytes
DATA_TYPE_IMU, DATA_TYPE_CART32 = 0, 1
SAMPLE_SIZE = {DATA_TYPE_IMU: IMU.size, DATA_TYPE_CART32: POINT.size}

RANGE_MIN_MM, RANGE_MAX_MM = 100, 70_000       # 手冊 0.1–70 m
STATES = {1: "SAMPLING", 2: "IDLE", 4: "ERROR", 5: "SELFCHECK",
          6: "MOTOR_STARTUP", 8: "UPGRADE", 9: "READY"}
HMS_DESC = {range(0x0210, 0x021A): "掃描模組異常（Livox HMS：0x0210–0x0219）",
            range(0x0116, 0x0117): "外部電壓異常（Livox HMS：0x0116）"}

DEFAULT_CFG = {                                # 草案值，可用參數調整
    "min_point_rate": 190_000.0,
    "min_valid_ratio": 0.5,
    "max_out_of_range_ratio": 0.01,
    "min_imu_hz": 190.0,
    "acc_norm_tol_g": 0.05,
    "static": True,
}
MIN_PACKETS = 10
STATUS_WAIT_S = 10.0
RCVBUF_BYTES = 8 * 1024 * 1024
TOPVIEW_PX, TOPVIEW_RANGE_M = 800, 10.0
TOPVIEW_Z_SLICE_MM = (-300, 1500)


# ---------------------------------------------------------------- 解析（純函式）
def parse_data_packet(data):
    """解析點雲／IMU 封包。回傳 dict；欄位 ok=False 時 error 說明原因。"""
    if len(data) < HEADER.size:
        return {"ok": False, "error": "short"}
    (version, length, time_interval, dot_num, udp_cnt, frame_cnt,
     data_type, time_type, _rsv, crc, ts) = HEADER.unpack_from(data)
    # 實機（韌體 13.18.02.40）：點雲封包的 crc32 欄位一律為 0（未提供），IMU 封包有提供且正確。
    # crc32 為 0 時視為「未提供」，不算錯誤，另以 crc_provided 記錄。
    pkt = {"version": version, "length": length, "time_interval_us": time_interval / 10,
           "dot_num": dot_num, "udp_cnt": udp_cnt, "frame_cnt": frame_cnt,
           "data_type": data_type, "time_type": time_type, "timestamp_ns": ts,
           "crc_provided": crc != 0,
           "crc_ok": crc == 0 or (zlib.crc32(data[28:]) & 0xFFFFFFFF) == crc,
           "length_ok": length == len(data), "payload": data[HEADER.size:]}
    size = SAMPLE_SIZE.get(data_type)
    pkt["size_ok"] = size is not None and len(pkt["payload"]) == dot_num * size
    pkt["ok"] = pkt["crc_ok"] and pkt["length_ok"] and pkt["size_ok"]
    if not pkt["ok"]:
        pkt["error"] = ("crc" if not pkt["crc_ok"] else "length" if not pkt["length_ok"] else "size")
    return pkt


def point_stats(payload):
    """回傳 (點數, 有回波點數, 有回波且超出範圍點數)。座標全為 0 視為無回波（推論）。"""
    total = valid = out = 0
    lo2, hi2 = RANGE_MIN_MM ** 2, RANGE_MAX_MM ** 2
    for x, y, z, _r, _t in POINT.iter_unpack(payload):
        total += 1
        if x or y or z:
            valid += 1
            d2 = x * x + y * y + z * z
            if d2 < lo2 or d2 > hi2:
                out += 1
    return total, valid, out


def parse_imu(payload):
    gx, gy, gz, ax, ay, az = IMU.unpack_from(payload)
    return {"gyro_rad_s": (gx, gy, gz), "acc_g": (ax, ay, az)}


def parse_status(data):
    """解析 0x0102 狀態推送；不是狀態封包回傳 None。"""
    if len(data) < 28 or data[0] != 0xAA or struct.unpack_from("<H", data, 8)[0] != 0x0102:
        return None
    n = struct.unpack_from("<H", data, 24)[0]
    i, kv = 28, {}
    for _ in range(n):
        if i + 4 > len(data):
            break
        k, l = struct.unpack_from("<HH", data, i)
        kv[k] = data[i + 4:i + 4 + l]
        i += 4 + l
    st = kv.get(0x8006, b"\xff")[0]
    return {
        "state": STATES.get(st, hex(st)),
        "temp_c": struct.unpack("<i", kv[0x8007])[0] / 100 if 0x8007 in kv else None,
        "powerup_cnt": struct.unpack("<I", kv[0x8008])[0] if 0x8008 in kv else None,
        "uptime_s": struct.unpack("<Q", kv[0x8009])[0] / 1e9 if 0x8009 in kv else None,
        "hms": [c for c in struct.unpack("<8I", kv[0x8011])] if 0x8011 in kv else [],
    }


def hms_text(code):
    aid, level = code >> 16, code & 0xFF
    desc = next((d for r, d in HMS_DESC.items() if aid in r), "未收錄於本程式的說明表")
    lv = {1: "info", 2: "warning", 3: "error", 4: "fatal"}.get(level, f"level {level}")
    return f"0x{code:08x}（{lv}）{desc}"


# ---------------------------------------------------------------- 統計（純函式）
def sequence_stats(packets):
    """packets：[{udp_cnt, timestamp_ns}, ...]（同一種資料、依接收順序）。"""
    # 實機觀察：udp_cnt 連續遞增（16 位元，會繞回），不像文件所述每幀歸 0；
    # 兩種行為都接受：相差 1（含 65535 → 0），或歸 0。
    cnt_gaps = cnt_lost = 0
    for prev, cur in zip(packets, packets[1:]):
        step = (cur["udp_cnt"] - prev["udp_cnt"]) & 0xFFFF
        if step == 1 or cur["udp_cnt"] == 0:
            continue
        cnt_gaps += 1
        cnt_lost += step - 1
    ts = [p["timestamp_ns"] for p in packets]
    dts = [b - a for a, b in zip(ts, ts[1:])]
    backwards = sum(1 for d in dts if d <= 0)
    pos = sorted(d for d in dts if d > 0)
    median = pos[len(pos) // 2] if pos else 0
    ts_lost = 0
    if median:
        for d in dts:
            if d > 1.5 * median:
                ts_lost += max(1, round(d / median) - 1)
    span_s = (ts[-1] - ts[0] + median) / 1e9 if len(ts) >= 2 else 0.0
    return {"udp_cnt_gaps": cnt_gaps, "udp_cnt_lost": cnt_lost, "timestamp_lost": ts_lost,
            "timestamp_backwards": backwards, "median_interval_us": round(median / 1000, 3),
            "max_interval_us": round(max(dts) / 1000, 3) if dts else None,
            "lidar_span_s": round(span_s, 4)}


def analyze(points, imu, statuses, bad_packets, static=True):
    """points/imu：解析後的封包摘要；statuses：狀態推送；bad_packets：{埠: {錯誤: 次數}}。"""
    pc = {"packets": len(points), **(sequence_stats(points) if points else {})}
    total = sum(p["points"] for p in points)
    valid = sum(p["valid"] for p in points)
    out = sum(p["out_of_range"] for p in points)
    span = pc.get("lidar_span_s") or 0
    pc.update(points=total, valid_points=valid, out_of_range_points=out,
              point_rate=round(total / span, 1) if span > 0 else 0.0,
              valid_ratio=round(valid / total, 4) if total else 0.0,
              out_of_range_ratio=round(out / valid, 5) if valid else 0.0,
              unexpected_data_type=sum(1 for p in points if p["data_type"] != DATA_TYPE_CART32),
              crc_not_provided=sum(1 for p in points if not p.get("crc_provided", True)),
              bad_packets=bad_packets.get(PORT_POINTS, {}))
    im = {"packets": len(imu), **(sequence_stats(imu) if imu else {})}
    span = im.get("lidar_span_s") or 0
    norms = [math.sqrt(sum(a * a for a in p["acc_g"])) for p in imu]
    gyro = [[abs(p["gyro_rad_s"][k]) for p in imu] for k in range(3)]
    im.update(rate_hz=round(len(imu) / span, 2) if span > 0 else 0.0,
              acc_norm_mean_g=round(sum(norms) / len(norms), 4) if norms else None,
              gyro_abs_mean_rad_s=[round(sum(g) / len(g), 5) for g in gyro] if imu else None,
              crc_not_provided=sum(1 for p in imu if not p.get("crc_provided", True)),
              bad_packets=bad_packets.get(PORT_IMU, {}))
    states = collections.Counter(s["state"] for s in statuses)
    codes = sorted({c for s in statuses for c in s["hms"] if c})
    st = {"pushes": len(statuses), "states": dict(states), "hms_codes": [hms_text(c) for c in codes],
          "powerup_cnt": statuses[-1]["powerup_cnt"] if statuses else None,
          "uptime_s_last": round(statuses[-1]["uptime_s"], 1) if statuses and statuses[-1]["uptime_s"] else None,
          "temp_c_range": [min(s["temp_c"] for s in statuses), max(s["temp_c"] for s in statuses)]
          if statuses and all(s["temp_c"] is not None for s in statuses) else None}
    return {"status": st, "pointcloud": pc, "imu": im, "static": static}


def evaluate(m, cfg=None):
    c = dict(DEFAULT_CFG, **(cfg or {}))
    st, pc, im = m["status"], m["pointcloud"], m["imu"]
    checks = {
        "status: pushes >= 1": st["pushes"] >= 1,
        "status: all SAMPLING": st["pushes"] >= 1 and set(st["states"]) == {"SAMPLING"},
        "status: no HMS codes": not st["hms_codes"],
        f"pointcloud: packets >= {MIN_PACKETS}": pc["packets"] >= MIN_PACKETS,
        "pointcloud: crc/length/size errors == 0": not pc["bad_packets"],
        "pointcloud: data_type == 1 only": pc["unexpected_data_type"] == 0,
        "pointcloud: udp_cnt lost == 0": pc.get("udp_cnt_lost", 0) == 0 and pc.get("udp_cnt_gaps", 0) == 0,
        "pointcloud: timestamp lost == 0": pc.get("timestamp_lost", 0) == 0 and pc.get("timestamp_backwards", 0) == 0,
        f"pointcloud: point_rate >= {c['min_point_rate']:g}": pc["point_rate"] >= c["min_point_rate"],
        f"pointcloud: valid_ratio >= {c['min_valid_ratio']:g}": pc["valid_ratio"] >= c["min_valid_ratio"],
        f"pointcloud: out_of_range_ratio <= {c['max_out_of_range_ratio']:g}":
            pc["valid_points"] > 0 and pc["out_of_range_ratio"] <= c["max_out_of_range_ratio"],
        f"imu: packets >= {MIN_PACKETS}": im["packets"] >= MIN_PACKETS,
        "imu: crc/length/size errors == 0": not im["bad_packets"],
        f"imu: rate_hz >= {c['min_imu_hz']:g}": im["rate_hz"] >= c["min_imu_hz"],
        "imu: timestamp lost == 0": im.get("timestamp_lost", 0) == 0 and im.get("timestamp_backwards", 0) == 0,
    }
    if c["static"]:
        checks[f"imu static: |acc_norm_mean - 1 g| <= {c['acc_norm_tol_g']:g}"] = (
            im["acc_norm_mean_g"] is not None and abs(im["acc_norm_mean_g"] - 1.0) <= c["acc_norm_tol_g"])
    return ("PASS" if all(checks.values()) else "FAIL"), checks


# ---------------------------------------------------------------- 俯視圖
def png_bytes(rgb, width, height):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    stride = width * 3
    raw = b"".join(b"\x00" + bytes(rgb[y * stride:(y + 1) * stride]) for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def height_color(z_mm):
    """高度著色：-1 m 藍 → 0 綠 → +2 m 紅。"""
    t = max(0.0, min(1.0, (z_mm + 1000) / 3000))
    if t < 1 / 3:
        return 0, int(255 * t * 3), 255
    if t < 2 / 3:
        return int(255 * (t - 1 / 3) * 3), 255, int(255 * (1 - (t - 1 / 3) * 3))
    return 255, int(255 * (1 - (t - 2 / 3) * 3)), 0


def topview(payloads, px=TOPVIEW_PX, range_m=TOPVIEW_RANGE_M, z_slice_mm=TOPVIEW_Z_SLICE_MM):
    """以 LiDAR 為中心的俯視圖（x 朝上、y 朝左），回傳 PNG bytes。
    只畫高度在 z_slice_mm 範圍內的點（預設 −0.3 m 到 +1.5 m），避免天花板蓋掉牆面與家具。"""
    img = bytearray(px * px * 3)
    scale = px / (2 * range_m * 1000)
    c = px // 2
    zlo, zhi = z_slice_mm if z_slice_mm else (-10**9, 10**9)
    for payload in payloads:
        for x, y, z, _r, _t in POINT.iter_unpack(payload):
            if not (x or y or z) or not zlo <= z <= zhi:
                continue
            row, col = c - int(x * scale), c - int(y * scale)
            if 0 <= row < px and 0 <= col < px:
                i = (row * px + col) * 3
                img[i:i + 3] = bytes(height_color(z))
    for d in range(-6, 7):                                   # 中心十字＝LiDAR
        for r, cc in ((c + d, c), (c, c + d)):
            i = (r * px + cc) * 3
            img[i:i + 3] = b"\xff\xff\xff"
    return png_bytes(img, px, px)


# ---------------------------------------------------------------- 接收
def udp_drops(ports):
    """讀 /proc/net/udp，回傳 {埠: 核心丟包數}（找不到則省略）。"""
    out = {}
    try:
        lines = Path("/proc/net/udp").read_text().splitlines()[1:]
    except OSError:
        return out
    for line in lines:
        f = line.split()
        port = int(f[1].split(":")[1], 16)
        if port in ports:
            out[port] = int(f[-1])
    return out


def open_socket(host, port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF_BYTES)
    s.bind((host, port))
    s.setblocking(False)
    return s


def drain(sock):
    """丟掉 socket 裡已累積的舊封包，回傳丟掉的數量。
    等待狀態訊息的期間，點雲會塞滿接收緩衝區並被核心丟棄；不先清掉，開頭會出現一段假的遺失。"""
    n = 0
    while True:
        try:
            sock.recv(2048)
            n += 1
        except BlockingIOError:
            return n


def capture(socks, seconds, lidar_ip, keep_s=1.0):
    """接收 seconds 秒，只接受來自 lidar_ip 的封包。回傳 (points, imu, statuses, bad, recent_payloads, rows)。"""
    points, imu, statuses, rows = [], [], [], []
    bad = collections.defaultdict(collections.Counter)
    recent = collections.deque()
    by_fd = {s.fileno(): (port, s) for port, s in socks.items()}
    start = time.monotonic()
    deadline = start + seconds
    while time.monotonic() < deadline:
        ready, _, _ = select.select(list(by_fd), [], [], 0.2)
        for fd in ready:
            port, s = by_fd[fd]
            while True:
                try:
                    data, addr = s.recvfrom(2048)
                except BlockingIOError:
                    break
                t = time.monotonic() - start
                if addr[0] != lidar_ip:
                    continue
                if port == PORT_STATUS:
                    st = parse_status(data)
                    if st:
                        st["host_t"] = t
                        statuses.append(st)
                    continue
                pkt = parse_data_packet(data)
                if not pkt["ok"]:
                    bad[port][pkt["error"]] += 1
                    rows.append((port, t, None, None, None, None, pkt["error"], 0))
                    continue
                summary = {"udp_cnt": pkt["udp_cnt"], "timestamp_ns": pkt["timestamp_ns"],
                           "data_type": pkt["data_type"], "crc_provided": pkt["crc_provided"]}
                valid = 0
                if port == PORT_POINTS:
                    n, valid, out = point_stats(pkt["payload"])
                    summary.update(points=n, valid=valid, out_of_range=out)
                    points.append(summary)
                    recent.append((t, pkt["payload"]))
                    while recent and recent[0][0] < t - keep_s:
                        recent.popleft()
                elif port == PORT_IMU and pkt["data_type"] == DATA_TYPE_IMU:
                    summary.update(parse_imu(pkt["payload"]))
                    imu.append(summary)
                rows.append((port, t, pkt["udp_cnt"], pkt["frame_cnt"], pkt["dot_num"],
                             pkt["timestamp_ns"], "ok", valid))
    return points, imu, statuses, {p: dict(c) for p, c in bad.items()}, [p for _, p in recent], rows


# ---------------------------------------------------------------- 輸出
def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_outputs(out, result, rows, recent):
    with (out / "packets.csv").open("w", encoding="utf-8") as f:
        f.write("port,host_elapsed_s,udp_cnt,frame_cnt,dot_num,timestamp_ns,parse,valid_points\n")
        for r in rows:
            f.write(",".join("" if v is None else (f"{v:.6f}" if isinstance(v, float) else str(v)) for v in r) + "\n")
    if recent:
        (out / "topview.png").write_bytes(topview(recent))
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {p.name: {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
                for p in sorted(out.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Livox Mid-360 系統整合驗證（只接收）")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--host-ip", required=True,
                    help="必填。LiDAR 送資料的目的地 IP，要在 LiDAR 接的埠上（lidar_flow.md 第 3.2、3.3 節）")
    ap.add_argument("--lidar-ip", required=True,
                    help="必填。LiDAR 自己的 IP，只接受這個來源的封包（lidar_flow.md 第 3.2 節）")
    ap.add_argument("--moving", action="store_true", help="LiDAR 在動，跳過 IMU 靜止檢查")
    ap.add_argument("--min-point-rate", type=float, default=DEFAULT_CFG["min_point_rate"])
    ap.add_argument("--min-imu-hz", type=float, default=DEFAULT_CFG["min_imu_hz"])
    ap.add_argument("--out", default=None, help="結果資料夾（預設 ./lidar-results/<UTC時間>_<識別碼>）")
    args = ap.parse_args(argv)
    cfg = dict(DEFAULT_CFG, static=not args.moving, min_point_rate=args.min_point_rate,
               min_imu_hz=args.min_imu_hz)

    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    out = Path(args.out).expanduser() if args.out else Path.cwd() / "lidar-results" / run_id
    out.mkdir(parents=True, exist_ok=False)

    result = {
        "test": "perception_board_livox_mid360_integration",
        "script_version": SCRIPT_VERSION,
        "script_sha256": sha256_file(__file__),
        "run_id": run_id,
        "hostname": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "host_ip": args.host_ip, "lidar_ip": args.lidar_ip,
        "ports": {"status": PORT_STATUS, "pointcloud": PORT_POINTS, "imu": PORT_IMU},
        "requested_seconds": args.seconds,
        "criteria": {"min_packets": MIN_PACKETS, "range_mm": [RANGE_MIN_MM, RANGE_MAX_MM], **cfg},
        "spec_sources": [
            "Livox Wiki: Livox LiDAR Communication Protocol–Mid360, v1.4.12 (2026-09-21)",
            "Livox Mid-360 User Manual v1.2 (2024.04): 200,000 points/s, range 0.1–70 m",
            "Livox Wiki: Mid-360 HMS code",
        ],
        "limitations": [
            "只接收資料，不送指令、不控制供電；供電與 LiDAR 埠的網路設定為前置條件。",
            "座標全為 0 視為無回波點：協定未載明，為推論。",
            "有效點比例與距離分布受環境影響；門檻為草案值。",
            "韌體 13.18.02.40 的點雲封包 crc32 欄位為 0（未提供），點雲無法以 CRC 驗證；IMU 封包有 CRC。",
            "實機 udp_cnt 為連續遞增（16 位元繞回），文件寫每幀歸 0；兩者都接受，並以封包時間戳輔助判斷遺失。",
        ],
    }
    status, reason, checks, m = "ERROR", "測試未完成", {}, {}
    socks, rows, recent = {}, [], []
    try:
        if not sys.platform.startswith("linux"):
            raise RuntimeError("必須在 Linux（感知板）上執行")
        try:
            for port in (PORT_STATUS, PORT_POINTS, PORT_IMU):
                socks[port] = open_socket(args.host_ip, port)
        except OSError as e:
            raise RuntimeError(f"無法綁定 {args.host_ip}:{port}（{e}）。請確認 LiDAR 接的埠上有 {args.host_ip}"
                               "（lidar_flow.md 第 3.3、3.4 節）；或 UDP 埠已被其他程式使用（第 3.6 節）")
        result["rcvbuf_bytes"] = {p: s.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF) for p, s in socks.items()}
        ready, _, _ = select.select([socks[PORT_STATUS]], [], [], STATUS_WAIT_S)
        if not ready:
            raise RuntimeError(f"{STATUS_WAIT_S:g} 秒內收不到 LiDAR 狀態訊息。請確認供電（lidar_flow.md 第 2 節）"
                               f"，以及 {args.host_ip} 是不是這顆 LiDAR 的目的地 IP、在不在它接的埠上（第 3.2–3.4 節）")
        result["drained_before_start"] = {p: drain(socks[p]) for p in (PORT_POINTS, PORT_IMU)}
        drops0 = udp_drops(set(socks))
        print(f"接收 {args.seconds:g} 秒（狀態 {PORT_STATUS}、點雲 {PORT_POINTS}、IMU {PORT_IMU}，只接收）...",
              flush=True)
        points, imu, statuses, bad, recent, rows = capture(socks, args.seconds, lidar_ip=args.lidar_ip)
        drops1 = udp_drops(set(socks))
        m = analyze(points, imu, statuses, bad, static=cfg["static"])
        m["host_kernel_udp_drops"] = {p: drops1.get(p, 0) - drops0.get(p, 0) for p in socks}
        status, checks = evaluate(m, cfg)
        reason = ("LiDAR 正常運作，點雲與 IMU 完整、速率達標、數值合理。" if status == "PASS"
                  else "有檢查項未達標準，見 checks。")
        if any(m["host_kernel_udp_drops"].values()):
            reason += "（感知板核心有 UDP 丟包，見 host_kernel_udp_drops）"
    except KeyboardInterrupt:
        reason = "操作人員中止"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"
    finally:
        for s in socks.values():
            s.close()

    result.update(status=status, reason=reason, checks=checks, measurements=m, ended_utc=utc_now())
    write_outputs(out, result, rows, recent)

    print(f"\n判定：{status}")
    print(f"原因：{reason}")
    if m:
        st, pc, im = m["status"], m["pointcloud"], m["imu"]
        print(f"狀態：{st['states']}，故障碼 {st['hms_codes'] or '無'}，開機次數 {st['powerup_cnt']}，溫度 {st['temp_c_range']} °C")
        print(f"點雲：{pc['packets']} 包、{pc['point_rate']} 點/秒、有回波 {pc['valid_ratio']:.1%}、"
              f"超出範圍 {pc['out_of_range_ratio']:.3%}、遺失 udp_cnt {pc.get('udp_cnt_lost')}／時間戳 {pc.get('timestamp_lost')}")
        print(f"IMU：{im['packets']} 包、{im['rate_hz']} Hz、加速度大小 {im['acc_norm_mean_g']} g")
        print(f"感知板核心 UDP 丟包：{m['host_kernel_udp_drops']}")
    for name, ok in checks.items():
        print(f"  [{'OK' if ok else 'NG'}] {name}")
    print(f"結果資料夾：{out}")
    return {"PASS": 0, "FAIL": 1}.get(status, 2)


if __name__ == "__main__":
    sys.exit(main())
