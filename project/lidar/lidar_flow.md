# LiDAR（Livox Mid-360）測試流程

適用：感知板（Jetson AGX Orin）上接一顆 Livox Mid-360，供電由 `lidar-power.service` 控制。

這是通用流程，所有步驟都用代號，不綁定特定機器。各台的實際數值只放在最後的附錄當範例。完整的 16 項檢查和門檻見 [README.md](README.md)。

## 代號

| 代號 | 意思 | 怎麼取得 |
|---|---|---|
| `<埠>` | LiDAR 接的網路埠 | 第 3.1 步 |
| `<LiDAR IP>` | LiDAR 自己的 IP | 第 3.2 步 |
| `<目的地 IP>` | LiDAR 送資料過去的 IP，存在 LiDAR 內部 | 第 3.2 步 |
| `lidar/configure` | 記錄這台的 `<埠>`、`<LiDAR IP>`、`<目的地 IP>` 的檔案 | 第 3.5 步產生 |
| `<容器>` | 執行 Livox ROS 2 驅動的 Docker 容器名稱（只有第 8 節用到） | 第 8.1 步 |
| `<命名空間>` | 應用程式的 ROS 命名空間（只有第 8 節用到） | 第 8.1 步 |

每台的這些值可能不同，**不要沿用別台的數值**。

`<目的地 IP>` 不統一（2026-12-08 決定），每台都照同一個順序處理：

1. 找出 `<LiDAR IP>`（第 3.2 步）。
2. 找出 `<目的地 IP>`（第 3.2 步，和上一步是同一個指令）。它不在 `<埠>` 上時加臨時 IP（第 3.3 步），否則板子收不到資料。
3. 把 `<埠>` 和兩個 IP 記錄到 `lidar/configure`（第 3.5 步）。
4. 把這兩個 IP 交給測試檔（第 4 節）。測試檔沒有預設 IP，也不會自己讀 `lidar/configure`。

## 0. 安全規則

- 不碰 GPIO35（`PH.00`，蜂鳴器）；禁用 `lidar_pwr.py test`。2026-12-08 起本專案的 `lidar_pwr.py` 已拿掉 `GPIO35` 和 `test` 兩個選項（尚未實機執行）；板子上若還留著舊版檔案，這條規則照樣適用。
- 不用 `reboot`：`sync && sudo poweroff`，按電池鍵斷電，等 10 秒以上再開機。
- 不用 `gpioget` 讀腳位：它會把腳位切成輸入，可能讓 LiDAR 斷電。
- 供電只交給 `lidar-power.service`；服務在跑時不要用 `lidar_pwr.py`。
- 驗證程式只接收資料，不對 LiDAR 送指令。

## 1. 前置條件（每台一次）

- 帳號 `syncrobotic` 已存在。
- 已執行 `sudo bash offline_setup.sh`，第 1 階段顯示 `lidar-power.service: enabled=enabled active=active`。
- LiDAR 的電源線和網路線已接好。

`syncrobotic` 在 `gpio` 群組時，斷電重開後服務會自己啟動並讓 LiDAR 上電（2026-12-08 一台實機確認，使用者回報）。

## 2. 確認供電（唯讀）

```bash
systemctl is-active lidar-power.service; journalctl -u lidar-power.service -n 3 --no-pager -o cat
```

```bash
sudo grep -E 'PBB\.0[01]' /sys/kernel/debug/gpio
```

| 項目 | 通過條件 |
|---|---|
| 服務狀態 | `active` |
| 日誌最後一行 | `GPIO08=0, LiDAR power on` |
| `PBB.00`（GPIO09） | 持有者 `lidar-power`，`out hi` |
| `PBB.01`（GPIO08） | 持有者 `lidar-power`，`out lo` |

任何一項不符，先照第 6 節處理，不要往下做。

`gpioinfo` 顯示的 `active-high` 是極性設定，不是目前的電位；電位要看上面的 `/sys/kernel/debug/gpio`。

## 3. 網路設定

### 3.1 找出 `<埠>`

```bash
ip -br link | grep enP5p1s0; ip -br addr | grep enP5p1s0; grep -H . /sys/class/net/enP5p1s0f*/speed
```

