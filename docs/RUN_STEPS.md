# 執行步驟（感知板 AGX SOM）

> 2026-12-08 整理。這份只列「照順序要下的指令」和每一步的通過條件。
> 每個階段的說明、已知問題和排除方式見同資料夾的 [NEW_MACHINE_SETUP.md](NEW_MACHINE_SETUP.md)；LiDAR 的細節見 [lidar_flow.md](../project/lidar/lidar_flow.md)。
>
> **2026-12-08 修改過的檔案都還沒在 Orin 上跑過**，也沒做過語法檢查，所以第 2 步一定要先做。第一次照這份執行時，請保留每一步的輸出。

除非另外註明，所有指令都在感知板上、專案資料夾 `~/Documents/AGX_SOM_Board_Test/project` 下執行。

## 全程禁止

- 不碰 GPIO35（`PH.00`，蜂鳴器）。
- 不用 `reboot`：用 `sync && sudo poweroff`，再按電池鍵斷電，等 10 秒以上再開機。
- CAN 測試只照 MB-02 到 MB-04 的程式做（BMS 另定）。會送訊框或可能讓馬達動作的程式，執行前要機器狗架高、急停可及、Rust 控制程式沒在跑。
- 不用 `gpioget` 讀 LiDAR 的供電腳位。
- LiDAR 供電只交給 `lidar-power.service`；服務在跑時不要用 `lidar_pwr.py`。

## 指令裡的代號

| 代號 | 意思 | 從哪一步取得 |
|---|---|---|
| `<感知板IP>` | 筆電瀏覽器連得到的感知板 IP | 現場網路 |
| `<埠>` | LiDAR 接的網路埠，例如 `enP5p1s0f2` | 第 10 步 |
| `<LiDAR IP>` | LiDAR 自己的 IP | 第 11 步 |
| `<目的地IP>` | LiDAR 送資料過去的 IP，存在 LiDAR 內部 | 第 11 步 |

Jetson 序號（機器編號）不用手動記：指令裡的 `"$(tr -d '\0' < /proc/device-tree/serial-number)"` 會在執行時自己讀出來。這個寫法 2026-12-08 新增，尚未實機執行。

`<埠>`、`<LiDAR IP>`、`<目的地IP>` 每台不同，不要沿用別台的數值。第 14 步會把它們存進 `lidar/configure`，之後的指令用 `. lidar/configure` 載入，就不用再手動換。

## 開始前（階段 0）

- 硬體接好：前後相機、LiDAR、USB Sensor Board、USB MIC、FN990（含 SIM 卡）、Wi-Fi/BT 模組、GPS 天線。
- 整個 `project/` 資料夾複製到感知板的 `~/Documents/AGX_SOM_Board_Test/project`。複製前確認裡面沒有別台留下的 `lidar/configure`。
- `motion_board_module/imu/imu_yis.py` 複製到運動板的 `~/`。
- 運動板 CAN 用的檔案複製到運動板的 `/home/nvidia/project/`，放在同一層：`can_adapter_check.py`、`can_iface_check.py`、`motor_can_check.py`、`innodisk_can_rename_start.sh`，以及整個 `motor_can/` 資料夾。
- 感知板上要有 `syncrobotic` 帳號。

## A. 安裝（階段 1、2）

`offline_setup.sh` 只負責安裝，不做任何測試。

### 1. 進專案資料夾，確認帳號和序號

```bash
cd ~/Documents/AGX_SOM_Board_Test/project && id syncrobotic && cat /proc/device-tree/serial-number; echo
```

通過條件：`id` 有輸出；最後一行是 Jetson 序號，不是空的。序號不用記，後面的指令會自己讀。

### 2. 語法檢查

```bash
python3 -m py_compile board_test.py check_env.py i2c/i2c.py led/led_ctrl.py lidar/lidar_livox.py lidar/lidar_status.py lidar/lidar_raw_capture.py lidar/lidar_pwr.py
```

通過條件：沒有任何輸出。出現 `SyntaxError` 就停下來回報，不要往下做。

### 3. 安裝

安裝或重啟 LiDAR 供電服務時，LiDAR 會上電。

```bash
sudo bash offline_setup.sh; echo "exit code: $?"
```

| 結束代碼 | 意思 | 下一步 |
|---|---|---|
| 0 | 完成 | 第 5 步 |
| 1 | 有失敗，最後會列出清單 | 修好後重跑第 3 步 |
| 2 | 需要斷電重開（新機器正常是這個） | 第 4 步 |

### 4. 斷電重開

```bash
sync && sudo poweroff
```

關機後按電池鍵斷電，等 10 秒以上再開機。

## B. 開機後確認（階段 3）

### 5. 環境檢查

