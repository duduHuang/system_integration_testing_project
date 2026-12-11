# 新機器安裝與測試流程（感知板 AGX SOM）

> 2026-12-04 整理，2026-12-07、2026-12-08 更新。
>
> **只要照順序下指令**：看同資料夾的 [RUN_STEPS.md](RUN_STEPS.md)（20 步，含每一步的通過條件）。本文件是各階段的說明、已知問題和排除方式。
>
> **運動板**（IMU、CAN、馬達）2026-12-11 起另寫在 [MOTION_SETUP.md](MOTION_SETUP.md) 和 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md)。
>
> **路徑說明**：本文件在 `docs/`。文中沒有特別註明的路徑（例如 `camera/README.md`、`lidar/lidar_flow.md`、`i2c/i2c.py`）都相對於 `project/`。
>
> **已在 Orin 實機跑過**：相機、LiDAR 驗證程式（2026-11-26／27；運動板的 IMU 見 `MOTION_SETUP.md`）、MCU I2C 轉接器的讀回，以及單獨執行的 `camera/install_camera.sh`（相機驅動安裝）。
>
> **尚未在 Orin 上跑過**：
>
> - `offline_setup.sh` 從頭到尾的流程。已實機安裝相機的那台是單獨跑 `install_camera.sh` 裝的，整支腳本在全新機器上還沒驗過。
> - `board_test.py`、`camera_v4l2.py` 1.2 版這一輪的修改。
> - 2026-12-07 的修改：`offline_setup.sh` 納入 `nvidia-l4t-gstreamer`（含版本比對）。
> - `check_env.py` 目前這一版（USB 裝置改讀 `/sys`、失敗時顯示回傳碼）。
> - 2026-12-08 的修改：`offline_setup.sh` 自動把 `syncrobotic` 加進 `gpio` 群組、救回失敗的 LiDAR 供電服務；`board_test.py` 的 `lidar` 項目。
> - 2026-12-08 的修改（續）：`offline_setup.sh` 的 3/7、4/7 改成呼叫 `gps/setup_gpsd_ttyTHS1.sh`、`gps/setup_chrony_pps.sh`（這兩支也改寫成離線可用）；`board_test.py` 的 `i2c` 項目改成呼叫 `i2c/i2c.py`、`led` 項目改成兩顆都測；`check_env.py` 加了 `pwmchip3` 檢查。
> - 2026-12-08 的修改（再續）：`board_test.py` 的 `lsusb` 上限從 5 秒改成 10 秒，`lidar` 項目新增 `--lidar-host-ip`、`--lidar-ip`；`lidar/lidar_livox.py` 1.4 版（`--host-ip`、`--lidar-ip` 必填）；`lidar/lidar_status.py`、`lidar/lidar_raw_capture.py` 的 IP 改成必填參數；`lidar/lidar_pwr.py` 拿掉 `GPIO35` 和 `test`；階段 3 新增「記錄到 `lidar/configure`」的指令。
> - 這幾輪改過的 `.py` 都沒有做過語法檢查（筆電沒有 Python），所以階段 1 的第一步是語法檢查。
>
> **LiDAR 供電服務 2026-12-08 實機結果（一台）**：
>
> - `offline_setup.sh` 的服務狀態檢查跑過，當時回報 `active=failed`，原因是 `syncrobotic` 不在 `gpio` 群組。
> - 把帳號加進群組並重啟服務後，服務是 `active`，GPIO09 `out hi`、GPIO08 `out lo`。
> - 加群組之後斷電重開，服務會自己啟動（使用者回報）。
>
> **`check_env.py` 2026-12-07 實機跑過一次（前一版，仍用 `lsusb`）**，結果 OK 11、WARN 2、MISSING 2：
>
> - 新增的 `CLI tools` 和 `FN990-SIM` 連線設定檢查都正常。
> - USB Sensor、USB MIC 的 WARN 是誤判：那台的 `lsusb` 要 4.6 秒，超過 5 秒上限。目前這一版已改讀 `/sys`，尚未重跑確認。
> - SIM 的 MISSING 是真的：那台的 USB 上沒有 FN990（`1bc7:1070`）。
> - `Stream encoder (nvjpeg)` 的 MISSING 是誤判，原因 2026-12-08 已查明（`check_env.py` 的查法問題，外掛本身正常），見文末「已知問題」。
>
> 新機器第一次照著做時，請保留每一階段的輸出。