LiDAR 的埠狀態是 `UP`，速度是 `100`。有多個埠符合時，用第 6 節的確實斷電，看哪個埠跟著變成 `NO-CARRIER`。

### 3.2 找出 `<LiDAR IP>` 和 `<目的地 IP>`

監聽 10 秒內的 5 個 ARP 封包，不送任何封包：

```bash
sudo python3 -c "import socket as S;s=S.socket(S.AF_PACKET,S.SOCK_RAW,S.htons(0x0806));s.bind(('<埠>',0));s.settimeout(10);[print(S.inet_ntoa(p[28:32]),'asks for',S.inet_ntoa(p[38:42])) for p in (s.recv(64) for _ in range(5))]"
```

| 輸出 | 判讀 | 下一步 |
|---|---|---|
| 重複出現 `A asks for B` | `A` = `<LiDAR IP>`，`B` = `<目的地 IP>`，板子上沒有 `B` | 做 3.3 |
| 以 `timeout` 結束 | LiDAR 已找到目的地，或 LiDAR 沒電 | 用 `ip neigh show dev <埠>` 取得 `<LiDAR IP>`；`<目的地 IP>` 是該埠現有的 IP；跳到 3.4 |

LiDAR 只把資料送到存在它內部的 `<目的地 IP>`，不廣播。綁其他 IP 不會收到任何封包。

### 3.3 加臨時 IP（會改網路設定，斷電後消失）

```bash
sudo ip addr add <目的地 IP>/32 dev <埠>
```

### 3.4 確認路由和連線

```bash
ip -br addr show <埠>; ip route get <LiDAR IP>; ping -c 3 -I <埠> <LiDAR IP>
```

| 項目 | 通過條件 |
|---|---|
| `<埠>` 的位址 | 包含 `<目的地 IP>` |
| `ip route get` | 顯示 `dev <埠>` |
| `ping` | 有回應 |

`ip route get` 走到別的埠時（另一個埠佔用同網段），加一條路由：

```bash
sudo ip route add <LiDAR IP>/32 dev <埠>
```

### 3.5 記錄到 `lidar/configure`

3.4 的三項都通過後才記錄，避免把錯的值存下來。在專案資料夾下執行，把三個代號換成實際的值：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
printf '# %s %s\nLIDAR_PORT=%s\nLIDAR_IP=%s\nLIDAR_HOST_IP=%s\n' "$(tr -d '\0' < /proc/device-tree/serial-number)" "$(date +%F)" <埠> <LiDAR IP> <目的地 IP> > lidar/configure && cat lidar/configure
```

產生的檔案像這樣（數值是範例）：

```text
# 1425224012345 2026-12-08
LIDAR_PORT=enP5p1s0f2
LIDAR_IP=192.168.1.143
LIDAR_HOST_IP=192.168.1.103
```

| 內容 | 意思 |
|---|---|
| 第一行註解 | Jetson 序號和記錄日期，用來分辨是哪一台、哪一天記的 |
| `LIDAR_PORT` | `<埠>` |
| `LIDAR_IP` | `<LiDAR IP>` |
| `LIDAR_HOST_IP` | `<目的地 IP>`，名稱對應測試檔的 `--host-ip` |

用法和注意事項：

- **後面的指令可以先載入它**，不用再手動換代號：`. lidar/configure` 之後就能用 `$LIDAR_PORT`、`$LIDAR_IP`、`$LIDAR_HOST_IP`（只在同一個終端機、同一行指令或之後的指令有效）。
- **下次開機可以沿用**：略過 3.1、3.2，載入後直接做 3.3（臨時 IP 斷電就消失，還是要重加）和 3.4。

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
. lidar/configure && sudo ip addr add "$LIDAR_HOST_IP/32" dev "$LIDAR_PORT"
. lidar/configure && ip -br addr show "$LIDAR_PORT"; ip route get "$LIDAR_IP"; ping -c 3 -I "$LIDAR_PORT" "$LIDAR_IP"
```

