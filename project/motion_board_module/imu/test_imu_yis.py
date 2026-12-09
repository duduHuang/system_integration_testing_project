"""imu_yis.py 的離線測試：不需要硬體，只用標準函式庫。

執行：python3 -m unittest test_imu_yis -v   （在 module_scripts 資料夾內）
"""
import math
import struct
import unittest

import imu_yis as m

# 2026-11-25 從運動板 /dev/ttyTHS0 實際擷取的 20 行資料（od -tx1 輸出）
REAL_CAPTURE_HEX = """
00 00 19 35 b5 42 2a 10 0c 83 b6 fd ff ee ad f7
ff fb 89 95 00 20 0c 70 56 fe ff 0b d7 fd ff d9
3c 02 00 40 0c ca 4f 0c 00 f4 54 d2 ff 92 c8 01
00 11 7a 59 53 3c e8 2a 10 0c 5e f8 fd ff 9c e2
f7 ff 4a 97 95 00 20 0c 24 43 03 00 ea f7 fe ff
3f 0f 04 00 40 0c df 4e 0c 00 ef 53 d2 ff 4f cc
01 00 20 21 59 53 3d e8 2a 10 0c 54 9e fd ff ae
3d f8 ff 8b 21 95 00 20 0c 0c c4 01 00 77 37 ff
ff f2 56 02 00 40 0c b8 4d 0c 00 55 55 d2 ff 6c
cf 01 00 83 6d 59 53 3e e8 2a 10 0c b7 d8 fd ff
4b 3a f8 ff 2f de 94 00 20 0c b9 ba 03 00 ca be
ff ff be 93 ff ff 40 0c fa 4d 0c 00 08 56 d2 ff
40 cf 01 00 69 02 59 53 3f e8 2a 10 0c f4 48 fe
ff 94 38 f8 ff 95 2a 95 00 20 0c b0 a8 05 00 25
bb 00 00 ef db 00 00 40 0c 3a 4e 0c 00 cb 5a d2
ff a5 ce 01 00 3a 64 59 53 40 e8 2a 10 0c 8c 14
fe ff 59 39 f8 ff b9 30 95 00 20 0c 93 ae 04 00
7d 54 00 00 d2 20 00 00 40 0c 90 4e 0c 00 09 5f
d2 ff a6 ce 01 00 2a c9 59 53 41 e8 2a 10 0c 77
e4 fd ff ac 06 f8 ff dd ed 94 00 20 0c e6 3f 03
"""
REAL = bytes.fromhex(REAL_CAPTURE_HEX.replace("\n", " "))


def packet(tid, acc=(0, 0, 9_800_000), gyro=(0, 0, 0), euler=(1_000_000, -2_000_000, 3_000_000)):
    payload = (bytes([m.TAG_ACC, 12]) + struct.pack("<iii", *acc)
               + bytes([m.TAG_GYRO, 12]) + struct.pack("<iii", *gyro)
               + bytes([m.TAG_EULER, 12]) + struct.pack("<iii", *euler))
    body = struct.pack("<H", tid) + bytes([len(payload)]) + payload
    c1 = c2 = 0
    for b in body:
        c1 = (c1 + b) & 0xFF
        c2 = (c2 + c1) & 0xFF
    return m.HEADER + body + bytes([c1, c2])


def rows_from(decoder, data, t=0.0):
    return [m.make_row(t, tid, p) for tid, p in decoder.feed(data)]


