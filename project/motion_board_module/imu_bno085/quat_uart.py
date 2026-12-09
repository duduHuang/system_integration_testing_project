#!/usr/bin/env python3

import math
import time
import serial
import numpy as np
import matplotlib.pyplot as plt

import adafruit_bno08x
from adafruit_bno08x.uart import BNO08X_UART


# ============================================================
# Configuration
# ============================================================

UART_PORT = "/dev/ttyTHS1"
UART_BAUD = 3_000_000

# Rotation Vector report interval
# 10,000 us = 100 Hz
REPORT_INTERVAL_US = 10_000

# GUI update rate
# 0.05 s = 20 Hz
GUI_INTERVAL_S = 0.05

# Stop only if UART errors happen this many times consecutively
MAX_CONSECUTIVE_UART_ERRORS = 10


# ============================================================
# Quaternion -> Euler
#
# Adafruit BNO08x quaternion order:
#   (i, j, k, real) = (x, y, z, w)
#
# Return:
#   roll, pitch, yaw in degrees
# ============================================================

def quaternion_to_euler(qx, qy, qz, qw):
    # Normalize quaternion
    norm = math.sqrt(qx*qx + qy*qy + qz*qz + qw*qw)

    if norm == 0.0:
        return 0.0, 0.0, 0.0

    qx /= norm
    qy /= norm
    qz /= norm
    qw /= norm

    # Roll (X axis)
    sinr_cosp = 2.0 * (qw * qx + qy * qz)
    cosr_cosp = 1.0 - 2.0 * (qx * qx + qy * qy)
    roll = math.atan2(sinr_cosp, cosr_cosp)

    # Pitch (Y axis)
    sinp = 2.0 * (qw * qy - qz * qx)

    if abs(sinp) >= 1.0:
        pitch = math.copysign(math.pi / 2.0, sinp)
    else:
        pitch = math.asin(sinp)

    # Yaw (Z axis)
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    yaw = math.atan2(siny_cosp, cosy_cosp)

    return (
        math.degrees(roll),
        math.degrees(pitch),
        math.degrees(yaw),
    )


# ============================================================
# Quaternion -> Rotation Matrix
# ============================================================

def quaternion_to_rotation_matrix(qx, qy, qz, qw):
    norm = math.sqrt(qx*qx + qy*qy + qz*qz + qw*qw)

    if norm == 0.0:
        return np.eye(3)

    qx /= norm
    qy /= norm
    qz /= norm
    qw /= norm

    return np.array([
        [
            1.0 - 2.0 * (qy*qy + qz*qz),
            2.0 * (qx*qy - qz*qw),
            2.0 * (qx*qz + qy*qw),
        ],
        [
            2.0 * (qx*qy + qz*qw),
            1.0 - 2.0 * (qx*qx + qz*qz),
            2.0 * (qy*qz - qx*qw),
        ],
        [
            2.0 * (qx*qz - qy*qw),
            2.0 * (qy*qz + qx*qw),
            1.0 - 2.0 * (qx*qx + qy*qy),
        ],
    ])


# ============================================================
# UART / BNO085 initialization
# ============================================================

uart = serial.Serial(
    UART_PORT,
    UART_BAUD,
    timeout=0.1,
)

# Drop stale bytes before BNO085 init
uart.reset_input_buffer()
uart.reset_output_buffer()

bno = BNO08X_UART(uart)

# Enable Rotation Vector at 100 Hz
bno.enable_feature(
    adafruit_bno08x.BNO_REPORT_ROTATION_VECTOR,
    REPORT_INTERVAL_US,
)


# ============================================================
# Matplotlib 3D setup
# ============================================================

plt.ion()

fig = plt.figure(figsize=(9, 8))
ax = fig.add_subplot(111, projection="3d")

ax.set_xlim(-1.5, 1.5)
ax.set_ylim(-1.5, 1.5)
ax.set_zlim(-1.5, 1.5)

ax.set_xlabel("X")
ax.set_ylabel("Y")
ax.set_zlabel("Z")

ax.set_title("BNO085 Orientation - UART-SHTP")
ax.set_box_aspect([1, 1, 1])


# Fixed world axes
ax.quiver(
    0, 0, 0,
    1, 0, 0,
    length=1.0,
    linewidth=1.2,
)

ax.quiver(
    0, 0, 0,
    0, 1, 0,
    length=1.0,
    linewidth=1.2,
)

ax.quiver(
    0, 0, 0,
    0, 0, 1,
    length=1.0,
    linewidth=1.2,
)


