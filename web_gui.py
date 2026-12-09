#!/usr/bin/env python3
"""
AGX SOM Remote Verification Web GUI (Host / Mac Side)
=====================================================
Zero third-party dependencies (uses Python stdlib + macOS/Linux OpenSSH).
All code & test reports stay on your host machine.

Usage:
  python3 web_gui.py
  python3 web_gui.py --port 8080
Then open http://127.0.0.1:8080 in Chrome/Safari.
"""

import argparse
import csv
import datetime
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


BASE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = BASE_DIR / "project"
REPORTS_DIR = BASE_DIR / "reports"
REMOTE_PROJECT_DIR = "~/project"

AUTO_TESTS = [
    ("wifi", "Wi-Fi 介面與 SSID 掃描"),
    ("bluetooth", "Bluetooth 控制器與裝置掃描"),
    ("sim", "FN990 SIM wwan0 IP / ping / HTTPS"),
    ("gps", "GNSS /dev/ttyTHS1 與 gpspipe NMEA"),
    ("pps", "PPS /dev/pps1 與 chrony 鎖定"),
    ("usb_sensor_board", "USB Sensor Board (1164:50a1)"),
    ("i2c", "MCU I2C Bridge (0x44) 暫存器讀回"),
    ("ethernet_auto", "Intel I350 4-Port 介面與連線"),
    ("usb_mic_auto", "USB MIC (0d8c:0147) & ALSA 列舉"),
    ("ultrasonic_auto", "Ultrasonic /dev/ttyACM0 封包驗證"),
]


# ============================================================
# SSH Helper (Zero third-party deps via OpenSSH SSH_ASKPASS)
# ============================================================