## ⚠️ 全程禁止

- **不要碰 GPIO35**（PH.00，J30 pin 18）：接著蜂鳴器。`lidar_pwr.py test` 也禁止使用。2026-12-08 起本專案的 `lidar/lidar_pwr.py` 已拿掉 `GPIO35` 和 `test` 兩個選項；板子上若還留著舊版檔案，這條規則照樣適用。
- **不要用 `reboot`**：要重開時，先 `sync && sudo poweroff`，再按電池鍵斷電，等 10 秒以上再開機。
- 運動板（CAN、馬達）的規則見 [MOTION_SETUP.md](MOTION_SETUP.md)。
- **不要用 `gpioget` 讀 LiDAR 的供電腳位**：它會把腳位切成輸入，可能讓 LiDAR 斷電。要看電位用 `sudo grep -E 'PBB\.0[01]' /sys/kernel/debug/gpio`。
- **LiDAR 供電只交給 `lidar-power.service`**：服務在跑時不要用 `lidar_pwr.py`。

## 階段 0：準備（筆電）

| 項目 | 內容 |
|---|---|
| 機器 | 相機（前、後）、LiDAR、USB Sensor Board、USB MIC、FN990（有 SIM 卡）、Wi-Fi/BT 模組、GPS 天線都接好 |
| 傳檔 | 整個 `AGX_SOM_Board_Test/project` 資料夾複製到感知板的 `~/Documents/AGX_SOM_Board_Test/project`。確認底下有 `offline_pkgs/`、`20261106_we310k6_v9_3.zip`、`camera/` 內的驅動包和規則檔、`gps/` 內的兩支設定腳本（`offline_setup.sh` 的 3/7、4/7 會呼叫）、`i2c/i2c.py`（`board_test.py` 的 `i2c` 項目會呼叫它）、`lidar/lidar_livox.py`。複製前確認來源資料夾裡沒有別台留下的 `lidar/configure`（每台的 LiDAR 埠和 IP 不同，這個檔要在每台上各自產生） |
| 運動板 | 另見 [MOTION_SETUP.md](MOTION_SETUP.md) 的「環境準備」 |
| 不用另外傳 | 相機驗證程式（`camera/camera_v4l2.py`）和串流工具（`camera/stream/`）都已在專案內 |
| 帳號 | 感知板上要有 `syncrobotic` 帳號（`id syncrobotic` 有輸出）。LiDAR 供電服務用這個帳號執行，沒有這個帳號時階段 1 不會安裝它，並列為失敗 |
| 記錄機器身分 | 同一份映像檔的主機名稱和 IP 都相同，**用 Jetson 序號當作機器編號**：`cat /proc/device-tree/serial-number`。不用手動記：階段 4、5 的 `--board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)"` 會在執行時自己讀出來（這個寫法 2026-12-08 新增，尚未實機執行） |

## 階段 1：環境安裝（感知板，離線）

