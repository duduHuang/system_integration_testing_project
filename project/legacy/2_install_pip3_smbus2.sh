#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Please run this script with sudo:"
    echo "  sudo $0"
    exit 1
fi

echo "== Update APT package index =="
apt-get update

echo
echo "== Install python3-pip =="
DEBIAN_FRONTEND=noninteractive apt-get install -y python3-pip

echo
echo "== Verify pip3 =="
python3 -m pip --version

echo
echo "== Install smbus2 if needed =="
if python3 -c 'import smbus2' >/dev/null 2>&1; then
    echo "smbus2 is already installed."
else
    if python3 -m pip install smbus2; then
        echo "smbus2 installed with pip."
    else
        echo "pip installation failed."
        echo "Trying Ubuntu package python3-smbus2 as fallback..."
        DEBIAN_FRONTEND=noninteractive apt-get install -y python3-smbus2
    fi
fi

echo
echo "== Verification =="
python3 - <<'PY'
import sys
import smbus2

print("Python :", sys.version.split()[0])

try:
    import pip
    print("pip    :", pip.__version__)
except Exception:
    print("pip    : installed (version check unavailable)")

print("smbus2 :", getattr(smbus2, "__version__", "installed"))
print("Path   :", smbus2.__file__)
PY

echo
echo "Installation completed successfully."