class RealCaptureTest(unittest.TestCase):
    def test_real_frames_decode_without_checksum_failures(self):
        d = m.YisDecoder()
        rows = rows_from(d, REAL)
        self.assertEqual(len(rows), 5)
        self.assertEqual(d.checksum_failures, 0)
        self.assertEqual([r["tid"] for r in rows], [0xE83C, 0xE83D, 0xE83E, 0xE83F, 0xE840])
        first = rows[0]
        self.assertAlmostEqual(first["acc"][2], 9.804, places=2)    # z 軸接近重力
        self.assertAlmostEqual(first["euler"][0], 0.807, places=2)
        self.assertAlmostEqual(first["euler"][1], -2.993, places=2)
        self.assertTrue(all(r["acc"] and r["gyro"] and r["euler"] for r in rows))

    def test_real_frames_fed_byte_by_byte(self):
        d = m.YisDecoder()
        rows = []
        for i in range(len(REAL)):
            rows += rows_from(d, REAL[i:i + 1])
        self.assertEqual(len(rows), 5)
        self.assertEqual(d.checksum_failures, 0)


class DecoderTest(unittest.TestCase):
    def test_garbage_before_first_packet_is_sync_not_failure(self):
        # 開頭的雜訊裡剛好有 59 53，校驗不會對；這發生在對齊前，不能算校驗失敗
        noise = b"\x59\x53\x00\x00\x05" + b"\x11" * 10
        d = m.YisDecoder()
        rows = rows_from(d, noise + packet(1) + packet(2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(d.checksum_failures, 0)
        self.assertGreaterEqual(d.sync_discards, 1)

    def test_corruption_after_sync_counts_as_checksum_failure(self):
        bad = bytearray(packet(2))
        bad[-1] ^= 0xFF
        d = m.YisDecoder()
        rows = rows_from(d, packet(1) + bytes(bad) + packet(3))
        self.assertEqual([r["tid"] for r in rows], [1, 3])
        self.assertEqual(d.checksum_failures, 1)

    def test_truncated_tlv_is_payload_error(self):
        self.assertIsNone(m.parse_payload(bytes([m.TAG_EULER, 12, 1, 2, 3])))
        self.assertIsNone(m.make_row(0.0, b"\x01\x00", bytes([m.TAG_EULER, 12, 1])))


def noisy_packet(i, tid=None, acc_z=9_806_650, euler=(800_000, -3_000_000, 120_000), gyro=(0, 0, 0)):
    """模擬靜止時的真實資料：每幀有微小雜訊，不會完全相同。"""
    n = i % 7
    return packet(i % (m.TID_MAX + 1) if tid is None else tid,
                  acc=(-130_000 + n, -510_000 - n, acc_z + n),
                  gyro=tuple(g + n for g in gyro),
                  euler=tuple(e + n for e in euler))


def build_summary(count=2000, interval=0.005, make=noisy_packet, corrupt=0, start=0, mutate=None):
    d = m.YisDecoder()
    rows = []
    for i in range(count):
        rows += rows_from(d, make(start + i), t=i * interval)
    if mutate:
        mutate(rows)
    d.checksum_failures += corrupt
    return m.summarize(rows, d, 0, count * interval, 0, baud=115200)


class EvaluateTest(unittest.TestCase):
    def test_pass_at_200hz_for_10s(self):
        summary = build_summary()
        status, checks = m.evaluate(summary)
        self.assertEqual(status, "PASS", checks)
        self.assertEqual(summary["lost_frames"], 0)
        self.assertAlmostEqual(summary["observed_rate_hz"], 200.0, delta=0.5)
        self.assertAlmostEqual(summary["acc_norm_mean"], math.sqrt(0.13**2 + 0.51**2 + 9.80665**2), places=3)
        self.assertEqual(summary["payload_layouts"], [["0x10", "0x20", "0x40"]])
        # 49 bytes × 200 幀/秒 × 10 bit ÷ 115200 ≈ 85%
        self.assertAlmostEqual(summary["uart_load_pct"], 85.1, delta=0.2)

    def test_fail_when_span_too_short(self):
        status, checks = m.evaluate(build_summary(count=100))   # 只有 0.5 秒
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks[f"span_s >= {m.MIN_SPAN_S}"])

    def test_fail_when_euler_missing(self):
        def drop_euler(rows):
            for r in rows[::2]:
                r["euler"] = None
        status, checks = m.evaluate(build_summary(mutate=drop_euler))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["incomplete_samples == 0"])

    def test_fail_on_checksum_failure(self):
        status, checks = m.evaluate(build_summary(corrupt=1))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["checksum_failures == 0"])

    def test_fail_with_no_data(self):
        summary = m.summarize([], m.YisDecoder(), 0, 10.0, 0)
        status, _ = m.evaluate(summary)
        self.assertEqual(status, "FAIL")

    def test_frozen_data_fails(self):
        # 每幀數值完全相同：感測器卡住，不可信
        status, checks = m.evaluate(build_summary(make=lambda i: packet(i)))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks[f"max_identical_run <= {m.DEFAULT_CFG['max_identical_run']}"])

    def test_euler_out_of_range_fails(self):
        status, checks = m.evaluate(build_summary(
            make=lambda i: noisy_packet(i, euler=(95_000_000, 0, 0))))   # pitch 95°，超過 ±90
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["euler_out_of_range == 0"])

    def test_low_rate_fails(self):
        status, checks = m.evaluate(build_summary(count=1000, interval=0.01))   # 100 Hz
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks[f"observed_rate_hz >= {m.DEFAULT_CFG['min_rate_hz']:g}"])

    def test_long_host_interval_fails(self):
        def stall(rows):
            for r in rows[1000:]:
                r["t"] += 0.2                     # 中間卡住 200 ms
        summary = build_summary(mutate=stall)
        status, checks = m.evaluate(summary)
        self.assertEqual(status, "FAIL")
        self.assertGreater(summary["host_max_interval_ms"], 200)

    def test_static_checks(self):
        tilted = build_summary(make=lambda i: noisy_packet(i, acc_z=5_000_000))   # |acc| 約 5，不合理
        self.assertEqual(m.evaluate(tilted)[0], "FAIL")
        self.assertEqual(m.evaluate(tilted, {"static": False})[0], "PASS")   # --moving 時不檢查
        spinning = build_summary(make=lambda i: noisy_packet(i, gyro=(0, 0, 10_000_000)))   # 10 °/s
        self.assertEqual(m.evaluate(spinning)[0], "FAIL")