- **換過 LiDAR 或換過接的埠**，或 3.4 用檔案裡的值不通過時，重做 3.1–3.5，重新記錄。
- **這個檔每台不同**，已列在 `.gitignore`，不會進 repo。從筆電複製專案資料夾到新機器時，確認裡面沒有帶著別台的 `lidar/configure`。
- 記錄指令是 2026-12-08 新增的，尚未實機執行。

### 3.6 確認埠沒有被佔用

```bash
sudo ss -ulpn | grep -E ':56[234]01'
```

| 結果 | 意思 | 下一步 |
|---|---|---|
| 沒有輸出 | 沒有程式在收 LiDAR 資料 | 第 4 節 |
| 出現 `livox_ros_drive` | 應用程式的 Livox 驅動正在收 | 驗證程式無法同時接收（`Address already in use`）。不停應用程式就改做第 8 節；是否停掉應用程式由負責人決定，停掉會讓定位和導航失效 |
| 出現 `python3` | 可能是沒關掉的 `lidar_status.py`／`lidar_livox.py` | 先關掉它，再做第 4 節 |

## 4. 執行驗證

LiDAR 保持靜止，周圍有可反射的物體。

```bash
python3 lidar_livox.py --host-ip <目的地 IP> --lidar-ip <LiDAR IP>
```

接收 30 秒。LiDAR 在移動時加 `--moving`，略過 IMU 靜止檢查。