先檢查 Python 腳本的語法。沒有任何輸出才是通過；有 `SyntaxError` 就停下來回報，不要往下做：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
python3 -m py_compile board_test.py check_env.py i2c/i2c.py led/led_ctrl.py lidar/lidar_livox.py lidar/lidar_status.py lidar/lidar_raw_capture.py lidar/lidar_pwr.py
```

再執行安裝：

```bash
sudo bash offline_setup.sh
```

| 步驟 | 內容 |
|---|---|
| 0/7 | 確認 Ubuntu 22.04、核心 5.15.185-tegra；不符就直接停止，不改任何東西 |
| 1/7 | 離線安裝 .deb（gpsd、chrony、NetworkManager、gpiod、v4l-utils、pulseaudio-module-bluetooth、nvidia-l4t-gstreamer…）。`nvidia-l4t-gstreamer` 的 .deb 版本和板子上的 `nvidia-l4t-multimedia` 不同時不會安裝，並列為失敗 |
| 1/7（LiDAR） | 把 `syncrobotic` 加進 `gpio` 群組，安裝 `livox-mid360-power`（開機供電服務 `lidar-power.service`），再確認服務已啟用且在執行。服務是 `failed` 時會重設並重啟一次。**安裝或重啟服務時 LiDAR 會上電**（已上電的會斷電再上電一次） |
| 2/7 | 離線安裝 Python 套件（gpiod v2、smbus2、pyserial），並確認 root 能 import |
| 3/7、4/7 | 呼叫 `gps/setup_gpsd_ttyTHS1.sh`（gpsd，`/dev/ttyTHS1` 38400）和 `gps/setup_chrony_pps.sh`（chrony，NMEA + `/dev/pps1`）。設定檔內容有變才會改寫，舊檔留成 `<檔名>.bak.<時間>`。腳本不存在或執行失敗會列為失敗 |
| 5/7 | NetworkManager 與 FN990-SIM 連線設定 |
| 6/7 | Wi-Fi/BT we310k6 驅動（含兩個廠商錯誤的修正，不修改原廠 zip） |
| 7/7 | 相機驅動、開機 overlay、`/dev/cam-*` 規則、VizionSDK（`camera/install_camera.sh`） |

結束代碼：

| 代碼 | 意思 | 下一步 |
|---|---|---|
| 0 | 完成 | 階段 3 |
| 1 | 有失敗（最後會列出清單） | 修好後再跑一次 |
| 2 | 需要斷電重開（新機器正常會是這個） | 階段 2 |

1/7 正常時會印出這兩行：

```text
  lidar-power.service: enabled=enabled active=active
  last log: GPIO08=0, LiDAR power on
```

## 階段 2：斷電重開

```bash
sync && sudo poweroff
```

關機後按電池鍵斷電，等 10 秒以上再開機。

## 階段 3：開機後確認環境（感知板）

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
sudo python3 check_env.py
sudo bash camera/install_camera.sh --verify
sudo bash camera/install_camera.sh --configure-camera     # 每台一次：自動曝光、自動白平衡、旋轉 180°，寫入相機記憶體
```

- `check_env.py` 全部 OK 才往下做。MISSING 代表驅動或設定有問題，要回階段 1；WARN 通常是硬體沒接好。
- `--verify` 必須是 `[RESULT] OK`，也就是 `/dev/cam-front`、`/dev/cam-rear` 都正確，而且兩顆都能出圖。
- `--configure-camera` 結尾那個已知的 `vizion-ctl -d 0 -g --all` ERROR，腳本會判成正常。
- 跑相機驗證的帳號要在 `video` 群組，用 `id` 確認。不在的話，改用 sudo 執行，或請負責人把帳號加進群組。

### 串流工具：目視確認前後相機

`--verify` 只確認裝置連結和出圖，**串流看得到畫面也不代表前後沒接反**，要用畫面內容確認。

```bash
cd ~/Documents/AGX_SOM_Board_Test/project/camera/stream && chmod +x server.py ./*.sh
./check-deps.sh          # 要看到 Dependencies OK; encoders: nvjpeg software
./start.sh --devices /dev/cam-front /dev/cam-rear    # 背景執行；第一個畫面是前相機，第二個是後相機
```

- `check-deps.sh` 的輸出沒有 `nvjpeg`，代表 `nvidia-l4t-gstreamer` 沒裝好，回頭看 `check_env.py` 的 `Stream encoder (nvjpeg)` 項目。
- 用瀏覽器打開 `http://<感知板IP>:8080/`，用手遮住前相機，確認變暗的是第一個畫面；兩個畫面都不能上下顛倒（`--configure-camera` 已把旋轉 180° 寫進相機）。
- 用 `/dev/cam-*` 當 `--devices` 的寫法還沒在實機試過。不行的話改用 `/dev/video0 /dev/video1`，並用 `ls -l /dev/cam-*` 對照哪個是前、哪個是後。
- 看完執行 `./stop.sh`。串流會占用兩顆相機，沒停掉的話階段 6 的相機驗證會失敗。
- 詳細說明見 `camera/stream/README.md`。

