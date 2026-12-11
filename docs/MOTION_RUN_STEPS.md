# 執行步驟（運動板 motion board）

> 2026-12-11 從 [RUN_STEPS.md](RUN_STEPS.md) 拆出。這份只列「照順序要下的指令」和每一步的通過條件。
> 各項目的說明、前置條件和排除方式見同資料夾的 [MOTION_SETUP.md](MOTION_SETUP.md)。感知板（AI 板）的步驟仍在 [RUN_STEPS.md](RUN_STEPS.md)。
>
> 第 4–6 步（含 2026-12-10 修改過的 `innodisk_can_rename_start.sh`）已在 2026-12-11 實機照本文件跑過，都 PASS。
>
> **在整機流程中的位置**：感知板做完 [RUN_STEPS.md](RUN_STEPS.md) 第 1–18 步後，從感知板 `ssh` 到運動板做這份第 1–7 步，回到感知板後再做 RUN_STEPS 第 19、20 步。第 1 步的連線、傳檔和第 7 步的拉回結果（2026-12-11 加入）尚未照本文件實機跑過。

運動板 IP `192.168.10.200`，帳號 `nvidia`；感知板是 `192.168.10.100`，同一網段，直接連線。每次 `ssh`、`scp` 都要輸入運動板的密碼。

除非另外註明，所有指令都在運動板的 `~/project` 下執行。標「在感知板上」的指令要在感知板的專案資料夾 `~/Documents/AGX_SOM_Board_Test/project` 下執行。

## 全程禁止

- 不用 `reboot`：用 `sync && sudo poweroff`，再按電池鍵斷電，等 10 秒以上再開機。
- CAN 測試只照第 4–6 步的程式做（BMS 另定）。第 5、6 步執行前要機器狗架高、急停可及、Rust 馬達控制程式（`g2_deploy_rs`）沒在跑。
- 不要加 `G2_INNODISK_RUN_TEST=1`；不要執行 `uart/serial_test.py`。

## A. 準備

### 1. 連到運動板、放好檔案

**在感知板上**確認連得到：

```bash
ping -c 3 192.168.10.200
```

通過條件：有回應。

