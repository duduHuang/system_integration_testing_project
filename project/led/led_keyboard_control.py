#!/usr/bin/env python3
"""Control the two TPS92200D1 LED channels from an interactive terminal."""

import argparse
import sys

from tps92200d1_pwm import DEFAULT_FREQ_HZ, PWM_MAP, TPS92200D1Driver


PINS = ("k57", "h52")
STEP = 5


def control(screen, curses, drivers):
    levels = dict.fromkeys(PINS, 0)
    selection = {ord("1"): PINS[:1], ord("2"): PINS[1:], ord("3"): PINS}
    targets = selection[ord("1")]

    for pin in PINS:
        drivers[pin] = TPS92200D1Driver(PWM_MAP[pin])

    while True:
        screen.erase()
        height, width = screen.getmaxyx()
        lines = (
            f"TPS92200D1 LED control ({DEFAULT_FREQ_HZ} Hz)",
            f"Selected: {' + '.join(targets).upper()}",
            f"LED 1 Front (K57): {levels['k57']:3d}%    LED 2 Rear (H52): {levels['h52']:3d}%",
            "1: Front   2: Rear   3: both",
            f"Up/Down: +/-{STEP}%   0: all off   Q: off and quit",
        )
        if width > 1:
            for row, line in enumerate(lines[:height]):
                screen.addnstr(row, 0, line, width - 1)
        screen.refresh()

        key = screen.getch()
        if key in (ord("q"), ord("Q")):
            return
        if key in selection:
            targets = selection[key]
            continue
        if key == ord("0"):
            for pin in PINS:
                drivers[pin].set_brightness(0)
                levels[pin] = 0
        elif key in (curses.KEY_UP, curses.KEY_DOWN):
            delta = STEP if key == curses.KEY_UP else -STEP
            for pin in targets:
                level = max(0, min(100, levels[pin] + delta))
                if level != levels[pin]:
                    drivers[pin].set_brightness(level)
                    levels[pin] = level


def main():
    parser = argparse.ArgumentParser(
        description="Adjust both Jetson LED channels from an interactive terminal."
    )
    parser.parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        parser.error("an interactive terminal is required")

    try:
        import curses
    except ImportError:
        parser.error("Python curses is required on the Jetson")

    drivers = {}
    exit_code = 0
    try:
        curses.wrapper(control, curses, drivers)
    except KeyboardInterrupt:
        exit_code = 130
    except (OSError, curses.error) as error:
        print(f"LED control error: {error}", file=sys.stderr)
        exit_code = 1
    finally:
        for pin, driver in drivers.items():
            try:
                driver.set_brightness(0)
            except OSError as error:
                print(f"Could not turn off {pin.upper()}: {error}", file=sys.stderr)
                exit_code = 1

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
