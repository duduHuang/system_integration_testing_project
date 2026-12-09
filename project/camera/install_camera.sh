#!/usr/bin/env bash
# =============================================================================
# install_camera.sh — TechNexion AR0234（TEVS）GMSL 相機驅動與固定名稱規則，離線安裝
#
# 依據：驅動包 pre-built/install_prebuilt.html（Jeff），以及 2026-11-26／27
#       在 arc6n0-syr（dog1、dog2）的實際安裝紀錄。與原始說明不同處：
#         - 不用 apt-get：v4l-utils 用 offline_pkgs/deb，VizionSDK 用驅動包內附 .deb
#         - 開機設定自動「複製目前 DEFAULT 項目」成新項目 tn_ar0234，加上 FDT＋OVERLAYS，
#           LINUX／INITRD／APPEND 沿用原值（例如 Image.yuan），原項目保留
#         - 先 modprobe 試載入，確認與核心相容後才改開機設定
#
# 用法（感知板，需 sudo）：
#   sudo ./install_camera.sh                    # 安裝；完成後依提示斷電重開
#   sudo ./install_camera.sh --verify           # 開機後檢查：模組、overlay、/dev/cam-*、出圖
#   sudo ./install_camera.sh --configure-camera # 設定相機 AE／AWB／旋轉 180° 並存入相機記憶體（每台一次）
#   sudo ./install_camera.sh --rollback [備份資料夾]   # 還原到安裝前
#
# 結束代碼：0 = 完成；1 = 失敗；2 = 需要斷電重開才會生效
#
# 注意：不要用 reboot（會觸發蜂鳴器）。請 sync && sudo poweroff，按電池鍵斷電，
#       等 10 秒以上再開機。
# =============================================================================
set -u -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON="${PYTHON:-python3}"

TGZ="$SCRIPT_DIR/technexion-ar0234-driver_20261126.tgz"
TGZ_SHA256="36efe70f6f529414a9605c1de196831769d4260c8b16ebe3070bd27657a575d0"
PKG_SUBDIR="technexion-ar0234-driver"
VIZION_DEB="vizionsdk-linuxarm64-26.9.1.deb"
RULE_SRC="$SCRIPT_DIR/98-technexion-gmsl-links.rules"
SET_CAMERA="$SCRIPT_DIR/set_technexion_camera.py"
DEB_DIR="$PROJECT_DIR/offline_pkgs/deb"
V4L_DEBS=(libv4l2rds0_1.22.1-2build1_arm64.deb v4l-utils_1.22.1-2build1_arm64.deb)

EXPECTED_KERNEL="5.15.185-tegra"
MODULES=(max_serdes_all_tn max96724_tn max96717_tn tevs)
MODULE_DIR="/lib/modules/$EXPECTED_KERNEL/extra/technexion"
DTBO=/boot/tn-ar0234.dtbo
MODLOAD_CONF=/etc/modules-load.d/tn-ar0234.conf
MODPROBE_CONF=/etc/modprobe.d/tn-ar0234.conf
RULE_DST=/etc/udev/rules.d/98-technexion-gmsl-links.rules
EXTLINUX=/boot/extlinux/extlinux.conf
BOOT_LABEL=tn_ar0234
BACKUP_ROOT=/var/backups
ORIGINAL_LINK="$BACKUP_ROOT/tn-ar0234-original"   # 第一次安裝前的備份（--rollback 預設還原到這裡）
INSTALL_TARGETS=("$MODULE_DIR" "$DTBO" "$MODLOAD_CONF" "$MODPROBE_CONF" "$RULE_DST")

# 相機在 device tree 的位置（與 98-technexion-gmsl-links.rules 相同）：
# MAX96724 經 I2C 多工器 0x73 第 1 通道；tevs@39 = link A（前），tevs@3c = link D（後）
DT_CAM_PATH="bus@0/i2c@3180000/tca9545@73/i2c@1"
CAMERAS=("front:0039:tevs@39" "rear:003c:tevs@3c")

