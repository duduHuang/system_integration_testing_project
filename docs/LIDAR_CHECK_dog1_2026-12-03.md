# LiDAR 檢查紀錄：dog1，2026-12-03（草稿，待使用者確認）

> **草稿**：內容整理自 2026-12-03 使用者在感知板上執行並貼回的終端機輸出。還沒交給應用團隊。

## 0. 摘要

- **LiDAR 有正常送資料，系統收得到。** 內建 IMU 200 Hz；點雲每幀約 20,000 點、10 Hz，等於每秒 200,000 點，符合 Livox Mid-360 手冊規格。
- **這台感知板開機就會啟動整套機器人應用程式（Docker 容器 `robot01`）。** 其中的 Livox ROS 2 驅動佔住 LiDAR 的三個 UDP 埠，所以本專案的 `lidar_livox.py` 在應用程式執行時**無法使用**（ERROR：`Address already in use`）。
- 因此 LiDAR 依「埠有沒有被佔用」分成兩種測試方式：方式 A 是 `lidar_livox.py`，方式 B 是從 ROS topic 檢查。做法見 [lidar_flow.md](../project/lidar/lidar_flow.md) 第 3.6、4、8 節。
- **點雲偶爾掉幀**（15～30 秒內約 1 次、每次約 2 幀），定位輸出 `lio_odom` 也有同樣的間隔。推測原因是通訊層的接收緩衝區（416 KB）比一幀點雲（約 380 KB）大不了多少，**待應用團隊確認**。

## 1. 兩種測試方式（當天用的數值）

通用做法已移到 [project/lidar/lidar_flow.md](../project/lidar/lidar_flow.md)（2026-12-08）：判斷埠有沒有被佔用在第 3.6 節，方式 A 在第 4 節，方式 B 的指令和兩種方式的涵蓋範圍在第 8 節。這裡只留當天 dog1 用的數值。

| 項目 | 當天的值 |
|---|---|
| 方式 A（`lidar_livox.py`）的參數 | `--host-ip 192.168.1.100 --lidar-ip 192.168.1.154`（LiDAR 接 f2，f2 上有 `192.168.1.100/24`） |
| 方式 B 的 `<容器>` | `robot01` |
| 方式 B 的 `<命名空間>` | `robot01`（topic 為 `/robot01/livox/lidar`、`/robot01/livox/imu`、`/robot01/pointlio/lio_odom`） |
| 容器內的工作區 `setup.bash` | 指令同時嘗試 `/home/syncrobotic/robot_ws/install/setup.bash` 和 `/ros2_ws/install/setup.bash`，當天沒有確認實際用到哪一個 |

方式 A 之前的實機結果：dog1 2026-11-26、dog2 2026-11-27 都是 PASS（[project/lidar/README.md](../project/lidar/README.md) 第 10 節）。當時板上沒有應用程式在跑。

## 2. 現場發現：開機就執行的應用程式

感知板 `arc6n0-syr`（Wi-Fi `10.8.140.110`），應用程式約在 03:11–03:12 啟動（`ps` 的時間；依結果資料夾的 UTC 時間推算，主機時鐘應為 UTC）。

**佔用 LiDAR 埠的程式**（`sudo ss -ulpn`）：

```text
UNCONN 0 0 255.255.255.255:56201 0.0.0.0:* users:(("livox_ros_drive",pid=4123,fd=26))
UNCONN 0 0   192.168.1.100:56201 0.0.0.0:* users:(("livox_ros_drive",pid=4123,fd=25))
UNCONN 0 0   192.168.1.100:56301 0.0.0.0:* users:(("livox_ros_drive",pid=4123,fd=21))
UNCONN 0 0   192.168.1.100:56401 0.0.0.0:* users:(("livox_ros_drive",pid=4123,fd=22))
```

**Docker 容器**：`robot01`（image `syncai-robot-base`，Livox 驅動和導航節點都在這裡）、`syncai_backend`、`syncai_frontend`、`syncai_tts`、`postgres`、`pgadmin`、`temporal`、`temporal_ui`。

**和感測器相關的程式**（命名空間 `/robot01`，機型參數 `g23.yaml`）：

| 程式 | 作用 |
|---|---|
| `livox_ros_driver2_node`（`livox_lidar_publisher`） | Livox ROS 2 驅動，發佈 `/robot01/livox/lidar`、`/robot01/livox/imu` |
| `pointlio_node`、`lio_bridge_node`、`localizer_node` | 用點雲＋**LiDAR 內建 IMU** 做定位 |
| `planner_server`、`controller_server`、`task_runner` | 路徑規劃、運動控制、任務執行（會控制機器人移動） |
| `camera_feeder` | 相機輸入；可能影響相機驗證和串流，未確認 |
| `/usr/local/lib/lidar-power/lidar_power_service.py`（主機上，PID 590） | 開機時控制 LiDAR 供電的服務；程式內容**尚未檢視**。2026-12-08 補充：這是 `livox-mid360-power` 套件裝的 `lidar-power.service`，行為見 [lidar_flow.md](../project/lidar/lidar_flow.md) 第 2 節 |

