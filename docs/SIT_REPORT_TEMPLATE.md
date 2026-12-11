# SIT 測試報告範本（機器狗整機）

> 2026-12-09 建立。一台機器狗出一份報告，分成 AI 板（感知板）、運動板、跨板整合三段。
> AI 板項目對應 [RUN_STEPS.md](RUN_STEPS.md) 的步驟，運動板 MB-01 到 MB-04 對應 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md)；其他運動板和跨板項目多半還沒有現成的測試程式或通過門檻，標「待定」的地方要有規格來源後再補，不要自行填數字。
>
> 使用方式：每台機器複製一份，檔名建議 `SIT_<機器狗編號>_<日期>.md`，填「結果」和「備註」欄。

## 1. 整機資訊

| 欄位 | 內容 | 取得方式 |
|---|---|---|
| 機器狗編號 | | |
| AI 板序號 | | 在 AI 板上執行 `tr -d '\0' < /proc/device-tree/serial-number; echo` |
| 運動板序號 | | 在運動板上執行同一個指令 |
| AI 板 JetPack／核心版本 | | `head -n 1 /etc/nv_tegra_release`、`uname -r` |
| 運動板 JetPack／核心版本 | | 同上，在運動板上執行 |
| 測試程式版本 | | `board_test.py`、`lidar/lidar_livox.py`（`SCRIPT_VERSION`）、`imu_yis.py` |
| LiDAR 序號、IP、目的地 IP、網路埠 | | `cat lidar/configure` |
| 供電方式 | 電池／外接電源 | |
| 測試日期、地點 | | |
| 測試人員 | | |

## 2. 結果代號

| 代號 | 意義 |
|---|---|
| PASS | 符合通過條件 |
| FAIL | 不符合；備註寫原因和當時的輸出 |
| WARN | 能動作但有疑慮，例如 LiDAR 的 UDP 埠被應用程式佔用 |
| 未測 | 這次沒測；備註寫原因，例如「沒有 SIM 卡」「通過門檻待定」 |
| N/A | 這台機器沒有這個配置 |

## 3. AI 板（感知板）項目

| 編號 | 項目 | 方法 | 通過條件 | 結果 | 備註 |
|---|---|---|---|---|---|
| AI-01 | 環境檢查 | RUN_STEPS 第 5 步 `check_env.py` | 沒有 MISSING | | |
| AI-02 | 相機安裝確認 | RUN_STEPS 第 6 步 `install_camera.sh --verify` | 照第 6 步的通過條件 | | |
| AI-03 | Wi-Fi | RUN_STEPS 第 15 步 `board_test.py --auto`（`wifi`） | 程式判定 OK | | |
| AI-04 | 藍牙 | 同上（`bluetooth`） | 同上 | | |
| AI-05 | SIM／行動網路 | 同上（`sim`） | 同上 | | 需要 SIM 卡有行動數據 |
| AI-06 | GPS | 同上（`gps`） | 同上 | | 天線要看得到天空 |
| AI-07 | PPS | 同上（`pps`） | 同上 | | 同上 |
| AI-08 | USB 感測器板 | 同上（`usb_sensor_board`） | 同上 | | |
| AI-09 | I2C | 同上（`i2c`） | 同上 | | |
| AI-10 | 乙太網路 | 第 15 步 `ethernet_auto`，加第 16 步 `ethernet_manual` | 兩項都 OK；四個 RJ45 埠逐一插線 | | |
| AI-11 | USB 麥克風 | 第 15 步 `usb_mic_auto`，加第 16 步 `usb_mic_manual` | 兩項都 OK；錄音有聲音 | | |
| AI-12 | 超音波 | 第 15 步 `ultrasonic_auto`，加第 16 步 `ultrasonic_manual` | 兩項都 OK；放、移開障礙物時距離會變 | | |
| AI-13 | LED | 第 16 步 `led` | 前、後兩顆各看一次滅 → 微亮 → 全亮 → 滅 | | |
| AI-14 | 前後相機串流 | RUN_STEPS 第 8 步目視 | 前後沒裝反、畫面沒有顛倒 | | 沒有證據檔，可附截圖 |
| AI-15 | 相機驗證 | RUN_STEPS 第 17 步 `camera/camera_v4l2.py` | PASS（幀率 ≥ 28.5 fps、掉幀 0、最大間隔 ≤ 66.7 ms） | | |
| AI-16 | LiDAR（板級） | 第 15 步 `board_test.py --auto`（`lidar`） | 供電、GPIO 正常，收到 LiDAR 的狀態訊息 | | UDP 56201 被佔用時是 WARN |
| AI-17 | LiDAR（資料） | RUN_STEPS 第 18 步 `lidar/lidar_livox.py` | PASS，16 項都 OK，遺失 0 | | 狀態 ERROR 時照 `lidar/lidar_flow.md` 第 6 節處理後重測 |

## 4. 運動板項目