info() { echo "  $*"; }
ok()   { echo "  [OK] $*"; }
warn() { echo "  [WARN] $*" >&2; }
die()  { echo "  [FAIL] $*" >&2; echo "[RESULT] FAILED" >&2; exit 1; }

require_root() { [ "$(id -u)" -eq 0 ] || die "請用 sudo 執行"; }

overlay_active() { [ -d "/proc/device-tree/$DT_CAM_PATH/tevs@39" ]; }
# 直接讀 /proc/modules，不用 lsmod | grep -q（pipefail 下 grep -q 提早結束可能誤判）
module_loaded() { grep -q "^$1 " /proc/modules; }

usage() { sed -n '2,24p' "$0" | sed 's/^# \{0,1\}//'; }

# -----------------------------------------------------------------------------
# 開機設定：複製目前 DEFAULT 項目為 LABEL tn_ar0234，加上 FDT＋OVERLAYS，設為 DEFAULT
# 參數：輸入檔 輸出檔 備用基底DTB（開機項目沒寫 FDT 時使用，可為空） [check]
#       第 4 個參數為 check 時只檢查、不寫檔，也不要求 overlay 檔已存在（安裝前預檢用）
# 結束代碼：0 = 有修改（寫到輸出檔）；3 = 已是目標狀態；1 = 錯誤（不寫檔）
# -----------------------------------------------------------------------------
edit_extlinux() {
    "$PYTHON" - "$1" "$2" "$BOOT_LABEL" "$DTBO" "$3" "${BOOT_ROOT:-}" "${4:-}" <<'PY'
import os, re, sys
src, dst, label, dtbo, fdt_fallback, root, mode = sys.argv[1:8]
check_only = mode == "check"

def fail(msg):
    print(f"  [FAIL] {msg}", file=sys.stderr)
    sys.exit(1)

lines = open(src, encoding="utf-8").read().splitlines()

def find_blocks():
    out, cur, start = {}, None, None
    for i, line in enumerate(lines):
        m = re.match(r"\s*LABEL\s+(\S+)", line)
        if m:
            if cur is not None:
                out[cur] = (start, i)
            cur, start = m.group(1), i
    if cur is not None:
        out[cur] = (start, len(lines))
    return out

def directive(block, key):
    for line in block:
        m = re.match(r"\s*" + key + r"\s+(.*\S)\s*$", line)
        if m:
            return m.group(1)
    return None

def must_exist(path, what):
    if not os.path.exists(root + path):
        fail(f"{what} 不存在：{path}")

blocks = find_blocks()
dl = [i for i, l in enumerate(lines) if re.match(r"\s*DEFAULT\s+\S+", l)]
if not dl:
    fail("extlinux.conf 沒有 DEFAULT 行")
default = lines[dl[0]].split()[1]
changed = False

if label in blocks:
    block = lines[slice(*blocks[label])]
    if directive(block, "OVERLAYS") != dtbo:
        fail(f"已有 LABEL {label}，但 OVERLAYS 不是 {dtbo}；請手動檢查 extlinux.conf")
    for key in ("LINUX", "FDT"):
        value = directive(block, key)
        if not value:
            fail(f"LABEL {label} 缺少 {key}")
        must_exist(value, f"LABEL {label} 的 {key}")
    print(f"  LABEL {label} 已存在，沿用")
else:
    if default not in blocks:
        fail(f"DEFAULT 指向 {default}，但找不到 LABEL {default}")
    block = lines[slice(*blocks[default])]
    if directive(block, "OVERLAYS"):
        fail(f"目前開機項目 {default} 已有 OVERLAYS（{directive(block, 'OVERLAYS')}），不自動合併；請手動處理")
    linux, initrd, fdt = directive(block, "LINUX"), directive(block, "INITRD"), directive(block, "FDT")
    if not linux:
        fail(f"LABEL {default} 沒有 LINUX")
    if not fdt:
        fdt = fdt_fallback
    if not fdt:
        fail(f"LABEL {default} 沒有寫 FDT，也無法判定基底 DTB（原因見上方）")
    must_exist(linux, "LINUX")
    if initrd:
        must_exist(initrd, "INITRD")
    must_exist(fdt, "FDT（基底 DTB）")
    if not check_only:
        must_exist(dtbo, "相機 overlay")

    new = []
    anchor = "INITRD" if initrd else "LINUX"
    for line in block:
        indent = re.match(r"\s*", line).group(0)
        if re.match(r"\s*LABEL\s", line):
            new.append(f"LABEL {label}")
        elif re.match(r"\s*MENU\s+LABEL\s", line):
            new.append(f"{indent}MENU LABEL TechNexion AR0234 camera")
        elif re.match(r"\s*FDT\s", line):
            continue
        else:
            new.append(line)
            if re.match(r"\s*" + anchor + r"\s", line):
                new += [f"{indent}FDT {fdt}", f"{indent}OVERLAYS {dtbo}"]
    # 去掉區塊尾端屬於下一個項目的空行與註解
    while new and (not new[-1].strip() or new[-1].lstrip().startswith("#")):
        new.pop()
    while lines and not lines[-1].strip():
        lines.pop()
    lines += ["", f"# TechNexion AR0234 camera: copied from LABEL {default} by install_camera.sh (FDT + OVERLAYS added)"] + new
    changed = True
    print(f"  新增 LABEL {label}（複製自 {default}）：LINUX {linux}，FDT {fdt}，OVERLAYS {dtbo}")

if default != label:
    lines[dl[0]] = re.sub(r"(DEFAULT\s+)\S+", lambda m: m.group(1) + label, lines[dl[0]])
    changed = True
    print(f"  DEFAULT：{default} -> {label}（原項目保留，開機選單可選回）")

if not changed:
    sys.exit(3)
if check_only:
    sys.exit(0)
with open(dst, "w", encoding="utf-8", newline="") as f:   # 一律寫 LF
    f.write("\n".join(lines) + "\n")
PY
}