class SSHRunner:
    def __init__(self, host: str, user: str, password: str, port: int = 22):
        self.host = host.strip()
        self.user = user.strip()
        self.password = password
        self.port = int(port)

    @property
    def remote_project(self) -> str:
        return "/root/project" if self.user == "root" else f"/home/{self.user}/project"

    def _make_askpass(self) -> Tuple[str, Dict[str, str]]:
        fd, path = tempfile.mkstemp(prefix="agx_askpass_", suffix=".sh")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nprintf '%s\\n' \"$AGX_SSH_PASSWORD\"\n")
        os.chmod(path, stat.S_IRWXU)
        env = os.environ.copy()
        env["AGX_SSH_PASSWORD"] = self.password
        env["SSH_ASKPASS"] = path
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = ":0"
        return path, env

    def _base_ssh_cmd(self, connect_timeout: int = 8) -> List[str]:
        return [
            "ssh",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ConnectTimeout={connect_timeout}",
            "-o", "NumberOfPasswordPrompts=1",
            "-p", str(self.port),
            f"{self.user}@{self.host}",
        ]

    def run(self, remote_cmd: str, sudo: bool = False, timeout: int = 45) -> Tuple[int, str, str]:
        askpass_path, env = self._make_askpass()
        try:
            if sudo:
                # Pass password safely via stdin to sudo -S -p ''
                full_cmd = f"sudo -S -p '' bash -lc {shlex.quote(remote_cmd)}"
                stdin_data = (self.password + "\n").encode("utf-8")
            else:
                full_cmd = f"bash -lc {shlex.quote(remote_cmd)}"
                stdin_data = None

            cmd = self._base_ssh_cmd() + [full_cmd]
            proc = subprocess.run(
                cmd,
                input=stdin_data,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=timeout,
            )
            out = proc.stdout.decode("utf-8", errors="replace")
            err = proc.stderr.decode("utf-8", errors="replace")
            # Strip noisy OpenSSH known_hosts warning
            err_lines = [
                ln for ln in err.splitlines()
                if "Warning: Permanently added" not in ln
            ]
            return proc.returncode, out, "\n".join(err_lines)
        except subprocess.TimeoutExpired:
            return 124, "", f"SSH command timed out after {timeout}s"
        finally:
            try:
                os.remove(askpass_path)
            except OSError:
                pass

    def sync_project(self, local_project: Path, timeout: int = 90) -> Tuple[int, str, str]:
        if not local_project.exists():
            return 1, "", f"Local project directory not found: {local_project}"

        askpass_path, env = self._make_askpass()
        try:
            tar_env = os.environ.copy()
            tar_env["COPYFILE_DISABLE"] = "1"
            tar_cmd = [
                "tar", "--no-xattrs", "-cf", "-",
                "-C", str(local_project.parent),
                "--exclude=project/test_logs",
                "--exclude=project/__pycache__",
                "--exclude=project/*/__pycache__",
                "--exclude=project/.DS_Store",
                "--exclude=project/*/.DS_Store",
                local_project.name,
            ]
            ssh_cmd = self._base_ssh_cmd() + ["mkdir -p ~ && tar -xf - -C ~"]

            p_tar = subprocess.Popen(tar_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=tar_env)
            p_ssh = subprocess.Popen(
                ssh_cmd,
                stdin=p_tar.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            assert p_tar.stdout is not None
            p_tar.stdout.close()

            ssh_out, ssh_err = p_ssh.communicate(timeout=timeout)
            _, tar_err = p_tar.communicate(timeout=10)

            err_text = (tar_err + ssh_err).decode("utf-8", errors="replace")
            err_lines = [
                ln for ln in err_text.splitlines()
                if "Warning: Permanently added" not in ln
                and "Ignoring unknown extended header keyword" not in ln
            ]
            return p_ssh.returncode, ssh_out.decode("utf-8", errors="replace"), "\n".join(err_lines)
        except subprocess.TimeoutExpired:
            return 124, "", f"Sync timed out after {timeout}s"
        finally:
            try:
                os.remove(askpass_path)
            except OSError:
                pass


# ============================================================
# API Handlers
# ============================================================

def handle_check_connection(body: Dict[str, Any]) -> Dict[str, Any]:
    host = body.get("host", "192.168.1.100").strip()
    user = body.get("user", "syncrobotic").strip()
    password = body.get("password", "")

    t0 = time.monotonic()
    # 1. Local ping check
    ping_flag = "-W" if sys.platform == "darwin" else "-W"
    ping_val = "1000" if sys.platform == "darwin" else "1"
    p_ping = subprocess.run(
        ["ping", "-c", "2", ping_flag, ping_val, host],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=5,
    )
    ping_ok = (p_ping.returncode == 0)

    if not ping_ok:
        hint = "無法 Ping 通板子！請檢查網路線是否接在 enP5p1s0f1，以及 Mac 有線網卡 (en7) 是否已設為 192.168.1.1。"
        return {
            "ok": False,
            "ping_ok": False,
            "ssh_ok": False,
            "duration_s": round(time.monotonic() - t0, 2),
            "message": hint,
            "detail": p_ping.stdout + "\n" + p_ping.stderr,
        }

    # 2. SSH check
    ssh = SSHRunner(host, user, password)
    rc, out, err = ssh.run("hostname && uname -r && uptime -p && test -d ~/project && echo PROJECT_EXISTS || echo PROJECT_MISSING", timeout=12)
    dt = round(time.monotonic() - t0, 2)

    if rc != 0:
        return {
            "ok": False,
            "ping_ok": True,
            "ssh_ok": False,
            "duration_s": dt,
            "message": f"Ping 正常，但 SSH 登入失敗 (rc={rc})，請確認帳號/密碼。",
            "detail": err or out,
        }

    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    hostname = lines[0] if len(lines) > 0 else "unknown"
    kernel = lines[1] if len(lines) > 1 else "unknown"
    uptime = lines[2] if len(lines) > 2 else ""
    proj_exists = "PROJECT_EXISTS" in out

    return {
        "ok": True,
        "ping_ok": True,
        "ssh_ok": True,
        "hostname": hostname,
        "kernel": kernel,
        "uptime": uptime,
        "project_exists": proj_exists,
        "duration_s": dt,
        "message": f"連線成功！{hostname} ({kernel}) | {uptime}",
        "detail": out,
    }


def handle_sync_project(body: Dict[str, Any]) -> Dict[str, Any]:
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    t0 = time.monotonic()
    rc, out, err = ssh.sync_project(PROJECT_DIR, timeout=90)
    dt = round(time.monotonic() - t0, 2)
    if rc != 0:
        return {"ok": False, "duration_s": dt, "message": f"同步失敗 (rc={rc})", "detail": err or out}

    # Count files synced
    rc2, out2, _ = ssh.run("chmod +x ~/project/*.sh ~/project/*.py 2>/dev/null || true; find ~/project -type f | wc -l", timeout=10)
    file_cnt = out2.strip() if rc2 == 0 else "?"
    return {
        "ok": True,
        "duration_s": dt,
        "message": f"同步完成！共 {file_cnt} 個檔案已部署至 ~/project ({dt}s)",
        "detail": out + ("\n" + err if err else ""),
    }


def handle_check_env(body: Dict[str, Any]) -> Dict[str, Any]:
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    t0 = time.monotonic()
    rc, out, err = ssh.run(f"python3 {ssh.remote_project}/check_env.py --json", sudo=True, timeout=20)
    dt = round(time.monotonic() - t0, 2)

    try:
        data = json.loads(out.strip())
    except Exception:
        return {
            "ok": False,
            "duration_s": dt,
            "message": "執行 check_env.py 失敗（請先按「按鈕 B」同步 project 到板子）",
            "detail": (out + "\n" + err).strip(),
            "items": [],
            "summary": {"ok": 0, "warn": 0, "missing": 0},
        }

    return {
        "ok": True,
        "duration_s": dt,
        "summary": data.get("summary", {}),
        "items": data.get("items", []),
        "message": f"健檢完成 ({dt}s)：OK={data['summary']['ok']}, WARN={data['summary']['warn']}, MISSING={data['summary']['missing']}",
    }


def handle_offline_setup(body: Dict[str, Any]) -> Dict[str, Any]:
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    force = "--force" if body.get("force") else ""
    t0 = time.monotonic()
    rc, out, err = ssh.run(f"bash {ssh.remote_project}/offline_setup.sh {force}", sudo=True, timeout=180)
    dt = round(time.monotonic() - t0, 2)
    need_reboot = "Please run 'sudo reboot'" in out
    return {
        "ok": (rc == 0),
        "need_reboot": need_reboot,
        "duration_s": dt,
        "message": (
            f"離線安裝完成 ({dt}s) — 偵測到新裝 Wi-Fi/BT 驅動，請重開機後再測藍牙！"
            if need_reboot else
            (f"離線安裝完成 ({dt}s)" if rc == 0 else f"離線安裝失敗 (rc={rc})")
        ),
        "detail": (out + ("\n" + err if err else "")).strip(),
    }


def handle_install_item(body: Dict[str, Any]) -> Dict[str, Any]:
    group = body.get("group", "").strip()
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    rp = ssh.remote_project
    t0 = time.monotonic()

    if group in ("Wi-Fi", "Bluetooth"):
        cmd = (
            f"if [ -f {rp}/20261106_we310k6_v9_3.zip ] && [ ! -x {rp}/bin_we310k6/1_install.sh ]; then "
            f"  unzip -qo {rp}/20261106_we310k6_v9_3.zip -d {rp}; "
            f"fi; "
            f"if [ -x {rp}/bin_we310k6/1_install.sh ]; then "
            f"  cd {rp}/bin_we310k6 && bash ./1_install.sh; "
            f"else "
            f"  echo '[ERROR] 找不到 {rp}/bin_we310k6/1_install.sh 或 20261106_we310k6_v9_3.zip，請先把驅動壓縮檔放進 Mac 的 project/ 再按按鈕 B 同步。'; exit 1; "
            f"fi"
        )
    elif group == "Python":
        cmd = (
            f"if ! command -v pip3 >/dev/null 2>&1; then "
            f"  DEBIAN_FRONTEND=noninteractive dpkg -i --skip-same-version {rp}/offline_pkgs/deb/*.deb || true; "
            f"  DEBIAN_FRONTEND=noninteractive dpkg --configure -a; "
            f"fi; "
            f"pip3 install --no-index --find-links={rp}/offline_pkgs/whl --upgrade gpiod smbus2 pyserial"
        )
    elif group in ("GPS / PPS", "SIM (FN990)", "Low-Level"):
        cmd = f"bash {rp}/offline_setup.sh"
    else:
        cmd = f"bash {rp}/offline_setup.sh"

    rc, out, err = ssh.run(cmd, sudo=True, timeout=180)
    dt = round(time.monotonic() - t0, 2)
    need_reboot = ("reboot" in out.lower() and group in ("Wi-Fi", "Bluetooth")) or ("Please run 'sudo reboot'" in out)
    return {
        "ok": (rc == 0),
        "need_reboot": need_reboot,
        "duration_s": dt,
        "message": (
            f"[{group}] 安裝完成 ({dt}s) — 新驅動需重開機生效，請按「重開機 AGX」！"
            if (rc == 0 and need_reboot) else
            (f"[{group}] 安裝完成 ({dt}s)" if rc == 0 else f"[{group}] 安裝失敗 (rc={rc})")
        ),
        "detail": (out + ("\n" + err if err else "")).strip(),
    }


def handle_reboot(body: Dict[str, Any]) -> Dict[str, Any]:
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    ssh.run("nohup bash -c 'sleep 1 && reboot' >/dev/null 2>&1 </dev/null &", sudo=True, timeout=8)
    return {"ok": True, "message": "已送出重開機指令，請等待約 30~60 秒後再按「A. 檢查 AGX 內網連線」。"}


def handle_run_auto_test(body: Dict[str, Any]) -> Dict[str, Any]:
    test_name = body.get("test_name", "").strip()
    sn = body.get("board_sn", "AGX-SOM").strip() or "AGX-SOM"
    i2c_target = body.get("i2c_bus_target", "c0")
    if i2c_target not in ("c0", "air"):
        i2c_target = "c0"

    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))
    t0 = time.monotonic()
    cmd = (
        f"python3 {ssh.remote_project}/board_test.py --only {shlex.quote(test_name)} "
        f"--board-sn {shlex.quote(sn)} --i2c-bus-target {i2c_target} --json-stdout"
    )
    rc, out, err = ssh.run(cmd, sudo=True, timeout=60)
    dt = round(time.monotonic() - t0, 2)

    m = re.search(r"===JSON_BEGIN===\s*(\{.*?\})\s*===JSON_END===", out, re.DOTALL)
    if m:
        try:
            payload = json.loads(m.group(1))
            if payload.get("results"):
                r = payload["results"][0]
                return {"ok": True, "result": r}
        except Exception:
            pass

    return {
        "ok": False,
        "result": {
            "name": test_name,
            "category": "auto",
            "status": "FAIL",
            "duration_s": dt,
            "summary": f"Execution failed (rc={rc})",
            "details": (out + "\n" + err).strip(),
        },
    }


