# 感知板套件紀錄：`nvidia-l4t-gstreamer`

這份文件記錄為了相機串流硬體 JPEG 編碼，在感知板上安裝的系統套件：為什麼裝、裝哪個版本、怎麼裝、怎麼確認、怎麼還原，以及每台板子的安裝紀錄。

驗證或判定相機**不需要**這個套件，`project/camera/camera_v4l2.py` 不依賴它。只有 [project/camera/stream/](../project/camera/stream/README.md) 的 `--encoder nvjpeg` 需要。

## 1. 摘要

| 項目 | 內容 |
|---|---|
| 套件 | `nvidia-l4t-gstreamer`（NVIDIA L4T 官方套件） |
| 提供的元件 | GStreamer 外掛 `nvvidconv`（VIC 硬體色彩轉換／縮放）、`nvjpegenc`（NVJPG 硬體 JPEG 編碼）等 NVIDIA 外掛 |
| 使用者 | `project/camera/stream/server.py --encoder nvjpeg`（預設） |
| 版本規則 | **必須和板子上的 `nvidia-l4t-multimedia` 同版本** |
| `10.8.140.110` 指定版本 | `36.5.0-20260115194252`（L4T R36.5.0） |
| 套件來源 | `/etc/apt/sources.list.d/nvidia-l4t-apt-source.list`（`repo.download.nvidia.com`，`r36.5`），板子原本就有設定 |
| 對系統的影響 | 模擬安裝結果：新增 1 個套件，不升級、不移除其他套件 |
| 還原 | `sudo apt-get remove nvidia-l4t-gstreamer` |

## 2. 為什麼要裝

2026-12-02 在 `10.8.140.110` 用 Jeff 原版串流工具看兩顆 1080p 相機時，CPU 吃滿 100%，畫面延遲卡頓，只有約 16 fps。原版在 CPU 上做色彩轉換（`videoconvert`）和 JPEG 編碼（`jpegenc`）。

Jetson AGX Orin 有專門做這兩件事的硬體（VIC、NVJPG），但對應的 GStreamer 外掛在 `nvidia-l4t-gstreamer` 套件裡。這台 YUAN 客製映像沒有裝這個套件：

```text
$ gst-inspect-1.0 nvjpegenc
No such element or plugin 'nvjpegenc'
WARNING: erroneous pipeline: no element "nvvidconv"
```

`/usr/lib/aarch64-linux-gnu/gstreamer-1.0/` 裡只有 `libgstaudioconvert.so`、`libgstvideoconvert.so`，沒有任何 NVIDIA 外掛。

## 3. 為什麼指定版本

| 套件 | `10.8.140.110` 狀態（2026-12-02） |
|---|---|
| `nvidia-l4t-multimedia` | 已安裝 36.5.0-20260115194252 |
| `nvidia-l4t-multimedia-utils` | 已安裝 36.5.0-20260115194252 |
| `nvidia-l4t-gstreamer` | 未安裝；apt 候選版本 **36.5.2-20260716114719**，來源裡也有 36.5.0-20260115194252 |
| `/etc/nv_tegra_release` | R36 REVISION 5.0 |

不指定版本的話，apt 會裝 36.5.2。外掛會呼叫 `nvidia-l4t-multimedia` 的函式庫，版本不同可能裝得上卻跑不起來，所以指定和 multimedia 相同的 36.5.0。

## 4. 安裝前確認（唯讀，不需要 sudo）

每台板子都要先做，**不要直接沿用 `10.8.140.110` 的版本號**。

```bash
gst-inspect-1.0 nvvidconv nvjpegenc | grep -E 'Long-name'      # 有輸出 = 已經可以用，不必安裝
dpkg -l | grep -E 'nvidia-l4t-gstreamer|nvidia-l4t-multimedia'  # 記下 multimedia 的版本
apt-cache policy nvidia-l4t-gstreamer                            # 列出可裝的版本
apt-get install -s nvidia-l4t-gstreamer=<multimedia 的版本>       # 模擬安裝
```

