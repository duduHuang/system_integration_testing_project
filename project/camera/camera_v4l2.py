#!/usr/bin/env python3
"""感知板雙相機系統整合驗證（只擷取影像，不改相機設定）。

驗證的是「我們的系統能不能以實際使用的設定，同時、完整、以規格頻率取得兩顆相機的影像」：
  - 身分：/dev/cam-front = 前鏡頭 tevs *-0039，/dev/cam-rear = 後鏡頭 tevs *-003c（用 I2C 位址確認）
    /dev/cam-* 由 camera/98-technexion-gmsl-links.rules 依 device tree 位置建立，
    不受 videoN 編號依 probe 順序變動的影響（由 camera/install_camera.sh 安裝）
  - 格式：1920x1080 UYVY，驅動實際採用的格式必須完全相同
  - 完整：兩顆同時擷取，幀序號連續（不掉幀）、沒有錯誤幀、每幀大小正確
  - 頻率：以驅動的幀時間戳計算實際 fps 與最大間隔
  - 可信：畫面沒有凍結、不是全黑或全白
  - 證據：每顆相機一張彩色 PNG（960x540）

在感知板上執行（帳號需在 video 群組，不需要 sudo）：

    python3 camera_v4l2.py                 # 兩顆同時擷取 30 秒
    python3 camera_v4l2.py --seconds 60

只使用 Python 標準函式庫。只設定擷取格式與幀率（V4L2 標準操作），
不讀寫相機控制項、不寫入相機記憶體、不改系統設定。

結束代碼：0 = PASS，1 = FAIL（量測有做，但未達標準），2 = ERROR（無法完成量測）

依據：
- 相機對應：2026-11-26 實機確認（使用者遮鏡頭比對）。
- 模式：TechNexion tevs 驅動 tevs_tbls.h，AR0234 1920x1080 最高 60 fps，UYVY。
- V4L2 結構與 ioctl 編號：Linux UAPI videodev2.h（aarch64，64 位元排列）。
"""
import argparse
import datetime
import hashlib
import json
import mmap
import os
import platform
import select
import struct
import sys
import time
import uuid
import zlib
from pathlib import Path

SCRIPT_VERSION = "camera-v4l2-1.2"

# ---------------------------------------------------------------- 設定與門檻
WIDTH, HEIGHT, FPS = 1920, 1080, 60
BYTES_PER_LINE = WIDTH * 2
FRAME_BYTES = BYTES_PER_LINE * HEIGHT          # 4,147,200
# (名稱, 固定名稱, I2C 位址)。1.2 起改用 udev 固定名稱；I2C 匯流排編號（例如 14）
# 是多工器通道開機時分配的，不寫死，只比對位址
CAMERAS = (
    ("front", "/dev/cam-front", "0039"),
    ("rear", "/dev/cam-rear", "003c"),
)
DEFAULT_CFG = {                                 # 草案值，可用參數調整
    # 1.1（2026-11-27 使用者決定）：要求頻率由 60 fps 降為 30 fps
    "min_fps": 28.5,                            # 30 fps 的 95%
    "max_interval_ms": 66.7,                    # 約兩個 30 fps 週期
    "max_identical_run": 10,
    "luma_min": 5.0,
    "luma_max": 250.0,
}
MIN_FRAMES = 10
Y_SAMPLE_STEP = 64                              # 每 64 bytes 取 1 個 Y（UYVY 中 Y 位於奇數位址）
NUM_BUFFERS = 4
SNAPSHOT_W, SNAPSHOT_H = WIDTH // 2, HEIGHT // 2

# ---------------------------------------------------------------- V4L2 定義（videodev2.h）
V4L2_BUF_TYPE_VIDEO_CAPTURE = 1
V4L2_MEMORY_MMAP = 1
V4L2_FIELD_NONE = 1
V4L2_CAP_VIDEO_CAPTURE = 0x00000001
V4L2_CAP_STREAMING = 0x04000000
V4L2_CAP_DEVICE_CAPS = 0x80000000
V4L2_BUF_FLAG_ERROR = 0x00000040
V4L2_BUF_FLAG_TIMESTAMP_MASK = 0x0000E000
V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC = 0x00002000


