# 運動板安裝與測試說明（motion board）

> 2026-12-11 從 [NEW_MACHINE_SETUP.md](NEW_MACHINE_SETUP.md)、[RUN_STEPS.md](RUN_STEPS.md) 拆出運動板的內容另寫。感知板（AI 板）的流程仍在那兩份。
>
> **只要照順序下指令**：看同資料夾的 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md)（7 步，含每一步的通過條件）。本文件是各項目的說明、前置條件和排除方式。
>
> **路徑說明**：本文件在 `docs/`。文中 repo 裡的路徑都相對於 `project/motion_board_module/`；運動板上的路徑會寫明 `~/project/` 或 `~/`。
>
> **已在運動板實機跑過**：
>
> - IMU（`imu_yis.py`，2026-11-26：10 秒靜止、310 秒長測、60 秒手動移動都通過）。
> - MB-02 `can_adapter_check.py`（2026-12-10，`emucd_64` 補上執行權限後 OVERALL PASS；這一次是使用者口頭回報，沒有貼輸出）。
> - MB-03 `can_iface_check.py`（2026-12-10 08:55，OVERALL PASS）。
> - MB-04 `motor_can_check.py`（2026-12-10 10:19，OVERALL PASS，12/12 顆回覆）。
> - 2026-12-11 03:21 照 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md) 第 4–6 步重跑：MB-02、MB-03、MB-04 都 OVERALL PASS，馬達設定和 12-10 相同。
>   這次用 2026-12-10 修改過的 `innodisk_can_rename_start.sh`（預設找 `motor_can/`、沒設 `G2_INNODISK_RUN_TEST` 時不報錯），直接 `bash innodisk_can_rename_start.sh` 就啟動成功，不需另外設環境變數。

## ⚠️ 全程禁止

- **不要用 `reboot`**：要重開時，先 `sync && sudo poweroff`，再按電池鍵斷電，等 10 秒以上再開機。
- **CAN 測試只照 MB-02 到 MB-04 的程式做**（BMS 另定）。會送訊框或可能讓馬達動作的程式，執行前要機器狗架高、急停可及、Rust 馬達控制程式（`g2_deploy_rs`）沒在跑。
- **不要用 `innodisk_can_rename_start.sh` 的 `G2_INNODISK_RUN_TEST=1`**：它會在四條腿的 CAN 上送訊框並用 `candump` 記錄，不是正式測試，用 MB-04 代替。
- **不要執行 `uart/serial_test.py`**：它會不停寫入 `/dev/ttyACM0`，而運動板的 `ttyACM0` 是 CAN 轉接器。

## 板子資訊

| 項目 | 內容 | 狀態 |
|---|---|---|
| 主機名稱 | `tegra-ubuntu` | 已確認（實機） |
| 帳號 | `nvidia` | 已確認（實機） |
| IP | `192.168.10.200`，和感知板（`192.168.10.100`）同網段，從感知板直接 `ssh` | 使用者提供（2026-12-11）。`imu/README.md` 和 `BOARD_DISCOVERY_arc6n0-syr.md` 記的 `192.168.1.120` 是舊紀錄 |
| 專案路徑 | CAN 程式放 `~/project/`（`/home/nvidia/project/`）；IMU 程式放 `~/` | 實機用法 |
| 型號 | 硬體探查紀錄 `BOARD_DISCOVERY_arc6n0-syr.md` 記為 Orin Nano Super 開發套件，不是 AGX Orin | **待確認** |
| CAN 轉接器 | 兩個 Innodisk EMUC USB 轉 CAN（USB ID `196d:f001`），驅動 `emuc2socketcan.ko`、常駐程式 `emucd_64` v4.3 | 已確認（實機） |
| 馬達 CAN | USB 埠 2 的轉接器 → `can1`、`can4`；USB 埠 3 → `can2`、`can3`；1 Mbps，CAN2.0B | 已確認（實機） |
| 腿位對應 | 腳本註解寫 `can1`=右後、`can2`=右前、`can3`=左前、`can4`=左後 | **未驗證** |
| CAN 啟動腳本 | `innodisk_can_rename_start.sh`（2026-12-10 修改版），在 `~/project/` 直接執行，不需另外設環境變數 | 已確認（實機，2026-12-11） |
| 馬達 | 每條腿關節 ID 2、3、4，共 12 顆 | 已確認（實機，MB-04） |
| IMU | Yesense YIS 系列，`/dev/ttyTHS0`，115200 baud | 已確認（實機）；型號待確認 |