# -----------------------------------------------------------------------------
# 判定基底 DTB（開機項目沒寫 FDT 時要用）。結果放在 BASE_FDT／BASE_FDT_SRC；
# 判定不了時 BASE_FDT 為空，原因放在 BASE_FDT_WHY。不猜：條件不符就留空。
#   1. /proc/device-tree/nvidia,dtsfilename → /boot/dtb/kernel_<名稱>.dtb
#   2. 沒有該屬性時：/boot/dtb/kernel_*.dtb 剛好一個，且內含目前開機的 compatible 字串
# -----------------------------------------------------------------------------
PROC_DT="${PROC_DT:-/proc/device-tree}"
BASE_FDT="" BASE_FDT_SRC="" BASE_FDT_WHY=""
detect_base_fdt() {
    local root="${BOOT_ROOT:-}" dts="" name compat="" f
    local -a cands=()
    BASE_FDT="" BASE_FDT_SRC="" BASE_FDT_WHY=""
    [ -r "$PROC_DT/nvidia,dtsfilename" ] && dts=$(tr -d '\0' < "$PROC_DT/nvidia,dtsfilename")
    if [ -n "$dts" ]; then
        name=$(basename "$dts"); name="${name%.*}"
        if [ -f "$root/boot/dtb/kernel_$name.dtb" ]; then
            BASE_FDT="/boot/dtb/kernel_$name.dtb"
            BASE_FDT_SRC="nvidia,dtsfilename = $dts"
        else
            BASE_FDT_WHY="nvidia,dtsfilename 是 $dts，但 /boot/dtb/kernel_$name.dtb 不存在"
        fi
        return 0
    fi
    for f in "$root"/boot/dtb/kernel_*.dtb; do [ -f "$f" ] && cands+=("$f"); done
    if [ "${#cands[@]}" -eq 0 ]; then
        BASE_FDT_WHY="沒有 nvidia,dtsfilename，/boot/dtb/ 也沒有 kernel_*.dtb"
        return 0
    fi
    if [ "${#cands[@]}" -gt 1 ]; then
        BASE_FDT_WHY="沒有 nvidia,dtsfilename，/boot/dtb/ 有 ${#cands[@]} 個 kernel_*.dtb，無法決定用哪一個"
        return 0
    fi
    # compatible 是以 NUL 分隔的字串清單，第一個最具體（例如 nvidia,p3737-0000+p3701-0004）
    IFS= read -r -d '' compat < "$PROC_DT/compatible" 2>/dev/null || true
    if [ -z "$compat" ]; then
        BASE_FDT_WHY="讀不到 $PROC_DT/compatible，無法確認 ${cands[0]#"$root"} 是否屬於這台"
        return 0
    fi
    if ! grep -qaF -- "$compat" "${cands[0]}"; then
        BASE_FDT_WHY="${cands[0]#"$root"} 不含目前開機的 compatible（$compat）"
        return 0
    fi
    BASE_FDT="${cands[0]#"$root"}"
    BASE_FDT_SRC="/boot/dtb 唯一的 kernel_*.dtb，compatible $compat 相符"
}