def fourcc(code):
    return code[0] | (code[1] << 8) | (code[2] << 16) | (code[3] << 24)


def fourcc_str(value):
    return bytes((value >> s) & 0xFF for s in (0, 8, 16, 24)).decode("latin-1")


V4L2_PIX_FMT_UYVY = fourcc(b"UYVY")

# struct 排列（aarch64 / LP64）
CAPABILITY = struct.Struct("<16s32s32sIII12x")          # v4l2_capability, 104 bytes
PIX_FORMAT = struct.Struct("<12I")                      # v4l2_pix_format, 48 bytes
FORMAT_SIZE = 208                                       # v4l2_format：type + 4 bytes 對齊 + union[200]
REQBUFS = struct.Struct("<IIIIB3x")                     # v4l2_requestbuffers, 20 bytes
BUFFER = struct.Struct("<5I4x2q16s2IQ2Ii4x")            # v4l2_buffer, 88 bytes
STREAMPARM_SIZE = 204                                   # v4l2_streamparm：type + union[200]
CAPTUREPARM = struct.Struct("<IIIIII16x")               # capability, capturemode, num, den, ext, readbuffers


def _ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("V") << 8) | nr


_W, _R = 1, 2
VIDIOC_QUERYCAP = _ioc(_R, 0, CAPABILITY.size)
VIDIOC_G_FMT = _ioc(_R | _W, 4, FORMAT_SIZE)
VIDIOC_S_FMT = _ioc(_R | _W, 5, FORMAT_SIZE)
VIDIOC_REQBUFS = _ioc(_R | _W, 8, REQBUFS.size)
VIDIOC_QUERYBUF = _ioc(_R | _W, 9, BUFFER.size)
VIDIOC_QBUF = _ioc(_R | _W, 15, BUFFER.size)
VIDIOC_DQBUF = _ioc(_R | _W, 17, BUFFER.size)
VIDIOC_STREAMON = _ioc(_W, 18, 4)
VIDIOC_STREAMOFF = _ioc(_W, 19, 4)
VIDIOC_G_PARM = _ioc(_R | _W, 21, STREAMPARM_SIZE)
VIDIOC_S_PARM = _ioc(_R | _W, 22, STREAMPARM_SIZE)


def pack_format(width, height, pixelformat, field=V4L2_FIELD_NONE):
    pix = PIX_FORMAT.pack(width, height, pixelformat, field, 0, 0, 0, 0, 0, 0, 0, 0)
    data = struct.pack("<I4x", V4L2_BUF_TYPE_VIDEO_CAPTURE) + pix
    return bytearray(data + bytes(FORMAT_SIZE - len(data)))


def unpack_format(buf):
    w, h, pf, field, bpl, size = PIX_FORMAT.unpack_from(buf, 8)[:6]
    return {"width": w, "height": h, "pixelformat": fourcc_str(pf), "field": field,
            "bytesperline": bpl, "sizeimage": size}


def pack_streamparm(numerator, denominator):
    body = CAPTUREPARM.pack(0, 0, numerator, denominator, 0, 0)
    data = struct.pack("<I", V4L2_BUF_TYPE_VIDEO_CAPTURE) + body
    return bytearray(data + bytes(STREAMPARM_SIZE - len(data)))


def unpack_streamparm(buf):
    cap, mode, num, den = CAPTUREPARM.unpack_from(buf, 4)[:4]
    return {"capability": cap, "timeperframe": [num, den],
            "fps": round(den / num, 3) if num else None}


def pack_buffer(index=0):
    return bytearray(BUFFER.pack(index, V4L2_BUF_TYPE_VIDEO_CAPTURE, 0, 0, 0, 0, 0,
                                 bytes(16), 0, V4L2_MEMORY_MMAP, 0, 0, 0, 0))