### LiDAR 網路設定（每次開機後做一次）

階段 4 的 `lidar` 項目和階段 6 的 LiDAR 驗證都要先完成這一段。LiDAR 只把資料送到存在它內部的目的地 IP，那個 IP 不在板子上就收不到。完整指令見 `lidar/lidar_flow.md` 第 2、3 節，摘要：

1. **確認供電**（第 2 節）：`lidar-power.service` 是 `active`，GPIO09 `out hi`、GPIO08 `out lo`。
2. **找出 LiDAR 接的埠，再找出 LiDAR IP 和目的地 IP**（第 3.1、3.2 節）。目的地 IP 不統一，每顆 LiDAR 可能不同，不要沿用別台的數值。把這三個值記下來，階段 4 和階段 6 都要把兩個 IP 交給測試檔。
3. **目的地 IP 不在埠上時加臨時 IP**（第 3.3 節）。這會改網路設定：

```bash
sudo ip addr add <目的地IP>/32 dev <埠>
```

4. **確認路由和連線**（第 3.4 節）：`ip route get <LiDAR IP>` 走該埠，`ping` 有回應。
5. **把埠和兩個 IP 記錄到 `lidar/configure`**（第 3.5 節）。上一步通過後才記錄：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
printf '# %s %s\nLIDAR_PORT=%s\nLIDAR_IP=%s\nLIDAR_HOST_IP=%s\n' "$(tr -d '\0' < /proc/device-tree/serial-number)" "$(date +%F)" <埠> <LiDAR IP> <目的地IP> > lidar/configure && cat lidar/configure
```

檔案內容是 `LIDAR_PORT`、`LIDAR_IP`、`LIDAR_HOST_IP`（目的地 IP）三行，第一行註解是 Jetson 序號和日期。之後的指令先執行 `. lidar/configure` 載入，就能用 `$LIDAR_PORT`、`$LIDAR_IP`、`$LIDAR_HOST_IP`，不用再手動換數字。測試檔不會自己讀這個檔。

**之後每次開機**：已經有 `lidar/configure` 時，第 2 步可以略過，載入後直接做第 3、4 步（指令見 `lidar/lidar_flow.md` 第 3.5 節）。換過 LiDAR 或換過接的埠時要重做第 2–5 步。

臨時 IP 斷電後會消失，所以每次開機後都要重做第 3 步；它也可能被 NetworkManager 清掉，收不到資料時先用 `ip -br addr show <埠>` 確認。

## 階段 4：板級自動測試（約 1～2 分鐘）

```bash
sudo python3 board_test.py --auto --board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)" --lidar-host-ip <目的地IP> --lidar-ip <LiDAR IP>
```

兩個 IP 是階段 3「LiDAR 網路設定」記下來的值，只有 `lidar` 項目會用到。已經有 `lidar/configure` 時可以這樣帶：

```bash
. lidar/configure && sudo python3 board_test.py --auto --board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)" --lidar-host-ip "$LIDAR_HOST_IP" --lidar-ip "$LIDAR_IP"
```
沒帶時其他項目照常執行，`lidar` 項目改成收任何位址、任何來源的狀態訊息，並在細節註明沒有檢查這兩個 IP。

| 項目 | 驗證內容 | 前提 |
|---|---|---|
| wifi | 介面存在、能掃到 SSID | 附近有 AP |
| bluetooth | 控制器存在、能掃描 | — |
| sim | wwan0 拿到 IP、ping、HTTPS | **SIM 卡要有行動數據**（這一項需要外網） |
| gps | `/dev/ttyTHS1` 能收到 NMEA | 天線看得到天空 |
| pps | `/dev/pps1`、chrony 鎖定 | GPS 要先定位 |
| usb_sensor_board | 1164:50a1、ttyACM | — |
| i2c | MCU 轉接器（0x44）讀回正確。由 `i2c/i2c.py` 執行，`board_test.py` 只負責呼叫並記錄結果 | 只驗證轉接器本身；`i2c/i2c.py` 要存在 |
| ethernet_auto | I350 四個埠存在、有連線 | 至少接一條網路線 |
| usb_mic_auto | 0d8c:0147、ALSA 認得到 | — |
| ultrasonic_auto | `/dev/ttyACM0` 有有效的資料幀 | — |
| lidar | `lidar-power.service` 在執行；GPIO09 `out hi`、GPIO08 `out lo`；6 秒內收到狀態訊息，`SAMPLING` 且沒有故障碼。有帶 IP 時只在目的地 IP 上接收、只接受 LiDAR IP 送來的訊息，來源不符是 FAIL | LiDAR 已接好；已做完階段 3 的「LiDAR 網路設定」 |

`lidar` 項目只讀取，不操作 GPIO，也不對 LiDAR 送封包。UDP 56201 被應用程式佔用時結果是 WARN（供電正常，狀態未檢查）。

Log 和 JSON 存在 `test_logs/board_test_<序號>_<時間>.{log,json}`。

## 階段 5：板級手動測試（需要人操作）

```bash
sudo python3 board_test.py --manual --board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)"
```

| 項目 | 操作 |
|---|---|
| led | 兩顆 LED 依序測：先 LED 1（Front，`pwmchip3`），再 LED 2（Rear，`pwmchip0`）。每顆各做一次滅 → 微亮 → 全亮 → 滅，並分別確認。兩顆都確認才是 PASS；任一顆失敗是 FAIL；只確認一顆、另一顆略過是 WARN |
| ultrasonic_manual | 在感測器前放、移開障礙物，看距離有沒有變 |
| usb_mic_manual | 錄 3 秒，確認有聲音 |
| ethernet_manual | 四個 RJ45 埠逐一插線，確認有連線 |

## 階段 6：感測器系統整合驗證

各模組的完整說明都在專案內：相機 `camera/README.md`、LiDAR `lidar/README.md`。運動板的 IMU 見 [MOTION_SETUP.md](MOTION_SETUP.md)。

### 相機（感知板）

先關掉串流程式 `server.py`，照明要正常。

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
python3 camera/camera_v4l2.py
```