def handle_manual_action(body: Dict[str, Any]) -> Dict[str, Any]:
    action = body.get("action", "")
    ssh = SSHRunner(body.get("host", ""), body.get("user", ""), body.get("password", ""))

    if action == "led_set":
        pct = int(body.get("brightness", 0))
        pct = max(0, min(100, pct))
        rc, out, err = ssh.run(f"python3 {ssh.remote_project}/led/led_ctrl.py {pct}", sudo=True, timeout=10)
        return {"ok": rc == 0, "message": f"LED 設為 {pct}%" if rc == 0 else f"LED 失敗 (rc={rc})", "detail": (out + "\n" + err).strip()}

    if action == "lidar_set":
        state = body.get("state", "release")
        # Always stop previous background holder first
        kill_cmd = "pkill -f 'lidar_pwr.py GPIO35' 2>/dev/null || true"
        if state == "release":
            rc, out, err = ssh.run(kill_cmd, sudo=True, timeout=8)
            return {"ok": True, "message": "已釋放 GPIO35", "detail": out}
        if state not in ("low", "high"):
            return {"ok": False, "message": "Invalid state"}
        cmd = f"{kill_cmd}; nohup python3 {ssh.remote_project}/lidar/lidar_pwr.py GPIO35 {state} >/tmp/lidar_pwr.log 2>&1 </dev/null & sleep 0.6; cat /tmp/lidar_pwr.log"
        rc, out, err = ssh.run(cmd, sudo=True, timeout=10)
        return {"ok": rc == 0, "message": f"LiDar_PWR GPIO35 已設為 {state.upper()}（維持中）", "detail": (out + "\n" + err).strip()}

    if action == "ultrasonic_delta":
        py = (
            "import serial, time, json\n"
            "min_mm, max_mm, samples = 10**9, -1, 0\n"
            "with serial.Serial('/dev/ttyACM0', 9600, timeout=0.5) as ser:\n"
            "  ser.reset_input_buffer()\n"
            "  dl = time.monotonic() + 12.0\n"
            "  while time.monotonic() < dl:\n"
            "    b = ser.read(1)\n"
            "    if not b or b[0] != 0xFF: continue\n"
            "    r = ser.read(3)\n"
            "    if len(r) != 3: continue\n"
            "    if ((0xFF + r[0] + r[1]) & 0xFF) != r[2]: continue\n"
            "    d = (r[0] << 8) | r[1]\n"
            "    samples += 1; min_mm = min(min_mm, d); max_mm = max(max_mm, d)\n"
            "    if samples >= 5 and (max_mm - min_mm) >= 150: break\n"
            "delta = (max_mm - min_mm) if samples > 0 else 0\n"
            "print(json.dumps({'samples': samples, 'min_mm': min_mm if samples else 0, 'max_mm': max_mm if samples else 0, 'delta': delta}))\n"
        )
        rc, out, err = ssh.run(f"python3 -c {shlex.quote(py)}", sudo=True, timeout=20)
        try:
            info = json.loads(out.strip().splitlines()[-1])
            passed = info["samples"] >= 5 and info["delta"] >= 150
            return {
                "ok": True,
                "status": "PASS" if passed else "FAIL",
                "message": f"變化量={info['delta']} mm (範圍 {info['min_mm']}~{info['max_mm']} mm, {info['samples']} 筆)",
                "detail": json.dumps(info),
            }
        except Exception:
            return {"ok": False, "status": "FAIL", "message": "超音波讀取失敗", "detail": (out + "\n" + err).strip()}

    if action == "usb_mic_record":
        py = (
            "import subprocess, re, tempfile, wave, struct, math, json, os\n"
            "out = subprocess.check_output(['arecord', '-l'], text=True, stderr=subprocess.STDOUT)\n"
            "dev = None\n"
            "for ln in out.splitlines():\n"
            "  m = re.match(r'card\\s+(\\d+):.*device\\s+(\\d+):', ln, re.I)\n"
            "  if m and any(k in ln.lower() for k in ('usb','c-media','audio')): dev = f'plughw:{m.group(1)},{m.group(2)}'; break\n"
            "if not dev: print(json.dumps({'ok': False, 'err': 'No USB ALSA device'})); raise SystemExit(0)\n"
            "wf_path = '/tmp/agx_mic_test.wav'\n"
            "subprocess.check_call(['arecord','-D',dev,'-f','S16_LE','-r','16000','-c','1','-d','3',wf_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "with wave.open(wf_path,'rb') as wf: raw = wf.readframes(wf.getnframes())\n"
            "n = len(raw)//2; s = struct.unpack(f'<{n}h', raw) if n else ()\n"
            "peak = max((abs(x) for x in s), default=0)\n"
            "rms = math.sqrt(sum(x*x for x in s)/n) if n else 0.0\n"
            "os.remove(wf_path)\n"
            "print(json.dumps({'ok': True, 'device': dev, 'peak': peak, 'rms': round(rms, 1)}))\n"
        )
        rc, out, err = ssh.run(f"python3 -c {shlex.quote(py)}", sudo=True, timeout=15)
        try:
            info = json.loads(out.strip().splitlines()[-1])
            if not info.get("ok"):
                return {"ok": False, "status": "FAIL", "message": info.get("err", "No USB MIC"), "detail": out}
            passed = info["peak"] >= 1500 or info["rms"] >= 200
            return {
                "ok": True,
                "status": "PASS" if passed else "FAIL",
                "message": f"裝置 {info['device']} | Peak={info['peak']}, RMS={info['rms']}",
                "detail": json.dumps(info),
            }
        except Exception:
            return {"ok": False, "status": "FAIL", "message": "錄音測試失敗", "detail": (out + "\n" + err).strip()}

    if action == "eth_poll":
        py = (
            "import json\nfrom pathlib import Path\n"
            "res = {}\n"
            "for iface in ['enP5p1s0f0','enP5p1s0f1','enP5p1s0f2','enP5p1s0f3']:\n"
            "  p = Path('/sys/class/net') / iface\n"
            "  if not p.exists(): res[iface] = {'exists': False, 'carrier': False, 'speed': -1}; continue\n"
            "  c = (p/'carrier').read_text().strip() == '1' if (p/'carrier').exists() else False\n"
            "  try: sp = int((p/'speed').read_text().strip())\n"
            "  except Exception: sp = -1\n"
            "  res[iface] = {'exists': True, 'carrier': c, 'speed': sp}\n"
            "print(json.dumps(res))\n"
        )
        rc, out, err = ssh.run(f"python3 -c {shlex.quote(py)}", sudo=False, timeout=10)
        try:
            ports = json.loads(out.strip().splitlines()[-1])
            return {"ok": True, "ports": ports}
        except Exception:
            return {"ok": False, "message": "讀取網卡狀態失敗", "detail": (out + "\n" + err).strip()}

    return {"ok": False, "message": f"Unknown manual action: {action}"}


