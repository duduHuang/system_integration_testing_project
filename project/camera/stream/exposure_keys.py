#!/usr/bin/env python3

"""@brief Adjust AR0234 exposure from the keyboard, in auto or manual mode.

@details Runs on the perception board in an SSH terminal, next to the
camera-stream viewer, and calls VizionSDK ``vizion-ctl`` for every change.

Auto mode (``exposure_mode=1``): arrows change ``brightness`` (auto-exposure
target, -10..10) and ``backlight`` (backlight compensation, -150..150).
Manual mode (``exposure_mode=0``, confirmed 2026-12-02 on 10.8.140.110): arrows
change ``exposure_time`` (microseconds, capped at 33333 so 30 fps holds) and
``exposure_gain`` (1..255). Uses only Python's standard library.

Writes live camera controls only. Never calls ``--set-osp`` and never touches
``exposure_min_time``/``exposure_max_time``. Whether a live ``-s`` survives a
power cycle while OSP is ENABLED_AND_SAVE is unconfirmed, so the start values
are printed on entry and on exit for manual restore.
"""

import argparse
import os
import re
import select
import shlex
import subprocess
import sys
import termios
import tty

AUTO, MANUAL = 1, 0
LIMITS = {
    "brightness": (-10, 10),
    "backlight": (-150, 150),
    "exposure_time": (1, 33333),  # one frame at 30 fps; longer drops fps
    "exposure_gain": (1, 255),
}
AUTO_CONTROLS = ("brightness", "backlight")
MANUAL_CONTROLS = ("exposure_time", "exposure_gain")
FACTORY = {"brightness": 0, "backlight": 10}  # default= in vizion-ctl -g --all
HELP = """\
Keys (the arrows act on the current mode):
               AUTO mode                    MANUAL mode
  Up / Down    brightness +1 / -1           exposure_time +step / -step
  W / S        brightness +5 / -5           exposure_time +5*step / -5*step
  Right / Left backlight +step / -step      exposure_gain +1 / -1
  D / A        backlight +5*step / -5*step  exposure_gain +5 / -5
  (w s d a work like Up Down Right Left)
  t            toggle AUTO <-> MANUAL exposure
  i            refresh the readout
  r            restore the mode and values read at start
  f            factory: AUTO, brightness 0, backlight 10
  h            show this help
  q / Ctrl-C   quit (settings stay as they are)"""


class VizionError(RuntimeError):
    """@brief vizion-ctl failed or printed output that could not be parsed."""


def vizion(device: str, *args: str) -> str:
    """@brief Run one vizion-ctl command and return its combined output.

    @param device SDK device index (0 = /dev/video0 on the inspected boards).
    @param args Remaining vizion-ctl arguments.
    @return Combined stdout and stderr.
    @throws VizionError On nonzero exit, an SDK error line, or a timeout.
    @throws OSError If vizion-ctl cannot be launched.
    """
    command = ["vizion-ctl", "-d", device, *args]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired as exc:
        raise VizionError(f"Timed out: {shlex.join(command)}") from exc
    if result.returncode or re.search(
        r"(?im)^\s*(?:error\s*:|.*\[error\])", result.stdout
    ):
        raise VizionError(
            f"Failed: {shlex.join(command)}\n{result.stdout.strip()}"
        )
    return result.stdout


def get(device: str, name: str) -> int:
    """@brief Read one integer control, e.g. "Info: brightness: 3".

    @throws VizionError If the value cannot be found in the output.
    """
    output = vizion(device, "-g", name)
    match = re.search(
        rf"\b{name}\s*:\s*(?:(-?[0-9]+)\b|[^\n]*\((-?[0-9]+)\))", output
    )
    if not match:
        raise VizionError(f"Cannot parse {name} from:\n{output.strip()}")
    return int(match.group(1) or match.group(2))


def put(device: str, name: str, value: int) -> int:
    """@brief Write a value (clamped when limited) and return the read-back."""
    if name in LIMITS:
        low, high = LIMITS[name]
        value = max(low, min(high, value))
    vizion(device, "-s", f"{name}={value}")
    return get(device, name)


def read_keys(fd: int) -> list[str]:
    """@brief Block for a key, then drain keys already typed.

    @return Key names; arrows become "up", "down", "left", "right".
    @details Draining lets held-down keys collapse into one vizion-ctl call.
    """
    data = os.read(fd, 64)
    while select.select([fd], [], [], 0.05)[0]:
        chunk = os.read(fd, 64)
        if not chunk:
            break
        data += chunk
    keys = []
    arrows = {b"A": "up", b"B": "down", b"C": "right", b"D": "left"}
    i = 0
    while i < len(data):
        if data[i:i + 2] in (b"\x1b[", b"\x1bO") and i + 2 < len(data):
            keys.append(arrows.get(data[i + 2:i + 3], ""))
            i += 3
            continue
        keys.append(chr(data[i]))
        i += 1
    return keys