這也證實了應用層確實使用 LiDAR 內建的 IMU（Point-LIO），`lidar_livox.py` 檢查 IMU 是有必要的。

## 3. 實測結果（2026-12-03 約 05:27–05:40 UTC）

### 3.1 方式 A：ERROR

```text
判定：ERROR
原因：RuntimeError: 無法綁定 192.168.1.100:56201（[Errno 98] Address already in use）。…
結果資料夾：/home/syncrobotic/Documents/system_test_project/modules/lidar/lidar-results/20261203T052733Z_cda957
```

`lidar_status.py` 也一樣，`OSError: [Errno 98] Address already in use`。Errno 98 表示埠被佔用；IP 沒設定時會是 Errno 99，所以網路設定沒有問題。

### 3.2 方式 B

| topic | 量測 | 結果 | 判讀 |
|---|---|---|---|
| `/robot01/livox/imu` | `ros2 topic hz`，15 秒，2,609 則 | 平均 199.94–200.04 Hz，間隔 0.000–0.014 s | ✅ 穩定，符合 200 Hz |
| `/robot01/livox/lidar` | `ros2 topic echo --once` | `point_num: 20064`、`lidar_id: 192` | ✅ × 10 Hz ≈ 200,000 點/秒 |
| `/robot01/livox/lidar` | `ros2 topic hz`，15 秒，134 則 | 平均 9.68–9.99 Hz，間隔 0.080–**0.299** s | ⚠️ 約 1 次長間隔（約少 2 幀） |
| `/robot01/pointlio/lio_odom` | `ros2 topic hz`，30 秒，176 則 | 平均 9.64–10.06 Hz（最後 9.87），間隔 0.046–**0.287** s | ⚠️ 也有 1 次長間隔 |

系統接收緩衝區上限：

```text
net.core.rmem_max = 212992
net.core.rmem_default = 212992
```

`ros2` 啟動時也印出 `failed to increase socket receive buffer size to 1048576 bytes, continuing with 425984 bytes`：容器的 DDS 想開到 1 MB，但系統只給 416 KB（核心會把上限加倍）。

## 4. 掉幀的推測（待應用團隊確認）

- 一幀點雲約 380 KB（20,064 點 × 約 19 bytes，依 `CustomMsg` 的點欄位推算），幾乎塞滿 416 KB 的接收緩衝區。接收端稍晚讀取，整幀就可能被丟掉。IMU 每則訊息很小，所以不受影響，和量到的結果一致。
- 定位輸出 `lio_odom` 也有約 0.29 s 的間隔，所以**應用程式這一側也會偶爾少收點雲**，不只是量測工具自己掉資料。
- 但也可能是 Point-LIO 在 CPU 忙的時候自己跳過一幀（驅動和 Point-LIO 的 CPU 各約 40–55%）。這次兩個 topic 是分開時間量的，分辨不出是哪一種。要分辨，就同時量 `/robot01/livox/lidar` 和 `/robot01/pointlio/lio_odom`，看長間隔是不是出現在同一個時間點。
- 量到的掉幀比例約 0.5–1%。

## 5. 給應用團隊的待確認事項

| # | 項目 | 說明 |
|---|---|---|
| 1 | 點雲掉幀是否影響定位品質、要不要處理 | 常見做法：把 `net.core.rmem_max` 調大到幾 MB，並在 CycloneDDS 設定裡調高 `SocketReceiveBufferSize` 的下限。前者是系統設定，後者是應用程式設定 |
| 2 | 要做方式 A 時，怎麼安全地讓出 LiDAR 埠 | 停掉容器（`robot01`），或用不含 Livox 驅動的方式啟動。停掉會讓定位和導航失效，機器人要處於安全狀態 |
| 3 | `lidar_power_service.py` 的供電邏輯 | 2026-12-08 已確認前半：服務在跑時 GPIO09 high、GPIO08 low，和 EE 說的一致（另一台實機的 `/sys/kernel/debug/gpio`）。供電由主機上的服務控制，不在容器裡。**仍未確認**：在 dog1 上停掉應用程式後 LiDAR 是否維持供電 |
| 4 | `camera_feeder` 是否佔用相機 | 影響 `camera_v4l2.py` 和串流工具 |

## 6. 本專案的後續（未做）

- 各模組的驗證流程原本都假設板上沒有其他程式在用感測器，要補上「先判斷埠有沒有被佔用」這一步。2026-12-08：LiDAR 的部分已補在 [project/lidar/lidar_flow.md](../project/lidar/lidar_flow.md) 第 3.6 節，方式 B 的指令在同一份文件第 8 節；相機、IMU 尚未補。
- 方式 B 的指令沒有產生證據檔。如果要列為正式驗證，就要寫成腳本並走 OpenSpec 提案。