def handle_save_report(body: Dict[str, Any]) -> Dict[str, Any]:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    sn = re.sub(r"[^A-Za-z0-9._-]", "_", body.get("board_sn", "AGX-SOM").strip() or "AGX-SOM")
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    results = body.get("results", {})

    json_path = REPORTS_DIR / f"board_test_{sn}_{ts}.json"
    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump(
            {
                "board_sn": sn,
                "timestamp": ts,
                "host": body.get("host", ""),
                "env_check": body.get("env_check", []),
                "results": results,
            },
            jf,
            indent=2,
            ensure_ascii=False,
        )

    # Append to master summary.csv
    csv_path = REPORTS_DIR / "summary.csv"
    all_keys = [k for k, _ in AUTO_TESTS] + ["led", "lidar_pwr", "ultrasonic_manual", "usb_mic_manual", "ethernet_manual"]
    file_exists = csv_path.exists()
    with open(csv_path, "a", newline="", encoding="utf-8-sig") as cf:
        writer = csv.writer(cf)
        if not file_exists:
            writer.writerow(["timestamp", "board_sn", "overall", *all_keys])
        statuses = [results.get(k, {}).get("status", "SKIP") for k in all_keys]
        overall = "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")
        writer.writerow([ts, sn, overall, *statuses])

    return {
        "ok": True,
        "message": f"報告已儲存：{json_path.name}（並已累加至 summary.csv）",
        "json_path": str(json_path),
        "csv_path": str(csv_path),
    }


