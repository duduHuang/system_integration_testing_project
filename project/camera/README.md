# 相機系統整合驗證（`camera_v4l2.py`）

> **狀態：PASS（依 30 fps 標準）**。2026-11-27 使用者決定把要求頻率由 60 fps 降為 30 fps，門檻改為 ≥ 28.5 fps、最大間隔 ≤ 66.7 ms（`camera-v4l2-1.1`）。dog1（2026-11-26）與 dog2（2026-11-27）的實測都是 fps 29.995、掉幀 0、錯誤 0，以新門檻重新判定為 PASS。原始 `result.json` 是 1.0 版產生的，判定仍寫 FAIL（門檻 57），保留不改。
> 待決：應用層若之後需要 60 fps，要先查明並調整相機的曝光設定。
> **1.2 版（2026-12-04）**：裝置改用 udev 固定名稱 `/dev/cam-front`、`/dev/cam-rear`（不再寫死 `/dev/video0`、`video1`），身分只比對 I2C 位址 `0039`／`003c`，不比對匯流排編號。判定標準不變。需先以 `AGX_SOM_Board_Test/.../project/camera/install_camera.sh` 安裝規則。

## 1. 目的

確認**我們的系統**能以實際使用的設定，**同時**、完整、以規格頻率取得前後兩顆相機的影像，讓應用層可以使用。

- 會測：相機身分、擷取格式、掉幀、實際 fps、畫面是否凍結或全黑，並各拍一張照片作證據。
- 不測：影像品質（色彩、銳利度、曝光準確度）、其他解析度、相機控制項、重開機穩定性（Jeff 的診斷已做）。
- 不改相機設定：只設定擷取格式（每個擷取程式都必須做的 V4L2 標準操作），不寫相機記憶體。

## 2. 受測對象與連接

| 項目 | 內容 | 狀態 |
|---|---|---|
| 相機 | TechNexion TEVS-AR0234-C（VLS-GM2-AR0234）GMSL，兩顆 | 已確認（`vizion-ctl --list-devices`） |
| 前鏡頭 | `/dev/cam-front` → `tevs 14-0039`，MAX96724（mux `0x73` 第 1 通道）link A；2026-11-26 時為 `/dev/video0` | 已確認（遮鏡頭比對） |
| 後鏡頭 | `/dev/cam-rear` → `tevs 14-003c`，同一顆 MAX96724 的 link D；2026-11-26 時為 `/dev/video1` | 已確認（遮鏡頭比對） |
| 驗證模式 | 1920×1080 UYVY，要求 60 fps | 與 `server.py` 相同；驅動模式表最高 60 fps |
| 相機設定 | 自動曝光、自動白平衡、旋轉 180°，已存入相機記憶體 | 已確認：斷電後仍保留 |
| 相機韌體 | 26.8.0.1，Chip ID 0x0A56，MIPI 800 | kernel log |

## 3. 前置條件

1. 感知板已安裝 TechNexion 驅動與固定名稱規則（`camera/install_camera.sh`，見附錄 A），`/dev/cam-front`、`/dev/cam-rear` 存在。
2. 帳號在 `video` 群組（不需要 sudo）。
3. **先關掉其他使用相機的程式**（例如串流工具的 `server.py`），否則判定 ERROR。串流工具在 [`stream/`](stream/README.md)：背景啟動的用 `./stop.sh` 停止，前景啟動的按 Ctrl+C；之後用 `ss -ltn 'sport = :8080'` 確認已關閉。
4. **正常照明**：光線不足時自動曝光會拉長，相機會自行降低 fps。

## 4. 執行方式

```bash
cd ~/Documents/AGX_SOM_Board_Test/project
```

| 情境 | 指令（感知板） |
|---|---|
| 基本（兩顆同時 30 秒） | `python3 camera/camera_v4l2.py` |
| 較長 | `python3 camera/camera_v4l2.py --seconds 60` |