模擬結果必須是 `0 upgraded, 1 newly installed, 0 to remove`，不是的話先停下來確認。

`10.8.140.110` 的模擬結果（2026-12-02）：`0 upgraded, 1 newly installed, 0 to remove and 502 not upgraded`。

## 5. 安裝（會改系統，需使用者同意；建議先知會硬體團隊）

```bash
sudo apt-get install nvidia-l4t-gstreamer=36.5.0-20260115194252
```

上面是 `10.8.140.110` 的版本，其他板子換成第 4 節查到的 multimedia 版本。

- **不要先跑 `apt-get update`**：套件清單裡已經有這個版本，update 可能改變其他套件的候選版本。
- **絕對不要跑 `apt upgrade`**：有 502 個套件可以升級，包含 L4T 核心相關套件，可能弄壞這台 YUAN 客製映像。
- 板子連不到 `repo.download.nvidia.com` 時：在筆電從 NVIDIA 官方套件庫下載同版本的 `.deb`，用 scp 傳到板子，再 `sudo dpkg -i <檔名>.deb` 離線安裝。

## 6. 安裝後確認

先停掉所有在用相機的串流（`./stop.sh`），再執行：

```bash
dpkg -l nvidia-l4t-gstreamer | tail -1                 # 版本要和 multimedia 相同
dpkg -L nvidia-l4t-gstreamer > ~/nvidia-l4t-gstreamer.files.txt   # 記下這個套件裝了哪些檔案
gst-inspect-1.0 nvvidconv | head -5; gst-inspect-1.0 nvjpegenc | head -5
gst-launch-1.0 v4l2src device=/dev/video0 io-mode=mmap num-buffers=300 ! 'video/x-raw,format=UYVY,width=1920,height=1080' ! nvvidconv ! 'video/x-raw(memory:NVMM),format=I420' ! nvjpegenc quality=70 ! fakesink
```

- 找不到外掛時，執行 `rm ~/.cache/gstreamer-1.0/registry.*.bin` 清掉外掛快取再試。這只是快取，GStreamer 會自動重建。
- 最後一行應在約 10 秒內正常結束（300 幀 ÷ 30 fps），執行時用 `top` 確認 CPU 使用率遠低於 100%。
- 接著照 [project/camera/stream/README.md](../project/camera/stream/README.md)「使用方式」啟動硬體編碼版串流，網頁標題下方要顯示 `encoder nvjpeg`。

## 7. 還原

```bash
sudo apt-get remove nvidia-l4t-gstreamer
```

安裝時只新增這 1 個套件，移除它就回到安裝前的狀態。實際裝了哪些檔案以第 6 節的 `dpkg -L` 輸出為準。移除後 `project/camera/stream` 只能用 `--encoder software`（和原版一樣用 CPU）。

## 8. 安裝紀錄

每台板子安裝或還原後補一列。結果欄寫實際看到的輸出，沒做的寫「未執行」。

| 日期 | 板子 | 動作 | 版本 | 執行者 | `dpkg -l` 結果 | `gst-launch` 測試 | 串流 fps／CPU（前→後） |
|---|---|---|---|---|---|---|---|
| 2026-12-02 | `10.8.140.110`（dog1） | 安裝 | 36.5.0-20260115194252 | syncrobotic | `ii  nvidia-l4t-gstreamer 36.5.0-20260115194252 arm64` | 可執行（使用者回報）。單顆 `/dev/video0`，900 幀：只收影格 `gst-launch` CPU < 1%；加 `nvvidconv` 約 30%；加 `nvjpegenc` 仍約 30%（以單核心計）。`v4l2-ctl --stream-mmap` 兩顆皆 30.00 fps | 原版約 16.3 fps（`/dev/video0`）、CPU 100% → 硬體編碼版雙相機串流 30.0 fps 編碼完成（使用者回報）；整體 CPU `0.3 us, 16.4 sy, 83.0 id`（12 核心） |
| 2026-12-07（查到的日期，安裝日期未記錄） | 未記錄（跑 `check_env.py` 的那台） | 安裝方式未記錄 | 36.5.0-20260115194252 | 未記錄 | `ii  nvidia-l4t-gstreamer  36.5.0-20260115194252 arm64`；`nvidia-l4t-multimedia` 同版 | 未執行。`gst-inspect-1.0 --exists nvjpegenc` 一般帳號和 sudo 都回 1（0.03 秒），`sudo gst-inspect-1.0 -b` 黑名單 0 個 | 未執行 |