# -----------------------------------------------------------------------------
# 安裝
# -----------------------------------------------------------------------------
do_install() {
    require_root
    echo "[0/7] 安裝前檢查"
    [ "$(uname -r)" = "$EXPECTED_KERNEL" ] || die "核心是 $(uname -r)，驅動只適用 $EXPECTED_KERNEL"
    for f in "$TGZ" "$RULE_SRC" "$EXTLINUX"; do [ -f "$f" ] || die "找不到 $f"; done
    for d in "${V4L_DEBS[@]}"; do [ -f "$DEB_DIR/$d" ] || die "找不到 $DEB_DIR/$d"; done
    command -v "$PYTHON" >/dev/null || die "找不到 $PYTHON"
    local sum
    sum=$(sha256sum "$TGZ" | awk '{print $1}')
    [ "$sum" = "$TGZ_SHA256" ] || die "驅動包 SHA-256 不符：$sum"
    ok "核心 $EXPECTED_KERNEL，驅動包 SHA-256 正確"
    detect_base_fdt
    if [ -n "$BASE_FDT" ]; then
        info "基底 DTB：$BASE_FDT（來源：$BASE_FDT_SRC）"
    else
        warn "無法判定基底 DTB：$BASE_FDT_WHY"
    fi
    # 開機設定預檢：在安裝任何東西之前，先確認第 6 步做得下去
    local pre_rc=0
    edit_extlinux "$EXTLINUX" /dev/null "$BASE_FDT" check >/dev/null || pre_rc=$?
    case "$pre_rc" in
        0|3) ok "開機設定預檢通過" ;;
        *)   die "開機設定預檢失敗；這次執行沒有變更系統" ;;
    esac

    echo "[1/7] 解壓驅動包、確認模組與核心相容"
    WORK=$(mktemp -d /tmp/tn-ar0234.XXXXXX) || die "無法建立暫存資料夾"
    trap 'rm -rf "$WORK"' EXIT
    tar xzf "$TGZ" -C "$WORK" || die "解壓失敗"
    local pre="$WORK/$PKG_SUBDIR/pre-built" vm
    for f in "${MODULES[@]/%/.ko}" tn-ar0234.dtbo tn-ar0234-modules-load.conf tn-ar0234-modprobe.conf; do
        [ -f "$pre/$f" ] || die "驅動包缺少 pre-built/$f"
    done
    [ -f "$WORK/$PKG_SUBDIR/$VIZION_DEB" ] || die "驅動包缺少 $VIZION_DEB"
    for m in "${MODULES[@]}"; do
        vm=$(modinfo -F vermagic "$pre/$m.ko" 2>/dev/null)
        [[ "$vm" == "$EXPECTED_KERNEL "* ]] || die "$m.ko 的 vermagic 是「$vm」，與核心不符"
    done
    ok "4 個模組 vermagic 都是 $EXPECTED_KERNEL"

    echo "[2/7] 離線安裝 v4l-utils 與 VizionSDK"
    local debs=()
    for d in "${V4L_DEBS[@]}"; do debs+=("$DEB_DIR/$d"); done
    debs+=("$WORK/$PKG_SUBDIR/$VIZION_DEB")
    dpkg -i --skip-same-version "${debs[@]}" || die "dpkg -i 失敗（相依套件不足？）；請看上方訊息"
    command -v v4l2-ctl >/dev/null || die "安裝後仍找不到 v4l2-ctl"
    command -v vizion-ctl >/dev/null || die "安裝後仍找不到 vizion-ctl"
    ok "v4l-utils、vizionsdk 已安裝"

    echo "[3/7] 備份"
    local first_install=0
    if [ ! -e "$MODULE_DIR" ] && [ ! -e "$DTBO" ] && ! grep -qE "^\s*LABEL\s+$BOOT_LABEL\s*$" "$EXTLINUX"; then
        first_install=1
    fi
    BACKUP_DIR="$BACKUP_ROOT/tn-ar0234-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$BACKUP_DIR" || die "無法建立 $BACKUP_DIR"
    cp -a "$EXTLINUX" "$BACKUP_DIR/extlinux.conf" || die "備份 extlinux.conf 失敗"
    : > "$BACKUP_DIR/previously-absent.txt"
    for t in "${INSTALL_TARGETS[@]}"; do
        if [ -e "$t" ]; then cp -a --parents "$t" "$BACKUP_DIR/" || die "備份 $t 失敗"
        else echo "$t" >> "$BACKUP_DIR/previously-absent.txt"; fi
    done
    if [ "$first_install" -eq 1 ] || [ ! -e "$ORIGINAL_LINK" ]; then
        [ "$first_install" -eq 1 ] || warn "找不到第一次安裝前的備份，改以這次備份當還原點（它已含先前安裝的檔案）"
        ln -sfn "$BACKUP_DIR" "$ORIGINAL_LINK"
    fi
    ok "備份：$BACKUP_DIR（還原點：$(readlink -f "$ORIGINAL_LINK")）"

    echo "[4/7] 安裝模組、開機載入設定、overlay"
    mkdir -p "$MODULE_DIR" || die "無法建立 $MODULE_DIR"
    for m in "${MODULES[@]}"; do install -m 0644 "$pre/$m.ko" "$MODULE_DIR/" || die "安裝 $m.ko 失敗"; done
    install -D -m 0644 "$pre/tn-ar0234-modules-load.conf" "$MODLOAD_CONF" || die "安裝 $MODLOAD_CONF 失敗"
    install -D -m 0644 "$pre/tn-ar0234-modprobe.conf" "$MODPROBE_CONF" || die "安裝 $MODPROBE_CONF 失敗"
    install -m 0644 "$pre/tn-ar0234.dtbo" "$DTBO" || die "安裝 $DTBO 失敗"
    depmod -a "$EXPECTED_KERNEL" || die "depmod 失敗"
    [[ "$(modinfo -n tevs 2>/dev/null)" == "$MODULE_DIR/"* ]] || die "modinfo -n tevs 沒有指向 $MODULE_DIR"
    ok "模組已安裝到 $MODULE_DIR"

    echo "[5/7] 試載入模組（確認與核心相容後才改開機設定）"
    modprobe tevs || die "modprobe tevs 失敗；開機設定未修改。還原：sudo $0 --rollback"
    for m in "${MODULES[@]}"; do
        module_loaded "$m" || die "模組 $m 沒有載入；開機設定未修改。還原：sudo $0 --rollback"
    done
    local bad
    bad=$(dmesg | grep -E "(tevs|max96724|max96717|max_serdes)" | grep -E "Unknown symbol|disagrees about version|Invalid module format" || true)
    if [ -n "$bad" ]; then
        echo "$bad" | tail -n 5 >&2
        die "模組與核心不相容；開機設定未修改。還原：sudo $0 --rollback"
    fi
    ok "4 個模組都能載入"

    echo "[6/7] 開機設定 $EXTLINUX"
    local rc
    edit_extlinux "$EXTLINUX" "$WORK/extlinux.new" "$BASE_FDT"
    rc=$?
    case "$rc" in
        0) diff -u "$BACKUP_DIR/extlinux.conf" "$WORK/extlinux.new" | sed 's/^/    /'
           cp "$WORK/extlinux.new" "$EXTLINUX" || die "寫入 $EXTLINUX 失敗"
           sync
           ok "已更新（原檔在 $BACKUP_DIR/extlinux.conf）" ;;
        3) ok "已是目標設定（DEFAULT $BOOT_LABEL），不需修改" ;;
        *) die "開機設定未修改；請手動檢查 $EXTLINUX" ;;
    esac

    echo "[7/7] 相機固定名稱規則"
    install -m 0644 "$RULE_SRC" "$RULE_DST" || die "安裝 $RULE_DST 失敗"
    udevadm control --reload-rules || warn "udevadm reload 失敗；開機後仍會生效"
    ok "$RULE_DST（/dev/cam-front、/dev/cam-rear）"

    echo
    if overlay_active; then
        echo "[RESULT] OK：相機 overlay 已在目前開機設定中生效。"
        echo "  下一步：sudo $0 --verify，再 sudo $0 --configure-camera"
        exit 0
    fi
    echo "[RESULT] 安裝完成，需要斷電重開才會生效："
    echo "  1. 確認兩顆相機已接好"
    echo "  2. sync && sudo poweroff，按電池鍵斷電，等 10 秒以上再開機（不要用 reboot）"
    echo "  3. 開機後：sudo $0 --verify"
    echo "  4. 通過後：sudo $0 --configure-camera"
    echo "  開不了機：在序列終端機的開機選單選回原本的項目，再執行 sudo $0 --rollback"
    exit 2
}