class SequenceTest(unittest.TestCase):
    def summary_of(self, tids):
        d = m.YisDecoder()
        rows = rows_from(d, b"".join(noisy_packet(i, tid=t) for i, t in enumerate(tids)))
        return m.summarize(rows, d, 0, 1.0, 0)

    def test_gap_counts_lost_frames(self):
        s = self.summary_of([1, 2, 5])
        self.assertEqual((s["sequence_gaps"], s["lost_frames"]), (1, 2))
        self.assertFalse(m.evaluate(s)[1]["lost_frames == 0"])

    def test_wrap_at_60000_is_not_a_gap(self):
        # 手冊：TID 最大 60000；繞回後從 0 或 1 開始都接受
        for tids in ([59999, 60000, 0, 1], [59999, 60000, 1, 2]):
            s = self.summary_of(tids)
            self.assertEqual((s["sequence_gaps"], s["lost_frames"], s["tid_wraps_observed"]), (0, 0, 1), tids)

    def test_gap_across_wrap(self):
        s = self.summary_of([59990, 5])     # 漏掉 59991..60000、0..4
        self.assertEqual(s["lost_frames"], 15)

    def test_tid_above_60000_is_out_of_range(self):
        s = self.summary_of([0xFFFE, 0xFFFF])
        self.assertEqual(s["tid_out_of_range"], 2)

    def test_garbage_between_frames_after_sync(self):
        d = m.YisDecoder()
        rows_from(d, noisy_packet(1) + b"\x00\x11\x22" + noisy_packet(2))
        self.assertEqual(d.skipped_after_sync, 3)
        self.assertEqual(d.checksum_failures, 0)


if __name__ == "__main__":
    unittest.main()
