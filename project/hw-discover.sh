#!/usr/bin/env bash
# 第三輪唯讀探索（感知板 arc6n0-syr）
# 不掃描 I2C、不寫入任何裝置、不開啟攝影機或序列埠、不控制 GPIO、
# 不執行 ~/project 內程式、不改任何設定。
out=~/hw-discover3-$(date -u +%Y%m%dT%H%M%SZ).txt
sudo -v || { echo "需要 sudo 才能讀取部分系統資訊"; exit 1; }
{
echo "########## C1. 攝影機：裝置樹中的攝影機模組描述 ##########"
P=/proc/device-tree/tegra-camera-platform
if [ -d "$P" ]; then
  for m in "$P"/modules/module*; do
    [ -d "$m" ] || continue
    echo "-- $(basename "$m")"
    for k in badge position orientation status; do
      [ -f "$m/$k" ] && echo "   $k = $(tr -d '\0' < "$m/$k")"
    done
    for dn in "$m"/drivernode*; do
      [ -d "$dn" ] || continue
      for k in devname proc-device-tree pcl_id; do
        [ -f "$dn/$k" ] && echo "   $(basename "$dn").$k = $(tr -d '\0' < "$dn/$k")"
      done
    done
  done
else
  echo "沒有 tegra-camera-platform 節點"
fi

echo; echo "########## C2. 攝影機：每個攝影機 I2C 裝置的裝置樹屬性 ##########"
for d in /sys/bus/i2c/devices/9-* /sys/bus/i2c/devices/1[0-5]-*; do
  [ -e "$d/of_node" ] || continue
  n=$(readlink -f "$d/of_node")
  echo "== $(basename "$d")  name=$(cat "$d/name")  node=${n#/sys/firmware/devicetree/base}"
  echo "   屬性: $(ls "$n" | tr '\n' ' ')"
  for f in "$n"/*; do
    [ -f "$f" ] || continue
    k=$(basename "$f")
    case "$k" in
      reg|*addr*|vc-id|*-id) echo "   $k = $(od -An -tx1 "$f" | tr -s ' \n' ' ')";;
      compatible|status|devnode|*model*|*name*|*type*|*badge*|*sensor*|*serdes*|*gmsl*|*des*|*ser*)
        echo "   $k = $(tr '\0' ' ' < "$f" | tr -cd '[:print:]')";;
    esac
  done
  if [ -d "$n/mode0" ]; then
    for k in active_w active_h pixel_t pixel_phase mode_type csi_pixel_bit_depth max_framerate num_lanes; do
      [ -f "$n/mode0/$k" ] && echo "   mode0.$k = $(tr -d '\0' < "$n/mode0/$k" | tr -cd '[:print:]')"
    done
  fi
done

echo; echo "########## C3. 攝影機：核心模組資訊 ##########"
for m in d4xx max9295 max9296 ap_cam_gmsl ap_isp_gmsl; do
  echo "-- $m"
  modinfo "$m" 2>&1 | grep -E '^(filename|description|author|version|firmware|parm):' | head -20
done

echo; echo "########## C4. 攝影機：完整開機紀錄 ##########"
sudo dmesg | grep -E 'd4xx|max929|max9671|isp_gmsl|ap_isp|ap_cam|gmsl' | grep -v 'FILE:/' | head -200

echo; echo "########## C5. 攝影機與感測器相關套件 ##########"
dpkg -l 2>/dev/null | grep -iE 'yuan|realsense|gmsl|argus|l4t-camera|l4t-multimedia|livox|gpiod|i2c-tools' | awk '{print $2, $3}'
ls /opt 2>&1
sudo find /sys/kernel/debug -maxdepth 2 \( -iname '*isp*' -o -iname '*gmsl*' -o -iname '*cam*' \) 2>/dev/null | head -30

echo; echo "########## L1. LiDAR：lidar_pwr.py 第 251 行以後 ##########"
sed -n '251,550p' ~/project/lidar/lidar_pwr.py 2>&1

echo; echo "########## L2. LiDAR：GPIO 目前狀態（只讀）##########"
sudo cat /sys/kernel/debug/gpio 2>/dev/null | grep -E 'PBB\.0[01]|PH\.00' || echo "debugfs 中找不到 PBB.00/PBB.01/PH.00"
command -v gpioinfo >/dev/null && gpioinfo 2>/dev/null | grep -E 'PBB\.0[01]|PH\.00'

echo; echo "########## L3. LiDAR：網路埠的連線紀錄 ##########"
sudo journalctl -k -b --no-pager 2>/dev/null | grep -E 'enP5p1s0f[0-3]|igb ' | tail -40
echo "-- 前幾次開機中 f0 的連線紀錄"
sudo journalctl -k --no-pager 2>/dev/null | grep -E 'enP5p1s0f0' | grep -iE 'link' | tail -20
for s in rx_packets rx_bytes multicast tx_packets; do
  echo "enP5p1s0f0 $s = $(cat /sys/class/net/enP5p1s0f0/statistics/$s)"
done
command -v ethtool >/dev/null && sudo ethtool enP5p1s0f0 2>&1 | grep -E 'Speed|Duplex|Link detected'
nmcli -t -f NAME,DEVICE,TYPE,AUTOCONNECT connection show 2>&1
grep -hE 'enP5|addresses' /etc/netplan/*.yaml 2>/dev/null

echo; echo "########## L4. LiDAR：系統中與 LiDAR 有關的檔案與套件 ##########"
sudo find / -xdev \( -iname '*livox*' -o -iname '*mid360*' -o -iname '*mid-360*' -o -iname '*hesai*' \
  -o -iname '*ouster*' -o -iname '*velodyne*' -o -iname '*robosense*' -o -iname '*rslidar*' \
  -o -iname '*rplidar*' -o -iname '*unitree*' -o -iname '*lidar*' \) \
  -not -path '/proc/*' -not -path '/sys/*' -not -path '*/robot-sensor-pytest-zh-TW/*' 2>/dev/null | head -40

echo; echo "########## I1. IMU：Nuvoton MCU 的 USB 介面描述 ##########"
for t in /sys/class/tty/ttyACM*; do
  dev=$(readlink -f "$t/device")
  echo "$(basename "$t"): interface=$(cat "$dev/interface" 2>/dev/null) num=$(cat "$dev/bInterfaceNumber" 2>/dev/null)"
done
sudo lsusb -v -d 1164:50a1 2>/dev/null | grep -E 'idVendor|idProduct|bcdDevice|iManufacturer|iProduct|iSerial|iInterface|bInterfaceClass'
sudo dmesg | grep -iE 'cdc_acm|nuvoton|1164' | tail -20

echo; echo "########## I2. IMU：I2C 與序列埠權限 ##########"
ls -l /dev/i2c-1 /dev/ttyACM* 2>&1
id

echo; echo "########## I3. IMU 測試可能需要的 Python 套件 ##########"
for m in smbus2 serial adafruit_bno08x numpy gpiod; do
  python3 -c "import $m; print('$m', getattr($m, '__version__', 'OK'))" 2>/dev/null || echo "缺少 $m"
done
pip3 list 2>/dev/null | grep -iE 'livox|lidar|open3d|realsense|bno|smbus|serial|gpiod|adafruit|blinka'

echo; echo "########## I4. ~/project 其他資料夾（找 MCU、I2C、ttyACM 的用法）##########"
ls -la ~/project/eeprom ~/project/led ~/project/ultrasonic ~/project/gps ~/project/uart 2>&1
grep -rnE '0x44|i2c-1|I2C_BUS|ttyACM|ttyTHS2|MCU' ~/project --include='*.py' --include='*.sh' --include='*.c' --include='*.cpp' --include='*.h' 2>/dev/null | head -60

echo; echo "########## H1. 指令歷史中的線索（只列出相關關鍵字）##########"
grep -aiE 'lidar|livox|gpio|camera|gst-launch|v4l|d4xx|realsense|bno|i2c|ttyACM|imu|nvargus' ~/.bash_history 2>/dev/null | tail -80

echo; echo "########## H2. 家目錄中的文件 ##########"
find ~ -maxdepth 3 \( -iname '*.pdf' -o -iname '*readme*' -o -iname '*.md' -o -iname '*.docx' -o -iname '*.txt' \) \
  -not -path '*/robot-sensor-pytest-zh-TW/*' -not -name 'hw-discover*' -not -name 'env-check*' 2>/dev/null | head -40
} 2>&1 | tee "$out"
echo "結果已存到 $out"