**在感知板上**傳檔（新機器或程式有更新時才做；會覆蓋運動板上同名的檔案，運動板已經有這些檔案而且沒更新時跳過）。來源是階段 0 一起複製過來的 `motion_board_module/`：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project/motion_board_module && ssh nvidia@192.168.10.200 'mkdir -p ~/project' && scp imu/imu_yis.py nvidia@192.168.10.200:~/ && scp -r can_adapter_check.py can_iface_check.py motor_can_check.py innodisk_can_rename_start.sh motor_can nvidia@192.168.10.200:~/project/
```

放置位置照 `MOTION_SETUP.md` 的「要放到運動板的檔案」：

- `imu/imu_yis.py` → `~/`
- `can_adapter_check.py`、`can_iface_check.py`、`motor_can_check.py`、`innodisk_can_rename_start.sh`、整個 `motor_can/` → `~/project/`，放在同一層

**在感知板上**登入運動板，之後第 1–7 步的運動板指令都在這個連線裡下：

```bash
ssh nvidia@192.168.10.200
```

```bash
hostname; whoami
```

通過條件：`tegra-ubuntu`、`nvidia`。

確認檔案：

```bash
ls ~/imu_yis.py ~/project/can_adapter_check.py ~/project/can_iface_check.py ~/project/motor_can_check.py ~/project/innodisk_can_rename_start.sh ~/project/motor_can/emucd_64
```

通過條件：六個檔案都列出來，沒有 `No such file`。

### 2. 補執行權限

```bash
cd ~/project && chmod +x motor_can/emucd_64 motor_can/utility/emucd_64
```

通過條件：沒有錯誤訊息。

## B. 測試

### 3. IMU 驗證（MB-01）

機器人靜止 10 秒，期間不要操作馬達控制程式和 CAN。

```bash
cd ~/project && python3 ~/imu_yis.py
```

通過條件：PASS。結果存在執行目錄下，也就是 `~/project/imu-results/`。

### 4. CAN 轉接器辨識（MB-02）

只讀，不啟用介面、不收發 CAN，不需要 sudo。

```bash
cd ~/project && python3 can_adapter_check.py
```

通過條件：`OVERALL: PASS`（C1–C4、C6 都過；C5 只記錄）。Log 和 JSON 存在 `~/project/test_logs/`。

| 結果 | 下一步 |
|---|---|
| C6 FAIL：`emucd_64` 沒有執行權限 | 回第 2 步，再重跑 |
| C6 FAIL：驅動沒裝或版本不符 | 停下來回報（新運動板的驅動安裝步驟待確認） |
| C1 FAIL：`196d:f001` 不是 2 個 | 檢查兩個 Innodisk 轉接器的 USB 線 |
| C4 WARN | `motor_can/script_cfgs` 的對應和實際 USB 位置不一致；第 5 步的啟動腳本照 USB 位置，不受影響，記在備註 |

### 5. 啟用馬達 CAN 介面（MB-03）

先確認：機器狗架高、馬達有電、急停可及、`g2_deploy_rs` 沒在跑。

```bash
cd ~/project && bash innodisk_can_rename_start.sh
```

- 腳本內部會用 `sudo`，可能要輸入密碼。
- 過程中出現一次 `Killed` 是腳本結束舊的 `emucd_64` 造成，無害。
- 輸出可能排成階梯狀，只影響顯示；之後終端機還是亂的話執行 `stty sane`。

啟動完成後檢查：

```bash
python3 can_iface_check.py
```

通過條件：`OVERALL: PASS`（D1、D2、D4、D5 都過；驅動不回報速率時 D3 是 INFO；D6 收包數只記錄）。介面保持啟用，直接做第 6 步。

### 6. 四腿馬達通訊（MB-04）

前置條件同第 5 步，且第 5 步 PASS。程式只送讀設定命令（`0x302`–`0x304`），不致能馬達。

```bash
python3 motor_can_check.py
```

程式會先監聽 1 秒，確認匯流排安靜，再列出要送的 12 個訊框；看過後輸入 `y` 才會送。

通過條件：`OVERALL: PASS`（E1 匯流排安靜；E2 12 顆馬達都在正確介面回覆；E3 回覆的關節 ID 正確、同一關節 ID 四腿設定一致）。

| 結果 | 下一步 |
|---|---|
| E1 FAIL：送出前就有資料 | 有別的程式在用 CAN（通常是 `g2_deploy_rs`），程式不會送任何訊框。停掉那個程式要先問負責人 |
| E2 FAIL：某幾顆沒回覆 | 記下是哪個介面、哪個關節 ID，檢查那條腿的接線和馬達供電 |
| E3 WARN | 同一關節 ID 在不同腿的設定不一致，記在備註 |

腿位對應（`can1` = 右後…）這一步驗不到，見 SIT 報告範本的「待確認事項」。

## C. 收尾

### 7. 把結果拉回感知板

先在運動板上記下運動板自己的序號，然後離開運動板：

```bash
tr -d '\0' < /proc/device-tree/serial-number; echo
```

```bash
exit
```

**在感知板上**把運動板的結果複製到感知板的 `motion-results/`：

```bash
cd ~/Documents/AGX_SOM_Board_Test/project && mkdir -p motion-results && scp -r 'nvidia@192.168.10.200:~/project/test_logs' 'nvidia@192.168.10.200:~/project/imu-results' motion-results/
```

通過條件：`motion-results/test_logs/`、`motion-results/imu-results/` 都有這次的檔案。

- `test_logs/`：第 4–6 步的 log 和 JSON。
- `imu-results/`：第 3 步的結果。IMU 若不是照第 3 步在 `~/project` 下執行，結果會在執行時所在目錄的 `imu-results/`，照 `imu_yis.py` 最後印出的「結果資料夾」路徑改拉那個資料夾。
- 第 5 步啟動腳本的完整輸出和運動板序號，另外記下來。

這些和感知板的結果放在一起，以**感知板**的 Jetson 序號命名（整機一份 SIT 報告）。接著回到 [RUN_STEPS.md](RUN_STEPS.md) 做第 19、20 步。

整機的 SIT 報告用 [SIT_REPORT_TEMPLATE.md](SIT_REPORT_TEMPLATE.md) 填寫，運動板 MB-01 到 MB-04 的項目都標了對應這份的步驟。