| 編號 | 項目 | 方法 | 通過條件 | 結果 | 備註 |
|---|---|---|---|---|---|
| MB-01 | YIS IMU | MOTION_RUN_STEPS 第 3 步 `imu_yis.py` | 程式判定 PASS | | |
| MB-02 | CAN 轉接器辨識 | MOTION_RUN_STEPS 第 4 步 `can_adapter_check.py` | OVERALL: PASS（C1 `196d:f001` 剛好 2 個；C2 兩個 USB by-path 連結各指到不同 `ttyACM*`；C3 驅動是 `cdc_acm`；C4 和 `motor_can/script_cfgs` 的對應一致；C6 `emuc2socketcan.ko` 已安裝且版本相符、`emucd_64` 可執行） | | 只讀，不啟用介面；C4 不一致是 WARN |
| MB-03 | 馬達 CAN 介面啟用（can1–can4） | MOTION_RUN_STEPS 第 5 步：`innodisk_can_rename_start.sh` 啟動，再跑 `can_iface_check.py` | OVERALL: PASS（D1 四個介面存在；D2 都是 UP；D4 兩個 `emucd_64` 在跑、對應正確、參數 `-f0 -s9`（CAN2.0B、1 Mbps）；D5 錯誤計數 0） | | 驅動不回報 bitrate／狀態時 D3 是 INFO；D6 收包數只記錄 |
| MB-04 | 四腿馬達通訊 | MOTION_RUN_STEPS 第 6 步 `motor_can_check.py`，確認後輸入 `y` | OVERALL: PASS（E1 送出前匯流排安靜；E2 12 顆馬達（4 腿 × 關節 ID 2、3、4）都在正確介面回覆；E3 回覆的關節 ID 正確、同一關節 ID 四腿設定一致） | | 前置：MB-03 PASS、架高、急停可及、Rust 控制程式沒在跑。只送讀設定命令（`0x302`–`0x304`），不致能馬達。腿位對應未驗 |
| MB-05 | BMS 讀值（can0） | `bms_can/bms_can0_monitor.py` 或 `bms_soc_voltage_logger.py` | 有收到資料；電芯壓差、溫度、SOC 的門檻待定 | | 待定：判定程式和門檻還沒做；程式會送 `0x87`／`0x86` |
| MB-06 | 急停按鈕輸入 | 讀 GPIO02、GPIO04 | 按下和放開時讀值會改變 | | 實際接線待確認；GPIO02 的腳位名稱兩個檔案寫的不一樣（PP.06／PAC.05） |
| MB-07 | 狀態燈（WS2814） | `led_ws2814/ws2814_x4_and_estop_system.py` 目視 | 4 顆燈都亮，顏色正確 | | |
| MB-08 | BNO085 IMU | 待定 | 待定 | | 裝在哪塊板、用哪個 UART 待確認 |

## 5. 跨板整合項目

| 編號 | 項目 | 方法 | 通過條件 | 結果 | 備註 |
|---|---|---|---|---|---|
| SYS-01 | 板間網路 | 兩邊互相 ping，持續時間待定 | 不掉包；延遲門檻待定 | | 兩塊板的連接方式待確認 |
| SYS-02 | 時間同步 | 兩邊執行 `chronyc tracking` | 時鐘差門檻待定 | | |
| SYS-03 | 開機和電源順序 | 用電池開機 | 兩塊板都正常開機，`lidar-power.service` 是 active | | 關機一律 `sync && sudo poweroff`，再按電池鍵斷電、等 10 秒 |
| SYS-04 | 急停鏈 | 按急停 | 兩邊都進入安全狀態 | | 待定：方法和程式還沒做；涉及馬達 |
| SYS-05 | 控制命令路徑 | AI 板送命令，運動板回應 | 待定 | | 待定：方法和程式還沒做；涉及 CAN、馬達 |
| SYS-06 | 同時負載 | 相機、LiDAR、IMU 同時運作，持續時間待定 | 不掉資料；溫度門檻待定 | | 找單項測試抓不到的問題，例如頻寬、散熱 |

## 6. 總結

| 欄位 | 內容 |
|---|---|
| 整機判定 | PASS／FAIL／有條件通過 |
| FAIL 項目 | 編號和原因 |
| WARN 項目 | 編號和原因 |
| 未測項目 | 編號和原因 |
| 後續處理 | |
| 測試者簽名、日期 | |
| 審核者簽名、日期 | |

判定原則（建議）：

- 有任何 FAIL → FAIL。
- 沒有 FAIL，但有 WARN 或未測 → 有條件通過，條件寫在「後續處理」。
- 全部 PASS 或 N/A → PASS。

## 7. 附件

AI 板照 [RUN_STEPS.md](RUN_STEPS.md) 第 20 步、運動板照 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md) 第 7 步收集，以 AI 板序號命名：

- `offline_setup.sh`、`check_env.py`、`install_camera.sh --verify` 的輸出
- `test_logs/`（`board_test` 的 log 和 JSON）
- `camera-results/`、`lidar-results/`
- 運動板 `~/project/imu-results/`
- `lidar/configure`
- 第 8 步的相機截圖（如果有）
- 運動板 `/home/nvidia/project/test_logs/`（`can_adapter_check`、`can_iface_check`、`motor_can_check` 的 log 和 JSON）
- 運動板和跨板其他項目的指令輸出

## 待確認事項

| 事項 | 影響的項目 |
|---|---|
| 運動板和跨板的通過門檻（電芯壓差、溫度、SOC、時鐘差、網路延遲、負載時間） | MB-05、SYS-01、SYS-02、SYS-06 |
| 腿位對應（腳本註解寫 `can1`=右後、`can2`=右前、`can3`=左前、`can4`=左後，未實機驗證） | MB-04 與之後會讓馬達出力的項目 |
| 運動板型號（`BOARD_DISCOVERY` 記為 Orin Nano Super 開發套件，不是 AGX Orin） | 整機資訊 |
| 兩塊板之間的連接方式 | SYS-01、SYS-05 |
| GPIO02、GPIO04 實際接到什麼 | MB-06 |
| BNO085 裝在哪塊板 | MB-08 |