```bash
cd ~/Documents/AGX_SOM_Board_Test/project && sudo python3 check_env.py
```

通過條件：全部 OK。MISSING 表示驅動或設定有問題，回第 3 步；WARN 通常是硬體沒接好。

### 6. 相機確認

```bash
sudo bash camera/install_camera.sh --verify
```

通過條件：`[RESULT] OK`。

### 7. 相機設定（每台只做一次）

把自動曝光、自動白平衡、旋轉 180° 寫入相機記憶體。

```bash
sudo bash camera/install_camera.sh --configure-camera
```

結尾那個 `vizion-ctl -d 0 -g --all` 的 ERROR 是已知的，腳本會判成正常。

### 8. 串流目視：確認前後相機沒裝反

```bash
cd camera/stream && chmod +x server.py ./*.sh && ./check-deps.sh && ./start.sh --devices /dev/cam-front /dev/cam-rear
```

用瀏覽器打開 `http://<感知板IP>:8080/`。

通過條件：

- `check-deps.sh` 印出 `Dependencies OK; encoders: nvjpeg software`。
- 用手遮住前相機，變暗的是第一個畫面。
- 兩個畫面都沒有上下顛倒。

用 `/dev/cam-*` 當 `--devices` 的寫法還沒在實機試過。`start.sh` 失敗或沒有畫面時，先停掉，再對照哪個 `/dev/videoN` 是前、哪個是後：

```bash
./stop.sh; ls -l /dev/cam-*
```

然後改用 `/dev/videoN` 啟動，**前相機放第一個**。下面是 `cam-front` 指向 `video0`、`cam-rear` 指向 `video1` 時的寫法，對照結果相反就把兩個對調：

```bash
./start.sh --devices /dev/video0 /dev/video1
```

看完一定要停掉串流，再回專案資料夾。沒停的話第 17 步會失敗：

```bash
./stop.sh; cd ~/Documents/AGX_SOM_Board_Test/project
```

## C. LiDAR 網路設定（階段 3）

- **第一次在這台做**：照第 9–14 步。
- **之後每次開機**（已經有 `lidar/configure`）：做第 9 步，再做本段最後的「之後每次開機」。

### 9. 確認供電

```bash
systemctl is-active lidar-power.service; journalctl -u lidar-power.service -n 3 --no-pager -o cat; sudo grep -E 'PBB\.0[01]' /sys/kernel/debug/gpio
```

通過條件：

- 服務是 `active`，日誌最後一行是 `GPIO08=0, LiDAR power on`。
- `PBB.00`（GPIO09）是 `out hi`，`PBB.01`（GPIO08）是 `out lo`。

### 10. 找埠

```bash
ip -br link | grep enP5p1s0; ip -br addr | grep enP5p1s0; grep -H . /sys/class/net/enP5p1s0f*/speed
```

狀態 `UP`、速度 `100` 的那個就是 `<埠>`。有多個符合時，見 `lidar/lidar_flow.md` 第 3.1 節。

### 11. 找 LiDAR IP 和目的地 IP

監聽 10 秒內的 5 個 ARP 封包，不送任何封包。把 `<埠>` 換成第 10 步的結果：

```bash
sudo python3 -c "import socket as S;s=S.socket(S.AF_PACKET,S.SOCK_RAW,S.htons(0x0806));s.bind(('<埠>',0));s.settimeout(10);[print(S.inet_ntoa(p[28:32]),'asks for',S.inet_ntoa(p[38:42])) for p in (s.recv(64) for _ in range(5))]"
```

| 輸出 | 判讀 | 下一步 |
|---|---|---|
| 重複出現 `A asks for B` | `A` 是 `<LiDAR IP>`，`B` 是 `<目的地IP>`，板子上還沒有 `B` | 第 12 步 |
| 以 `timeout` 結束 | LiDAR 已經找到目的地（或 LiDAR 沒電） | 用下面的指令取值，跳過第 12 步 |

`timeout` 時，第一個指令的輸出是 `<LiDAR IP>`，第二個指令顯示的該埠現有 IP 是 `<目的地IP>`：

```bash
ip neigh show dev <埠>; ip -br addr show <埠>
```

### 12. 加臨時 IP（第 11 步出現 `asks for` 才做）

會改網路設定，斷電後消失。

```bash
sudo ip addr add <目的地IP>/32 dev <埠>
```

### 13. 確認連線

```bash
ip -br addr show <埠>; ip route get <LiDAR IP>; ping -c 3 -I <埠> <LiDAR IP>
```

通過條件：

- `<埠>` 的位址包含 `<目的地IP>`。
- `ip route get` 顯示 `dev <埠>`。走到別的埠時，加一條路由：`sudo ip route add <LiDAR IP>/32 dev <埠>`。
- `ping` 有回應。

