"""camera_v4l2.py 的離線測試：不需要硬體，只用標準函式庫。

執行：python3 -m unittest test_camera_v4l2 -v   （在 camera 資料夾內）
"""
import struct
import unittest
import zlib

import camera_v4l2 as m


def frames(seqs, interval=1 / 60, size=m.FRAME_BYTES, flags=m.V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC,
           luma=120.0, digests=None, stall=None):
    out, t = [], 100.0
    for i, s in enumerate(seqs):
        if stall and i == stall[0]:
            t += stall[1]
        out.append({"sequence": s, "timestamp": t, "bytesused": size, "flags": flags,
                    "luma": luma, "digest": digests[i] if digests else f"d{i}"})
        t += interval
    return out


GOOD_FORMAT = {"width": 1920, "height": 1080, "pixelformat": "UYVY", "field": 1,
               "bytesperline": 3840, "sizeimage": 4147200}


def cams(front, rear, fmt=GOOD_FORMAT):
    return {"front": {"format": fmt, "stats": m.analyze(front)},
            "rear": {"format": fmt, "stats": m.analyze(rear)}}


class AbiTest(unittest.TestCase):
    """結構大小與 ioctl 編號要符合 aarch64 的 videodev2.h。"""

    def test_struct_sizes(self):
        self.assertEqual(m.CAPABILITY.size, 104)
        self.assertEqual(m.PIX_FORMAT.size, 48)
        self.assertEqual(m.REQBUFS.size, 20)
        self.assertEqual(m.BUFFER.size, 88)
        self.assertEqual(len(m.pack_format(1920, 1080, m.V4L2_PIX_FMT_UYVY)), 208)
        self.assertEqual(len(m.pack_streamparm(1, 60)), 204)

    def test_ioctl_numbers(self):
        self.assertEqual(m.VIDIOC_QUERYCAP, 0x80685600)
        self.assertEqual(m.VIDIOC_S_FMT, 0xC0D05605)
        self.assertEqual(m.VIDIOC_REQBUFS, 0xC0145608)
        self.assertEqual(m.VIDIOC_QUERYBUF, 0xC0585609)
        self.assertEqual(m.VIDIOC_QBUF, 0xC058560F)
        self.assertEqual(m.VIDIOC_DQBUF, 0xC0585611)
        self.assertEqual(m.VIDIOC_STREAMON, 0x40045612)
        self.assertEqual(m.VIDIOC_STREAMOFF, 0x40045613)
        self.assertEqual(m.VIDIOC_S_PARM, 0xC0CC5616)

    def test_uyvy_fourcc(self):
        self.assertEqual(m.V4L2_PIX_FMT_UYVY, 0x59565955)
        self.assertEqual(m.fourcc_str(m.V4L2_PIX_FMT_UYVY), "UYVY")

    def test_format_fields_at_union_offset_8(self):
        buf = m.pack_format(1920, 1080, m.V4L2_PIX_FMT_UYVY)
        self.assertEqual(struct.unpack_from("<I", buf, 0)[0], m.V4L2_BUF_TYPE_VIDEO_CAPTURE)
        struct.pack_into("<II", buf, 24, 3840, 4147200)          # 驅動回填 bytesperline、sizeimage
        self.assertEqual(m.unpack_format(buf), GOOD_FORMAT)

    def test_buffer_field_offsets(self):
        buf = bytearray(88)
        struct.pack_into("<I", buf, 0, 2)              # index
        struct.pack_into("<I", buf, 8, 4147200)        # bytesused
        struct.pack_into("<I", buf, 12, 0x2040)        # flags
        struct.pack_into("<qq", buf, 24, 12, 500000)   # timestamp 12.5 s
        struct.pack_into("<I", buf, 56, 77)            # sequence
        struct.pack_into("<I", buf, 64, 0x1000)        # m.offset
        struct.pack_into("<I", buf, 72, 4147200)       # length
        b = m.unpack_buffer(buf)
        self.assertEqual((b["index"], b["bytesused"], b["flags"], b["sequence"], b["offset"], b["length"]),
                         (2, 4147200, 0x2040, 77, 0x1000, 4147200))
        self.assertAlmostEqual(b["timestamp"], 12.5)

    def test_streamparm_roundtrip(self):
        p = m.unpack_streamparm(m.pack_streamparm(1, 60))
        self.assertEqual(p["timeperframe"], [1, 60])
        self.assertEqual(p["fps"], 60.0)