def unpack_buffer(buf):
    (index, _type, bytesused, flags, field, sec, usec, _tc, sequence, _mem,
     m_offset, length, _r2, _req) = BUFFER.unpack(bytes(buf))
    return {"index": index, "bytesused": bytesused, "flags": flags, "field": field,
            "timestamp": sec + usec / 1e6, "sequence": sequence,
            "offset": m_offset & 0xFFFFFFFF, "length": length}


# ---------------------------------------------------------------- 純函式（可離線測試）
def y_sample(frame, length=None):
    """從 UYVY 影像抽樣 Y 值（奇數位址）。frame 可為 bytes 或 mmap，直接切片不複製整張影像。"""
    return bytes(frame[1:length:Y_SAMPLE_STEP])


def frame_digest(sample):
    return hashlib.blake2b(sample, digest_size=8).hexdigest()


def frame_luma(sample):
    return sum(sample) / len(sample) if sample else 0.0


def check_identity(sysfs_name, expected_addr):
    """sysfs 名稱例如 'vi-output, tevs 14-0039'；比對驅動為 tevs 且 I2C 位址相符（不看匯流排編號）。"""
    if not sysfs_name:
        return False
    parts = sysfs_name.split()
    return "tevs" in parts and parts[-1].endswith(f"-{expected_addr}")


def analyze(frames):
    """frames：[{sequence, timestamp, bytesused, flags, luma, digest}, ...]，回傳單顆相機的統計。"""
    n = len(frames)
    gaps = lost = backwards = 0
    for prev, cur in zip(frames, frames[1:]):
        step = cur["sequence"] - prev["sequence"]
        if step != 1:
            gaps += 1
            if step > 1:
                lost += step - 1
            else:
                backwards += 1
    ts = [f["timestamp"] for f in frames]
    intervals = sorted(b - a for a, b in zip(ts, ts[1:]))
    span = ts[-1] - ts[0] if n >= 2 else 0.0
    run = best = 1 if n else 0
    for prev, cur in zip(frames, frames[1:]):
        run = run + 1 if cur["digest"] == prev["digest"] else 1
        best = max(best, run)
    lumas = [f["luma"] for f in frames]
    p99 = intervals[min(len(intervals) - 1, int(len(intervals) * 0.99))] if intervals else None
    return {
        "frames": n,
        "sequence_first_last": [frames[0]["sequence"], frames[-1]["sequence"]] if n else None,
        "sequence_gaps": gaps,
        "lost_frames": lost,
        "sequence_backwards": backwards,
        "error_frames": sum(1 for f in frames if f["flags"] & V4L2_BUF_FLAG_ERROR),
        "wrong_size_frames": sum(1 for f in frames if f["bytesused"] != FRAME_BYTES),
        "span_s": round(span, 4),
        "fps": round((n - 1) / span, 3) if span > 0 else 0.0,
        "max_interval_ms": round(intervals[-1] * 1000, 3) if intervals else None,
        "p99_interval_ms": round(p99 * 1000, 3) if p99 is not None else None,
        "max_identical_run": best,
        "luma_mean": round(sum(lumas) / n, 2) if n else None,
        "luma_min_max": [round(min(lumas), 2), round(max(lumas), 2)] if n else None,
        "monotonic_timestamps": all(f["flags"] & V4L2_BUF_FLAG_TIMESTAMP_MASK
                                    == V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC for f in frames) if n else None,
    }


