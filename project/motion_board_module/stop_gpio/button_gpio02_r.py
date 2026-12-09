#!/usr/bin/env python3

import time
import gpiod
from gpiod.line import Direction, Value

CHIP = "/dev/gpiochip0"
LINE = 98

with gpiod.request_lines(
    CHIP,
    consumer="gpio02-monitor",
    config={
        LINE: gpiod.LineSettings(
            direction=Direction.INPUT
        )
    },
) as request:

    print("Monitoring GPIO02")
    print("SOM Pin 124 -> PAC.05 -> /dev/gpiochip0 line 98")
    print("Press Ctrl+C to stop")

    last = None

    try:
        while True:
            value = request.get_value(LINE)

            gpio_value = 1 if value == Value.ACTIVE else 0

            if gpio_value != last:
                print(f"GPIO02 = {gpio_value}")
                last = gpio_value

            time.sleep(0.01)

    except KeyboardInterrupt:
        print("\nStopped")