通過條件：兩顆同時擷取 30 秒、幀率 ≥ 28.5 fps、掉幀 0、最大間隔 ≤ 66.7 ms。

### LiDAR（感知板）

完整步驟（含排除問題的指令）見 `lidar/lidar_flow.md`。

前提：階段 3 的「LiDAR 網路設定」已完成，目的地 IP 還在埠上（`ip -br addr show <埠>`）。

先確認 UDP 埠沒被佔用，再執行驗證：

```bash
sudo ss -ulpn | grep -E ':56[234]01'      # 沒有輸出才能繼續
cd ~/Documents/AGX_SOM_Board_Test/project
python3 lidar/lidar_livox.py --host-ip <目的地IP> --lidar-ip <LiDAR IP>
```

`--host-ip`、`--lidar-ip` 必填，沒有預設值；少一個程式會印出用法後結束。已經有 `lidar/configure` 時，最後一行可以改成：

```bash
. lidar/configure && python3 lidar/lidar_livox.py --host-ip "$LIDAR_HOST_IP" --lidar-ip "$LIDAR_IP"
```

通過條件：PASS，16 項都 OK，遺失 0。結果存在執行目錄下的 `lidar-results/`。

`ss` 有輸出且出現 `livox_ros_drive` 時，表示應用程式的 Livox 驅動佔住埠，`lidar_livox.py` 無法執行。要不要停掉應用程式由負責人決定；不停的話改照 `lidar/lidar_flow.md` 第 8 節從 ROS topic 檢查，但那不是正式驗證（沒有證據檔，涵蓋項目較少）。

狀態一直是 `ERROR`（故障碼 `0x0210xxxx`–`0x0219xxxx`）時，做一次確實的斷電再上電（`lidar/lidar_flow.md` 第 6 節）。服務重啟只斷電 0.1 秒，可能不夠，要分開停止和啟動。

