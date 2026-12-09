#!/bin/sh
## @brief Check dependencies and run the two-camera viewer in the foreground.
## @param ... Arguments forwarded literally to server.py; use --help for options.
## @details Changes to this script's directory and replaces itself with Python.
## Missing dependencies exit nonzero. Ctrl+C stops capture and the HTTP listener.
set -eu
camera_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$camera_dir"
./check-deps.sh
exec python3 "$camera_dir/server.py" "$@"