**2026-12-08 已查明：`--exists` 查不到外掛是查法的問題，外掛正常**（主機名稱 `arc6n0-syr` 的一台，實機確認；是不是 12-07 那一台沒有記錄）。

| 檢查 | 結果 |
|---|---|
| `dpkg -l` | `nvidia-l4t-gstreamer`、`nvidia-l4t-multimedia` 都是 `ii`，同為 36.5.0-20260115194252 |
| 外掛檔 | `libgstnvjpeg.so`、`libgstnvvidconv.so` 都在 `/usr/lib/aarch64-linux-gnu/gstreamer-1.0/`，`ldd` 沒有 `not found` |
| 全新登錄檔 + `gst-inspect-1.0 nvjpegenc` | 兩個外掛都載入成功，查得到 `nvjpegenc`，黑名單 0 個 |
| 全新登錄檔 + `gst-inspect-1.0 --exists` | `nvvidconv`、`nvjpegenc` 都回 1 |
| 外掛版本 | 兩個都是 1.2.3；GStreamer 是 1.20.3 |
| `gst-inspect-1.0 --exists --atleast-version=0.0.1` | 兩個都回 0 |

原因：`--exists` 沒有給 `--atleast-version` 時，會要求外掛版本不低於 GStreamer 本身的版本。NVIDIA 外掛用自己的版本編號 1.2.3，比 1.20 小，所以被當成不存在。這和登錄快取無關，不用清快取。`check_env.py` 已改成帶 `--atleast-version=0.0.1`（修改後尚未實機重跑）。要手動確認外掛時，用不加 `--exists` 的寫法（第 4 節的指令）。

以下是 2026-12-07 當時的紀錄，保留備查：**套件已裝但查不到外掛**。上表最後一列那台，套件版本正確，`gst-inspect-1.0 --exists` 卻查不到 `nvjpegenc`。尚未確認的項目：`gst-inspect-1.0 nvjpegenc` 不加 `--exists` 的結果、`dpkg -L nvidia-l4t-gstreamer | grep '\.so'` 列出的檔案是否存在、清掉 `~/.cache/gstreamer-1.0/registry.*.bin` 後是否恢復、`check-deps.sh` 的輸出。

**納入離線安裝流程（2026-12-07）**：`offline_setup.sh` 的必要套件清單已加入本套件，.deb 放在 `offline_pkgs/deb/nvidia-l4t-gstreamer_36.5.0-20260115194252_arm64.deb`。安裝前會比對 .deb 和板子上 `nvidia-l4t-multimedia` 的版本，不同就不安裝並列為失敗。`check_env.py` 的 `Stream encoder (nvjpeg)` 項目會檢查套件、版本和兩個外掛。這兩處修改尚未在實機走過完整流程。

**2026-12-02 拆管線測試的結論**：硬體 JPEG 編碼（`nvjpegenc`）幾乎不吃 CPU。剩下約 30% 是 `nvvidconv` 把 `v4l2src` 的一般記憶體影格複製到 NVMM 硬體記憶體（每顆相機約 124 MB/s）。

**未解的觀察：核心執行緒 `vi-output, tevs`**：
- 30 秒的 A／B／C 拆管線測試沒有看到它。
- 硬體編碼版串流跑約 4 分鐘時，它約 98.7%（`TIME+` 4:01，表示從開始就一直忙）。整體 CPU 是 `16.4 sy`，約等於 2 個核心，推測兩顆相機各有一個這樣的執行緒（top 只截到一個）。
- 不影響使用：整體閒置 83%，串流穩定 30 fps。
- 原因未確認。只用 `v4l2-ctl --stream-mmap` 收 300 幀時沒看到它。
