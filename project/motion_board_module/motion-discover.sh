#!/usr/bin/env bash
# 運動板唯讀探索：盤點序列埠、裝置與既有 IMU 設定。
# 不開啟序列埠、不收發 CAN、不啟停服務、不修改系統設定。
case $#:$1 in
  0:) use_sudo=false ;;
  1:--sudo) use_sudo=true ;;
  1:-h|1:--help)
    echo "用法: bash motion-discover.sh [--sudo]"
    echo "預設使用目前帳號。經同意後可用 --sudo 提權查詢序列埠占用與 Docker 容器。"
    exit 0
    ;;
  *)
    echo "用法: bash motion-discover.sh [--sudo]" >&2
    exit 2
    ;;
esac

query_prefix=()
permission_note="未使用 sudo，查詢結果受目前帳號權限限制"
if "$use_sudo"; then
  if sudo -v; then
    query_prefix=(sudo -n)
    permission_note="序列埠占用與 Docker 查詢使用 sudo -n"
  else
    permission_note="sudo 驗證失敗，使用目前帳號繼續探查"
  fi
fi

stamp=$(date -u +%Y%m%dT%H%M%SZ) || exit 1
out=$(mktemp "$HOME/motion-discover-$stamp-XXXXXX.txt") || exit 1
R="$HOME/Documents/SyncAI-Device-MotorControl-dev"
shopt -s nullglob
ports=(/dev/ttyTHS* /dev/ttyUSB* /dev/ttyACM*)
if {
echo "########## M1. 平台 ##########"
hostname
if [[ -r /proc/device-tree/model ]]; then
  tr -d '\0' < /proc/device-tree/model
  echo
fi
lsb_release -ds 2>/dev/null; uname -m
head -1 /etc/nv_tegra_release 2>/dev/null
python3 --version

echo; echo "########## M2. 網路 ##########"
ip -br addr

echo; echo "########## M3. 序列埠、占用與 USB 拓撲 ##########"
if ((${#ports[@]})); then
  ls -l -- "${ports[@]}"
  for t in "${ports[@]}"; do
    echo "-- $t"
    if owners=$("${query_prefix[@]}" fuser "$t") && [[ -n "$owners" ]]; then
      pids=$(xargs <<< "$owners")
      echo "使用中 PID:$pids ($(ps -o comm= -p "${pids// /,}" | xargs))"
    else
      echo "未取得占用 PID（未占用、權限不足或查詢失敗）"
    fi
    udevadm info -q property -n "$t" | grep -E '^(ID_VENDOR|ID_MODEL|ID_SERIAL|ID_SERIAL_SHORT|ID_PATH|ID_USB_INTERFACE_NUM)='
  done
else
  echo "未發現 ttyTHS、ttyUSB 或 ttyACM 裝置"
fi
ls -l /dev/serial/by-id /dev/serial/by-path
lsusb
lsusb -t

echo; echo "########## M4. I2C 與 IIO（只讀 sysfs，不掃描）##########"
for d in /sys/bus/i2c/devices/*-*; do
  drv=$(readlink "$d/driver" 2>/dev/null); drv=${drv##*/}
  echo "$(basename "$d")  name=$(cat "$d/name" 2>/dev/null)  driver=${drv:-未綁定}"
done
ls /sys/bus/iio/devices/ 2>/dev/null | while read d; do echo "iio $d: $(cat /sys/bus/iio/devices/$d/name 2>/dev/null)"; done

echo; echo "########## M5. Python 與權限 ##########"
/usr/bin/python3 -c "import serial; print('pyserial', serial.__version__)" 2>&1
echo "$permission_note"
if ((${#query_prefix[@]})); then
  sudo -n true && echo "目前可非互動執行 sudo" || echo "目前無法非互動執行 sudo"
fi
id

echo; echo "########## M6. 與 IMU 有關的程式、服務、容器 ##########"
grep -rIl -D skip --exclude='motion-discover-*.txt' -iE 'yesense|yis3|ttyTHS|imu' "$HOME" /opt 2>/dev/null |
  grep -v robot-sensor-test | head -40
systemctl list-units --type=service --all --no-pager | grep -iE 'imu|motion|motor|robot|ros|serial|syncai' || echo "未列出相關服務"
if command -v docker >/dev/null; then "${query_prefix[@]}" docker ps -a --format '{{.Names}}  {{.Status}}'; else echo "沒有 docker"; fi

echo; echo "########## M7. 姿態（IMU）裝置原始碼 ##########"
attitude_sources=("$R"/src/devices/attitude/*.rs)
if ((${#attitude_sources[@]} == 0)); then
  echo "找不到姿態原始碼：$R/src/devices/attitude"
fi
for f in "${attitude_sources[@]}"; do
  [[ -f "$f" ]] || continue
  echo "================ $f ($(wc -l < "$f") 行)"
  cat "$f"
done

echo; echo "########## M8. 設定讀取方式與設定檔 ##########"
echo "================ $R/src/platform/config_env.rs"
[[ -f "$R/src/platform/config_env.rs" ]] && cat "$R/src/platform/config_env.rs"
echo "-- 專案根目錄"
ls -la "$R"
echo "-- 設定檔"
find "$R" -maxdepth 3 \( -name '*.toml' -o -name '*.env' -o -name '.env*' -o -name '*.ini' -o -name '*.yaml' -o -name '*.yml' \) \
  -not -path '*/target/*' -not -path '*/third_party/*' 2>/dev/null | head -40
echo "-- 設定檔與文件中提到序列埠或 IMU 的行"
grep -rnE -D skip 'tty|baud|IMU|ATTITUDE|YIS|yis' "$R" \
  --include='*.toml' --include='*.env' --include='*.ini' --include='*.yaml' --include='*.yml' --include='*.md' --include='*.sh' \
  2>/dev/null | grep -v -e '/target/' -e '/third_party/' | head -80

echo; echo "########## M9. BMI088 裝置樹節點 ##########"
if [[ -e /sys/bus/i2c/devices/1-0069/of_node ]]; then
  n=$(readlink -f /sys/bus/i2c/devices/1-0069/of_node)
  echo "node=${n#/sys/firmware/devicetree/base}"
  echo "屬性: $(ls "$n" | tr '\n' ' ')"
  echo "compatible = $(tr '\0' ' ' < "$n/compatible" 2>/dev/null)"
  echo "status = $(tr -d '\0' < "$n/status" 2>/dev/null)"
else
  echo "找不到 I2C 1-0069 的裝置樹節點"
fi

echo; echo "########## M10. 指令歷史中的線索 ##########"
if [[ -f "$HOME/.bash_history" ]]; then
  echo "-- IMU 與序列埠（最近 40 筆）"
  grep -aiE 'imu|yesense|yis|ttyTHS|serial' "$HOME/.bash_history" | tail -40
  echo "-- IMU、序列埠、CAN 與馬達（最近 80 筆）"
  grep -aiE 'imu|yis|tty|serial|candump|cansend|motor|cargo' "$HOME/.bash_history" | tail -80
else
  echo "找不到指令歷史"
fi
} 2>&1 | tee "$out"; then
  echo "結果已存到 $out"
else
  echo "寫入報告失敗：$out" >&2
  exit 1
fi
