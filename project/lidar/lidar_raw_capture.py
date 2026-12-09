#!/usr/bin/env python3
"""Livox Mid-360 原始封包擷取（只接收，不送任何封包給 LiDAR）。

把點雲（56301）與 IMU（56401）的原始 UDP 內容存檔，供離線分析封包格式與 CRC。

Usage (perception board, LiDAR in SAMPLING, destination IP present on the LiDAR port):
    python3 lidar_raw_capture.py <host_ip> <lidar_ip> [point_packets] [imu_packets]
host_ip (destination IP stored in the LiDAR) and lidar_ip are required; both differ
per LiDAR (lidar_flow.md section 3.2), so there are no defaults.
Defaults: 300 point-cloud packets, 100 IMU packets.
Output: ~/lidar-raw-<UTC>.bin
  format: repeated [port u16][length u16][payload], little-endian
"""
import datetime
import select
import socket
import struct
import sys
import zlib
from pathlib import Path


def main():
    if len(sys.argv) < 3 or sys.argv[1] in ("-h", "--help"):
        print("usage: python3 lidar_raw_capture.py <host_ip> <lidar_ip> [point_packets] [imu_packets]\n"
              "  host_ip : destination IP stored in the LiDAR (lidar_flow.md section 3.2)\n"
              "  lidar_ip: the LiDAR's own IP")
        sys.exit(2)
    host, lidar = sys.argv[1], sys.argv[2]
    want = {56301: int(sys.argv[3]) if len(sys.argv) > 3 else 300,
            56401: int(sys.argv[4]) if len(sys.argv) > 4 else 100}
    socks = {}
    for port in want:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind((host, port))
        s.setblocking(False)
        socks[s.fileno()] = (port, s)
    got = {p: [] for p in want}
    end = datetime.datetime.now().timestamp() + 15
    while any(len(got[p]) < want[p] for p in want) and datetime.datetime.now().timestamp() < end:
        ready, _, _ = select.select(list(socks), [], [], 1.0)
        for fd in ready:
            port, s = socks[fd]
            try:
                data, addr = s.recvfrom(2048)
            except BlockingIOError:
                continue
            if addr[0] == lidar and len(got[port]) < want[port]:
                got[port].append(data)
    name = Path.home() / f"lidar-raw-{datetime.datetime.now(datetime.timezone.utc):%Y%m%dT%H%M%SZ}.bin"
    with name.open("wb") as f:
        for port, pkts in got.items():
            for d in pkts:
                f.write(struct.pack("<HH", port, len(d)) + d)
    for port, pkts in got.items():
        print(f"port {port}: {len(pkts)} packets")
        for d in pkts[:3]:
            hdr = d[:36]
            crc = struct.unpack_from("<I", d, 24)[0]
            print(f"  len={len(d)} header={hdr.hex()} crc_field=0x{crc:08x} "
                  f"crc32[28:]=0x{zlib.crc32(d[28:]) & 0xFFFFFFFF:08x} crc32[36:]=0x{zlib.crc32(d[36:]) & 0xFFFFFFFF:08x}")
    print(f"saved {name}")


if __name__ == "__main__":
    main()
