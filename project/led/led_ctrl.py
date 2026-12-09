#!/usr/bin/env python3
import os
import time
import argparse

PWM_CHIP = "/sys/class/pwm/pwmchip0"
PWM_CHANNEL = 0

DEFAULT_FREQ_HZ = 1000


def write_file(path, value):
    with open(path, "w") as f:
        f.write(str(value))


def ensure_exported():
    pwm_path = f"{PWM_CHIP}/pwm{PWM_CHANNEL}"

    if not os.path.exists(pwm_path):
        write_file(f"{PWM_CHIP}/export", PWM_CHANNEL)

        # 等待 sysfs 建立 pwm0
        for _ in range(50):
            if os.path.exists(pwm_path):
                break
            time.sleep(0.01)

    if not os.path.exists(pwm_path):
        raise RuntimeError(f"PWM channel export failed: {pwm_path}")

    return pwm_path


def read_int(path):
    with open(path, "r") as f:
        return int(f.read().strip())


def configure_pwm(freq_hz):
    pwm_path = ensure_exported()

    period_ns = int(1_000_000_000 / freq_hz)

    enable_path = f"{pwm_path}/enable"
    period_path = f"{pwm_path}/period"
    duty_path = f"{pwm_path}/duty_cycle"

    # Disable first
    try:
        write_file(enable_path, 0)
    except OSError:
        pass

    old_period = read_int(period_path)
    old_duty = read_int(duty_path)

    print(
        f"Current PWM state: "
        f"period={old_period} ns, "
        f"duty={old_duty} ns"
    )

    if old_period == 0:
        # Fresh PWM channel:
        # period must be initialized before duty_cycle.
        write_file(period_path, period_ns)
        write_file(duty_path, 0)

    else:
        # Existing PWM:
        # Linux requires duty_cycle <= period.
        #
        # If new period is shorter than current duty,
        # reduce duty first.
        if old_duty > period_ns:
            write_file(duty_path, 0)

        write_file(period_path, period_ns)

        # Ensure known starting duty
        write_file(duty_path, 0)

    return pwm_path, period_ns


def set_brightness(pwm_path, period_ns, brightness):
    """
    brightness: 0.0 ~ 100.0 %
    """
    brightness = max(0.0, min(100.0, brightness))

    duty_ns = int(period_ns * brightness / 100.0)

    write_file(f"{pwm_path}/duty_cycle", duty_ns)
    write_file(f"{pwm_path}/enable", 1)

    print(
        f"Brightness: {brightness:.1f}%  "
        f"Duty: {duty_ns} ns / {period_ns} ns"
    )


def disable_pwm(pwm_path):
    write_file(f"{pwm_path}/duty_cycle", 0)
    print("LED OFF")


def main():
    # The helpers above read the module-level PWM_CHIP; --chip overrides it.
    global PWM_CHIP

    parser = argparse.ArgumentParser(
        description="Jetson AGX Orin PWM LED brightness control"
    )

    parser.add_argument(
        "brightness",
        type=float,
        help="LED brightness: 0 ~ 100 percent"
    )

    parser.add_argument(
        "--freq",
        type=int,
        default=DEFAULT_FREQ_HZ,
        help="PWM frequency in Hz (default: 1000)"
    )

    parser.add_argument(
        "--chip",
        default=PWM_CHIP,
        help=(
            "PWM chip sysfs path (default: %(default)s = LED 2 Rear; "
            "LED 1 Front is /sys/class/pwm/pwmchip3)"
        ),
    )

    args = parser.parse_args()

    if not 0 <= args.brightness <= 100:
        parser.error("brightness must be between 0 and 100")

    if not os.path.isdir(args.chip):
        parser.error(f"PWM chip not found: {args.chip}")

    PWM_CHIP = args.chip

    if args.freq <= 0:
        parser.error("frequency must be > 0")

    pwm_path, period_ns = configure_pwm(args.freq)

    if args.brightness == 0:
        disable_pwm(pwm_path)
    else:
        set_brightness(
            pwm_path,
            period_ns,
            args.brightness
        )


if __name__ == "__main__":
    main()