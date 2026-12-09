"""lidar_livox.py 的離線測試：不需要硬體，只用標準函式庫。

執行：python3 -m unittest test_lidar_livox -v   （在 lidar 資料夾內）
"""
import struct
import unittest
import zlib

import lidar_livox as m


def data_packet(data_type, samples, udp_cnt=0, ts=0, frame_cnt=0, corrupt=False):
    payload = b"".join(samples)
    size = m.SAMPLE_SIZE[data_type]
    dot_num = len(payload) // size
    length = 36 + len(payload)
    tail = struct.pack("<Q", ts) + payload
    crc = zlib.crc32(tail) & 0xFFFFFFFF
    if corrupt:
        crc ^= 1
    head = struct.pack("<BHHHHBBB12sI", 0, length, 4800, dot_num, udp_cnt, frame_cnt,
                       data_type, 0, bytes(12), crc)
    return head + tail


def pt(x, y, z, r=50, tag=0):
    return m.POINT.pack(x, y, z, r, tag)


def imu_sample(acc=(0.0, 0.0, 1.0), gyro=(0.0, 0.0, 0.0)):
    return m.IMU.pack(*gyro, *acc)


def status_packet(state=1, hms=(0,) * 8, temp=4000, cnt=442, uptime_ns=30 * 10**9):
    items = [(0x8006, bytes([state])), (0x8007, struct.pack("<i", temp)),
             (0x8008, struct.pack("<I", cnt)), (0x8009, struct.pack("<Q", uptime_ns)),
             (0x8011, struct.pack("<8I", *hms))]
    body = struct.pack("<HH", len(items), 0) + b"".join(struct.pack("<HH", k, len(v)) + v for k, v in items)
    hdr = bytearray(24)
    hdr[0] = 0xAA
    struct.pack_into("<H", hdr, 8, 0x0102)
    return bytes(hdr) + body


# 模擬一段時間的封包摘要（等同 capture() 產生的資料）
PKT_DT_NS = 480_000                          # 96 點 ÷ 200,000 點/秒 = 480 µs


def pc_summaries(seconds=2.0, per_frame=208, skip=(), valid=90, out=0, start_cnt=0):
    res, ts, i = [], 0, 0
    n = int(seconds * 1e9 / PKT_DT_NS)
    for k in range(n):
        if k not in skip:
            res.append({"udp_cnt": (start_cnt + k) % per_frame, "timestamp_ns": ts, "data_type": 1,
                        "points": 96, "valid": valid, "out_of_range": out})
        ts += PKT_DT_NS
    return res


def imu_summaries(seconds=2.0, hz=200, acc=(0.0, 0.0, 1.0)):
    return [{"udp_cnt": 0, "timestamp_ns": int(k * 1e9 / hz), "data_type": 0,
             "acc_g": acc, "gyro_rad_s": (0.001, 0.0, 0.0)} for k in range(int(seconds * hz))]


def statuses(n=2, **kw):
    return [m.parse_status(status_packet(**kw)) for _ in range(n)]


