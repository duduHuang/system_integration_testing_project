# 相機串流檢視工具（硬體 JPEG 版）

在瀏覽器即時看前後兩顆相機的畫面。**這是檢視工具，不是驗證工具**：判定相機能不能用請跑上一層資料夾的 `camera_v4l2.py`。

## 和原版的差別

原版是 Jeff 的 CPU 編碼串流程式，沒有收在本專案。本工具的操作方式見下方「使用方式」。

| 項目 | 原版 | 本工具 |
|---|---|---|
| 色彩轉換＋JPEG 編碼 | CPU：`videoconvert` + `jpegenc` | 預設 Jetson 硬體：`nvvidconv`（VIC）+ `nvjpegenc`（NVJPG） |
| 參數 | — | 新增 `--encoder nvjpeg\|software`，`software` 就是原版管線 |
| `check-deps.sh` | 只檢查 CPU 編碼元件 | 檢查兩種編碼路徑，列出可用的 |
| 網頁、啟動 log | — | 顯示目前使用的 encoder |

**為什麼改**：2026-12-02 在 `10.8.140.110` 這台用原版串流，CPU 吃滿 100%、畫面延遲卡頓。原因是兩路 1080p 都在 CPU 上做色彩轉換和 JPEG 編碼。

**驗證層級**：實機（使用者回報，2026-12-02，`10.8.140.110`）。`--encoder nvjpeg` 雙相機串流 30.0 fps 編碼完成（原版約 16.3 fps）；單顆管線 `gst-launch` CPU 約 30%（以單核心計），主要花在 `nvvidconv` 把影格複製到 NVMM，JPEG 編碼本身幾乎不吃 CPU。`--encoder software` 未在本工具上測過。

## 前置條件：NVIDIA GStreamer 外掛 `nvidia-l4t-gstreamer`

`--encoder nvjpeg` 需要 `nvvidconv`、`nvjpegenc` 兩個外掛，它們在 `nvidia-l4t-gstreamer` 套件裡。

> 套件的完整紀錄（原因、版本規則、安裝與還原、各板安裝紀錄表）見 [docs/PACKAGE_nvidia-l4t-gstreamer.md](../../../docs/PACKAGE_nvidia-l4t-gstreamer.md)。安裝後請在該文件第 8 節補紀錄。下面是操作摘要。

**現況（2026-12-02，`10.8.140.110`，L4T R36.5.0）**：
- 已安裝 `nvidia-l4t-multimedia` 36.5.0-20260115194252。
- **未安裝** `nvidia-l4t-gstreamer`：`gst-inspect-1.0 nvjpegenc` 回 `No such element`，外掛目錄裡沒有 NVIDIA 的外掛。
- 套件來源已設定（`/etc/apt/sources.list.d/nvidia-l4t-apt-source.list`，`r36.5`）。來源裡有 36.5.0-20260115194252 和 36.5.2-20260716114719 兩個版本，**apt 預設會裝 36.5.2**。
- 模擬 `apt-get install -s nvidia-l4t-gstreamer` 的結果：只新增 1 個套件，不升級、不移除其他套件。
- 安裝狀態：**已安裝**（2026-12-02，使用者回報 `nvjpegenc` 管線可執行）。其他板子要先用第 1 步確認。

### 1. 確認（唯讀）

```bash
gst-inspect-1.0 nvvidconv nvjpegenc | grep -E 'Long-name'      # 有輸出 = 已可用，跳到「使用方式」
dpkg -l | grep -E 'nvidia-l4t-gstreamer|nvidia-l4t-multimedia'  # 記下 multimedia 的版本
apt-cache policy nvidia-l4t-gstreamer                            # 列出可裝的版本
apt-get install -s nvidia-l4t-gstreamer=<multimedia 的版本>       # 模擬，不需要 sudo
```

模擬結果必須是 `0 upgraded, 1 newly installed, 0 to remove`。

### 2. 安裝（會改系統，需使用者同意；建議先知會硬體團隊）

**版本必須和 `nvidia-l4t-multimedia` 相同**。外掛會呼叫 multimedia 的函式庫，版本不同可能裝得上卻跑不起來。在 `10.8.140.110` 上：

```bash
sudo apt-get install nvidia-l4t-gstreamer=36.5.0-20260115194252
```

- 不要先跑 `apt-get update`：套件清單裡已經有這個版本，update 可能改變其他套件的候選版本。
- **絕對不要跑 `apt upgrade`**：有 502 個套件可以升級，包含 L4T 核心相關套件，可能弄壞這台 YUAN 客製映像。
- 板子連不到 `repo.download.nvidia.com` 時：在筆電從 NVIDIA 官方套件庫下載同版本的 `.deb`，傳到板子用 `sudo dpkg -i` 離線安裝。

### 3. 確認安裝成功

先停掉所有在用相機的串流，再執行：