| 參數 | 預設值 | 說明 |
|---|---|---|
| `--seconds` | 30 | 擷取秒數 |
| `--min-fps` | 28.5 | fps 下限（30 的 95%；1.0 版為 57） |
| `--max-interval-ms` | 66.7 | 最大幀間隔（約兩個 30 fps 週期；1.0 版為 33.4） |
| `--out` | `./camera-results/<UTC時間>_<識別碼>` | 結果資料夾 |

注意：結果寫在**執行時所在的目錄**底下。

離線自我測試：`python3 -m unittest test_camera_v4l2 -v`（23 個），要在 `camera/` 資料夾下執行。

## 5. 測試流程

1. **前置檢查**：`/dev/cam-front`、`/dev/cam-rear` 存在、有權限、沒有其他程式使用；解析連結指向的 `/dev/videoN`，讀 sysfs 確認前 = `tevs *-0039`、後 = `tevs *-003c`。任一不成立 → ERROR。
2. **設定擷取**：要求 1920×1080 UYVY 與 60 fps，記錄驅動實際採用的格式與幀率。
3. **同時擷取**：兩顆以 mmap 緩衝區同時接收；每幀只抽樣 Y 通道算亮度與雜湊，立即歸還緩衝區，避免程式本身造成掉幀。
4. **照片**：最後各保留一張完整影像，轉成 960×540 彩色 PNG。
5. **判定**：兩顆都通過所有檢查才是 PASS。

## 6. 通過與失敗標準

每顆相機分別判定，兩顆都要通過。

| 層級 | 檢查 | 通過條件 | 為什麼 | 依據 |
|---|---|---|---|---|
| 存取 | 身分 | `/dev/cam-front` = `tevs *-0039`（前）、`/dev/cam-rear` = `tevs *-003c`（後）；不符 → ERROR | video 編號依 probe 順序分配，可能對調；固定名稱再加一層確認 | 實機對應 |
| 格式 | 驅動採用的格式 | 1920×1080 UYVY、3,840 B/行、4,147,200 B/幀 | 驅動不能偷換格式 | 驅動模式表 |
| 完整 | 幀數 | ≥ 10 | 有足夠資料 | — |
| 完整 | **掉幀** | 幀序號連續，= 0 | 應用層需要連續的影像 | V4L2 |
| 完整 | 錯誤幀 | = 0 | 帶錯誤旗標的幀不能用 | V4L2 |
| 完整 | 幀大小錯誤 | = 0 | 每幀都要完整 | V4L2 |
| 頻率 | **fps** | ≥ 28.5 | 以驅動的幀時間戳計算 | 使用者決定（2026-11-27）：要求 30 fps，取 95% |
| 頻率 | 最大幀間隔 | ≤ 66.7 ms | 不能中途卡頓 | 約兩個 30 fps 週期 |
| 可信 | 連續完全相同的幀 | ≤ 10 | 相同代表畫面凍結 | 草案 |
| 可信 | 亮度平均 | 5–250 | 排除全黑（鏡頭被遮）或全白 | 草案 |

## 7. 判定結果與結束代碼

| 結果 | 結束代碼 | 意思 | 常見原因 |
|---|---|---|---|
| PASS | 0 | 兩顆同時以規格頻率連續出圖，沒有掉幀、錯誤或凍結 | — |
| FAIL | 1 | 擷取完成，但至少一項未達標 | fps 不足（先檢查照明）、掉幀、卡頓、畫面凍結、鏡頭被遮 |
| ERROR | 2 | 無法完成擷取 | 裝置不存在、沒有權限、被其他程式占用、前後鏡頭對調、操作人員中止 |

## 8. 產生的檔案

資料夾 `camera-results/<UTC時間>_<識別碼>/`：