## 階段 7：保存結果

每台機器保存以下資料，並以 Jetson 序號命名：

- `offline_setup.sh` 的完整輸出
- `check_env.py`、`install_camera.sh --verify` 的輸出
- `test_logs/` 底下 board_test 的 log 和 JSON
- `camera-results/`、LiDAR 的結果資料夾（含 `result.json` 和 `manifest.json`）
- 運動板的結果，見 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md) 第 7 步
- `lidar/configure`（這台的 LiDAR 埠、LiDAR IP、目的地 IP）

## 出問題時

| 狀況 | 處理 |
|---|---|
| 相機裝完開不了機 | 在序列終端機的開機選單選回原本的項目，再執行 `sudo bash camera/install_camera.sh --rollback` |
| `/dev/cam-*` 不存在 | `install_camera.sh --verify` 會指出原因；`sudo dmesg \| grep -i tevs` |
| Wi-Fi/BT MISSING | 確認模組插好，重跑 `offline_setup.sh`，再斷電重開 |
| `v4l-utils` 裝不上，或沒有 `v4l2-ctl` | `offline_pkgs/deb` 裡的 `libv4l2rds0` 必須是 arm64 版（`libv4l2rds0_1.22.1-2build1_arm64.deb`）。放成其他架構的檔案時，`v4l-utils` 的相依套件不滿足 |
| `install_camera.sh` 說無法決定用哪個 dtb | 有些機器的 device tree 沒有 `nvidia,dtsfilename`。這時腳本改用 `/boot/dtb/` 底下的 `kernel_*.dtb`，但只有剛好一個檔時才會自動選；沒有或有多個時會停下來並說明原因 |
| `check_env.py` 的 `CLI tools` MISSING | `nmcli`、`curl` 重跑 `offline_setup.sh`；`lsusb`（usbutils）、`lspci`（pciutils）、`bluetoothctl`（bluez）不在離線包內，要另外取得 .deb。`check_env.py` 的 USB 項目讀 `/sys`，不受 `lsusb` 影響；缺 `lspci` 時 Wi-Fi 項目會註明無法判斷；`board_test.py` 仍需要這些指令 |
| SIM MISSING，細節有 `usb(1bc7:1070)=False` | 系統沒認到 FN990，不是驅動或設定問題。確認模組有裝、有上電，再看 `sudo dmesg \| grep -i 1bc7` |
| `board_test.py` 的 `usb_sensor_board`、`usb_mic_auto` 失敗，但 `check_env.py` 的 USB 項目是 OK | 可能是 `lsusb` 逾時（上限 10 秒，見「已知問題」）。用 `time lsusb` 確認花多久，接近或超過 10 秒就是這個原因，重跑一次該項目 |
| `Stream encoder (nvjpeg)` MISSING | 看細節是套件沒裝、版本和 `nvidia-l4t-multimedia` 不同，還是找不到外掛（外掛名稱後面的括號是原因：`rc=1` 表示查不到，另有「逾時」「指令不存在」）。套件已裝、版本相同卻找不到外掛時，用 `gst-inspect-1.0 nvjpegenc \| head -n 5` 直接查：有印出內容就表示外掛正常，是檢查誤判（見「已知問題」）。版本規則見和本文件同資料夾的 `PACKAGE_nvidia-l4t-gstreamer.md` |
| `offline_setup.sh` 回報 `livox-mid360-power not installed`，原因是帳號不存在 | 先建立或改名出 `syncrobotic` 帳號，再重跑 `offline_setup.sh` |
| `lidar-power.service` 是 `failed`，`journalctl -u lidar-power.service -n 20` 有 `Permission denied` | `syncrobotic` 不在 `gpio` 群組（`id syncrobotic` 確認）。重跑 `offline_setup.sh`，它會補群組並重啟服務 |
| `gpiofind`、`gpioinfo` 不加 sudo 回 `Permission denied` | 同上。加進群組後，終端機要登出再登入才生效；或直接加 sudo |
| `lidar_livox.py` 回報 10 秒內收不到狀態訊息 | LiDAR 只送資料到存在它內部的目的地 IP，那個 IP 不在板子上就收不到。照 `lidar/lidar_flow.md` 第 3.2、3.3 節找出目的地 IP 並加臨時 IP |
| `board_test.py` 的 `lidar` 項目回報 powered but no status received | 同上 |
| `board_test.py` 的 `lidar` 項目回報 Cannot listen on UDP `<目的地IP>`:56201 | `--lidar-host-ip` 給的 IP 不在板子上。照 `lidar/lidar_flow.md` 第 3.3 節加臨時 IP，或確認 IP 有沒有打錯 |
| `board_test.py` 的 `lidar` 項目回報 status came from …, not from --lidar-ip | `--lidar-ip` 和實際送狀態訊息的 LiDAR 不同。重做 `lidar/lidar_flow.md` 第 3.2 節確認 LiDAR IP |
| LiDAR 驗證中途突然收不到資料 | 臨時 IP 可能被 NetworkManager 清掉。用 `ip -br addr show <埠>` 確認，不在就重加 |