def evaluate(cameras, cfg=None):
    """cameras：{名稱: {"format": {...}, "stats": {...}}}；回傳 (PASS/FAIL, {檢查: 結果})。"""
    c = dict(DEFAULT_CFG, **(cfg or {}))
    checks = {}
    for name, info in cameras.items():
        f, s = info["format"], info["stats"]
        p = f"{name}: "
        checks[p + f"format == {WIDTH}x{HEIGHT} UYVY, {BYTES_PER_LINE} B/line, {FRAME_BYTES} B/frame"] = (
            f["width"] == WIDTH and f["height"] == HEIGHT and f["pixelformat"] == "UYVY"
            and f["bytesperline"] == BYTES_PER_LINE and f["sizeimage"] == FRAME_BYTES)
        checks[p + f"frames >= {MIN_FRAMES}"] = s["frames"] >= MIN_FRAMES
        checks[p + "lost_frames == 0"] = s["lost_frames"] == 0 and s["sequence_gaps"] == 0
        checks[p + "error_frames == 0"] = s["error_frames"] == 0
        checks[p + "wrong_size_frames == 0"] = s["wrong_size_frames"] == 0
        checks[p + f"fps >= {c['min_fps']:g}"] = s["fps"] >= c["min_fps"]
        checks[p + f"max_interval_ms <= {c['max_interval_ms']:g}"] = (
            s["max_interval_ms"] is not None and s["max_interval_ms"] <= c["max_interval_ms"])
        checks[p + f"max_identical_run <= {c['max_identical_run']}"] = (
            s["frames"] > 0 and s["max_identical_run"] <= c["max_identical_run"])
        checks[p + f"{c['luma_min']:g} <= luma_mean <= {c['luma_max']:g}"] = (
            s["luma_mean"] is not None and c["luma_min"] <= s["luma_mean"] <= c["luma_max"])
    return ("PASS" if checks and all(checks.values()) else "FAIL"), checks


def _clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


def uyvy_to_rgb_half(frame, width=WIDTH, height=HEIGHT):
    """UYVY → 半解析度 RGB（每 2x2 取 1 點，BT.601 limited range）。回傳 bytes，長度 = (w/2)*(h/2)*3。"""
    out = bytearray()
    stride = width * 2
    for y in range(0, height, 2):
        row = frame[y * stride:(y + 1) * stride]
        for x in range(0, stride, 4):
            u, yy, v = row[x] - 128, (row[x + 1] - 16) * 1.164, row[x + 2] - 128
            out += bytes((_clamp(yy + 1.596 * v),
                          _clamp(yy - 0.392 * u - 0.813 * v),
                          _clamp(yy + 2.017 * u)))
    return bytes(out)