# -----------------------------------------------------------------------------
# 開機後檢查（只讀，會各擷取 30 幀）
# -----------------------------------------------------------------------------
do_verify() {
    local fails=0
    ng() { echo "  [NG] $*"; fails=$((fails + 1)); }
    echo "== 相機驅動與固定名稱檢查"
    for m in "${MODULES[@]}"; do
        if module_loaded "$m"; then ok "模組 $m 已載入"; else ng "模組 $m 未載入"; fi
    done
    if overlay_active; then ok "device tree 有相機節點（overlay 已生效）"
    else ng "device tree 沒有 $DT_CAM_PATH/tevs@39（overlay 未生效：開機項目或 FDT 不對？）"; fi

    info "目前的 video 裝置："
    local d
    for d in /sys/class/video4linux/video*; do
        [ -e "$d/name" ] && info "  $(basename "$d"): $(cat "$d/name")"
    done

    local entry pos addr node link dev name i2c of
    for entry in "${CAMERAS[@]}"; do
        IFS=: read -r pos addr node <<< "$entry"
        link="/dev/cam-$pos"
        if [ ! -e "$link" ]; then ng "$link 不存在（相機沒註冊，或規則未生效）"; continue; fi
        dev=$(readlink -f "$link")
        name=$(cat "/sys/class/video4linux/$(basename "$dev")/name" 2>/dev/null)
        if [[ "$name" != *"-$addr" ]]; then ng "$link -> $dev 的名稱是「$name」，不是 *-$addr"; continue; fi
        i2c=${name##* }
        of=$(readlink -f "/sys/bus/i2c/devices/$i2c/of_node" 2>/dev/null)
        if [ "$of" != "/sys/firmware/devicetree/base/$DT_CAM_PATH/$node" ]; then
            ng "$link（$name）的 device tree 節點是「$of」，預期 …/$DT_CAM_PATH/$node"; continue
        fi
        ok "$link -> $dev（$name，$node）"
        if timeout 20 v4l2-ctl -d "$link" --stream-mmap --stream-count=30 --stream-to=/dev/null >/dev/null 2>&1; then
            ok "$link 擷取 30 幀成功"
        else
            ng "$link 擷取失敗（是否有其他程式在使用相機，例如 server.py？）"
        fi
    done
    if [ "$fails" -eq 0 ]; then echo "[RESULT] OK"; return 0; fi
    echo "[RESULT] FAILED：$fails 項未通過"
    return 1
}

# -----------------------------------------------------------------------------
# 相機設定（AE、AWB、旋轉 180°，存入相機記憶體 OSP；每台一次）
# -----------------------------------------------------------------------------
do_configure() {
    require_root
    [ -f "$SET_CAMERA" ] || die "找不到 $SET_CAMERA"
    command -v vizion-ctl >/dev/null || die "找不到 vizion-ctl；請先執行 sudo $0"
    do_verify || die "相機檢查未通過，不設定相機"
    echo "== 設定相機（寫入相機記憶體，斷電後保留）"
    local log rc errs
    log=$(mktemp /tmp/set_technexion_camera.XXXXXX.log)
    # 不加 --install：VizionSDK 已離線安裝，加了會改走 apt 連網
    "$PYTHON" "$SET_CAMERA" --on-device 2>&1 | tee "$log"
    rc=${PIPESTATUS[0]}
    errs=$(grep '^ERROR:' "$log" | grep -v 'Command failed: vizion-ctl -d 0 -g --all')
    if [ "$rc" -eq 0 ]; then
        echo "[RESULT] OK"
    elif [ -z "$errs" ] && grep -q '^ERROR: Command failed: vizion-ctl -d 0 -g --all' "$log"; then
        echo "  結尾的「vizion-ctl -d 0 -g --all」ERROR 是已知現象（jpeg_quality 讀取失敗），不影響設定"
        echo "[RESULT] OK"
        rc=0
    else
        echo "[RESULT] FAILED（紀錄：$log）"
        rc=1
    fi
    exit "$rc"
}

# -----------------------------------------------------------------------------
# 還原
# -----------------------------------------------------------------------------
do_rollback() {
    require_root
    local dir="${1:-$ORIGINAL_LINK}" t
    dir=$(readlink -f "$dir") || die "找不到備份 $dir"
    [ -f "$dir/extlinux.conf" ] && [ -f "$dir/previously-absent.txt" ] || die "$dir 不是 install_camera.sh 的備份"
    echo "== 從 $dir 還原"
    cp -a "$dir/extlinux.conf" "$EXTLINUX" || die "還原 extlinux.conf 失敗"
    ok "extlinux.conf"
    for t in "${INSTALL_TARGETS[@]}"; do
        if grep -qxF "$t" "$dir/previously-absent.txt"; then
            rm -rf -- "$t" && ok "移除 $t"
        elif [ -e "$dir$t" ]; then
            rm -rf -- "$t" && cp -a "$dir$t" "$t" && ok "還原 $t"
        fi
    done
    depmod -a "$EXPECTED_KERNEL" || warn "depmod 失敗"
    udevadm control --reload-rules || true
    [ "$(readlink -f "$ORIGINAL_LINK" 2>/dev/null)" = "$dir" ] && rm -f "$ORIGINAL_LINK"
    sync
    echo "  v4l-utils、vizionsdk 保留未移除；目前已載入的模組在斷電重開後才會消失"
    echo "[RESULT] 已還原，需要斷電重開：sync && sudo poweroff，按電池鍵斷電，等 10 秒以上再開機"
    exit 2
}

main() {
    case "${1:-}" in
        ""|--install)        do_install ;;
        --verify)            do_verify; exit $? ;;
        --configure-camera)  do_configure ;;
        --rollback)          do_rollback "${2:-}" ;;
        -h|--help)           usage ;;
        *)                   usage; exit 1 ;;
    esac
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
