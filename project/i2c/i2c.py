#!/usr/bin/env python3
"""
MCU I2C bridge test.

Topology
--------
Jetson /dev/i2c-1
    -> MCU @ 0x44
        -> I2C_AIR or I2C_C0

Select the downstream path with --bus-target (default: c0).

Usage
-----
  sudo python3 i2c.py                    # I2C_C0
  sudo python3 i2c.py --bus-target air   # I2C_AIR

board_test.py runs this script for its 'i2c' item and uses the exit code
and the last output line ([PASS] ... / [FAIL] ...) as the result.

MCU bridge registers
--------------------
0x03 = downstream bus selector
       0x00 -> I2C_AIR
       0x01 -> I2C_C0
0x04 = Address_0
0x05 = Address_1

The test writes the bridge configuration and reads all three registers back.

Exit code: 0 = PASS (readback matches), 1 = FAIL (I2C error or readback mismatch)
"""

import argparse
import os
import sys
import time


# ============================================================
# Configuration
# ============================================================

I2C_BUS = 1

MCU_ADDRESS = 0x44

MCU_REG_BUS_SELECT = 0x03
MCU_REG_ADDRESS_0 = 0x04
MCU_REG_ADDRESS_1 = 0x05

# Downstream bus selectors
I2C_AIR = 0x00
I2C_C0 = 0x01

# --bus-target choices
BUS_TARGETS = {"c0": I2C_C0, "air": I2C_AIR}

# Proxy address assigned to the active side
PROXY_ADDRESS = 0x4A

# Inactive proxy addresses.
# MCU rejects Address_0 == Address_1.
AIR_INACTIVE_ADDRESS = 0x50
C0_INACTIVE_ADDRESS = 0x51


# ============================================================
# MCU bridge
# ============================================================

def configure_mcu_bridge(bus, target_bus):
    """
    Configure MCU bridge for I2C_AIR or I2C_C0.

    MCU registers:
      0x03 = bus selector
      0x04 = Address_0
      0x05 = Address_1

    Address_0 and Address_1 must not be equal, so the inactive
    proxy address is moved away before assigning 0x4A to the
    active side.
    """

    print(
        f"Configuring MCU I2C bridge: "
        f"/dev/i2c-{I2C_BUS}, "
        f"MCU=0x{MCU_ADDRESS:02X}"
    )

    if target_bus == I2C_AIR:
        print("Selecting downstream bus: I2C_AIR")

        # Move C0 away from 0x4A first.
        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_ADDRESS_1,
            C0_INACTIVE_ADDRESS,
        )
        time.sleep(0.01)

        # Assign 0x4A to AIR / Address_0.
        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_ADDRESS_0,
            PROXY_ADDRESS,
        )
        time.sleep(0.01)

        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_BUS_SELECT,
            I2C_AIR,
        )
        time.sleep(0.01)

        expected_address_0 = PROXY_ADDRESS
        expected_address_1 = C0_INACTIVE_ADDRESS
        bus_name = "I2C_AIR"

    elif target_bus == I2C_C0:
        print("Selecting downstream bus: I2C_C0")

        # Move AIR away from 0x4A first.
        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_ADDRESS_0,
            AIR_INACTIVE_ADDRESS,
        )
        time.sleep(0.01)

        # Assign 0x4A to C0 / Address_1.
        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_ADDRESS_1,
            PROXY_ADDRESS,
        )
        time.sleep(0.01)

        bus.write_byte_data(
            MCU_ADDRESS,
            MCU_REG_BUS_SELECT,
            I2C_C0,
        )
        time.sleep(0.01)

        expected_address_0 = AIR_INACTIVE_ADDRESS
        expected_address_1 = PROXY_ADDRESS
        bus_name = "I2C_C0"

    else:
        raise ValueError(
            f"Invalid downstream bus selector: 0x{target_bus:02X}"
        )

    selected_bus = bus.read_byte_data(
        MCU_ADDRESS,
        MCU_REG_BUS_SELECT,
    )

    address_0 = bus.read_byte_data(
        MCU_ADDRESS,
        MCU_REG_ADDRESS_0,
    )

    address_1 = bus.read_byte_data(
        MCU_ADDRESS,
        MCU_REG_ADDRESS_1,
    )

    print(
        f"MCU bridge readback: "
        f"bus={bus_name}, "
        f"bus_select=0x{selected_bus:02X}, "
        f"Address_0=0x{address_0:02X}, "
        f"Address_1=0x{address_1:02X}"
    )

    if selected_bus != target_bus:
        raise RuntimeError(
            "MCU bus-select verification failed: "
            f"expected 0x{target_bus:02X}, "
            f"got 0x{selected_bus:02X}"
        )

    if address_0 != expected_address_0:
        raise RuntimeError(
            "MCU Address_0 verification failed: "
            f"expected 0x{expected_address_0:02X}, "
            f"got 0x{address_0:02X}"
        )

    if address_1 != expected_address_1:
        raise RuntimeError(
            "MCU Address_1 verification failed: "
            f"expected 0x{expected_address_1:02X}, "
            f"got 0x{address_1:02X}"
        )

    print("MCU bridge configuration OK.")


# ============================================================
# Main
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="MCU I2C bridge register readback test")
    parser.add_argument(
        "--bus-target",
        choices=sorted(BUS_TARGETS),
        default="c0",
        help="MCU I2C bridge downstream bus (default: c0)",
    )
    args = parser.parse_args()
    target_bus = BUS_TARGETS[args.bus_target]
    bus_name = "I2C_C0" if target_bus == I2C_C0 else "I2C_AIR"

    i2c_dev = f"/dev/i2c-{I2C_BUS}"
    if not os.path.exists(i2c_dev):
        print(f"[FAIL] {i2c_dev} does not exist")
        return 1

    try:
        from smbus2 import SMBus
    except ImportError:
        print("[FAIL] Python package 'smbus2' is not installed (run offline_setup.sh)")
        return 1

    try:
        with SMBus(I2C_BUS) as bus:
            configure_mcu_bridge(
                bus,
                target_bus,
            )
    except OSError as e:
        print(f"[FAIL] I2C communication error on {i2c_dev}: {e}")
        return 1
    except RuntimeError as e:
        print(f"[FAIL] {e}")
        return 1

    print(f"[PASS] MCU bridge ({bus_name}) register readback OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
