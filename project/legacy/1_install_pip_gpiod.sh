#!/usr/bin/env bash
# Jetson / Ubuntu setup: pip3, libgpiod Python API v2, and GPIO/serial permissions.
# Run with sudo from the regular target account: sudo bash script.sh.

set -Eeuo pipefail
log()  { printf '\n[INFO] %s\n' "$*"; }
warn() { printf '\n[WARN] %s\n' "$*" >&2; }
die()  { printf '\n[ERROR] %s\n' "$*" >&2; exit 1; }

[[ "${EUID}" -eq 0 ]] || die "請使用 sudo 執行此腳本，例如：sudo bash $0"

command -v sudo >/dev/null 2>&1 || die "找不到 sudo。"
command -v python3 >/dev/null 2>&1 || die "找不到 python3。"

# sudo preserves the invoking account in SUDO_USER. Install --user packages
# for that account, not for root.
TARGET_USER="${SUDO_USER:-}"
[[ -n "$TARGET_USER" && "$TARGET_USER" != "root" ]] || \
    die "無法取得原始一般使用者。請從一般帳號執行：sudo bash $0"
id "$TARGET_USER" >/dev/null 2>&1 || die "使用者不存在：$TARGET_USER"

PYTHON="$(command -v python3)"
run_as_target() {
    sudo -u "$TARGET_USER" -H "$@"
}

log "目標使用者：$TARGET_USER"
log "Python：$("$PYTHON" --version 2>&1)"
log "更新 APT 套件索引"
apt-get update

log "安裝 pip3、Python 開發標頭與 gpiod CLI"
# Intentionally do not install python3-libgpiod: Ubuntu 22.04 commonly
# provides API v1.6.x, which conflicts with code importing gpiod.line.
apt-get install -y python3-pip python3-dev gpiod

log "安裝/更新目前使用者的 libgpiod Python API v2"
run_as_target "$PYTHON" -m pip install --user --upgrade 'gpiod>=2.0.2,<3'

log "確認 gpio 群組存在（/dev/gpiochip* 使用此群組）"
if ! getent group gpio >/dev/null 2>&1; then
    sudo groupadd gpio
fi

log "將 $TARGET_USER 加入 gpio 與 dialout 群組"
sudo usermod -aG gpio,dialout "$TARGET_USER"

log "驗證 gpiod v2 API"
run_as_target "$PYTHON" - <<'PY'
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

log "pip version（使用目前選定的 Python）"
run_as_target "$PYTHON" -m pip --version

log "GPIO device permissions"
if compgen -G "/dev/gpiochip*" >/dev/null; then
    ls -l /dev/gpiochip*
else
    warn "找不到 /dev/gpiochip*；請確認 GPIO 控制器與核心驅動是否已載入。"
fi

log "Current group list (new memberships apply after a new login)"
id "$TARGET_USER"

printf '\n[完成] 已安裝 gpiod Python v2，並將使用者加入 gpio、dialout 群組。\n'
printf '請登出再登入，或重新開機，讓 gpio 與 dialout 群組生效。\n'
printf '\n目前 /dev/gpiochip* 權限為 root:gpio、0660 時，加入 gpio 群組即可存取。\n'
printf '不需要使用 chmod 777。\n'
printf 'gpiod v2 安裝在原始使用者的 Python user site；GPIO 程式可由該使用者執行。\n'
printf '重新登入後可用 id -nG 確認 gpio 與 dialout 已生效。\n'
