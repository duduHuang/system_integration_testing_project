#!/usr/bin/env python3

import serial
import time

PORT = "/dev/ttyACM0"
BAUDRATE = 9600


def read_a02yyuw(ser):
    """
    A02YYUW frame:
        Byte 0 : 0xFF
        Byte 1 : DATA_H
        Byte 2 : DATA_L
        Byte 3 : CHECKSUM

    Distance = DATA_H * 256 + DATA_L [mm]
    Checksum = (0xFF + DATA_H + DATA_L) & 0xFF
    """

    # 找 frame header 0xFF
    while True:
        b = ser.read(1)

        if not b:
            return None

        if b[0] == 0xFF:
            break

    # Header 後還有 3 bytes
    rest = ser.read(3)

    if len(rest) != 3:
        return None

    frame = bytes([0xFF]) + rest

    data_h = frame[1]
    data_l = frame[2]
    checksum_rx = frame[3]

    checksum_calc = (frame[0] + data_h + data_l) & 0xFF

    distance_mm = (data_h << 8) | data_l

    return {
        "raw": frame,
        "data_h": data_h,
        "data_l": data_l,
        "checksum_rx": checksum_rx,
        "checksum_calc": checksum_calc,
        "checksum_ok": checksum_rx == checksum_calc,
        "distance_mm": distance_mm,
    }


def main():

    print(f"Opening {PORT} @ {BAUDRATE} baud...")

    with serial.Serial(
        port=PORT,
        baudrate=BAUDRATE,
        bytesize=serial.EIGHTBITS,
        parity=serial.PARITY_NONE,
        stopbits=serial.STOPBITS_ONE,
        timeout=1,
        rtscts=False,
        dsrdtr=False,
        xonxoff=False,
    ) as ser:

        ser.reset_input_buffer()

        print("A02YYUW reader started")
        print("Press Ctrl+C to stop\n")

        while True:

            result = read_a02yyuw(ser)

            if result is None:
                print("Timeout: no complete frame")
                continue

            raw = result["raw"]

            # 顯示原始 UART frame
            raw_hex = " ".join(f"{b:02X}" for b in raw)

            print(
                f"RAW=[{raw_hex}]  ",
#                f"H=0x{result['data_h']:02X}  "
#                f"L=0x{result['data_l']:02X}  "
#                f"SUM=0x{result['checksum_rx']:02X}  ",
                end=""
            )

            if result["checksum_ok"]:

                mm = result["distance_mm"]

                print(
                    f"#  "
                    f"Distance={mm:4d} mm  "
                    f"({mm / 10:.1f} cm, "
                    f"{mm / 1000:.3f} m)"
                )

            else:

                print(
                    "? CHECKSUM ERROR  "
                    f"expected=0x{result['checksum_calc']:02X}"
                )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")