# ============================================================
# Embedded Single-Page Web UI
# ============================================================

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AGX SOM Board Remote Verification GUI</title>
<style>
  :root {
    --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f1f5f9;
    --muted: #94a3b8; --blue: #3b82f6; --green: #22c55e; --red: #ef4444;
    --yellow: #eab308; --purple: #a855f7;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); }
  .wrap { max-width: 1180px; margin: 0 auto; padding: 20px; }
  h1 { margin: 0 0 6px; font-size: 22px; }
  .sub { color: var(--muted); font-size: 13px; margin-bottom: 18px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; margin-bottom: 16px; }
  .card h2 { margin: 0 0 12px; font-size: 16px; display: flex; align-items: center; justify-content: space-between; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
  label { font-size: 12px; color: var(--muted); display: flex; flex-direction: column; gap: 4px; }
  input, select { background: #0f172a; color: var(--text); border: 1px solid var(--border); border-radius: 7px; padding: 7px 10px; font-size: 13px; }
  button { background: var(--blue); color: #fff; border: none; border-radius: 8px; padding: 8px 14px; font-size: 13px; font-weight: 600; cursor: pointer; transition: opacity .15s; }
  button:hover { opacity: .9; }
  button:disabled { opacity: .45; cursor: not-allowed; }
  button.sec { background: #334155; }
  button.green { background: #16a34a; }
  button.red { background: #dc2626; }
  button.warn { background: #ca8a04; }
  button.sm { padding: 5px 10px; font-size: 12px; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; }
  .b-PASS, .b-OK { background: rgba(34,197,94,.18); color: #4ade80; border: 1px solid rgba(34,197,94,.4); }
  .b-FAIL, .b-MISSING { background: rgba(239,68,68,.18); color: #f87171; border: 1px solid rgba(239,68,68,.4); }
  .b-WARN { background: rgba(234,179,8,.18); color: #facc15; border: 1px solid rgba(234,179,8,.4); }
  .b-PENDING, .b-SKIP { background: rgba(148,163,184,.15); color: #cbd5e1; border: 1px solid rgba(148,163,184,.3); }
  .b-RUNNING { background: rgba(59,130,246,.2); color: #60a5fa; border: 1px solid rgba(59,130,246,.45); }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 13px; }
  th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 600; font-size: 12px; }
  .status-box { margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: #0f172a; border: 1px solid var(--border); font-size: 13px; white-space: pre-wrap; word-break: break-word; }
  .log-pre { margin-top: 6px; padding: 8px; border-radius: 6px; background: #020617; color: #cbd5e1; font-family: ui-monospace, Menlo, monospace; font-size: 11.5px; max-height: 220px; overflow: auto; white-space: pre-wrap; display: none; }
  .manual-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
  .m-card { background: #0f172a; border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
  .m-card h3 { margin: 0 0 8px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }
  .port-pill { display: inline-flex; align-items: center; gap: 6px; padding: 5px 10px; border-radius: 8px; border: 1px solid var(--border); font-size: 12px; margin: 4px 6px 4px 0; background: #1e293b; }
  .port-pill.ok { border-color: #22c55e; background: rgba(34,197,94,.15); color: #4ade80; }
  .hint { color: #facc15; font-size: 12px; margin-top: 3px; }
</style>
</head>
<body>
<div class="wrap">
  <h1>AGX SOM Board Remote Verification GUI</h1>
  <div class="sub">所有程式碼與報告皆存於本機，透過區域網路 SSH 遠控 AGX SOM 進行離線安裝與全項目檢驗</div>

  <!-- 連線參數列 -->
  <div class="card">
    <div class="row">
      <label>AGX IP<input id="host" value="192.168.1.100" style="width:145px" /></label>
      <label>帳號<input id="user" value="syncrobotic" style="width:125px" /></label>
      <label>密碼 (SSH / sudo)<input id="password" type="password" placeholder="輸入密碼" style="width:150px" /></label>
      <label>板號 (SN)<input id="board_sn" value="EVT-001" style="width:130px" /></label>
      <label>I2C Bus<select id="i2c_bus_target"><option value="c0" selected>I2C_C0</option><option value="air">I2C_AIR</option></select></label>
    </div>
  </div>

  <!-- 第一區塊：連線、部署、環境健檢 -->
  <div class="card">
    <h2>
      <span>1. 內網連線與環境準備</span>
      <span id="sec1-badge" class="badge b-PENDING">待檢查</span>
    </h2>
    <div class="row">
      <button id="btn-conn" onclick="checkConnection()">A. 檢查 AGX 內網連線</button>
      <button id="btn-sync" class="sec" onclick="syncProject()">B. 同步 project 整包到 AGX</button>
      <button id="btn-env" class="sec" onclick="checkEnv()">C. 執行 check_env.py 健檢</button>
      <button id="btn-install" class="warn" style="display:none" onclick="runOfflineSetup()">一鍵離線安裝全部缺項</button>
      <button id="btn-reboot" class="red" style="display:none" onclick="rebootAgx()">重開機 AGX (sudo reboot)</button>
    </div>
    <div id="sec1-msg" class="status-box">請先輸入密碼，依序點擊 A → B → C。</div>
    <div id="env-table-wrap"></div>
    <pre id="install-log" class="log-pre"></pre>
  </div>

  <!-- 第二區塊：全自動測試 -->
  <div class="card">
    <h2>
      <span>2. 全自動測試（Auto — 10 項）</span>
      <div class="row">
        <button id="btn-run-auto" class="green" onclick="runAllAuto()">▶ 執行全部 Auto 測試</button>
      </div>
    </h2>
    <table>
      <thead>
        <tr><th style="width:170px">項目</th><th style="width:90px">狀態</th><th style="width:70px">耗時</th><th>摘要 / 詳情</th><th style="width:80px">操作</th></tr>
      </thead>
      <tbody id="auto-tbody"></tbody>
    </table>
  </div>

  <!-- 第三區塊：人工 / 硬體互動測試 -->
  <div class="card">
    <h2><span>3. 硬體互動測試（Manual — 5 項）</span></h2>
    <div class="manual-grid">
      <!-- LED -->
      <div class="m-card">
        <h3><span>LED (PWM 亮度)</span><span id="badge-led" class="badge b-PENDING">PENDING</span></h3>
        <div class="row" style="margin-bottom:8px">
          <button class="sm sec" onclick="ledSet(0)">0% (滅)</button>
          <button class="sm sec" onclick="ledSet(30)">30% (微亮)</button>
          <button class="sm sec" onclick="ledSet(100)">100% (全亮)</button>
        </div>
        <div class="row">
          <button class="sm green" onclick="markManual('led','PASS','Operator visual check PASS')">標記 PASS</button>
          <button class="sm red" onclick="markManual('led','FAIL','Operator visual check FAIL')">標記 FAIL</button>
        </div>
        <div id="msg-led" class="hint" style="color:var(--muted)"></div>
      </div>

      <!-- LiDar_PWR -->
      <div class="m-card">
        <h3><span>LiDar_PWR (GPIO35)</span><span id="badge-lidar_pwr" class="badge b-PENDING">PENDING</span></h3>
        <div class="row" style="margin-bottom:8px">
          <button class="sm sec" onclick="lidarSet('low')">設為 LOW</button>
          <button class="sm sec" onclick="lidarSet('high')">設為 HIGH</button>
          <button class="sm sec" onclick="lidarSet('release')">釋放 GPIO</button>
        </div>
        <div class="row">
          <button class="sm green" onclick="markManual('lidar_pwr','PASS','GPIO35 LOW/HIGH verified')">標記 PASS</button>
          <button class="sm red" onclick="markManual('lidar_pwr','FAIL','GPIO35 check failed')">標記 FAIL</button>
        </div>
        <div id="msg-lidar_pwr" class="hint" style="color:var(--muted)"></div>
      </div>

      <!-- Ultrasonic Manual -->
      <div class="m-card">
        <h3><span>Ultrasonic 遮擋變化</span><span id="badge-ultrasonic_manual" class="badge b-PENDING">PENDING</span></h3>
        <div class="row" style="margin-bottom:8px">
          <button id="btn-us" class="sm" onclick="runUltrasonicManual()">▶ 開始 12 秒遮擋偵測</button>
        </div>
        <div id="msg-ultrasonic_manual" class="hint" style="color:var(--muted)">點擊後請用手靠近/移開感測器（變化 ≥ 150 mm 自動通過）</div>
      </div>

      <!-- USB MIC Manual -->
      <div class="m-card">
        <h3><span>USB MIC 錄音驗證</span><span id="badge-usb_mic_manual" class="badge b-PENDING">PENDING</span></h3>
        <div class="row" style="margin-bottom:8px">
          <button id="btn-mic" class="sm" onclick="runMicManual()">▶ 錄音 3 秒分析音量</button>
        </div>
        <div id="msg-usb_mic_manual" class="hint" style="color:var(--muted)">點擊後請對麥克風說話或拍手 3 秒</div>
      </div>

      <!-- 4-Port Ethernet -->
      <div class="m-card" style="grid-column: 1 / -1">
        <h3><span>Ethernet 4-Port RJ45 逐孔測試</span><span id="badge-ethernet_manual" class="badge b-PENDING">PENDING</span></h3>
        <div id="eth-ports" style="margin-bottom:8px"></div>
        <div class="row">
          <button class="sm" onclick="pollEthernet()">偵測目前網孔連線</button>
          <button class="sm sec" onclick="resetEthernetPorts()">重置孔位紀錄</button>
        </div>
        <div id="msg-ethernet_manual" class="hint" style="color:var(--muted)">將網路線依序插入各孔並點「偵測目前網孔連線」，已連線過的孔位會自動鎖定為綠燈，4 孔全綠即 PASS。</div>
      </div>
    </div>
  </div>

  <!-- 第四區塊：報告匯出 -->
  <div class="card">
    <h2>
      <span>4. 檢驗結果總計與報告</span>
      <span id="summary-counts" style="font-size:13px;color:var(--muted)"></span>
    </h2>
    <div class="row">
      <button class="green" onclick="saveReport()">儲存報告 (JSON + 累加 CSV)</button>
      <button class="sec" onclick="resetAll()">清空結果（準備測下一張板子）</button>
    </div>
    <div id="report-msg" class="status-box" style="display:none"></div>
  </div>
</div>

<script>
const AUTO_LIST = __AUTO_LIST_JSON__;
const state = { envItems: [], results: {}, ethPassed: {}, openLogs: new Set() };

function creds() {
  return {
    host: document.getElementById('host').value.trim(),
    user: document.getElementById('user').value.trim(),
    password: document.getElementById('password').value,
    board_sn: document.getElementById('board_sn').value.trim() || 'AGX-SOM',
    i2c_bus_target: document.getElementById('i2c_bus_target').value,
  };
}

async function api(path, payload) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  return await res.json();
}

function renderAutoTable() {
  const tbody = document.getElementById('auto-tbody');
  tbody.innerHTML = AUTO_LIST.map(([name, desc]) => {
    const r = state.results[name] || { status: 'PENDING', duration_s: '-', summary: desc, details: '' };
    const safeDet = (r.details || '').replace(/</g, '&lt;');
    const isOpen = state.openLogs.has(name);
    return `<tr>
      <td><strong>${name}</strong><div style="font-size:11px;color:var(--muted)">${desc}</div></td>
      <td><span class="badge b-${r.status}">${r.status}</span></td>
      <td>${r.duration_s === '-' ? '-' : r.duration_s + 's'}</td>
      <td>
        <div>${(r.summary || '').replace(/</g, '&lt;')}</div>
        ${safeDet ? `<a href="#" onclick="toggleLog('${name}');return false;" style="font-size:11px;color:#60a5fa">${isOpen ? '收合 log' : '展開 log'}</a><pre id="log-${name}" class="log-pre" style="display:${isOpen ? 'block' : 'none'}">${safeDet}</pre>` : ''}
      </td>
      <td><button class="sm sec" onclick="runOneAuto('${name}')">測試</button></td>
    </tr>`;
  }).join('');
  updateSummary();
}

function toggleLog(name) {
  if (state.openLogs.has(name)) state.openLogs.delete(name);
  else state.openLogs.add(name);
  renderAutoTable();
}

function updateSummary() {
  const c = { PASS: 0, WARN: 0, FAIL: 0, PENDING: 0 };
  const keys = AUTO_LIST.map(x => x[0]).concat(['led','lidar_pwr','ultrasonic_manual','usb_mic_manual','ethernet_manual']);
  for (const k of keys) {
    const st = (state.results[k] && state.results[k].status) || 'PENDING';
    c[st] = (c[st] || 0) + 1;
  }
  document.getElementById('summary-counts').textContent = `PASS: ${c.PASS} | WARN: ${c.WARN} | FAIL: ${c.FAIL} | 待測: ${c.PENDING}`;
}

async function checkConnection() {
  const msg = document.getElementById('sec1-msg');
  const badge = document.getElementById('sec1-badge');
  badge.className = 'badge b-RUNNING'; badge.textContent = '連線檢查中...';
  msg.textContent = '正在 Ping 與測試 SSH 連線...';
  const r = await api('/api/check_connection', creds());
  badge.className = 'badge ' + (r.ok ? 'b-PASS' : 'b-FAIL');
  badge.textContent = r.ok ? '已連線' : '連線失敗';
  msg.textContent = r.message + (r.ok && !r.project_exists ? '\n(提示：板子上尚未有 ~/project，請按「B. 同步 project 整包到 AGX」)' : '');
}

async function syncProject() {
  const msg = document.getElementById('sec1-msg');
  const badge = document.getElementById('sec1-badge');
  badge.className = 'badge b-RUNNING'; badge.textContent = '同步中...';
  msg.textContent = '正在將本機 project/ 整包同步到 AGX ~/project/ ...';
  const r = await api('/api/sync_project', creds());
  badge.className = 'badge ' + (r.ok ? 'b-PASS' : 'b-FAIL');
  badge.textContent = r.ok ? '同步完成' : '同步失敗';
  msg.textContent = r.message + (r.detail ? '\n' + r.detail : '');
}

async function checkEnv() {
  const msg = document.getElementById('sec1-msg');
  const badge = document.getElementById('sec1-badge');
  const installBtn = document.getElementById('btn-install');
  badge.className = 'badge b-RUNNING'; badge.textContent = '健檢中...';
  msg.textContent = '正在遠端執行 check_env.py ...';
  const r = await api('/api/check_env', creds());
  state.envItems = r.items || [];
  msg.textContent = r.message + (r.detail ? '\n' + r.detail : '');

  const missing = (r.summary && r.summary.missing) || 0;
  badge.className = 'badge ' + (!r.ok ? 'b-FAIL' : (missing > 0 ? 'b-MISSING' : 'b-PASS'));
  badge.textContent = !r.ok ? '健檢失敗' : (missing > 0 ? `缺 ${missing} 項` : '環境就緒');
  installBtn.style.display = (r.ok && missing > 0) ? 'inline-block' : 'none';

  const wrap = document.getElementById('env-table-wrap');
  if (!state.envItems.length) { wrap.innerHTML = ''; return; }
  const installable = {
    'Wi-Fi': '安裝 Wi-Fi/BT 驅動',
    'Bluetooth': '安裝 Wi-Fi/BT 驅動',
    'SIM (FN990)': '離線安裝 SIM 設定',
    'GPS / PPS': '離線安裝 GPS/PPS',
    'Low-Level': '離線安裝 gpiod',
    'Python': '離線安裝 Python 套件',
  };
  wrap.innerHTML = `<table>
    <thead><tr><th>類別</th><th>檢查項目</th><th>狀態</th><th>詳情與處理建議</th><th style="width:155px">安裝操作</th></tr></thead>
    <tbody>${state.envItems.map(it => {
      const btnLabel = (it.status !== 'OK' && installable[it.group]) ? installable[it.group] : '';
      return `<tr>
        <td>${it.group}</td>
        <td>${it.item}</td>
        <td><span class="badge b-${it.status}">${it.status}</span></td>
        <td><div>${(it.detail||'').replace(/</g,'&lt;')}</div>${it.status !== 'OK' && it.fix_hint ? `<div class="hint">建議：${it.fix_hint}</div>` : ''}</td>
        <td>${btnLabel ? `<button class="sm warn" onclick="installEnvItem('${it.group}', this)">${btnLabel}</button>` : '<span style="color:var(--muted);font-size:12px">-</span>'}</td>
      </tr>`;
    }).join('')}</tbody>
  </table>`;
}

async function installEnvItem(group, btnEl) {
  const logEl = document.getElementById('install-log');
  const msg = document.getElementById('sec1-msg');
  if (btnEl) { btnEl.disabled = true; btnEl.textContent = '安裝中...'; }
  msg.textContent = `正在安裝 [${group}]，請稍候...`;
  logEl.style.display = 'block';
  logEl.textContent = `正在遠端安裝 [${group}]...`;
  const r = await api('/api/install_item', { ...creds(), group });
  msg.textContent = r.message;
  logEl.textContent = r.detail || '';
  if (r.need_reboot) {
    document.getElementById('btn-reboot').style.display = 'inline-block';
  }
  await checkEnv();
}

async function rebootAgx() {
  if (!confirm('確定要將 AGX SOM 重新開機嗎？')) return;
  const msg = document.getElementById('sec1-msg');
  const r = await api('/api/reboot', creds());
  msg.textContent = r.message;
  document.getElementById('btn-reboot').style.display = 'none';
}

async function runOfflineSetup() {
  const btn = document.getElementById('btn-install');
  const logEl = document.getElementById('install-log');
  const msg = document.getElementById('sec1-msg');
  btn.disabled = true;
  msg.textContent = '正在執行 offline_setup.sh 離線安裝中（約 20~60 秒，免外網）...';
  logEl.style.display = 'block'; logEl.textContent = '安裝中...';
  const r = await api('/api/offline_setup', creds());
  btn.disabled = false;
  msg.textContent = r.message;
  logEl.textContent = r.detail || '';
  if (r.need_reboot) {
    document.getElementById('btn-reboot').style.display = 'inline-block';
  }
  await checkEnv();
}

async function runOneAuto(name) {
  state.results[name] = { name, category: 'auto', status: 'RUNNING', duration_s: '-', summary: '測試執行中...', details: '' };
  renderAutoTable();
  const r = await api('/api/run_auto', { ...creds(), test_name: name });
  state.results[name] = r.result;
  renderAutoTable();
}

async function runAllAuto() {
  const btn = document.getElementById('btn-run-auto');
  btn.disabled = true;
  for (const [name] of AUTO_LIST) {
    await runOneAuto(name);
  }
  btn.disabled = false;
}

function markManual(name, status, summary, details='') {
  state.results[name] = { name, category: 'manual', status, duration_s: 0, summary, details };
  const b = document.getElementById('badge-' + name);
  if (b) { b.className = 'badge b-' + status; b.textContent = status; }
  const m = document.getElementById('msg-' + name);
  if (m && summary) m.textContent = summary;
  updateSummary();
}

async function ledSet(pct) {
  document.getElementById('msg-led').textContent = `正在設定 LED 亮度 ${pct}% ...`;
  const r = await api('/api/manual', { ...creds(), action: 'led_set', brightness: pct });
  document.getElementById('msg-led').textContent = r.message;
}

async function lidarSet(st) {
  document.getElementById('msg-lidar_pwr').textContent = `正在設定 GPIO35 -> ${st} ...`;
  const r = await api('/api/manual', { ...creds(), action: 'lidar_set', state: st });
  document.getElementById('msg-lidar_pwr').textContent = r.message;
}

async function runUltrasonicManual() {
  const btn = document.getElementById('btn-us');
  btn.disabled = true;
  markManual('ultrasonic_manual', 'RUNNING', '偵測中（12 秒內請用手遮擋並移開超音波感測器）...');
  const r = await api('/api/manual', { ...creds(), action: 'ultrasonic_delta' });
  btn.disabled = false;
  markManual('ultrasonic_manual', r.status || 'FAIL', r.message, r.detail || '');
}

async function runMicManual() {
  const btn = document.getElementById('btn-mic');
  btn.disabled = true;
  markManual('usb_mic_manual', 'RUNNING', '錄音 3 秒中，請對麥克風說話或拍手...');
  const r = await api('/api/manual', { ...creds(), action: 'usb_mic_record' });
  btn.disabled = false;
  markManual('usb_mic_manual', r.status || 'FAIL', r.message, r.detail || '');
}

function renderEthPorts(latest = {}) {
  const ports = ['enP5p1s0f0', 'enP5p1s0f1', 'enP5p1s0f2', 'enP5p1s0f3'];
  document.getElementById('eth-ports').innerHTML = ports.map(p => {
    const passed = state.ethPassed[p];
    const cur = latest[p];
    const lbl = passed ? `${p}: PASS (${passed}M)` : (cur && cur.exists ? `${p}: 未插線` : `${p}: 待測`);
    return `<span class="port-pill ${passed ? 'ok' : ''}">${lbl}</span>`;
  }).join('');
}

async function pollEthernet() {
  const r = await api('/api/manual', { ...creds(), action: 'eth_poll' });
  if (!r.ok) { document.getElementById('msg-ethernet_manual').textContent = r.message; return; }
  for (const [iface, info] of Object.entries(r.ports || {})) {
    if (info.carrier) state.ethPassed[iface] = info.speed > 0 ? info.speed : 1000;
  }
  renderEthPorts(r.ports);
  const doneCount = Object.keys(state.ethPassed).length;
  const st = doneCount === 4 ? 'PASS' : 'WARN';
  markManual('ethernet_manual', st, `已通過 ${doneCount}/4 孔：${Object.keys(state.ethPassed).join(', ') || '無'}`);
}

function resetEthernetPorts() {
  state.ethPassed = {};
  renderEthPorts();
  markManual('ethernet_manual', 'PENDING', '已重置孔位紀錄');
}

async function saveReport() {
  const r = await api('/api/save_report', { ...creds(), env_check: state.envItems, results: state.results });
  const box = document.getElementById('report-msg');
  box.style.display = 'block';
  box.textContent = r.message;
}

function resetAll() {
  state.results = {};
  state.ethPassed = {};
  renderAutoTable();
  renderEthPorts();
  for (const k of ['led','lidar_pwr','ultrasonic_manual','usb_mic_manual','ethernet_manual']) {
    const b = document.getElementById('badge-' + k);
    if (b) { b.className = 'badge b-PENDING'; b.textContent = 'PENDING'; }
  }
  document.getElementById('report-msg').style.display = 'none';
  updateSummary();
}

renderAutoTable();
renderEthPorts();
</script>
</body>
</html>
"""


class RequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Quiet normal HTTP logs
        pass

    def _send_json(self, data: Dict[str, Any], code: int = HTTPStatus.OK):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            html = HTML_PAGE.replace("__AUTO_LIST_JSON__", json.dumps(AUTO_TESTS, ensure_ascii=False))
            raw = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"ok": False, "message": "Invalid JSON"}, HTTPStatus.BAD_REQUEST)
            return

        routes = {
            "/api/check_connection": handle_check_connection,
            "/api/sync_project": handle_sync_project,
            "/api/check_env": handle_check_env,
            "/api/offline_setup": handle_offline_setup,
            "/api/install_item": handle_install_item,
            "/api/reboot": handle_reboot,
            "/api/run_auto": handle_run_auto_test,
            "/api/manual": handle_manual_action,
            "/api/save_report": handle_save_report,
        }
        handler = routes.get(self.path)
        if not handler:
            self._send_json({"ok": False, "message": "Unknown endpoint"}, HTTPStatus.NOT_FOUND)
            return

        try:
            resp = handler(body)
            self._send_json(resp)
        except Exception as e:
            self._send_json({"ok": False, "message": f"Server error: {e}"}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main():
    parser = argparse.ArgumentParser(description="AGX SOM Remote Verification Web GUI")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), RequestHandler)
    url = f"http://{args.host}:{args.port}"
    print(f"AGX SOM Remote Verification GUI running at: {url}")
    print(f"Project dir : {PROJECT_DIR}")
    print(f"Reports dir : {REPORTS_DIR}")
    print("Press Ctrl+C to stop.")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
