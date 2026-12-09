#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
BMS SOC / Total Voltage Logger

透過 SocketCAN 接收 BMS 資料，每隔指定秒數記錄：
    - UTC 時間
    - SOC (%)
    - 總電壓 (V)

預設：
    CAN interface : can0
    Sampling      : 60 seconds
    Output        : bms_log.csv

CAN ID:
    0x87 : Start command
    0x86 : Stop command
    0x1A : Pack voltage, raw unit mV
    0xCB : SOC, raw value * 0.1 %
"""

import argparse
import csv
import os
import socket
import struct
import sys
import time

from datetime import datetime, timezone


# Linux SocketCAN constants
CAN_EFF_FLAG = 0x80000000
CAN_EFF_MASK = 0x1FFFFFFF

# struct can_frame: can_id, can_dlc, padding, data[8]
CAN_FRAME_FORMAT = "=IB3x8s"
CAN_FRAME_SIZE = struct.calcsize(CAN_FRAME_FORMAT)

# BMS CAN IDs
CAN_ID_START = 0x87
CAN_ID_STOP = 0x86
CAN_ID_VOLTAGE = 0x1A
CAN_ID_SOC = 0xCB


def utc_timestamp():
    """取得 ISO-8601 UTC 時間，格式例如 2026-10-15T03:00:00Z。"""
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def u16be(data):
    """將前兩個 byte 以 Big-endian 方式轉換為 unsigned 16-bit 整數。"""
    return (data[0] << 8) | data[1]


def send_can_command(can_socket, can_id):
    """傳送 Extended CAN frame，資料區為 8 個 0。"""
    data = bytes(8)

    frame = struct.pack(
        CAN_FRAME_FORMAT,
        CAN_EFF_FLAG | (can_id & CAN_EFF_MASK),
        8,
        data,
    )

    can_socket.send(frame)


def decode_can_frame(frame):
    """
    解析 CAN frame。

    回傳：
        ("soc_pct", value)
        ("pack_voltage_v", value)
        None
    """
    if len(frame) < CAN_FRAME_SIZE:
        return None

    can_id_raw, dlc, data = struct.unpack(
        CAN_FRAME_FORMAT, frame[:CAN_FRAME_SIZE]
    )

    # 本程式只處理 Extended CAN ID
    if not (can_id_raw & CAN_EFF_FLAG):
        return None

    can_id = can_id_raw & CAN_EFF_MASK

    if dlc < 2:
        return None

    raw_value = u16be(data)

    if can_id == CAN_ID_VOLTAGE:
        # 原始值為 mV，轉換為 V
        voltage_v = raw_value / 1000.0
        return ("pack_voltage_v", voltage_v)

    if can_id == CAN_ID_SOC:
        # 原始值每單位代表 0.1%
        soc_pct = raw_value * 0.1
        return ("soc_pct", soc_pct)

    return None


def main():
    parser = argparse.ArgumentParser(
        description="Log BMS SOC and total voltage to CSV."
    )

    parser.add_argument(
        "--interface",
        default="can0",
        help="SocketCAN interface (default: can0)",
    )

    parser.add_argument(
        "--interval",
        type=float,
        default=60.0,
        help="Sampling interval in seconds (default: 60)",
    )

    parser.add_argument(
        "--output",
        default="bms_log.csv",
        help="Output CSV file (default: bms_log.csv)",
    )

    args = parser.parse_args()

    if args.interval <= 0:
        print("Error: --interval must be greater than 0.", file=sys.stderr)
        return 1

    # 建立輸出目錄（若有指定目錄）
    output_path = os.path.abspath(args.output)
    output_dir = os.path.dirname(output_path)
    os.makedirs(output_dir, exist_ok=True)

    # 最新收到的數值
    latest_soc = None
    latest_voltage = None

    can_socket = None

    try:
        # 開啟 CSV，採用 append 模式
        with open(
            output_path,
            "a",
            newline="",
            encoding="utf-8",
        ) as csv_file:

            fieldnames = [
                "timestamp_utc",
                "soc_pct",
                "pack_voltage_v",
            ]

            writer = csv.DictWriter(
                csv_file,
                fieldnames=fieldnames,
            )

            # 只有新檔案才寫入標題
            if os.path.getsize(output_path) == 0:
                writer.writeheader()
                csv_file.flush()

            # 建立 SocketCAN socket
            can_socket = socket.socket(
                socket.PF_CAN,
                socket.SOCK_RAW,
                socket.CAN_RAW,
            )

            can_socket.bind((args.interface,))
            can_socket.settimeout(0.2)

            # 要求 BMS 開始傳送資料
            send_can_command(can_socket, CAN_ID_START)

            print(f"CAN interface : {args.interface}")
            print(f"Sampling      : {args.interval} seconds")
            print(f"Output CSV    : {output_path}")
            print("Waiting for BMS data. Press Ctrl+C to stop.")

            # 第一筆紀錄會在第一個 interval 到期時寫入
            next_sample = time.monotonic() + args.interval

            while True:
                # 接收 CAN frame
                try:
                    frame = can_socket.recv(CAN_FRAME_SIZE)
                    decoded = decode_can_frame(frame)

                    if decoded is not None:
                        key, value = decoded

                        if key == "soc_pct":
                            latest_soc = value

                        elif key == "pack_voltage_v":
                            latest_voltage = value

                except socket.timeout:
                    pass

                # 到達記錄時間
                now = time.monotonic()

                if now >= next_sample:
                    timestamp = utc_timestamp()

                    row = {
                        "timestamp_utc": timestamp,
                        "soc_pct": (
                            f"{latest_soc:.1f}"
                            if latest_soc is not None
                            else ""
                        ),
                        "pack_voltage_v": (
                            f"{latest_voltage:.3f}"
                            if latest_voltage is not None
                            else ""
                        ),
                    }

                    writer.writerow(row)

                    # 確保資料寫入磁碟
                    csv_file.flush()
                    os.fsync(csv_file.fileno())

                    print(
                        f"[{timestamp}] "
                        f"SOC={row['soc_pct'] or 'N/A'}%  "
                        f"Voltage={row['pack_voltage_v'] or 'N/A'} V"
                    )

                    # 避免系統延遲後連續補寫多筆
                    next_sample += args.interval

                    if next_sample <= now:
                        next_sample = now + args.interval

    except KeyboardInterrupt:
        print("\nStopping BMS logger...")

    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    finally:
        if can_socket is not None:
            # 嘗試通知 BMS 停止傳送
            try:
                send_can_command(can_socket, CAN_ID_STOP)
            except OSError:
                pass

            can_socket.close()

        print("BMS logger stopped.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