def png_bytes(rgb, width, height):
    """以 zlib 寫出 8-bit RGB PNG。"""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    stride = width * 3
    raw = b"".join(b"\x00" + rgb[y * stride:(y + 1) * stride] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


# ---------------------------------------------------------------- 硬體存取
def other_users(dev):
    target = os.path.realpath(dev)
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        if proc.name == str(os.getpid()):
            continue
        try:
            for fd in (proc / "fd").iterdir():
                if os.path.realpath(fd) == target:
                    found.append({"pid": int(proc.name), "comm": (proc / "comm").read_text().strip()})
                    break
        except (PermissionError, FileNotFoundError, ProcessLookupError):
            continue
    return found


def sysfs_name(dev):
    """dev 可以是 /dev/cam-* 連結：先解析成實際的 /dev/videoN 再讀 sysfs。"""
    try:
        return Path(f"/sys/class/video4linux/{Path(os.path.realpath(dev)).name}/name").read_text().strip()
    except OSError:
        return None


class Camera:
    """一顆相機的 V4L2 mmap 擷取。只設定格式、幀率與緩衝區。"""

    def __init__(self, name, dev):
        import fcntl
        self._ioctl = fcntl.ioctl
        self.name, self.dev = name, dev
        self.fd = os.open(dev, os.O_RDWR | os.O_NONBLOCK)
        self.maps, self.streaming = [], False
        self.frames, self.info = [], {}

    def ioctl(self, request, buf):
        self._ioctl(self.fd, request, buf, True)
        return buf

    def setup(self, fps=FPS):
        cap = CAPABILITY.unpack(bytes(self.ioctl(VIDIOC_QUERYCAP, bytearray(CAPABILITY.size))))
        caps = cap[5] if cap[4] & V4L2_CAP_DEVICE_CAPS else cap[4]
        self.info["driver"] = cap[0].rstrip(b"\0").decode(errors="replace")
        self.info["card"] = cap[1].rstrip(b"\0").decode(errors="replace")
        if not (caps & V4L2_CAP_VIDEO_CAPTURE and caps & V4L2_CAP_STREAMING):
            raise RuntimeError(f"{self.dev} 不支援單平面串流擷取（device_caps=0x{caps:08x}）")
        self.info["requested_format"] = {"width": WIDTH, "height": HEIGHT, "pixelformat": "UYVY"}
        self.info["format"] = unpack_format(self.ioctl(VIDIOC_S_FMT, pack_format(WIDTH, HEIGHT, V4L2_PIX_FMT_UYVY)))
        try:
            self.info["s_parm"] = unpack_streamparm(self.ioctl(VIDIOC_S_PARM, pack_streamparm(1, fps)))
        except OSError as e:
            self.info["s_parm"] = f"not supported: {e}"
        try:
            self.info["g_parm"] = unpack_streamparm(self.ioctl(VIDIOC_G_PARM, pack_streamparm(0, 0)))
        except OSError as e:
            self.info["g_parm"] = f"not supported: {e}"
        req = bytearray(REQBUFS.pack(NUM_BUFFERS, V4L2_BUF_TYPE_VIDEO_CAPTURE, V4L2_MEMORY_MMAP, 0, 0))
        count = REQBUFS.unpack(bytes(self.ioctl(VIDIOC_REQBUFS, req)))[0]
        if count < 2:
            raise RuntimeError(f"{self.dev} 只配置到 {count} 個緩衝區")
        self.info["buffers"] = count
        for i in range(count):
            b = unpack_buffer(self.ioctl(VIDIOC_QUERYBUF, pack_buffer(i)))
            self.maps.append(mmap.mmap(self.fd, b["length"], mmap.MAP_SHARED,
                                       mmap.PROT_READ | mmap.PROT_WRITE, offset=b["offset"]))
        for i in range(count):
            self.ioctl(VIDIOC_QBUF, pack_buffer(i))

    def start(self):
        self.ioctl(VIDIOC_STREAMON, bytearray(struct.pack("<i", V4L2_BUF_TYPE_VIDEO_CAPTURE)))
        self.streaming = True

    def dequeue(self, host_t, keep=False):
        """取出一幀、抽樣統計、立即歸還；沒有幀時回傳 None。keep=True 時回傳完整影像。"""
        buf = pack_buffer()
        try:
            self.ioctl(VIDIOC_DQBUF, buf)
        except BlockingIOError:
            return None
        b = unpack_buffer(buf)
        mm = self.maps[b["index"]]
        sample = y_sample(mm, b["bytesused"]) if b["bytesused"] else b""
        full = bytes(mm[:b["bytesused"]]) if keep else None
        self.ioctl(VIDIOC_QBUF, pack_buffer(b["index"]))
        self.frames.append({"host_t": host_t, "sequence": b["sequence"], "timestamp": b["timestamp"],
                            "bytesused": b["bytesused"], "flags": b["flags"],
                            "luma": frame_luma(sample), "digest": frame_digest(sample)})
        return full if keep else True

    def close(self):
        try:
            if self.streaming:
                self.ioctl(VIDIOC_STREAMOFF, bytearray(struct.pack("<i", V4L2_BUF_TYPE_VIDEO_CAPTURE)))
                self.streaming = False
        finally:
            for m in self.maps:
                m.close()
            self.maps = []
            try:
                self.ioctl(VIDIOC_REQBUFS, bytearray(REQBUFS.pack(0, V4L2_BUF_TYPE_VIDEO_CAPTURE,
                                                                  V4L2_MEMORY_MMAP, 0, 0)))
            except OSError:
                pass
            os.close(self.fd)


def capture(cams, seconds):
    """兩顆同時擷取 seconds 秒，最後各保留一張完整影像作為照片。"""
    fds = {c.fd: c for c in cams}
    start = time.monotonic()
    deadline = start + seconds
    while True:
        now = time.monotonic()
        if now >= deadline:
            break
        ready, _, _ = select.select(list(fds), [], [], min(1.0, deadline - now))
        t = time.monotonic() - start
        for fd in ready:
            while fds[fd].dequeue(t):
                pass
    snapshots = {}
    for c in cams:
        end = time.monotonic() + 2.0
        while c.name not in snapshots and time.monotonic() < end:
            select.select([c.fd], [], [], 0.5)
            frame = c.dequeue(time.monotonic() - start, keep=True)
            if frame:
                snapshots[c.name] = frame
    return time.monotonic() - start, snapshots


# ---------------------------------------------------------------- 輸出
def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_outputs(out, result, cams, snapshots):
    with (out / "frames.csv").open("w", encoding="utf-8") as f:
        f.write("camera,host_elapsed_s,sequence,timestamp_s,bytesused,flags,luma_mean,digest\n")
        for c in cams:
            for r in c.frames:
                f.write(f"{c.name},{r['host_t']:.6f},{r['sequence']},{r['timestamp']:.6f},"
                        f"{r['bytesused']},0x{r['flags']:08x},{r['luma']:.2f},{r['digest']}\n")
    for name, frame in snapshots.items():
        if len(frame) == FRAME_BYTES:
            (out / f"{name}.png").write_bytes(
                png_bytes(uyvy_to_rgb_half(frame), SNAPSHOT_W, SNAPSHOT_H))
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest = {p.name: {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
                for p in sorted(out.iterdir()) if p.is_file() and p.name != "manifest.json"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description="感知板雙相機系統整合驗證（只擷取影像）")
    ap.add_argument("--seconds", type=float, default=30.0)
    ap.add_argument("--min-fps", type=float, default=DEFAULT_CFG["min_fps"])
    ap.add_argument("--max-interval-ms", type=float, default=DEFAULT_CFG["max_interval_ms"])
    ap.add_argument("--out", default=None, help="結果資料夾（預設 ./camera-results/<UTC時間>_<識別碼>）")
    args = ap.parse_args(argv)
    cfg = dict(DEFAULT_CFG, min_fps=args.min_fps, max_interval_ms=args.max_interval_ms)

    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    out = Path(args.out).expanduser() if args.out else Path.cwd() / "camera-results" / run_id
    out.mkdir(parents=True, exist_ok=False)

    result = {
        "test": "perception_board_dual_camera_integration",
        "script_version": SCRIPT_VERSION,
        "script_sha256": sha256_file(__file__),
        "run_id": run_id,
        "hostname": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "requested": {"width": WIDTH, "height": HEIGHT, "pixelformat": "UYVY", "fps": FPS,
                      "seconds": args.seconds, "buffers": NUM_BUFFERS},
        "expected_cameras": {n: {"device": d, "i2c_address": a} for n, d, a in CAMERAS},
        "criteria": {"min_frames": MIN_FRAMES, "frame_bytes": FRAME_BYTES, **cfg},
        "limitations": [
            "驗證系統能否以 1920x1080 UYVY 至少 30 fps 同時、完整取得兩顆相機影像；不驗證影像品質。驅動仍要求 60 fps，判定門檻依 30 fps（2026-11-27 決定）。",
            "幀率受光線影響：自動曝光的最長曝光為 33.3 ms，光線不足時相機會自行降低幀率。請在正常照明下測試。",
            "凍結與亮度判定使用 Y 通道抽樣（每 64 bytes 取 1 點）。",
            "門檻為草案值；照片為半解析度，供人工確認內容與方向。",
            "非 root 執行時，看不到其他帳號的程式是否開著相機。",
        ],
    }
    status, reason, checks, cams, snapshots = "ERROR", "測試未完成", {}, [], {}
    try:
        if not sys.platform.startswith("linux"):
            raise RuntimeError("必須在 Linux（感知板）上執行")
        identity = {}
        for name, dev, addr in CAMERAS:
            if not os.path.exists(dev):
                raise RuntimeError(f"{name} 相機裝置不存在：{dev}（相機沒註冊，或未安裝 "
                                   "camera/install_camera.sh 的固定名稱規則；可用 sudo bash install_camera.sh --verify 檢查）")
            if not os.access(dev, os.R_OK | os.W_OK):
                raise RuntimeError(f"沒有 {dev} 的存取權限；帳號需在 video 群組")
            sname = sysfs_name(dev)
            identity[name] = {"device": dev, "video_node": os.path.realpath(dev),
                              "sysfs_name": sname, "expected_i2c_address": addr,
                              "match": check_identity(sname, addr)}
            users = other_users(dev)
            identity[name]["other_users_visible"] = users
            if users:
                raise RuntimeError(f"{dev} 正被其他程式使用：{users}（例如串流程式，請先關閉）")
        result["identity"] = identity
        bad = [n for n, i in identity.items() if not i["match"]]
        if bad:
            raise RuntimeError("相機身分不符（/dev/cam-* 指向的相機不對，請檢查 udev 規則）："
                               + "; ".join(f"{n} {identity[n]['device']} = {identity[n]['sysfs_name']!r}" for n in bad))
        for name, dev, _ in CAMERAS:
            cams.append(Camera(name, dev))
        for c in cams:
            c.setup()
        for c in cams:
            c.start()
        print(f"兩顆相機同時擷取 {args.seconds:g} 秒（{WIDTH}x{HEIGHT} UYVY，要求 {FPS} fps）...", flush=True)
        duration, snapshots = capture(cams, args.seconds)
        result["duration_s"] = round(duration, 3)
        per_cam = {c.name: {"device": c.dev, **c.info, "stats": analyze(c.frames)} for c in cams}
        result["cameras"] = per_cam
        status, checks = evaluate(per_cam, cfg)
        if status == "PASS":
            reason = "兩顆相機同時以規格頻率連續出圖，沒有掉幀、錯誤幀或凍結。"
        else:
            reason = "有檢查項未達標準，見 checks。"
            if any(not ok for k, ok in checks.items() if "fps" in k):
                reason += "幀率不足時請先確認照明是否足夠。"
    except KeyboardInterrupt:
        reason = "操作人員中止"
    except OSError as e:
        reason = f"相機存取失敗：{e}"
    except Exception as e:
        reason = f"{type(e).__name__}: {e}"
    finally:
        for c in cams:
            try:
                c.close()
            except OSError:
                pass

    if "cameras" not in result and cams:
        result["cameras"] = {c.name: {"device": c.dev, **c.info, "stats": analyze(c.frames)} for c in cams}
    result.update(status=status, reason=reason, checks=checks, ended_utc=utc_now())
    write_outputs(out, result, cams, snapshots)

    print(f"\n判定：{status}")
    print(f"原因：{reason}")
    for name, info in result.get("cameras", {}).items():
        s, f = info["stats"], info.get("format", {})
        print(f"[{name}] {info.get('device')} 格式 {f.get('width')}x{f.get('height')} {f.get('pixelformat')}、"
              f"幀數 {s['frames']}、fps {s['fps']}、掉幀 {s['lost_frames']}、錯誤 {s['error_frames']}、"
              f"最大間隔 {s['max_interval_ms']} ms、亮度 {s['luma_mean']}、凍結最長 {s['max_identical_run']}")
    for name, ok in checks.items():
        print(f"  [{'OK' if ok else 'NG'}] {name}")
    print(f"結果資料夾：{out}")
    return {"PASS": 0, "FAIL": 1}.get(status, 2)


if __name__ == "__main__":
    sys.exit(main())
