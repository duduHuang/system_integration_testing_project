#!/usr/bin/env bash
# Jetson / Ubuntu setup: pip3, libgpiod Python API v2, and dialout membership.
# Run as the regular target user, NOT with "sudo ./script.sh".

set -Eeuo pipefail
log()  { printf '\n[INFO] %s\n' "$*"; }
warn() { printf '\n[WARN] %s\n' "$*" >&2; }
die()  { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

[[ "${EUID}" -ne 0 ]] || die "請以一般使用者執行此腳本，不要用 sudo 執行整個腳本。"
command -v sudo >/dev/null 2>&1 || die "找不到 sudo。"
sudo -v || die "sudo 驗證失敗。"

TARGET_USER="${USER:-}"
[[ -n "$TARGET_USER" ]] || die "無法判斷目前使用者。"
id "$TARGET_USER" >/dev/null 2>&1 || die "使用者不存在：$TARGET_USER"
PYTHON="$(command -v python3 || true)"
[[ -n "$PYTHON" ]] || die "找不到 python3。"

log "目標使用者：$TARGET_USER"
log "Python：$("$PYTHON" --version 2>&1)"
log "更新 APT 套件索引"
sudo apt-get update

log "安裝 pip3、Python 開發標頭與 gpiod CLI"
# Intentionally do not install python3-libgpiod: Ubuntu 22.04 commonly
# provides API v1.6.x, which conflicts with code importing gpiod.line.
sudo apt-get install -y python3-pip python3-dev gpiod

log "安裝/更新目前使用者的 libgpiod Python API v2"
"$PYTHON" -m pip install --user --upgrade 'gpiod>=2.0.2,<3'

log "將 $TARGET_USER 加入 dialout（序列埠權限）"
sudo usermod -aG dialout "$TARGET_USER"

log "驗證 gpiod v2 API"
"$PYTHON" - <<'PY'
import sys
import gpiod
from gpiod.line import Direction, Value
print("Python:", sys.executable)
print("gpiod version:", getattr(gpiod, "__version__", "unknown"))
print("gpiod path:", gpiod.__file__)
print("gpiod.line import: OK")
print("Direction:", Direction)
print("Value:", Value)
PY

log "pip3 version"
pip3 --version

log "Current group list (dialout applies after a new login)"
id "$TARGET_USER"

printf '\n[完成] 已安裝 gpiod Python v2，並將使用者加入 dialout。\n'
printf '請登出再登入，或重新開機，讓 dialout 群組生效。\n'
printf '\n注意：dialout 只處理序列埠權限，不會自動授予 GPIO 權限。\n'
printf 'GPIO 存取權限需依 /dev/gpiochip* 的 owner/group/mode 或 udev 規則另行設定。\n'
printf '請以一般使用者執行程式；sudo python3 可能載入系統的舊版 gpiod。\n'
printf '檢查 GPIO 裝置權限：ls -l /dev/gpiochip*\n'