已經做過 3.5 的話，可以在專案資料夾下用記錄的值執行：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
. lidar/configure && python3 lidar/lidar_livox.py --host-ip "$LIDAR_HOST_IP" --lidar-ip "$LIDAR_IP"
```

`--host-ip`、`--lidar-ip` 必填（`lidar-livox-1.4` 起沒有預設值），少一個程式會直接結束並印出用法。

其他測試檔也用同樣的兩個 IP：

| 測試檔 | 帶法 | 沒帶 IP 時 |
|---|---|---|
| `lidar_livox.py` | `--host-ip <目的地 IP> --lidar-ip <LiDAR IP>` | 不執行，印用法 |
| `lidar_status.py` | `python3 lidar_status.py <目的地 IP> [秒數]` | 不執行，印用法 |
| `lidar_raw_capture.py` | `python3 lidar_raw_capture.py <目的地 IP> <LiDAR IP> [點雲包數] [IMU 包數]` | 不執行，印用法 |
| `board_test.py` 的 `lidar` 項目 | `sudo python3 board_test.py --only lidar --lidar-host-ip <目的地 IP> --lidar-ip <LiDAR IP>` | 照舊執行：收任何位址、任何來源的狀態訊息，細節會註明沒有檢查這兩個 IP |

`board_test.py` 有帶 IP 時，只在 `<目的地 IP>` 上接收，而且只接受 `<LiDAR IP>` 送來的狀態訊息；來源是別的 IP 會判 FAIL 並列出實際來源。

## 5. 判定

| 判定 | 意思 |
|---|---|
| PASS | 16 項檢查全部 OK |
| FAIL | 收得到資料，但有項目未達標準 |
| ERROR | 無法完成接收（沒電、IP 不對、埠被佔用） |

主要通過條件：狀態全為 `SAMPLING`、沒有故障碼、點雲約 20 萬點/秒且無遺失、IMU 約 200 Hz、加速度大小約 1 g、核心 UDP 丟包為 0。

## 6. 排除問題

| 現象 | 原因 | 處理 |
|---|---|---|
| 服務 `failed`，日誌有 `Permission denied` | `syncrobotic` 不在 `gpio` 群組 | 重跑 `offline_setup.sh` |
| 服務 `failed`，日誌有 `resource busy` | 腳位被其他程式佔用 | 停掉佔用的程式後重啟服務 |
| `10 秒內收不到 LiDAR 狀態訊息` | `<目的地 IP>` 不對或不在埠上；LiDAR 沒電 | 重做第 2 節和 3.2 |
| `無法綁定` | 埠被佔用，或板子上沒有 `<目的地 IP>` | 重做 3.4、3.6 |
| 狀態 `ERROR`，故障碼 `0x0210xxxx`–`0x0219xxxx` | 掃描模組異常，LiDAR 卡在錯誤狀態 | 做確實斷電 |
| 驗證中途收不到資料 | 臨時 IP 被 NetworkManager 清掉 | 重做 3.3 |

**確實斷電再上電**（會操作 GPIO）：

```bash
sudo systemctl stop lidar-power.service; sleep 15; cat /sys/class/net/<埠>/carrier
```

印出 `0` 表示 LiDAR 確實斷電。印出 `1` 表示 LiDAR 的電不受服務控制，停止並回報。

```bash
sudo systemctl start lidar-power.service; sleep 30; ip -br addr show <埠>
```

臨時 IP 不見就重做 3.3，再從第 4 節重跑。斷電後故障碼仍在，交給硬體團隊。

## 7. 收尾

還原臨時設定（有加才要做）：

```bash
sudo ip addr del <目的地 IP>/32 dev <埠>
```

`lidar/configure` 不用刪，下次開機還要用（見第 3.5 步）。

- 交付 `lidar-results/<時間>_<識別碼>/` 整個資料夾，連同 `lidar/configure`。
- 在附錄的表格補一列這台的 `<埠>`、`<LiDAR IP>`、`<目的地 IP>` 和判定。

## 8. 埠被應用程式佔用時：從 ROS topic 檢查

第 3.6 步出現 `livox_ros_drive`、又不能停掉應用程式時用這個方式。它只讀取 ROS topic，不停止、也不修改任何應用程式（會多訂閱一份資料，增加少量 CPU 負擔）。

**這不是正式驗證**：不產生證據檔，涵蓋的項目也比第 4 節少（見 8.4）。正式判定仍以第 4 節的 `lidar_livox.py` 為準。

### 8.1 找出 `<容器>` 和 `<命名空間>`

```bash
docker ps --format '{{.Names}}\t{{.Image}}'
```

帳號不在 `docker` 群組時，`docker` 指令前面都要加 `sudo`。找出跑 Livox 驅動的容器後，列出 topic：

```bash
docker exec <容器> bash -c 'source /opt/ros/humble/setup.bash; ros2 topic list' 2>&1 | grep -E 'livox|lio_odom'
```

輸出像 `/<命名空間>/livox/lidar`，前面那一段就是 `<命名空間>`。

### 8.2 量測

下面四個指令的前半段相同：進容器、載入 ROS 和工作區的 `setup.bash`。工作區路徑每個映像可能不同，指令裡列的兩個路徑是 dog1 的映像用的，找不到時向應用團隊確認。

```bash
# 點雲頻率（15 秒後自動結束）
docker exec <容器> bash -c 'source /opt/ros/humble/setup.bash; for f in /home/syncrobotic/robot_ws/install/setup.bash /ros2_ws/install/setup.bash; do [ -f "$f" ] && source "$f"; done; timeout -s INT 15 ros2 topic hz /<命名空間>/livox/lidar' 2>&1 | grep -v 'ros2: '
```

```bash
# IMU 頻率
docker exec <容器> bash -c 'source /opt/ros/humble/setup.bash; for f in /home/syncrobotic/robot_ws/install/setup.bash /ros2_ws/install/setup.bash; do [ -f "$f" ] && source "$f"; done; timeout -s INT 15 ros2 topic hz /<命名空間>/livox/imu' 2>&1 | grep -v 'ros2: '
```

```bash
# 每幀點數
docker exec <容器> bash -c 'source /opt/ros/humble/setup.bash; for f in /home/syncrobotic/robot_ws/install/setup.bash /ros2_ws/install/setup.bash; do [ -f "$f" ] && source "$f"; done; ros2 topic echo --once /<命名空間>/livox/lidar' 2>&1 | grep -E 'point_num|lidar_id|timebase'
```

```bash
# 定位輸出頻率（用來判斷應用程式是否也少收點雲；有跑 Point-LIO 才有這個 topic）
docker exec <容器> bash -c 'source /opt/ros/humble/setup.bash; for f in /home/syncrobotic/robot_ws/install/setup.bash /ros2_ws/install/setup.bash; do [ -f "$f" ] && source "$f"; done; timeout -s INT 30 ros2 topic hz /<命名空間>/pointlio/lio_odom' 2>&1 | grep -v 'ros2: '
```

注意：

- ROS 只裝在容器裡，板子的系統上沒有 `/opt/ros/humble/setup.bash`，所以要用 `docker exec` 進容器。
- 一定要載入工作區的 `setup.bash`。點雲用的是驅動自訂的格式 `livox_ros_driver2/msg/CustomMsg`，少了這一步會出現 `The message type ... is invalid`。
- 容器把 CycloneDDS 的除錯訊息輸出到畫面時，用 `grep -v 'ros2: '` 濾掉。不要拿掉容器的 DDS 設定：它把 ROS 通訊限定在本機，拿掉後會找不到其他節點。

### 8.3 判讀

| 量測 | 預期 |
|---|---|
| IMU 頻率 | 約 200 Hz |
| 點雲頻率 | 約 10 Hz |
| 每幀點數 `point_num` | 約 20,000（× 10 Hz ≈ 20 萬點/秒） |
| 定位輸出頻率 | 約 10 Hz |

`ros2 topic hz` 的最大間隔明顯大於 0.1 秒，表示有掉幀。掉幀可能發生在 LiDAR 之後的任何一段（驅動、DDS、訂閱端），這個方式分不出是哪一段；要不要處理由應用團隊判斷。實測範例見 [LIDAR_CHECK_dog1_2026-12-03.md](../../docs/LIDAR_CHECK_dog1_2026-12-03.md)。

### 8.4 兩種方式涵蓋的範圍

| 檢查 | 第 4 節 `lidar_livox.py` | 第 8 節 ROS topic |
|---|---|---|
| LiDAR 狀態（SAMPLING）、HMS 故障碼 | ✅ | ❌ |
| 封包層：CRC、長度、`udp_cnt` 連續、時間戳遺失 | ✅ | ❌ |
| 點速率、IMU 速率 | ✅ | ✅（以 topic 頻率 × 每幀點數換算） |
| 點的合理性（有回波比例、超出範圍比例）、靜止 1 g | ✅ | ❌ |
| 俯視圖 | ✅ | ❌ |
| 驅動 → ROS → 應用程式（Point-LIO）這一段 | ❌ | ✅ |
| 需要停掉應用程式 | 要 | 不用 |
| 證據檔（`result.json`、SHA-256） | 有 | 沒有，只有終端機輸出 |

## 附錄：各台紀錄（範例，不可直接沿用）

| 機器 | 日期 | `<埠>` | `<LiDAR IP>` | `<目的地 IP>` | 加臨時 IP | 判定 |
|---|---|---|---|---|---|---|
| dog1 | 2026-12-01 | f2 | `192.168.1.154` | `192.168.1.100` | 不用 | 見 [README.md](README.md) |
| dog2 | 2026-11-27 | f3 | `192.168.1.102` | `192.168.1.144` | 要，另加路由 | PASS |
| 未記錄 | 2026-12-08 | f2 | `192.168.1.143` | `192.168.1.103` | 要 | 未確認（第一次 FAIL：`ERROR`，故障碼 `0x02100003`、`0x02160003`、`0x04010002`；斷電重上電後的結果未記錄） |

## 尚未確認

- **2026-12-08 改的測試檔還沒在實機跑過**：`lidar_livox.py` 1.4（IP 必填）、`lidar_status.py`、`lidar_raw_capture.py` 的新參數順序、`board_test.py` 的 `--lidar-host-ip`／`--lidar-ip`。
- **臨時 IP 斷電後會消失**：`<目的地 IP>` 不統一，所以每次開機後仍要重做第 3.3 步。要不要寫成固定網路設定，尚未決定。
- **應用程式的 Livox 驅動會不會自動改寫 `<目的地 IP>`**：依 Livox SDK2 的一般行為推測會，沒有在實機驗證。
- **`0x04010002`（warning）的意思**：`lidar_livox.py` 的說明表沒有收錄。
- **第 8 節只在 dog1 一台跑過**（2026-12-03）：其他映像的容器名稱、工作區路徑、topic 名稱是否相同沒有確認。