class Session:
    """@brief Camera state for one device and the key actions on it."""

    def __init__(self, device: str, backlight_step: int, time_step: int):
        """@brief Read the start state.

        @throws VizionError If any control cannot be read.
        """
        self.device = device
        self.backlight_step = backlight_step
        self.time_step = time_step
        self.mode = get(device, "exposure_mode")
        self.values = {name: get(device, name) for name in LIMITS}
        self.start_mode = self.mode
        self.start = dict(self.values)

    def bindings(self) -> dict:
        """@brief Map value keys to (control, delta) for the current mode."""
        if self.mode == MANUAL:
            t = self.time_step
            up, big, right = ("exposure_time", t), 5 * t, ("exposure_gain", 1)
            names, side_big = ("exposure_time", "exposure_gain"), 5
        else:
            b = self.backlight_step
            up, big, right = ("brightness", 1), 5, ("backlight", b)
            names, side_big = ("brightness", "backlight"), 5 * b
        return {
            "up": up, "w": up, "down": (names[0], -up[1]),
            "s": (names[0], -up[1]),
            "W": (names[0], big), "S": (names[0], -big),
            "right": right, "d": right, "left": (names[1], -right[1]),
            "a": (names[1], -right[1]),
            "D": (names[1], side_big), "A": (names[1], -side_big),
        }

    def apply(self, deltas: dict) -> None:
        """@brief Write accumulated deltas, one vizion-ctl call per control."""
        changed = False
        for name, delta in deltas.items():
            if not delta:
                continue
            try:
                self.values[name] = put(
                    self.device, name, self.values[name] + delta
                )
                changed = True
            except (VizionError, OSError) as exc:
                print(exc)
        if changed:
            self.show()

    def set_mode(self, mode: int) -> None:
        """@brief Switch exposure mode and refresh the values it unlocks."""
        try:
            self.mode = put(self.device, "exposure_mode", mode)
        except (VizionError, OSError) as exc:
            print(exc)
            return
        self.show()

    def restore(self, mode: int, values: dict) -> None:
        """@brief Set a mode and the values that are writable in it.

        @details Manual time/gain are only writable in manual mode, and auto
        brightness/backlight are only meaningful in auto mode.
        """
        self.set_mode(mode)
        names = MANUAL_CONTROLS if mode == MANUAL else AUTO_CONTROLS
        self.apply({
            name: values[name] - self.values[name]
            for name in names if name in values
        })

    def show(self) -> None:
        """@brief Print the mode and the live values for it."""
        try:
            for name in MANUAL_CONTROLS:
                self.values[name] = get(self.device, name)
        except (VizionError, OSError) as exc:
            print(f"readout failed: {exc}")
        v = self.values
        if self.mode == MANUAL:
            print(f"[MANUAL] exposure_time {v['exposure_time']:>6} us   "
                  f"exposure_gain {v['exposure_gain']:>3}")
        else:
            print(f"[AUTO  ] brightness {v['brightness']:>3}   "
                  f"backlight {v['backlight']:>4}   "
                  f"(AE chose exposure_time {v['exposure_time']} us, "
                  f"gain {v['exposure_gain']})")


def main() -> int:
    """@brief Parse arguments, show state, and run the key loop.

    @return 0 on normal exit, 1 if the camera cannot be read at start.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-d", "--device", default="0",
        help="vizion-ctl device index (default 0 = /dev/video0)",
    )
    parser.add_argument(
        "--backlight-step", type=int, default=5,
        help="backlight change per Left/Right key in AUTO (default 5)",
    )
    parser.add_argument(
        "--time-step", type=int, default=1000,
        help="exposure_time change in us per Up/Down key in MANUAL "
        "(default 1000)",
    )
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.error("needs an interactive terminal (run it over ssh -t)")
    if args.backlight_step <= 0 or args.time_step <= 0:
        parser.error("steps must be positive")

    try:
        session = Session(args.device, args.backlight_step, args.time_step)
    except (VizionError, OSError) as exc:
        print(f"Cannot read camera {args.device}: {exc}", file=sys.stderr)
        return 1
    print(f"Camera index {args.device}, start state:")
    session.show()
    print(HELP)

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        running = True
        while running:
            deltas: dict = {}
            for key in read_keys(fd):
                binding = session.bindings().get(key)
                if binding:
                    name, delta = binding
                    deltas[name] = deltas.get(name, 0) + delta
                    continue
                session.apply(deltas)  # flush before a command key
                deltas = {}
                if key in ("q", "\x03"):
                    running = False
                    break
                if key == "t":
                    session.set_mode(AUTO if session.mode == MANUAL else MANUAL)
                elif key == "r":
                    session.restore(session.start_mode, session.start)
                elif key == "f":
                    session.restore(AUTO, FACTORY)
                elif key == "i":
                    session.show()
                elif key == "h":
                    print(HELP)
            session.apply(deltas)
    except KeyboardInterrupt:
        pass
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    d, s = args.device, session.start
    print("\nFinal state:")
    session.show()
    if session.mode == MANUAL:
        print("Note: still MANUAL; brightness will not follow lighting. "
              f"Back to auto: vizion-ctl -d {d} -s exposure_mode=1")
    print(f"Start state was exposure_mode {session.start_mode}, brightness "
          f"{s['brightness']}, backlight {s['backlight']}"
          + (f", exposure_time {s['exposure_time']}, "
             f"exposure_gain {s['exposure_gain']}"
             if session.start_mode == MANUAL else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