class ParseTest(unittest.TestCase):
    def test_header_size(self):
        self.assertEqual(m.HEADER.size, 36)
        self.assertEqual(m.POINT.size, 14)
        self.assertEqual(m.IMU.size, 24)

    def test_real_sizes_match_capture(self):
        # 實機：點雲每包 1422 bytes（含 42 bytes 網路標頭）、IMU 102 bytes
        self.assertEqual(len(data_packet(1, [pt(1, 2, 3)] * 96)) + 42, 1422)
        self.assertEqual(len(data_packet(0, [imu_sample()])) + 42, 102)

    def test_point_packet_fields_and_crc(self):
        pkt = m.parse_data_packet(data_packet(1, [pt(1000, -2000, 300)] * 96, udp_cnt=7, ts=123456789))
        self.assertTrue(pkt["ok"])
        self.assertEqual((pkt["dot_num"], pkt["udp_cnt"], pkt["timestamp_ns"], pkt["time_interval_us"]),
                         (96, 7, 123456789, 480.0))

    def test_crc_error_detected(self):
        pkt = m.parse_data_packet(data_packet(1, [pt(1, 1, 1)] * 96, corrupt=True))
        self.assertEqual((pkt["ok"], pkt["error"]), (False, "crc"))

    def test_real_point_header_crc_zero_accepted(self):
        # 實機點雲封包標頭（2026-11-26 擷取）：crc32 欄位為 0，視為未提供
        hdr = bytes.fromhex("0064058e126000c939000100000000000000000000000000000000006c4e0c3f04000000")
        pkt = m.parse_data_packet(hdr + m.POINT.pack(1000, 0, 0, 10, 0) * 96)
        self.assertTrue(pkt["ok"], pkt.get("error"))
        self.assertFalse(pkt["crc_provided"])
        self.assertEqual((pkt["length"], pkt["dot_num"], pkt["udp_cnt"], pkt["time_interval_us"]),
                         (1380, 96, 14793, 475.0))

    def test_real_imu_header_crc(self):
        # 實機 IMU 標頭的 crc32 = 0x157ecaa6，等於 crc32(timestamp + 資料)；這裡只驗欄位位置
        hdr = bytes.fromhex("003c00000001008d05000000000000000000000000000000a6ca7e1594574e3f04000000")
        f = m.HEADER.unpack(hdr)
        self.assertEqual((f[1], f[3], f[4], f[6], f[9]), (60, 1, 1421, 0, 0x157ECAA6))

    def test_length_error_detected(self):
        raw = bytearray(data_packet(1, [pt(1, 1, 1)] * 96))
        struct.pack_into("<H", raw, 1, 999)
        pkt = m.parse_data_packet(bytes(raw))
        self.assertEqual(pkt["error"], "length")

    def test_short_packet(self):
        self.assertEqual(m.parse_data_packet(b"\x00" * 10)["error"], "short")

    def test_point_stats(self):
        payload = b"".join([pt(0, 0, 0), pt(5000, 0, 0), pt(50, 0, 0), pt(80_000, 0, 0)])
        self.assertEqual(m.point_stats(payload), (4, 3, 2))   # 1 無回波；50 mm 與 80 m 超出範圍

    def test_imu_parse(self):
        p = m.parse_imu(imu_sample(acc=(0.01, -0.02, 0.99), gyro=(0.1, 0.2, 0.3)))
        self.assertAlmostEqual(p["acc_g"][2], 0.99, places=5)
        self.assertAlmostEqual(p["gyro_rad_s"][1], 0.2, places=5)

    def test_status_parse_and_hms(self):
        s = m.parse_status(status_packet(state=4, hms=(0x02160003, 0x02100003, 0, 0, 0, 0, 0, 0)))
        self.assertEqual(s["state"], "ERROR")
        self.assertIn("掃描模組異常", m.hms_text(0x02160003))
        self.assertIn("error", m.hms_text(0x02160003))
        self.assertIsNone(m.parse_status(b"\x00" * 40))


