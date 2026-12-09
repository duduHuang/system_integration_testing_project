#!/bin/sh
## @brief Start one background viewer and record its PID and log in this folder.
## @param ... Arguments forwarded literally to run.sh and server.py.
## @details Requires flock; holds a lock through the child to reject duplicate starts.
## Reports early startup failure; later camera health must be checked with /status.
set -eu
camera_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$camera_dir"
command -v flock >/dev/null 2>&1 || {
    echo 'Install util-linux for flock.' >&2
    exit 1
}
./check-deps.sh
exec 9>camera-stream.lock
flock -n 9 || {
    echo 'Already running from this folder.' >&2
    exit 1
}
nohup ./run.sh "$@" >>camera-stream.log 2>&1 </dev/null 9>&9 &
camera_pid=$!
printf '%s\n' "$camera_pid" >camera-stream.pid
sleep 1
kill -0 "$camera_pid" 2>/dev/null || {
    echo 'Startup failed; inspect camera-stream.log.' >&2
    exit 1
}
echo "Started PID $camera_pid; log: $camera_dir/camera-stream.log"
