#!/usr/bin/env python3

import argparse
import subprocess
import sys
import time

import gpiod
from gpiod.line import Direction, Value


GPIO_MAP = {
    "GPIO08": {
        "line_name": "PBB.01",
        "header_pin": 16,
    },
    "GPIO09": {
        "line_name": "PBB.00",
        "header_pin": 32,
    },
}
# GPIO35 (PH.00, J30 pin 18) drives the buzzer and was removed from this tool on
# 2026-12-08, together with the "test" mode that pulsed every GPIO in GPIO_MAP.
# Do not add either back.


def gpiofind(line_name):
    result = subprocess.run(
        ["gpiofind", line_name],
        text=True,
        capture_output=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"gpiofind failed for {line_name}: "
            f"{result.stderr.strip()}"
        )

    parts = result.stdout.strip().split()

    if len(parts) != 2:
        raise RuntimeError(
            f"Unexpected gpiofind output: "
            f"{result.stdout!r}"
        )

    chip_name = parts[0]
    offset = int(parts[1])

    return chip_name, offset


def resolve_gpio(name):
    name = name.upper()

    if name not in GPIO_MAP:
        raise ValueError(f"Unsupported GPIO: {name}")

    info = GPIO_MAP[name]

    chip_name, offset = gpiofind(
        info["line_name"]
    )

    return {
        "name": name,
        "line_name": info["line_name"],
        "header_pin": info["header_pin"],
        "chip_name": chip_name,
        "offset": offset,
    }


def show_info():
    print("Jetson AGX Orin GPIO mapping")
    print("=" * 70)

    for name in GPIO_MAP:
        try:
            gpio = resolve_gpio(name)

            print(
                f"{gpio['name']}: "
                f"J30 pin {gpio['header_pin']}, "
                f"{gpio['line_name']}, "
                f"{gpio['chip_name']} "
                f"line {gpio['offset']}"
            )

        except Exception as e:
            print(f"{name}: ERROR: {e}")


def request_output(gpio, high):
    chip_path = f"/dev/{gpio['chip_name']}"
    offset = gpio["offset"]

    value = (
        Value.ACTIVE if high
        else Value.INACTIVE
    )

    request = gpiod.request_lines(
        chip_path,
        consumer="lidar-pwr",
        config={
            offset: gpiod.LineSettings(
                direction=Direction.OUTPUT,
                output_value=value,
            )
        },
    )

    return request


def hold_gpio(name, high):
    gpio = resolve_gpio(name)

    print(
        f"{gpio['name']}: "
        f"J30 pin {gpio['header_pin']}, "
        f"{gpio['line_name']} "
        f"-> {'HIGH' if high else 'LOW'}"
    )

    request = None

    try:
        request = request_output(gpio, high)

        print("GPIO requested successfully.")
        print(
            f"GPIO output: "
            f"{'HIGH' if high else 'LOW'}"
        )
        print("Press Ctrl+C to release GPIO.")

        while True:
            time.sleep(1.0)

    finally:
        if request is not None:
            request.release()
            print("GPIO released.")


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Jetson AGX Orin GPIO08 / "
            "GPIO09 manual control "
            "for libgpiod 2.x. "
            "Do not use while lidar-power.service is running."
        )
    )

    parser.add_argument(
        "target",
        choices=[
            "GPIO08",
            "GPIO09",
            "info",
        ],
    )

    parser.add_argument(
        "state",
        nargs="?",
        choices=[
            "high",
            "low",
            "1",
            "0",
        ],
    )

    args = parser.parse_args()

    if args.target == "info":
        show_info()
        return

    if args.state is None:
        parser.error(
            "state required: high or low"
        )

    high = args.state in (
        "high",
        "1",
    )

    hold_gpio(
        args.target,
        high,
    )


if __name__ == "__main__":
    try:
        main()

    except KeyboardInterrupt:
        print("\nGPIO released.")

    except Exception as e:
        print(
            f"[ERROR] {e}",
            file=sys.stderr,
        )
        sys.exit(1)