| 檔案 | 內容 | 用途 |
|---|---|---|
| `result.json` | 判定、原因、每項檢查 OK/NG、身分、驅動回報的格式與幀率、每顆相機的統計、門檻、限制、主機與腳本版本 | 測試報告本體 |
| `frames.csv` | 每一幀一行（兩顆合計 30 秒約 1,800 行） | 找掉幀或卡頓發生的時間點 |
| `front.png`、`rear.png` | 前、後鏡頭各一張彩色照片，960×540 | 人工確認畫面內容與方向 |
| `manifest.json` | 各檔大小與 SHA-256 | 證明結果檔沒有被修改 |

`frames.csv` 欄位：

| 欄位 | 意思 |
|---|---|
| `camera` | `front` 或 `rear` |
| `host_elapsed_s` | 從開始擷取到收到這一幀的時間（秒） |
| `sequence` | 驅動給的幀序號，連續代表沒掉幀 |
| `timestamp_s` | 驅動給的幀時間戳（秒，monotonic），用來算 fps |
| `bytesused` | 幀大小，應為 4,147,200 |
| `flags` | V4L2 緩衝區旗標（`0x00000040` = 錯誤幀） |
| `luma_mean` | Y 通道抽樣的亮度平均 |
| `digest` | Y 通道抽樣的雜湊，連續相同代表凍結 |

`result.json` 的 `cameras.<front|rear>` 重點欄位：`format`、`s_parm`、`g_parm`、`stats.frames`、`stats.lost_frames`、`stats.fps`、`stats.max_interval_ms`、`stats.luma_mean`、`stats.max_identical_run`。

## 9. 終端機輸出

以下為 1.0 版（2026-11-26）的實際輸出；1.2 版裝置欄會顯示 `/dev/cam-front`、`/dev/cam-rear`。

```
兩顆相機同時擷取 30 秒（1920x1080 UYVY，要求 60 fps）...

判定：FAIL
原因：有檢查項未達標準，見 checks。幀率不足時請先確認照明是否足夠。
[front] /dev/video0 格式 1920x1080 UYVY、幀數 899、fps 29.995、掉幀 0、錯誤 0、最大間隔 33.339 ms、亮度 146.93、凍結最長 1
[rear] /dev/video1 格式 1920x1080 UYVY、幀數 898、fps 29.996、掉幀 0、錯誤 0、最大間隔 33.339 ms、亮度 118.9、凍結最長 1
  [OK] front: format == 1920x1080 UYVY, 3840 B/line, 4147200 B/frame
  [NG] front: fps >= 57
  ...（每項檢查一行）
結果資料夾：/home/syncrobotic/camera-stream/camera-results/20261126T085106Z_930a0f
```

## 10. 實機結果（2026-11-26，腳本 camera-v4l2-1.0）

| 項目 | 結果 |
|---|---|
| 驗證程式（`20261126T085106Z_930a0f`） | **FAIL，僅因 fps**：兩顆同時 30 秒，掉幀 0、錯誤 0、格式與身分正確、兩張照片皆正向；fps 29.995／29.996，間隔全部 33.3 ms |
| `v4l2-ctl` 對照 | 30.00 fps；`--set-parm=60` 回 `Invalid argument`，`--get-parm` 卻回報 60 |
| Jeff 的串流程式 `server.py` | 約 17 fps（軟體 JPEG 編碼的 CPU 上限，不代表相機） |
| 30 fps 的原因 | **待確認**：可能是相機自動曝光範圍被鎖在 33,333 µs（`exposure_min_time` = `exposure_max_time` = 33333） |

**依 30 fps 標準重新判定（2026-11-27）**：fps 29.995 ≥ 28.5、最大間隔 33.339 ms ≤ 66.7 ms，其他項目原本就全部 OK → **PASS**。dog2 的 4 次結果也一樣，見 `reports/2026-11-27_dog2/camera/rejudge-30fps.md`。

