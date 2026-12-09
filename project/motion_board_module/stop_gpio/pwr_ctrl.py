#!/usr/bin/env python3

import time
import gpiod
from gpiod.line import Direction, Value

CHIP = "/dev/gpiochip1"
LINE = 12

with gpiod.request_lines(
    CHIP,
    consumer="gpio03-output",
    config={
        LINE: gpiod.LineSettings(
            direction=Direction.OUTPUT,
            output_value=Value.INACTIVE,
        )
    },
) as request:

    last = None

    try:
        while True:
            value = request.set_value(LINE, Value.INACTIVE)

            gpio_value = 1 if value == Value.ACTIVE else 0

            print(f"GPIO03 = LOW")

            time.sleep(1)

    except KeyboardInterrupt:
        print("\nStopped")