```bash
dpkg -l nvidia-l4t-gstreamer | tail -1                   # 版本要和 multimedia 相同
gst-inspect-1.0 nvvidconv | head -5; gst-inspect-1.0 nvjpegenc | head -5
gst-launch-1.0 v4l2src device=/dev/video0 io-mode=mmap num-buffers=300 ! 'video/x-raw,format=UYVY,width=1920,height=1080' ! nvvidconv ! 'video/x-raw(memory:NVMM),format=I420' ! nvjpegenc quality=70 ! fakesink
```

- 找不到外掛時，執行 `rm ~/.cache/gstreamer-1.0/registry.*.bin` 清掉外掛快取再試。這只是快取，GStreamer 會自動重建。
- 最後一行應在約 10 秒內正常結束（300 幀 ÷ 30 fps），執行時用 `top` 確認 CPU 使用率遠低於 100%。

### 還原

```bash
sudo apt-get remove nvidia-l4t-gstreamer
```

這個套件只在 GStreamer 外掛目錄（`/usr/lib/aarch64-linux-gnu/gstreamer-1.0/`）加檔案，不動核心、驅動或開機設定。

## 使用方式

工具在專案的 `camera/stream/`，隨專案一起傳到板子，不用另外傳。

```bash
ls ~/Documents/AGX_SOM_Board_Test/project/camera/stream     # 確認 7 個檔案都在
```

在板子上：

```bash
cd ~/camera-stream && ./stop.sh               # 先停掉原版（如果有在跑）
cd ~/Documents/AGX_SOM_Board_Test/project/camera/stream && chmod +x server.py ./*.sh
./check-deps.sh                               # 要看到 encoders: nvjpeg ...
./start.sh                                    # 背景執行；前景用 python3 server.py
curl -s http://127.0.0.1:8080/status; echo
```

瀏覽器打開 `http://<感知板IP>:8080/`，停止用 `./stop.sh`。

硬體編碼不能用時，改回 CPU 編碼：`./start.sh --encoder software`。

## 鍵盤調整曝光：`exposure_keys.py`

邊看串流網頁，邊在 SSH 終端機用鍵盤調整曝光。每按一次鍵就呼叫一次 `vizion-ctl -s`，然後讀回實際的值。可以和串流同時執行。有兩種模式，按 `t` 切換：

- **自動（`exposure_mode=1`）**：調整目標亮度（`brightness`，-10～10）和背光補償（`backlight`，-150～150），並顯示自動曝光選了多少曝光時間和增益。
- **手動（`exposure_mode=0`）**：直接設定曝光時間（`exposure_time`，微秒，上限鎖在 33333，確保 30 fps）和增益（`exposure_gain`，1～255）。

2026-12-02 已在 `10.8.140.110` 確認：`exposure_mode=0` 是手動模式。切到手動後，`exposure_time`、`exposure_gain` 可以設定；`exposure_min_time`、`exposure_max_time` 則變成唯讀，它們只在自動模式下有作用。

```bash
cd ~/Documents/AGX_SOM_Board_Test/project/camera/stream && chmod +x exposure_keys.py
./exposure_keys.py            # 調 /dev/video0（vizion-ctl 編號 0）
./exposure_keys.py -d 1       # 調 /dev/video1
```

| 按鍵 | 自動模式 | 手動模式 |
|---|---|---|
| ↑ ↓ 或 `w` `s` | `brightness` ±1 | `exposure_time` ±1000 µs（`--time-step` 可改） |
| `W` `S` | `brightness` ±5 | `exposure_time` ±5000 µs |
| → ← 或 `d` `a` | `backlight` ±5（`--backlight-step` 可改） | `exposure_gain` ±1 |
| `D` `A` | `backlight` ±25 | `exposure_gain` ±5 |
| `t` | 切到手動 | 切回自動 |
| `i` | 重新讀取並顯示 | 同左 |
| `r` | 還原成啟動時的模式和數值 | 同左 |
| `f` | 出廠值：自動、`brightness` 0、`backlight` 10 | 同左 |
| `q` 或 Ctrl-C | 離開，設定維持目前的值 | 離開時會提醒你目前還在手動模式 |

- 只改上面四個即時控制項和 `exposure_mode`。**不呼叫 `--set-osp`**，也不碰 `exposure_min_time`／`exposure_max_time`。
- 手動模式下，光線變了亮度不會自動跟著調，調完記得按 `t` 或 `f` 切回自動。
- `-s` 改的值重開機後還在不在，目前還沒確認（相機設定是 `ENABLED_AND_SAVE`）。啟動和離開時都會印出原本的值和還原指令。
- 如果 `vizion-ctl` 需要 root 權限，就用 `sudo ./exposure_keys.py` 執行。
- 驗證層級：腳本本身未執行（筆電沒有 Python，連語法檢查都沒做）。`vizion-ctl -g` 的輸出格式是照 2026-11-27 的 log（`Info: brightness: 0`）解析的；手動模式的控制項是 2026-12-02 用 `vizion-ctl` 手動確認的。

## 注意

- 執行時占用兩顆相機。跑 `camera_v4l2.py` 之前要先 `./stop.sh`。
- 沒有登入驗證，預設在所有網卡上監聽。
- 畫面的 180° 旋轉來自相機記憶體裡的設定，管線本身不做翻轉。
