#!/usr/bin/env python3
"""Livox Mid-360 status-push observer (receive only, sends nothing to the LiDAR).

Listens for the 1 Hz status push (LiDAR port 56200 -> host 56201) and prints the
work state, power-up count, uptime, core temperature and HMS fault codes.

Usage (perception board, LiDAR powered, destination IP present on the LiDAR port):
    python3 lidar_status.py <host_ip> [seconds]
host_ip is required: the destination IP stored in the LiDAR (lidar_flow.md section 3.2).
It differs per LiDAR, so there is no default. seconds defaults to 30.

Protocol: Livox Mid-360 communication protocol (livox-wiki-en), 0x0102 info push;
keys 0x8006 cur_work_state, 0x8007 core_temp (0.01 C), 0x8008 powerup_cnt,
0x8009 local_time_now (ns), 0x8011 hms_code (uint32[8]).
Reading the state value with the table below is an inference from the doc.
"""
import socket
import struct
import sys
import time

STATES = {1: "SAMPLING", 2: "IDLE", 4: "ERROR", 5: "SELFCHECK",
          6: "MOTOR_STARTUP", 8: "UPGRADE", 9: "READY"}


def parse(d):
    if len(d) < 28 or d[0] != 0xAA or struct.unpack_from("<H", d, 8)[0] != 0x0102:
        return None
    n = struct.unpack_from("<H", d, 24)[0]
    i, kv = 28, {}
    for _ in range(n):
        k, l = struct.unpack_from("<HH", d, i)
        kv[k] = d[i + 4:i + 4 + l]
        i += 4 + l
    return kv


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print("usage: python3 lidar_status.py <host_ip> [seconds]\n"
              "  host_ip: destination IP stored in the LiDAR (lidar_flow.md section 3.2)")
        sys.exit(2)
    host = sys.argv[1]
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 30.0
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((host, 56201))
    s.settimeout(5)
    end = time.time() + seconds
    got = 0
    while time.time() < end:
        try:
            d, addr = s.recvfrom(4096)
        except socket.timeout:
            print(f"{time.strftime('%H:%M:%S')} no status push for 5 s")
            continue
        kv = parse(d)
        if not kv:
            continue
        got += 1
        st = kv.get(0x8006, b"\xff")[0]
        temp = struct.unpack("<i", kv[0x8007])[0] / 100 if 0x8007 in kv else None
        cnt = struct.unpack("<I", kv[0x8008])[0] if 0x8008 in kv else None
        up = struct.unpack("<Q", kv[0x8009])[0] / 1e9 if 0x8009 in kv else None
        hms = ([f"0x{c:08x}" for c in struct.unpack("<8I", kv[0x8011]) if c]
               if 0x8011 in kv else ["(no hms field)"])
        print(f"{time.strftime('%H:%M:%S')} from={addr[0]} state={STATES.get(st, hex(st))} "
              f"powerup_cnt={cnt} uptime={up:.0f}s temp={temp}C hms={hms or 'none'}")
    print(f"received {got} status pushes in {seconds:g} s")


if __name__ == "__main__":
    main()