## 目前流程沒有涵蓋的部分

- MCU I2C 轉接器的下游：目前沒有接裝置，所以沒有驗證。
- LED 編號以 `led/led2_gui.py` 為準：LED 1 是 Front（`pwmchip3`），LED 2 是 Rear（`pwmchip0`）。`pwmchip3` 是否在每台都對應前 LED，尚未實機確認。
- 超音波只確認資料幀有效，沒有檢查距離是否在合理範圍。
- 序列埠是照編號（`ttyACM0`）使用的，多個 USB 序列裝置時，編號可能變動。
- 固定 IP（`set_syr_i350_static_ip.sh`）和改帳號名稱（`rename_nvidia_to_syncrobotic.sh`）是否屬於新機器流程，尚未決定，本文件沒有寫入。但 LiDAR 供電服務需要 `syncrobotic` 帳號，所以帳號必須在階段 1 之前就存在（階段 0）。
- LiDAR 的目的地 IP 每顆不同（已知三台分別是 `192.168.1.100`、`.144`、`.103`），2026-12-08 決定不統一：每台先找 LiDAR IP、再找目的地 IP，然後交給測試檔。目前靠臨時 IP 驗證，斷電後要重加；要不要寫成固定網路設定，尚未決定。
- LiDAR 的點雲和 IMU 資料量只由 `lidar_livox.py` 檢查；`board_test.py` 的 `lidar` 項目只看供電和狀態訊息。

## 已知問題（2026-12-07）

- **`board_test.py` 呼叫 `lsusb` 的上限**（`usb_sensor_board`、`usb_mic_auto` 兩項）：實機量到 `lsusb` 要 4.6 秒，原本的 5 秒上限可能因逾時誤判失敗。2026-12-08 已改成 10 秒，尚未實機驗證。`check_env.py` 已改讀 `/sys`，不受影響。
- **有一台裝了 `nvidia-l4t-gstreamer` 卻查不到外掛**：套件和 `nvidia-l4t-multimedia` 同為 36.5.0-20260115194252，但 `gst-inspect-1.0 --exists nvjpegenc` 用一般帳號和 sudo 都回 1，黑名單是空的。**原因 2026-12-08 已查明（主機名稱 `arc6n0-syr` 的一台，實機確認）**：`--exists` 預設還會要求外掛版本不低於 GStreamer 本身的版本（1.20.3），NVIDIA 外掛回報的版本是 1.2.3，所以被當成不存在。外掛本身正常：不加 `--exists` 查得到、載入成功；加上 `--atleast-version=0.0.1` 後 `--exists` 回 0。`check_env.py` 已改成帶 `--atleast-version=0.0.1`，**修改後尚未實機重跑**。舊版 `check_env.py` 在這一項回報 MISSING 而套件已裝、版本相同時，是誤判，以 `check-deps.sh` 的輸出為準。
- **`camera/stream/server.py` 的 `--devices` 預設值只剩 `/dev/video0`**（第二個被註解掉），但參數要求兩個裝置。啟動時請明確指定 `--devices`，如階段 3 所示。