class AnalyzeTest(unittest.TestCase):
    def run_eval(self, points=None, imu=None, st=None, bad=None, static=True):
        r = m.analyze(pc_summaries() if points is None else points,
                      imu_summaries() if imu is None else imu,
                      statuses() if st is None else st, bad or {}, static=static)
        return r, m.evaluate(r, {"static": static})

    def test_pass(self):
        r, (status, checks) = self.run_eval()
        self.assertEqual(status, "PASS", checks)
        self.assertAlmostEqual(r["pointcloud"]["point_rate"], 200_000, delta=500)
        self.assertAlmostEqual(r["imu"]["rate_hz"], 200, delta=0.5)

    def test_frame_reset_is_not_a_gap(self):
        s = m.sequence_stats(pc_summaries(per_frame=208))
        self.assertEqual((s["udp_cnt_gaps"], s["timestamp_lost"]), (0, 0))

    def test_continuous_counter_wrap_is_not_a_gap(self):
        # 實機 udp_cnt 連續遞增，16 位元繞回 65535 → 0 不算遺失
        s = m.sequence_stats(pc_summaries(per_frame=65536, start_cnt=65530, seconds=0.01))
        self.assertEqual((s["udp_cnt_gaps"], s["udp_cnt_lost"]), (0, 0))

    def test_lost_packet_inside_frame(self):
        r, (status, checks) = self.run_eval(points=pc_summaries(skip={10, 11}))
        self.assertEqual(r["pointcloud"]["udp_cnt_lost"], 2)
        self.assertEqual(r["pointcloud"]["timestamp_lost"], 2)
        self.assertEqual(status, "FAIL")

    def test_lost_packet_at_frame_boundary_caught_by_timestamp(self):
        # 第 208 包（新幀 udp_cnt=0）遺失：計數器看不出來，時間戳看得出來
        s = m.sequence_stats(pc_summaries(skip={208}))
        self.assertEqual(s["timestamp_lost"], 1)

    def test_low_point_rate(self):
        pts = pc_summaries()
        for p in pts:
            p["points"] = 60
        _, (status, checks) = self.run_eval(points=pts)
        self.assertFalse(checks["pointcloud: point_rate >= 190000"])

    def test_all_zero_points_fail(self):
        _, (status, checks) = self.run_eval(points=pc_summaries(valid=0))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["pointcloud: valid_ratio >= 0.5"])

    def test_out_of_range_fails(self):
        _, (_, checks) = self.run_eval(points=pc_summaries(valid=90, out=10))
        self.assertFalse(checks["pointcloud: out_of_range_ratio <= 0.01"])

    def test_crc_errors_fail(self):
        _, (_, checks) = self.run_eval(bad={m.PORT_POINTS: {"crc": 1}})
        self.assertFalse(checks["pointcloud: crc/length/size errors == 0"])

    def test_error_state_and_hms_fail(self):
        st = statuses(state=4, hms=(0x02160003, 0, 0, 0, 0, 0, 0, 0))
        r, (status, checks) = self.run_eval(st=st)
        self.assertFalse(checks["status: all SAMPLING"])
        self.assertFalse(checks["status: no HMS codes"])
        self.assertTrue(any("0x02160003" in t for t in r["status"]["hms_codes"]))

    def test_no_status_fails(self):
        _, (status, checks) = self.run_eval(st=[])
        self.assertFalse(checks["status: pushes >= 1"])

    def test_imu_low_rate_fails(self):
        _, (_, checks) = self.run_eval(imu=imu_summaries(hz=100))
        self.assertFalse(checks["imu: rate_hz >= 190"])

    def test_imu_static_check(self):
        tilted = imu_summaries(acc=(0.0, 0.0, 0.5))
        self.assertEqual(self.run_eval(imu=tilted)[1][0], "FAIL")
        self.assertEqual(self.run_eval(imu=tilted, static=False)[1][0], "PASS")


class DrainTest(unittest.TestCase):
    def test_drain_discards_stale_packets(self):
        import socket
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.setblocking(False)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for _ in range(5):
            tx.sendto(b"x" * 100, rx.getsockname())
        import time
        time.sleep(0.05)
        self.assertEqual(m.drain(rx), 5)
        self.assertEqual(m.drain(rx), 0)
        rx.close()
        tx.close()


class LidarIpFilterTest(unittest.TestCase):
    def _run(self, lidar_ip):
        import socket
        rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        rx.bind(("127.0.0.1", 0))
        rx.setblocking(False)
        tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        tx.sendto(status_packet(), rx.getsockname())
        try:
            return m.capture({m.PORT_STATUS: rx}, 0.3, lidar_ip=lidar_ip)[2]
        finally:
            rx.close()
            tx.close()

    def test_accepts_configured_lidar_ip(self):
        self.assertEqual(len(self._run("127.0.0.1")), 1)

    def test_ignores_other_sources(self):
        self.assertEqual(len(self._run("192.168.1.102")), 0)


class TopviewTest(unittest.TestCase):
    def test_png_valid_and_points_drawn(self):
        payload = b"".join([pt(5000, 0, 0), pt(0, 5000, 1000), pt(0, 0, 0)])
        data = m.topview([payload], px=100, range_m=10.0)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pos, chunks = 8, {}
        while pos < len(data):
            n = struct.unpack(">I", data[pos:pos + 4])[0]
            chunks[data[pos + 4:pos + 8]] = data[pos + 8:pos + 8 + n]
            pos += 12 + n
        self.assertEqual(struct.unpack(">II", chunks[b"IHDR"][:8]), (100, 100))
        raw = zlib.decompress(chunks[b"IDAT"])
        self.assertEqual(len(raw), 100 * (1 + 300))
        row = 50 - int(5000 * 100 / 20000)                   # x = +5 m 畫在中心上方
        i = row * 301 + 1 + 50 * 3
        self.assertNotEqual(raw[i:i + 3], b"\x00\x00\x00")

    def test_height_colors(self):
        self.assertEqual(m.height_color(-1000), (0, 0, 255))
        self.assertEqual(m.height_color(2000)[0], 255)


if __name__ == "__main__":
    unittest.main()
