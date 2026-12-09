#!/usr/bin/env python3
"""運動板 YIS IMU 系統整合驗證（只接收，不送任何資料給 IMU）。

驗證的是「我們的系統能不能完整、可信地拿到 IMU 輸出的資料」，不是 IMU 本身的精度：
  1. 存取：序列埠存在、有權限、沒有其他程式在用、能以獨佔方式開啟。
  2. 完整：IMU 送出的每一幀都收到（序號連續、沒有校驗錯誤、沒有多餘位元組），
     每一幀都包含加速度／角速度／尤拉角，頻率達標。
  3. 可信：數值在協定定義的範圍內、不是卡住重複的值；靜止時物理上合理。
  4. 時序：主機端相鄰兩幀的最大間隔，給應用層參考。

在運動板上執行（帳號需在 dialout 群組，不需要 sudo）：

    python3 imu_yis.py                          # 預設 /dev/ttyTHS0、115200、讀 10 秒，機器人需靜止
    python3 imu_yis.py --seconds 310            # 長跑，跨過一次序號繞回（200 Hz 約每 300 秒一次）
    python3 imu_yis.py --moving                 # 機器人在動時使用，跳過靜止合理性檢查

只使用 Python 標準函式庫，不需要 pyserial。不會寫入序列埠、不碰 CAN、不執行馬達控制程式。

結束代碼：0 = PASS，1 = FAIL（量測有做，但未達標準），2 = ERROR（無法完成量測）

依據：
- 實機（2026-11-25/26）：運動板 /dev/ttyTHS0、115200 baud，約 200 幀/秒；
  payload 為 0x10、0x20、0x40 三個 TLV，各 12 bytes。
- Yesense 官方手冊（同家族型號）：YIS100 產品手冊 修訂 1.3（2020-09-24）第 5 章、
  YIS330 系列產品手冊第 5 章。兩份內容一致：
    幀 = 59 53 + TID(2, 最大 60000) + LEN(1) + MESSAGE + CK1 CK2；
    校驗範圍從 TID 到 MESSAGE 結尾，CK1 += b、CK2 += CK1（各 1 byte）；
    0x10 加速度 ×0.000001 m/s²；0x20 角速度 ×0.000001 deg/s；
    0x40 尤拉角 ×0.000001 度，順序 pitch、roll、yaw；
    橫滾、航向範圍 ±180°，俯仰 ±90°；除時間戳外皆為有符號數。
- YIS321 本身的手冊尚未取得：量程（°/s、g）不檢查；上述定義套用到 YIS321 為 **待確認**。
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import platform
import select
import struct
import sys
import time
import uuid
from pathlib import Path

SCRIPT_VERSION = "imu-yis-2.0"

HEADER = b"\x59\x53"
FRAME_OVERHEAD = 7         # 標頭 2 + TID 2 + LEN 1 + 校驗 2
TAG_ACC = 0x10             # 加速度，×1e-6 m/s²（YIS100/YIS330 手冊）
TAG_GYRO = 0x20            # 角速度，×1e-6 deg/s（同上）
TAG_EULER = 0x40           # 尤拉角，×1e-6 度，pitch、roll、yaw（同上）
EXPECTED_TAGS = (TAG_ACC, TAG_GYRO, TAG_EULER)
SCALE = 1e-6
TID_MAX = 60000            # 手冊：TID 最大 60000（0xEA60）
EULER_LIMITS = (90.0, 180.0, 180.0)   # |pitch|、|roll|、|yaw| 上限（手冊）
G = 9.80665

# 通過標準
MIN_COMPLETE_SAMPLES = 10
MIN_SPAN_S = 5.0
# 以下門檻為草案，可用參數調整；正式數值需由應用層決定
DEFAULT_CFG = {
    "min_rate_hz": 190.0,          # 實機觀察約 200 Hz
    "max_interval_ms": 50.0,       # 主機端相鄰兩幀最大間隔
    "max_identical_run": 20,       # 連續完全相同的幀數上限（雜訊下幾乎不可能相同）
    "static": True,                # 機器人靜止時才做下面三項
    "acc_norm_tol": 0.5,           # |加速度| 平均與 9.80665 的差，m/s²
    "gyro_mean_abs_max": 2.0,      # 各軸角速度絕對值平均上限，deg/s
    "tilt_range_max": 2.0,         # 量測期間 pitch／roll 的變化範圍上限，度
}

RAW_LIMIT_BYTES = 8 * 1024 * 1024


class YisDecoder:
    """YIS 封包串流解碼器。

    第一個有效封包之前的校驗失敗，視為「對齊中」（開始讀取時可能從封包中間切入，
    payload 裡剛好出現 59 53），另外計數，不算校驗失敗；對齊之後的校驗失敗才算。
    對齊之後在幀與幀之間出現的多餘位元組，另外計數為 skipped_after_sync。
    """

    def __init__(self):
        self.buf = bytearray()
        self.synced = False
        self.packets = 0
        self.frame_bytes = 0
        self.checksum_failures = 0
        self.sync_discards = 0
        self.skipped_bytes = 0
        self.skipped_after_sync = 0

    def _skip(self, n):
        self.skipped_bytes += n
        if self.synced:
            self.skipped_after_sync += n

    def feed(self, data):
        """餵入新收到的位元組，回傳完整且校驗正確的 [(序號 bytes, payload bytes), ...]。"""
        buf = self.buf
        buf.extend(data)
        out = []
        while len(buf) >= FRAME_OVERHEAD:
            start = buf.find(HEADER)
            if start < 0:
                keep = 1 if buf[-1:] == HEADER[:1] else 0
                self._skip(len(buf) - keep)
                del buf[:len(buf) - keep]
                break
            if start:
                self._skip(start)
                del buf[:start]
            if len(buf) < FRAME_OVERHEAD:
                break
            length = buf[4]
            total = length + FRAME_OVERHEAD
            if len(buf) < total:
                break
            ck1 = ck2 = 0
            for byte in buf[2:5 + length]:
                ck1 = (ck1 + byte) & 0xFF
                ck2 = (ck2 + ck1) & 0xFF
            if (ck1, ck2) != (buf[5 + length], buf[6 + length]):
                if self.synced:
                    self.checksum_failures += 1
                else:
                    self.sync_discards += 1
                self._skip(1)
                del buf[0]
                continue
            self.synced = True
            self.packets += 1
            self.frame_bytes += total
            out.append((bytes(buf[2:4]), bytes(buf[5:5 + length])))
            del buf[:total]
        return out


def parse_payload(payload):
    """解析 TLV payload，回傳 {tag: 值}；12 bytes 的解成 3 個數值，其他保留原始 bytes。
    格式錯誤（長度對不上）回傳 None。"""
    values = {}
    i = 0
    while i + 2 <= len(payload):
        tag, size = payload[i], payload[i + 1]
        end = i + 2 + size
        if end > len(payload):
            return None
        chunk = payload[i + 2:end]
        values[tag] = tuple(v * SCALE for v in struct.unpack("<iii", chunk)) if size == 12 else bytes(chunk)
        i = end
    if i != len(payload):
        return None
    return values


def make_row(t, tid_bytes, payload):
    """把一個封包轉成一列樣本；payload 格式錯誤回傳 None。"""
    values = parse_payload(payload)
    if values is None:
        return None

    def triple(tag):
        v = values.get(tag)
        return v if isinstance(v, tuple) else None

    return {
        "t": t,
        "tid": struct.unpack("<H", tid_bytes)[0],
        "tags": tuple(sorted(values)),
        "acc": triple(TAG_ACC),
        "gyro": triple(TAG_GYRO),
        "euler": triple(TAG_EULER),   # (pitch, roll, yaw)
    }


def tid_step(prev, cur):
    """回傳 (是否連續, 漏掉的幀數, 是否為繞回)。
    手冊只寫 TID 最大 60000，沒寫繞回後從 0 還是 1 開始，兩者都視為連續。"""
    if cur == prev + 1:
        return True, 0, False
    if prev >= TID_MAX - 1 and cur <= 1:
        return True, 0, True
    missed = (cur - prev - 1) % (TID_MAX + 1)
    return False, missed, False


def longest_identical_run(rows):
    best = run = 1 if rows else 0
    for prev, cur in zip(rows, rows[1:]):
        same = (prev["acc"], prev["gyro"], prev["euler"]) == (cur["acc"], cur["gyro"], cur["euler"])
        run = run + 1 if same else 1
        best = max(best, run)
    return best


def summarize(rows, decoder, payload_errors, duration_s, raw_bytes, baud=None):
    """由樣本列計算量測結果（純函式，方便離線測試）。"""
    complete = [r for r in rows if r["acc"] and r["gyro"] and r["euler"]]
    span = complete[-1]["t"] - complete[0]["t"] if len(complete) >= 2 else 0.0

    gaps = lost = wraps = 0
    for prev, cur in zip(rows, rows[1:]):
        ok, missed, wrapped = tid_step(prev["tid"], cur["tid"])
        gaps += not ok
        lost += missed
        wraps += wrapped

    intervals = sorted(b["t"] - a["t"] for a, b in zip(rows, rows[1:]))
    p99 = intervals[min(len(intervals) - 1, int(len(intervals) * 0.99))] if intervals else None

    euler_oor = sum(1 for r in complete
                    if any(abs(v) > lim for v, lim in zip(r["euler"], EULER_LIMITS)))
    norms = [math.sqrt(sum(v * v for v in r["acc"])) for r in complete]
    gyro_abs_mean = ([round(sum(abs(r["gyro"][k]) for r in complete) / len(complete), 4) for k in range(3)]
                     if complete else None)
    tilt_range = ([round(max(r["euler"][k] for r in complete) - min(r["euler"][k] for r in complete), 4)
                   for k in (0, 1)] if complete else None)
    layouts = sorted({r["tags"] for r in rows})
    load = (round(decoder.frame_bytes * 10 / duration_s / baud * 100, 1)
            if baud and duration_s > 0 else None)
    last = complete[-1] if complete else None
    return {
        "duration_s": round(duration_s, 3),
        "bytes_received": raw_bytes,
        "valid_packets": decoder.packets,
        "complete_samples": len(complete),
        "incomplete_samples": len(rows) - len(complete),
        "payload_layouts": [[f"0x{t:02x}" for t in tags] for tags in layouts],
        "checksum_failures": decoder.checksum_failures,
        "sync_discards_before_first_packet": decoder.sync_discards,
        "skipped_bytes": decoder.skipped_bytes,
        "skipped_bytes_after_sync": decoder.skipped_after_sync,
        "payload_errors": payload_errors,
        "span_s": round(span, 3),
        "observed_rate_hz": round((len(complete) - 1) / span, 1) if span > 0 else 0.0,
        "tid_out_of_range": sum(1 for r in rows if r["tid"] > TID_MAX),
        "sequence_gaps": gaps,
        "lost_frames": lost,
        "tid_wraps_observed": wraps,
        "host_max_interval_ms": round(intervals[-1] * 1000, 2) if intervals else None,
        "host_p99_interval_ms": round(p99 * 1000, 2) if p99 is not None else None,
        "uart_load_pct": load,
        "euler_out_of_range": euler_oor,
        "max_identical_run": longest_identical_run(complete),
        "acc_norm_mean": round(sum(norms) / len(norms), 4) if norms else None,
        "acc_norm_min_max": [round(min(norms), 4), round(max(norms), 4)] if norms else None,
        "gyro_abs_mean_dps": gyro_abs_mean,
        "pitch_roll_range_deg": tilt_range,
        "last_sample": None if last is None else {
            "acc_mps2": [round(v, 4) for v in last["acc"]],
            "gyro_dps": [round(v, 4) for v in last["gyro"]],
            "pitch_roll_yaw_deg": [round(v, 4) for v in last["euler"]],
        },
    }


def evaluate(m, cfg=None):
    """依通過標準判定；回傳 (PASS/FAIL, {檢查名稱: 是否通過})。"""
    c = dict(DEFAULT_CFG, **(cfg or {}))
    checks = {
        # 完整：IMU 送出的每一幀都收到，且內容齊全
        f"complete_samples >= {MIN_COMPLETE_SAMPLES}": m["complete_samples"] >= MIN_COMPLETE_SAMPLES,
        f"span_s >= {MIN_SPAN_S}": m["span_s"] >= MIN_SPAN_S,
        "checksum_failures == 0": m["checksum_failures"] == 0,
        "payload_errors == 0": m["payload_errors"] == 0,
        "skipped_bytes_after_sync == 0": m["skipped_bytes_after_sync"] == 0,
        "incomplete_samples == 0": m["incomplete_samples"] == 0,
        "tid_out_of_range == 0": m["tid_out_of_range"] == 0,
        "lost_frames == 0": m["lost_frames"] == 0 and m["sequence_gaps"] == 0,
        f"observed_rate_hz >= {c['min_rate_hz']:g}": m["observed_rate_hz"] >= c["min_rate_hz"],
        # 可信：數值在定義範圍內、沒有卡住
        "euler_out_of_range == 0": m["euler_out_of_range"] == 0,
        f"max_identical_run <= {c['max_identical_run']}": m["max_identical_run"] <= c["max_identical_run"],
        # 時序
        f"host_max_interval_ms <= {c['max_interval_ms']:g}": (
            m["host_max_interval_ms"] is not None and m["host_max_interval_ms"] <= c["max_interval_ms"]),
    }
    if c["static"]:
        has = m["acc_norm_mean"] is not None
        checks[f"static: |acc_norm_mean - {G}| <= {c['acc_norm_tol']:g}"] = (
            has and abs(m["acc_norm_mean"] - G) <= c["acc_norm_tol"])
        checks[f"static: gyro_abs_mean_dps <= {c['gyro_mean_abs_max']:g}"] = (
            has and max(m["gyro_abs_mean_dps"]) <= c["gyro_mean_abs_max"])
        checks[f"static: pitch_roll_range_deg <= {c['tilt_range_max']:g}"] = (
            has and max(m["pitch_roll_range_deg"]) <= c["tilt_range_max"])
    return ("PASS" if all(checks.values()) else "FAIL"), checks


def other_users(port):
    """找出看得到的、正開著這個埠的其他行程（非 root 時看不到別人的行程）。"""
    target = os.path.realpath(port)
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        if proc.name == str(os.getpid()):
            continue
        try:
            for fd in (proc / "fd").iterdir():
                if os.path.realpath(fd) == target:
                    comm = (proc / "comm").read_text().strip()
                    found.append({"pid": int(proc.name), "comm": comm})
                    break
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            continue
    return found


def open_port(port, baud):
    """唯讀開啟序列埠並設成 raw、8N1、無流量控制；回傳 (fd, 原本的設定)。"""
    import fcntl
    import termios
    speed = getattr(termios, f"B{baud}", None)
    if speed is None:
        raise RuntimeError(f"不支援的鮑率：{baud}")
    fd = os.open(port, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        # 獨佔：測試期間其他程式不能再開這個埠
        fcntl.ioctl(fd, termios.TIOCEXCL)
        old = termios.tcgetattr(fd)
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0                                                # iflag
        attrs[1] = 0                                                # oflag
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL     # cflag：8N1，無 RTS/CTS
        attrs[3] = 0                                                # lflag
        attrs[4] = speed
        attrs[5] = speed
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIFLUSH)
        return fd, old
    except Exception:
        os.close(fd)
        raise


def close_port(fd, old):
    import fcntl
    import termios
    try:
        if old is not None:
            termios.tcsetattr(fd, termios.TCSANOW, old)
        fcntl.ioctl(fd, termios.TIOCNXCL)
    finally:
        os.close(fd)


def capture(fd, seconds, decoder, rows, raw, counters):
    """讀取 seconds 秒；只讀不寫。"""
    start = time.monotonic()
    deadline = start + seconds
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ready, _, _ = select.select([fd], [], [], min(0.2, remaining))
        if not ready:
            continue
        chunk = os.read(fd, 4096)
        if not chunk:
            continue
        now = time.monotonic() - start
        counters["bytes"] += len(chunk)
        if len(raw) < RAW_LIMIT_BYTES:
            raw.extend(chunk[:RAW_LIMIT_BYTES - len(raw)])
        for tid, payload in decoder.feed(chunk):
            row = make_row(now, tid, payload)
            if row is None:
                counters["payload_errors"] += 1
            else:
                rows.append(row)
    return time.monotonic() - start


def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_outputs(out, result, rows, raw):
    (out / "raw.bin").write_bytes(bytes(raw))
    with (out / "samples.csv").open("w", encoding="utf-8") as f:
        f.write("host_elapsed_s,tid,acc_x_mps2,acc_y_mps2,acc_z_mps2,gyro_x_dps,gyro_y_dps,gyro_z_dps,"
                "pitch_deg,roll_deg,yaw_deg\n")
        for r in rows:
            cells = [f"{r['t']:.6f}", str(r["tid"])]
            for key in ("acc", "gyro", "euler"):
                cells += [f"{v:.6f}" for v in r[key]] if r[key] else ["", "", ""]
            f.write(",".join(cells) + "\n")
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {p.name: {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
                for p in sorted(out.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="運動板 YIS IMU 系統整合驗證（只讀）")
    ap.add_argument("--port", default="/dev/ttyTHS0")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--moving", action="store_true", help="機器人在動，跳過靜止合理性檢查")
    ap.add_argument("--min-rate-hz", type=float, default=DEFAULT_CFG["min_rate_hz"])
    ap.add_argument("--max-interval-ms", type=float, default=DEFAULT_CFG["max_interval_ms"])
    ap.add_argument("--out", default=None, help="結果資料夾（預設 ./imu-results/<UTC時間>_<識別碼>）")
    args = ap.parse_args(argv)
    cfg = dict(DEFAULT_CFG, static=not args.moving,
               min_rate_hz=args.min_rate_hz, max_interval_ms=args.max_interval_ms)

    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    out = Path(args.out).expanduser() if args.out else Path.cwd() / "imu-results" / run_id
    out.mkdir(parents=True, exist_ok=False)

    result = {
        "test": "motion_board_yis_imu_integration",
        "script_version": SCRIPT_VERSION,
        "script_sha256": sha256_file(__file__),
        "run_id": run_id,
        "hostname": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "port": args.port,
        "baud": args.baud,
        "requested_seconds": args.seconds,
        "started_utc": utc_now(),
        "criteria": {"complete_samples_min": MIN_COMPLETE_SAMPLES, "span_s_min": MIN_SPAN_S,
                     "tid_max": TID_MAX, "euler_limits_deg": EULER_LIMITS, **cfg},
        "spec_sources": [
            "Yesense YIS100 產品手冊 修訂 1.3（2020-09-24）第 5 章 通讯协议",
            "Yesense YIS330 系列產品手冊 第 5 章 通讯协议",
        ],
        "limitations": [
            "驗證系統能否完整、可信地取得 IMU 資料；不驗證 IMU 精度、校正、安裝方向。",
            "協定定義取自同家族 YIS100/YIS330 手冊；套用到實際型號（標示為 YIS321）待確認。",
            "陀螺儀、加速度計量程依型號而異，YIS321 手冊未取得，未檢查。",
            "TID 繞回後從 0 或 1 開始手冊未寫明，兩者都視為連續。",
            "主機端間隔受讀取時機影響，反映的是應用層實際拿到資料的間隔，不是 IMU 的取樣間隔。",
            "靜止檢查的門檻為草案；非 root 執行時看不到其他帳號的行程是否開著這個埠。",
        ],
    }
    status, reason, checks, m = "ERROR", "測試未完成", {}, {}
    decoder, rows, raw = YisDecoder(), [], bytearray()
    counters = {"bytes": 0, "payload_errors": 0}
    fd = old = None
    try:
        if not sys.platform.startswith("linux"):
            raise RuntimeError("必須在 Linux（運動板）上執行")
        if not os.path.exists(args.port):
            raise RuntimeError(f"序列埠不存在：{args.port}")
        if not os.access(args.port, os.R_OK):
            raise RuntimeError(f"沒有 {args.port} 的讀取權限；帳號需在 dialout 群組")
        users = other_users(args.port)
        result["other_users_visible"] = users
        if users:
            raise RuntimeError(f"序列埠正被其他程式使用：{users}；不與其他程式競爭，未開始量測")
        fd, old = open_port(args.port, args.baud)
        mode = "移動中" if args.moving else "靜止"
        print(f"讀取 {args.port} @ {args.baud}，{args.seconds:g} 秒（只接收，{mode}模式）...", flush=True)
        duration = capture(fd, args.seconds, decoder, rows, raw, counters)
        m = summarize(rows, decoder, counters["payload_errors"], duration, counters["bytes"], args.baud)
        status, checks = evaluate(m, cfg)
        reason = ("系統完整收到 IMU 每一幀，內容齊全、數值在定義範圍內、時序達標。"
                  if status == "PASS" else "有檢查項未達標準，見 checks。")
    except KeyboardInterrupt:
        reason = "操作人員中止"
    except OSError as e:
        reason = f"無法存取序列埠：{e}"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"
    finally:
        if fd is not None:
            close_port(fd, old)

    result.update(status=status, reason=reason, checks=checks, measurements=m, ended_utc=utc_now())
    write_outputs(out, result, rows, raw)

    print(f"\n判定：{status}")
    print(f"原因：{reason}")
    if m:
        print(f"有效封包 {m['valid_packets']}、完整樣本 {m['complete_samples']}、時間跨度 {m['span_s']} 秒、"
              f"約 {m['observed_rate_hz']} Hz、漏幀 {m['lost_frames']}、序號繞回 {m['tid_wraps_observed']} 次")
        print(f"主機端最大間隔 {m['host_max_interval_ms']} ms（p99 {m['host_p99_interval_ms']} ms）、"
              f"UART 使用率 {m['uart_load_pct']}%")
        if m["last_sample"]:
            s = m["last_sample"]
            print(f"最後一筆：acc(m/s²)={s['acc_mps2']}  gyro(°/s)={s['gyro_dps']}  "
                  f"pitch/roll/yaw(°)={s['pitch_roll_yaw_deg']}")
    for name, ok in checks.items():
        print(f"  [{'OK' if ok else 'NG'}] {name}")
    print(f"結果資料夾：{out}")
    return {"PASS": 0, "FAIL": 1}.get(status, 2)


if __name__ == "__main__":
    sys.exit(main())
