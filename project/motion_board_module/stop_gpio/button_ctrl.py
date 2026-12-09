#!/usr/bin/env python3

import time
import gpiod
from gpiod.line import Direction, Value

# GPIO2
GPIO2_CHIP = "/dev/gpiochip0"
GPIO2_LINE = 98      # SOM Pin124 -> GPIO02 -> PP.06

# GPIO3 / GPIO4
GPIO34_CHIP = "/dev/gpiochip1"
GPIO3_LINE = 12      # SOM Pin126 -> GPIO03 -> PCC.00 -> Output
GPIO4_LINE = 13      # SOM Pin127 -> GPIO04 -> PCC.01 -> Input


with gpiod.request_lines(
    GPIO2_CHIP,
    consumer="gpio02-monitor",
    config={
        GPIO2_LINE: gpiod.LineSettings(
            direction=Direction.INPUT
        )
    },
) as gpio2_req, gpiod.request_lines(
    GPIO34_CHIP,
    consumer="gpio34-test",
    config={
        GPIO3_LINE: gpiod.LineSettings(
            direction=Direction.OUTPUT,
            output_value=Value.INACTIVE
        ),
        GPIO4_LINE: gpiod.LineSettings(
            direction=Direction.INPUT
        ),
    },
) as gpio34_req:

    print("GPIO monitor started")
    print("GPIO02: SOM Pin124 -> PP.06 -> gpiochip0 line 98")
    print("GPIO03: SOM Pin126 -> PCC.00 -> gpiochip1 line 12 OUT")
    print("GPIO04: SOM Pin127 -> PCC.01 -> gpiochip1 line 13 IN")
    print("Press Ctrl+C to stop")

    output_state = 0
    last_gpio2 = None
    last_gpio4 = None

    next_toggle = time.monotonic()

    try:
        while True:
            now = time.monotonic()

            # GPIO3 switch per sec
            if now >= next_toggle:
                output_state = 1 - output_state

                gpio34_req.set_value(
                    GPIO3_LINE,
                    Value.ACTIVE if output_state else Value.INACTIVE
                )

                next_toggle += 1.0
                
            print(f"GPIO03 OUT = {output_state}")

            # r GPIO2
            gpio2_value = gpio2_req.get_value(GPIO2_LINE)
            gpio2_state = 1 if gpio2_value == Value.ACTIVE else 0

#            if gpio2_state != last_gpio2:
            print(f"GPIO02 IN  = {gpio2_state}")
            last_gpio2 = gpio2_state

            # w GPIO4
            gpio4_value = gpio34_req.get_value(GPIO4_LINE)
            gpio4_state = 1 if gpio4_value == Value.ACTIVE else 0

#            if gpio4_state != last_gpio4:
            print(f"GPIO04 IN  = {gpio4_state}")
            last_gpio4 = gpio4_state
            
            print(f"================================")
            time.sleep(0.01)

    except KeyboardInterrupt:
        print("\nStopped")