**系統整合發現**：
- 兩顆共用同一顆解串器與 CSI 通道，30 fps 下同時擷取完全不掉幀；60 fps 下的頻寬尚未驗證。
- 應用層無法以 V4L2 `S_PARM` 改變 fps，且 `G_PARM` 回報 60 與實際 30 不符。
- video 編號依 probe 順序分配，應用層應以 I2C 位址（`0039`／`003c`）辨識前後鏡頭；1.2 版起改用依 device tree 位置建立的 `/dev/cam-front`、`/dev/cam-rear`。

## 11. 限制與待確認

- **已定（2026-11-27，使用者決定）**：要求頻率為 30 fps，門檻 ≥ 28.5 fps、最大間隔 ≤ 66.7 ms。若應用層之後需要 60 fps，要先查明並調整相機曝光設定（需再寫相機記憶體）。
- 凍結與亮度判定使用 Y 通道抽樣（每 64 bytes 取 1 點）。
- 照片為半解析度，供人工確認。
- 非 root 執行時，看不到其他帳號的程式是否開著相機。

規格與決策：`openspec/changes/add-camera-integration-validation/`。

---

## 附錄 A：驅動安裝紀錄（感知板 arc6n0-syr，2026-11-26）

依驅動包（專案內的 `camera/technexion-ar0234-driver_20261126.tgz`）安裝，並依本板調整（Jeff 的指南是給另一台機器：FDT 檔名、開機項目都不同）：

1. 備份：`/var/backups/tn-ar0234-20261126-065313/extlinux.conf`
2. 模組：`/lib/modules/5.15.185-tegra/extra/technexion/`（`tevs`、`max96724_tn`、`max96717_tn`、`max_serdes_all_tn`）；開機載入設定 `/etc/modules-load.d/tn-ar0234.conf`、`/etc/modprobe.d/tn-ar0234.conf`
3. 先以 `modprobe` 試載入，4 個模組都通過（確認與 YUAN 核心相容），才改開機設定
4. Overlay：`/boot/tn-ar0234.dtbo`（離線 `fdtoverlay` 套用測試 `APPLY_OK`）
5. 開機設定：新增 `LABEL tn_ar0234`（`Image.yuan` + `FDT /boot/dtb/kernel_tegra234-p3737-0000+p3701-0004-nv-syr.dtb` + `OVERLAYS /boot/tn-ar0234.dtbo`）並設為 `DEFAULT`；原本的 `arc6n0_syr_32g` 保留
6. 離線安裝 `libv4l2rds0`、`v4l-utils`（專案內的 `offline_pkgs/deb/`）與 `vizionsdk` 26.9.1（`dpkg -i`）
7. 以 Jeff 的 `set_technexion_camera.py` 設定兩顆相機（AE、AWB、旋轉 180°、存入 OSP）。結尾的 `ERROR` 是 `jpeg_quality` 讀取失敗（UYVY 相機沒有此控制），不影響設定

**回復方法**（不要用 `reboot`，見專案 README）：

```bash
sudo cp /var/backups/tn-ar0234-20261126-065313/extlinux.conf /boot/extlinux/extlinux.conf
sudo rm /etc/modules-load.d/tn-ar0234.conf /etc/modprobe.d/tn-ar0234.conf /boot/tn-ar0234.dtbo
sudo rm -r /lib/modules/$(uname -r)/extra/technexion && sudo depmod -a
sync && sudo poweroff    # 然後用電池鍵斷電再開機
```

## 附錄 B：已知小問題

- RealSense 的 udev 規則把兩顆相機誤認成深度相機，建立 `/dev/video-rs-depth-0`、`/dev/video-rs-depth-md-0`，並把 video0 權限改成 `crw-rw-rw-`。程式請使用 `/dev/cam-front`、`/dev/cam-rear`（`98-technexion-gmsl-links.rules`），不要用 RealSense 的名稱。
- 沒接相機的 6 路每次開機都會反覆 probe，log 很多，但不影響功能。