### 14. 記錄到 `lidar/configure`

第 13 步三項都通過才做。把三個代號換成實際的值：

```bash
printf '# %s %s\nLIDAR_PORT=%s\nLIDAR_IP=%s\nLIDAR_HOST_IP=%s\n' "$(tr -d '\0' < /proc/device-tree/serial-number)" "$(date +%F)" <埠> <LiDAR IP> <目的地IP> > lidar/configure && cat lidar/configure
```

通過條件：印出四行，像這樣（數值是範例）：

```text
# 1425224012345 2026-12-08
LIDAR_PORT=enP5p1s0f2
LIDAR_IP=192.168.1.143
LIDAR_HOST_IP=192.168.1.103
```

`LIDAR_HOST_IP` 就是目的地 IP。

### 之後每次開機（取代第 10–14 步）

臨時 IP 斷電就消失，所以每次開機都要重加。先做第 9 步，再做：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project && . lidar/configure && sudo ip addr add "$LIDAR_HOST_IP/32" dev "$LIDAR_PORT"
```

```bash
. lidar/configure && ip -br addr show "$LIDAR_PORT"; ip route get "$LIDAR_IP"; ping -c 3 -I "$LIDAR_PORT" "$LIDAR_IP"
```

- 第一個指令回 `File exists`，表示 IP 本來就在埠上，不是錯誤。
- 第二個指令的通過條件和第 13 步相同。不通過，或換過 LiDAR、換過接的埠時，重做第 10–14 步。

## D. 測試（階段 4、5、6）

### 15. 板級自動測試

```bash
. lidar/configure && sudo python3 board_test.py --auto --board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)" --lidar-host-ip "$LIDAR_HOST_IP" --lidar-ip "$LIDAR_IP"
```

共 11 項：`wifi`、`bluetooth`、`sim`、`gps`、`pps`、`usb_sensor_board`、`i2c`、`ethernet_auto`、`usb_mic_auto`、`ultrasonic_auto`、`lidar`。

- `sim` 需要 SIM 卡有行動數據；`gps`、`pps` 需要天線看得到天空。
- `lidar` 只看供電和一則狀態訊息。UDP 56201 被應用程式佔用時是 WARN。
- Log 和 JSON 存在 `test_logs/`。

### 16. 板級手動測試

需要有人在場操作。

```bash
sudo python3 board_test.py --manual --board-sn "$(tr -d '\0' < /proc/device-tree/serial-number)"
```

| 項目 | 操作 |
|---|---|
| `led` | 先 LED 1（Front），再 LED 2（Rear）；每顆各看一次滅 → 微亮 → 全亮 → 滅 |
| `ultrasonic_manual` | 在感測器前放、移開障礙物，看距離有沒有變 |
| `usb_mic_manual` | 錄 3 秒，確認有聲音 |
| `ethernet_manual` | 四個 RJ45 埠逐一插線 |

### 17. 相機驗證

先確認第 8 步的串流已經停掉，照明要正常。兩顆同時擷取 30 秒。

```bash
python3 camera/camera_v4l2.py
```

通過條件：PASS（幀率 ≥ 28.5 fps、掉幀 0、最大間隔 ≤ 66.7 ms）。結果存在 `camera-results/`。

第 8 步和這一步驗的東西不同，兩個都要做：

| | 第 8 步 串流目視 | 第 17 步 相機驗證 |
|---|---|---|
| 誰判定 | 人看畫面 | 程式 |
| 確認什麼 | 前後有沒有裝反、畫面有沒有顛倒 | 能不能連續 30 秒不掉幀、達到 30 fps |
| 證據檔 | 沒有 | 有 |

### 18. LiDAR 驗證

LiDAR 保持靜止，周圍有可反射的物體。先確認三個 UDP 埠沒被佔用：

```bash
sudo ss -ulpn | grep -E ':56[234]01'
```

| 結果 | 下一步 |
|---|---|
| 沒有輸出 | 執行下面的驗證 |
| 出現 `livox_ros_drive` | 應用程式佔住埠。**停下來回報**，要不要停應用程式由負責人決定；不停就改照 `lidar/lidar_flow.md` 第 8 節從 ROS topic 檢查（不是正式驗證） |
| 出現 `python3` | 可能是沒關掉的 `lidar_status.py`，先關掉它 |

```bash
. lidar/configure && python3 lidar/lidar_livox.py --host-ip "$LIDAR_HOST_IP" --lidar-ip "$LIDAR_IP"
```

通過條件：PASS，16 項都 OK，遺失 0。結果存在 `lidar-results/`。

狀態一直是 `ERROR`（故障碼 `0x0210xxxx`–`0x0219xxxx`）時，照 `lidar/lidar_flow.md` 第 6 節做確實的斷電再上電。

### 19. IMU 驗證（在運動板上執行）

機器人靜止 10 秒。

```bash
python3 ~/imu_yis.py
```

### 20. CAN 轉接器辨識（MB-02，在運動板上執行）

只讀，不啟用介面、不收發 CAN，不需要 sudo。

```bash
cd ~/project && python3 can_adapter_check.py
```

通過條件：`OVERALL: PASS`（C1–C4、C6 都過；C5 只記錄）。Log 和 JSON 存在運動板的 `~/project/test_logs/`。

| 結果 | 下一步 |
|---|---|
| C6 FAIL：`emucd_64` 沒有執行權限 | 從 Windows 複製過來會掉執行權限。執行 `chmod +x motor_can/emucd_64 motor_can/utility/emucd_64` 後重跑 |
| C1 FAIL：`196d:f001` 不是 2 個 | 檢查兩個 Innodisk 轉接器的 USB 線 |
| C4 WARN | `motor_can/script_cfgs` 的對應和實際 USB 位置不一致；第 21 步用的啟動腳本是照 USB 位置，不受影響，記在備註 |

### 21. 啟用馬達 CAN 介面（MB-03，在運動板上執行）

先確認：機器狗架高、馬達有電、急停可及、Rust 馬達控制程式沒在跑。

```bash
cd ~/project && bash innodisk_can_rename_start.sh
```

- 腳本內部會用 `sudo`，可能要輸入密碼。
- 過程中出現一次 `Killed` 是腳本結束舊的 `emucd_64` 造成，無害。
- 不要加 `G2_INNODISK_RUN_TEST=1`。

啟動完成後檢查：

```bash
python3 can_iface_check.py
```

通過條件：`OVERALL: PASS`（D1、D2、D4、D5 都過；驅動不回報速率時 D3 是 INFO；D6 收包數只記錄）。介面保持啟用，直接做第 22 步。

### 22. 四腿馬達通訊（MB-04，在運動板上執行）

前置條件同第 21 步，且第 21 步 PASS。程式只送讀設定命令（`0x302`–`0x304`），不致能馬達。

```bash
python3 motor_can_check.py
```

程式會先監聽 1 秒，確認匯流排安靜，再列出要送的 12 個訊框；看過後輸入 `y` 才會送。

通過條件：`OVERALL: PASS`（E1 匯流排安靜；E2 12 顆馬達都在正確介面回覆；E3 回覆的關節 ID 正確、同一關節 ID 四腿設定一致）。

| 結果 | 下一步 |
|---|---|
| E1 FAIL：送出前就有資料 | 有別的程式在用 CAN（通常是 Rust 控制程式），程式不會送任何訊框。停掉那個程式要先問負責人 |
| E2 FAIL：某幾顆沒回覆 | 記下是哪個介面、哪個關節 ID，檢查那條腿的接線和馬達供電 |
| E3 WARN | 同一關節 ID 在不同腿的設定不一致，記在備註 |

腿位對應（`can1` = 右後…）這一步驗不到，見 SIT 報告範本的「待確認事項」。

## E. 收尾（階段 7）

### 23. 還原臨時 IP（第 12 步或「之後每次開機」有加才做）

```bash
. lidar/configure && sudo ip addr del "$LIDAR_HOST_IP/32" dev "$LIDAR_PORT"
```

`lidar/configure` 不用刪，下次開機還要用。

### 24. 保存結果

以 Jetson 序號命名，收集以下資料。序號可以從 `lidar/configure` 的第一行、`test_logs/` 的檔名（`board_test_<序號>_<時間>`）看到，或再執行一次 `cat /proc/device-tree/serial-number; echo`：

- 第 3 步 `offline_setup.sh` 的完整輸出
- 第 5 步 `check_env.py`、第 6 步 `install_camera.sh --verify` 的輸出
- `test_logs/`（第 15、16 步）
- `camera-results/`、`lidar-results/`、IMU 的結果資料夾
- `lidar/configure`
- 運動板 `~/project/test_logs/`（第 20–22 步）

另外在 `lidar/lidar_flow.md` 的附錄補一列這台的埠、兩個 IP 和判定。

整機的 SIT 報告用 [SIT_REPORT_TEMPLATE.md](SIT_REPORT_TEMPLATE.md) 填寫，AI 板和運動板 MB-01 到 MB-04 的項目都標了對應這份的步驟。

## 出問題時

各種狀況的處理方式在 [NEW_MACHINE_SETUP.md](NEW_MACHINE_SETUP.md) 的「出問題時」；LiDAR 相關的在 `lidar/lidar_flow.md` 第 6 節。