## 環境準備

### 要放到運動板的檔案

| repo 裡的位置 | 放到運動板 | 用途 |
|---|---|---|
| `imu/imu_yis.py` | `~/` | MB-01 |
| `can_adapter_check.py` | `~/project/` | MB-02 |
| `can_iface_check.py` | `~/project/` | MB-03 |
| `innodisk_can_rename_start.sh` | `~/project/` | MB-03 啟動 CAN 介面 |
| `motor_can/`（整個資料夾） | `~/project/motor_can/` | `emucd_64`、驅動原始碼、設定檔 |
| `motor_can_check.py` | `~/project/` | MB-04 |

`can_adapter_check.py`、`innodisk_can_rename_start.sh` 都預設 `motor_can/` 在同一層，不要拆開放。

**傳檔方式**：從感知板 `scp` 過去。感知板在階段 0 已複製整個 `project/`，其中的 `motion_board_module/` 就是來源；指令見 [MOTION_RUN_STEPS.md](MOTION_RUN_STEPS.md) 第 1 步。`imu/README.md` 第 4 節的「從筆電經感知板跳到運動板（`scp -J`）」是舊做法，IP 也是舊的。

### 執行權限

從 Windows 複製過去的檔案會掉執行權限。`emucd_64` 沒有執行權限時，MB-02 的 C6 會 FAIL，MB-03 的啟動也會失敗：

```bash
cd ~/project && chmod +x motor_can/emucd_64 motor_can/utility/emucd_64
```

### CAN 驅動（`emuc2socketcan.ko`）

- MB-02 的 C6 會檢查驅動已裝在目前 kernel 的 `/lib/modules/<版本>/` 底下、列在 `modules.dep`、版本和 kernel 相符。2026-12-10 實機那台已經裝好（`kernel/drivers/net/can/`，`5.15.185-tegra`）。
- **新運動板怎麼安裝驅動，目前沒有寫好的步驟（待確認）**。`motor_can/start.sh` 會複製並載入模組，但它同時會照 `ttyACM` 編號啟動 `emucd_64`，對應可能和 USB 位置不一致，不適合直接當安裝步驟。

## 各測試項目

項目編號對應 [SIT_REPORT_TEMPLATE.md](SIT_REPORT_TEMPLATE.md)。

### MB-01 IMU（`imu_yis.py`）

完整說明見 `imu/README.md`。

- 前置條件：帳號在 `dialout` 群組；沒有其他程式開著 `/dev/ttyTHS0`（`sudo fuser -v /dev/ttyTHS0`，例如 `g2_deploy_rs`）；機器人靜止；驗證期間不要操作馬達控制程式和 CAN。
- 會測：每一幀都收到、數值合理、資料到達時序。不寫入 IMU、不改設定。
- 結果存在執行目錄下的 `imu-results/`。

### MB-02 CAN 轉接器辨識（`can_adapter_check.py`）

只讀，不開 `ttyACM*`、不載入模組、不啟動 `emucd_64`、不設定介面，不需要 sudo。

| 檢查 | 內容 | 不符合時 |
|---|---|---|
| C1 | `196d:f001` 剛好 2 個 | FAIL |
| C2 | 兩個 USB by-path 連結（`platform-3610000.usb-usb-0:2:1.0`、`…0:3:1.0`）都在，各指到不同的 `ttyACM*` | FAIL |
| C3 | 兩個 tty 的驅動是 `cdc_acm`，上層 USB 是 `196d:f001` | FAIL |
| C4 | `motor_can/script_cfgs/dev_*.sh` 的 `ttyACM` 對應和 by-path 對應一致 | WARN |
| C5 | `emuc2socketcan` 模組、`emucd_64`、`can1`–`can4` 的狀態 | 只記錄 |
| C6 | 驅動已安裝且版本相符；`emucd_64` 存在且可執行 | FAIL |

兩個轉接器回報的序號相同（空字串），所以只能用 USB 實體位置區分，不能用序號或 `ttyACM` 編號。

### MB-03 馬達 CAN 介面啟用（`innodisk_can_rename_start.sh` + `can_iface_check.py`）

- 先用 `innodisk_can_rename_start.sh` 依 USB 位置啟動兩個 `emucd_64`，建立並啟用 `can1`–`can4`。腳本內部會用 `sudo`。
  - `emucd_64` 預設找腳本旁邊，找不到時用 `motor_can/`；也可以用 `G2_INNODISK_DIR` 指定。
  - 過程中出現一次 `Killed` 是腳本結束舊的 `emucd_64` 造成，無害。
