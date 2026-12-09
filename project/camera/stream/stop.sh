#!/bin/sh
## @brief Send SIGTERM to the background viewer recorded in this folder.
## @details Validates the PID and Linux process command before signaling it.
## A missing, stale, or unexpected PID exits nonzero without signaling a process.
## SIGTERM lets server.py stop its camera subprocesses; no forced kill is used.
set -eu
camera_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "$camera_dir"
camera_pid=$(cat camera-stream.pid)
case "$camera_pid" in
    ''|*[!0-9]*) echo 'Invalid PID file.' >&2; exit 1 ;;
esac
[ "$camera_pid" -gt 1 ] || exit 1
camera_command=$(tr '\000' '\n' <"/proc/$camera_pid/cmdline")
case "$camera_command" in
    "python3
$camera_dir/server.py"|"python3
$camera_dir/server.py
"*) kill -TERM "$camera_pid" ;;
    *) echo 'PID does not belong to this viewer; refusing to stop it.' >&2; exit 1 ;;
esac
echo "Stop requested for PID $camera_pid"