class AnalyzeTest(unittest.TestCase):
    def test_pass_both_cameras_60fps(self):
        status, checks = m.evaluate(cams(frames(range(1800)), frames(range(500, 2300))))
        self.assertEqual(status, "PASS", checks)

    def test_dropped_frames_counted(self):
        s = m.analyze(frames([100, 101, 104]))
        self.assertEqual((s["sequence_gaps"], s["lost_frames"]), (1, 2))

    def test_one_camera_drops_fails(self):
        rear = frames(list(range(1000)) + list(range(1003, 1800)))
        status, checks = m.evaluate(cams(frames(range(1800)), rear))
        self.assertEqual(status, "FAIL")
        self.assertTrue(checks["front: lost_frames == 0"])
        self.assertFalse(checks["rear: lost_frames == 0"])

    def test_low_fps_fails(self):
        status, checks = m.evaluate(cams(frames(range(600), interval=1 / 20), frames(range(1800))))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["front: fps >= 28.5"])

    def test_30fps_passes(self):
        status, checks = m.evaluate(cams(frames(range(900), interval=1 / 30),
                                         frames(range(900), interval=1 / 30)))
        self.assertEqual(status, "PASS", checks)
        self.assertTrue(checks["front: fps >= 28.5"])
        self.assertTrue(checks["front: max_interval_ms <= 66.7"])

    def test_stall_fails_on_max_interval(self):
        s = m.analyze(frames(range(1800), stall=(900, 0.1)))
        self.assertGreater(s["max_interval_ms"], 100)
        status, checks = m.evaluate(cams(frames(range(1800), stall=(900, 0.1)), frames(range(1800))))
        self.assertFalse(checks["front: max_interval_ms <= 66.7"])

    def test_wrong_size_and_error_frames_fail(self):
        bad = frames(range(100), size=1000)
        err = frames(range(100), flags=m.V4L2_BUF_FLAG_ERROR | m.V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC)
        _, checks = m.evaluate(cams(bad, err))
        self.assertFalse(checks["front: wrong_size_frames == 0"])
        self.assertFalse(checks["rear: error_frames == 0"])

    def test_frozen_fails(self):
        status, checks = m.evaluate(cams(frames(range(300), digests=["same"] * 300), frames(range(300))))
        self.assertEqual(status, "FAIL")
        self.assertFalse(checks["front: max_identical_run <= 10"])

    def test_black_frame_fails(self):
        _, checks = m.evaluate(cams(frames(range(300), luma=2.0), frames(range(300))))
        self.assertFalse(checks["front: 5 <= luma_mean <= 250"])

    def test_wrong_format_fails(self):
        fmt = dict(GOOD_FORMAT, height=1200, sizeimage=3840 * 1200)
        status, checks = m.evaluate(cams(frames(range(300)), frames(range(300)), fmt=fmt))
        self.assertEqual(status, "FAIL")

    def test_no_frames_fails(self):
        status, _ = m.evaluate(cams([], []))
        self.assertEqual(status, "FAIL")

    def test_monotonic_flag_reported(self):
        self.assertTrue(m.analyze(frames(range(10)))["monotonic_timestamps"])
        self.assertFalse(m.analyze(frames(range(10), flags=0))["monotonic_timestamps"])


class IdentityAndSampleTest(unittest.TestCase):
    def test_identity(self):
        self.assertTrue(m.check_identity("vi-output, tevs 14-0039", "0039"))
        self.assertTrue(m.check_identity("vi-output, tevs 15-0039", "0039"))      # 匯流排編號不同也可以
        self.assertFalse(m.check_identity("vi-output, tevs 14-003c", "0039"))     # 前後對調
        self.assertFalse(m.check_identity("vi-output, tevs 14-10039", "0039"))    # 只比對完整位址
        self.assertFalse(m.check_identity(None, "0039"))
        self.assertFalse(m.check_identity("", "0039"))
        self.assertFalse(m.check_identity("vi-output, d4xx 14-0039", "0039"))

    def test_cameras_use_stable_links(self):
        self.assertEqual([d for _, d, _ in m.CAMERAS], ["/dev/cam-front", "/dev/cam-rear"])

    def test_y_sample_takes_only_luma(self):
        # UYVY：U=10, Y=200, V=30, Y=200 重複 → 抽樣全部是 Y
        frame = bytes([10, 200, 30, 200]) * 1024
        sample = m.y_sample(frame)
        self.assertTrue(sample and set(sample) == {200})
        self.assertEqual(m.frame_luma(sample), 200.0)

    def test_digest_changes_with_content(self):
        a = m.y_sample(bytes(range(256)) * 64)
        b = m.y_sample(bytes(reversed(range(256))) * 64)
        self.assertNotEqual(m.frame_digest(a), m.frame_digest(b))


class SnapshotTest(unittest.TestCase):
    def test_uyvy_colors(self):
        # 4x2 影像：白（Y=235,U=V=128）與 limited-range 紅（Y=81,U=90,V=240）
        white = bytes([128, 235, 128, 235])
        red = bytes([90, 81, 240, 81])
        frame = (white + red) * 2
        rgb = m.uyvy_to_rgb_half(frame, width=4, height=2)
        self.assertEqual(len(rgb), 2 * 1 * 3)
        self.assertTrue(all(c >= 250 for c in rgb[0:3]))                     # 白
        r, g, b = rgb[3:6]
        self.assertTrue(r > 230 and g < 30 and b < 30, (r, g, b))             # 紅

    def test_png_is_valid(self):
        w, h = 4, 3
        rgb = bytes(range(w * h * 3))
        data = m.png_bytes(rgb, w, h)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pos, chunks = 8, {}
        while pos < len(data):
            length = struct.unpack(">I", data[pos:pos + 4])[0]
            tag = data[pos + 4:pos + 8]
            body = data[pos + 8:pos + 8 + length]
            crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
            self.assertEqual(crc, zlib.crc32(tag + body) & 0xFFFFFFFF)
            chunks[tag] = body
            pos += 12 + length
        self.assertEqual(struct.unpack(">II", chunks[b"IHDR"][:8]), (w, h))
        raw = zlib.decompress(chunks[b"IDAT"])
        self.assertEqual(len(raw), h * (1 + w * 3))
        self.assertEqual(raw[1:1 + w * 3], rgb[:w * 3])
        self.assertIn(b"IEND", chunks)


if __name__ == "__main__":
    unittest.main()