- 再用 `can_iface_check.py` 檢查（只讀，不送訊框）：

| 檢查 | 內容 | 不符合時 |
|---|---|---|
| D1 | `can1`–`can4` 都存在且是 CAN 介面 | FAIL |
| D2 | 四個介面都是 UP | FAIL |
| D3 | 速率和匯流排狀態 | 速率不對或 BUS-OFF 是 FAIL；`emuc2socketcan` 不回報這些資料時是 INFO |
| D4 | 兩個 `emucd_64` 在跑、對應正確、參數 `-f0`（CAN2.0B）`-s9`（1 Mbps） | FAIL |
| D5 | 錯誤計數都是 0 | WARN |
| D6 | 3 秒內收到的封包數 | 只記錄 |

D6 收到 0 個封包本身分不出是馬達不主動送資料，還是沒接或沒電，由 MB-04 確認。2026-12-10 實機 D6 是 0，但 MB-04 12 顆都有回覆，表示那台的馬達只是不主動送資料。

### MB-04 四腿馬達通訊（`motor_can_check.py`）

- 前置條件：MB-03 PASS；機器狗架高、急停可及；`g2_deploy_rs` 沒在跑。
- 只送一種命令：讀設定（GET_CONFIG），送 `0x302`–`0x304`（DLC 0），馬達回 `0x312`–`0x314`（DLC 8）。不致能馬達、不產生扭力。
- 只用 Python 標準函式庫，不需要 `can-utils`、不需要 sudo。

| 檢查 | 內容 | 不符合時 |
|---|---|---|
| E1 | 送出前監聽 1 秒，匯流排要安靜 | FAIL，且不送任何訊框 |
| （確認） | 列出 12 個要送的訊框，輸入 `y` 才送 | 沒輸入 `y` 是 SKIP |
| E2 | 12 顆馬達都在正確的介面回覆、DLC 8 | FAIL |
| E3 | 回覆的關節 ID 正確；同一關節 ID 在四條腿的設定一致 | ID 不對是 FAIL；設定不一致是 WARN |

2026-12-10 實機讀到的設定（四條腿一致）：CAN 逾時 100 ms、電流環頻寬 100 Hz、電流上限 28.00 A；內部參數 ID2、ID3 是 `0x3D70`，ID4 是 `0x5E00`。

協定來自馬達廠的協定文件（使用者提供）。

## 出問題時

| 狀況 | 處理 |
|---|---|
| MB-02 C6 FAIL：`emucd_64` 沒有執行權限 | 照「環境準備」的 `chmod +x` 補上後重跑 |
| MB-02 C6 FAIL：驅動沒裝或版本不符 | 新運動板的安裝步驟待確認，先回報 |
| MB-02 C1 FAIL | 檢查兩個 Innodisk 轉接器的 USB 線 |
| MB-02 C4 WARN | `motor_can/script_cfgs` 是照 `ttyACM` 編號；MB-03 用的啟動腳本照 USB 位置，不受影響，記在備註 |
| 啟動腳本出現 `unbound variable` | 板子上還是 2026-12-10 修改前的舊版腳本，換成 repo 裡的新版 |
| 啟動腳本執行後，終端機輸出排成階梯狀 | `emucd_64` 改了終端機的換行設定，只影響顯示、不影響結果。之後的輸出還是亂的話，執行 `stty sane` 還原 |
| MB-03 D4 FAIL | 重跑啟動腳本，看輸出有沒有錯誤 |
| MB-04 E1 FAIL | 有別的程式在用 CAN（通常是 `g2_deploy_rs`）。停掉那個程式要先問負責人 |
| MB-04 E2 FAIL | 記下是哪個介面、哪個關節 ID 沒回覆，檢查那條腿的接線和馬達供電 |

## 目前流程沒有涵蓋的部分

- **MB-05 BMS（`can0`）**：判定程式和門檻還沒做。現有的 `bms_can/` 程式只顯示資料，會送 `0x87`／`0x86`。
- **MB-06 急停按鈕、MB-07 狀態燈**：接線待確認，還沒有測試程式。
- **腿位對應**：MB-04 只確認每個介面都有 ID 2、3、4 的馬達回覆，分不出是哪一條腿。要等會讓馬達出力的測試項才能驗。
- **測完要不要關掉 CAN 介面**：MB-03 之後 `emucd_64` 一直在跑、介面保持啟用，會不會影響之後 `g2_deploy_rs` 啟動，目前不知道。
