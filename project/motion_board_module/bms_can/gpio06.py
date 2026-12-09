#!/usr/bin/env python3

import sys
import time
import gpiod
from gpiod.line import Direction, Value


GPIO_CHIP = "/dev/gpiochip1"
GPIO_LINE = 15


def set_gpio(level):

    value = Value.ACTIVE if level else Value.INACTIVE

    config = {
        GPIO_LINE: gpiod.LineSettings(
            direction=Direction.OUTPUT,
            output_value=value,
        )
    }

    with gpiod.request_lines(
        GPIO_CHIP,
        consumer="gpio06-control",
        config=config,
    ) as request:

        print(
            f"GPIO06 / SOM pin 130 / line {GPIO_LINE} "
            f"set to {'HIGH' if level else 'LOW'}"
        )

        # 保持一小段時間
        time.sleep(0.2)


def main():

    if len(sys.argv) != 2:
        print(
            f"Usage:\n"
            f"  sudo -E python3 {sys.argv[0]} high\n"
            f"  sudo -E python3 {sys.argv[0]} low"
        )
        sys.exit(1)

    cmd = sys.argv[1].lower()

    if cmd in ("high", "1"):
        set_gpio(1)

    elif cmd in ("low", "0"):
        set_gpio(0)

    else:
        print("Invalid argument. Use high / low / 1 / 0")
        sys.exit(1)
    
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()