# Roll / Pitch / Yaw + quaternion text at upper-left
angle_text = ax.text2D(
    0.02,
    0.95,
    "",
    transform=ax.transAxes,
    fontsize=12,
    verticalalignment="top",
    family="monospace",
)


# Keep handles to body-axis quivers
body_quivers = []


def remove_body_quivers():
    global body_quivers

    for q in body_quivers:
        try:
            q.remove()
        except (ValueError, AttributeError):
            pass

    body_quivers = []


def draw_body_axes(rotation_matrix):
    global body_quivers

    body_x = rotation_matrix @ np.array([1.0, 0.0, 0.0])
    body_y = rotation_matrix @ np.array([0.0, 1.0, 0.0])
    body_z = rotation_matrix @ np.array([0.0, 0.0, 1.0])

    remove_body_quivers()

    # All body axes are RED as requested
    body_quivers.append(
        ax.quiver(
            0, 0, 0,
            body_x[0], body_x[1], body_x[2],
            length=1.2,
            linewidth=3,
            color="red",
        )
    )

    body_quivers.append(
        ax.quiver(
            0, 0, 0,
            body_y[0], body_y[1], body_y[2],
            length=1.2,
            linewidth=3,
            color="red",
        )
    )

    body_quivers.append(
        ax.quiver(
            0, 0, 0,
            body_z[0], body_z[1], body_z[2],
            length=1.2,
            linewidth=3,
            color="red",
        )
    )


# ============================================================
# Main loop
# ============================================================

consecutive_uart_errors = 0
last_gui_update = 0.0

try:
    while True:

        # ----------------------------------------------------
        # Read quaternion with UART error protection
        # ----------------------------------------------------
        try:
            quaternion = bno.quaternion

        except RuntimeError as e:
            msg = str(e)

            recoverable_error = (
                "Unhandled UART control SHTP protocol" in msg
                or "Didn't find packet end" in msg
            )

            if recoverable_error:
                consecutive_uart_errors += 1

                print(
                    f"[WARN] UART packet dropped "
                    f"({consecutive_uart_errors}/"
                    f"{MAX_CONSECUTIVE_UART_ERRORS}): {msg}"
                )

                if consecutive_uart_errors >= MAX_CONSECUTIVE_UART_ERRORS:
                    print(
                        "[ERROR] Too many consecutive UART errors. "
                        "Stopping."
                    )
                    raise

                # Drop this read and continue to next packet
                continue

            # Unknown RuntimeError: do not hide it
            raise

        # No quaternion available
        if quaternion is None:
            continue

        # Successful read -> clear consecutive error counter
        consecutive_uart_errors = 0

        # Adafruit BNO08x:
        # (i, j, k, real) = (x, y, z, w)
        qx, qy, qz, qw = quaternion

        # ----------------------------------------------------
        # Quaternion -> Euler
        # ----------------------------------------------------
        roll, pitch, yaw = quaternion_to_euler(
            qx,
            qy,
            qz,
            qw,
        )

        # ----------------------------------------------------
        # Console output
        # ----------------------------------------------------
        print(
            f"Roll={roll:8.2f}  "
            f"Pitch={pitch:8.2f}  "
            f"Yaw={yaw:8.2f}"
        )

        # ----------------------------------------------------
        # Limit 3D GUI redraw to ~20 Hz
        # Sensor reading still runs at up to 100 Hz
        # ----------------------------------------------------
        now = time.monotonic()

        if now - last_gui_update < GUI_INTERVAL_S:
            continue

        last_gui_update = now

        rotation_matrix = quaternion_to_rotation_matrix(
            qx,
            qy,
            qz,
            qw,
        )

        draw_body_axes(rotation_matrix)

        angle_text.set_text(
            f"Roll : {roll:8.2f} deg\n"
            f"Pitch: {pitch:8.2f} deg\n"
            f"Yaw  : {yaw:8.2f} deg\n\n"
            f"Quaternion\n"
            f"x: {qx:+.4f}\n"
            f"y: {qy:+.4f}\n"
            f"z: {qz:+.4f}\n"
            f"w: {qw:+.4f}"
        )

        fig.canvas.draw_idle()
        fig.canvas.flush_events()

        # Give GUI event loop a very short processing window
        plt.pause(0.001)


except KeyboardInterrupt:
    print("\nStopped by user.")

except Exception as e:
    print(f"\nFatal error: {e}")
    raise

finally:
    print("Exiting...")

    try:
        uart.close()
    except Exception:
        pass

    plt.ioff()
    plt.show()
