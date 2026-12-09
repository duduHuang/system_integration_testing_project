#!/usr/bin/env python3
"""@brief Install VizionSDK and persist AE, AWB, and 180-degree rotation.

@details Run locally without sudo to configure a JetPack 6+ Jetson over SSH.
Uses Python's standard library, OpenSSH, and default ARM64 APT packages.
Optional password authentication uses sshpass. OSP saves the current profile,
including other controls. No passwords are stored in this file.
Existing SDK installations are reused by default.
"""

import argparse
import getpass
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def run(command: list[str], timeout: int = 120) -> str:
    """@brief Execute a command and reject exit-code or SDK error failures.

    @param command Argument vector; never interpreted by a shell.
    @param timeout Maximum blocking time in seconds.
    @return Combined standard output and standard error, also printed.
    @throws RuntimeError On a nonzero exit status or SDK error diagnostic.
    @throws OSError If the executable cannot be started.
    @throws subprocess.TimeoutExpired If the command exceeds its timeout.
    @details Subprocesses may change packages or persistent camera settings.
    Output is printed after completion; commands execute sequentially.
    """
    print(f"$ {shlex.join(command)}", flush=True)
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    print(result.stdout, end="", flush=True)
    if result.returncode or re.search(
        r"(?im)^\s*(?:error\s*:|.*\[error\])", result.stdout
    ):
        raise RuntimeError(
            f"Command failed: {shlex.join(command)}\n{result.stdout}"
        )
    return result.stdout


def install_sdk(force: bool) -> None:
    """@brief Ensure the default ARM64 VizionSDK APT package is installed.

    @param force Refresh repositories and install even if already present.
    @throws RuntimeError On unsupported hardware or installation failure.
    @throws OSError On filesystem or executable access failure.
    @throws subprocess.TimeoutExpired On a stalled download or APT command.
    @details Requires root. Adds the documented signing key and SDK/viewer
    repositories when installation is needed. Does not select a version,
    upgrade the OS, install Python packages, or reboot the Jetson.
    """
    if platform.machine() not in ("aarch64", "arm64"):
        raise RuntimeError("This installer requires an ARM64 Jetson.")
    release = Path("/etc/nv_tegra_release")
    if not release.exists():
        raise RuntimeError("Jetson Linux release information is missing.")
    match = re.search(r"# R(\d+)", release.read_text())
    if not match or int(match.group(1)) < 36:
        raise RuntimeError("The default SDK requires JetPack 6 or later.")
    package = subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", "vizionsdk"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if (
        not force
        and package.returncode == 0
        and package.stdout == "install ok installed"
        and shutil.which("vizion-ctl")
    ):
        run(["dpkg-query", "-W", "vizionsdk"])
        return
    run(["apt-get", "update"], timeout=600)
    run(["apt-get", "install", "-y", "wget", "gpg"], timeout=600)
    with tempfile.TemporaryDirectory(prefix="vizionsdk-") as directory:
        key = str(Path(directory) / "technexion.asc")
        binary = str(Path(directory) / "packages.technexion.gpg")
        run(
            [
                "wget",
                "--timeout=30",
                "--tries=3",
                "-O",
                key,
                "https://download.technexion.com/apt/technexion.asc",
            ]
        )
        run(["gpg", "--batch", "--yes", "--dearmor", "-o", binary, key])
        run(
            [
                "install",
                "-D",
                "-o",
                "root",
                "-g",
                "root",
                "-m",
                "644",
                binary,
                "/etc/apt/keyrings/packages.technexion.gpg",
            ]
        )
    source = Path("/etc/apt/sources.list.d/vizionsdk.list")
    source.write_text(
        "".join(
            "deb [arch=arm64 "
            "signed-by=/etc/apt/keyrings/packages.technexion.gpg] "
            f"https://download.technexion.com/apt/{name}/ stable main\n"
            for name in ("vizionsdk", "vizionviewer")
        )
    )
    source.chmod(0o644)
    run(["apt-get", "update"], timeout=600)
    run(["apt-get", "install", "-y", "vizionsdk"], timeout=600)
    if not shutil.which("vizion-ctl"):
        raise RuntimeError("Package installed but vizion-ctl is unavailable.")


def verify_controls(index: str) -> None:
    """@brief Read back AE, AWB, and rotation from a freshly opened device.

    @param index SDK device index from discovery.
    @throws RuntimeError If a requested control differs or a command fails.
    @throws OSError If the SDK executable cannot be launched.
    @throws subprocess.TimeoutExpired If a read stalls.
    @details Reads live controls, not the contents of nonvolatile OSP storage.
    Each SDK invocation opens and closes the camera independently.
    """
    for control, expected in (
        ("exposure_mode", 1),
        ("white_balance_mode", 1),
        ("flip_mode", 3),
    ):
        output = run(["vizion-ctl", "-d", index, "-g", control])
        match = re.search(
            rf"\b{control}\s*:\s*(?:([0-9]+)\b|[^\n]*\(([0-9]+)\))",
            output,
        )
        if not match or int(match.group(1) or match.group(2)) != expected:
            raise RuntimeError(
                f"Device {index}: {control} did not read back as {expected}."
            )


def configure(index: str) -> None:
    """@brief Set AE/AWB and rotation, save OSP, and verify live read-back.

    @param index SDK device index parsed from --list-devices.
    @throws RuntimeError If a command or live read-back fails.
    @throws OSError If vizion-ctl cannot be launched.
    @throws subprocess.TimeoutExpired If a camera command stalls.
    @details Changes hardware controls and writes the current profile to
    nonvolatile OSP storage once. Checks all three controls before and after
    saving and verifies the save acknowledgement and OSP flag. Does not
    power-cycle or independently read the contents of OSP storage.
    """
    base = ["vizion-ctl", "-d", index]
    for setting in ("exposure_mode=1", "white_balance_mode=1", "flip_mode=3"):
        run(base + ["-s", setting])
    verify_controls(index)
    saved = run(base + ["--set-osp", "2"])
    if "Successfully set OSP profile flag to: ENABLED_AND_SAVE" not in saved:
        raise RuntimeError(f"Device {index}: OSP save not acknowledged.")
    output = run(base + ["--get-osp"])
    if not re.search(
        r"OSP profile flag:\s*ENABLED_AND_SAVE\b",
        output,
        re.IGNORECASE,
    ):
        raise RuntimeError(f"Device {index}: OSP enabled flag not confirmed.")
    verify_controls(index)


def dump_camera(node: str) -> None:
    """@brief Dump device 0, temporarily streaming if standby blocks reads.

    @param node Device-0 video node obtained from SDK discovery.
    @throws RuntimeError If dumping or starting the temporary stream fails.
    @throws OSError On process or temporary-file failures.
    @throws subprocess.TimeoutExpired If a command times out.
    @details Installs the default v4l-utils APT package only if needed.
    Captures and discards frames without changing the format. Always stops
    its own stream; does not reboot or restart other camera applications.
    """
    command = ["vizion-ctl", "-d", "0", "-g", "--all"]
    try:
        run(command)
        return
    except RuntimeError as exc:
        if "standby mode" not in str(exc):
            raise
    if not shutil.which("v4l2-ctl"):
        run(["apt-get", "install", "-y", "v4l-utils"], timeout=600)
    with tempfile.TemporaryFile(mode="w+t") as log:
        stream = subprocess.Popen(
            ["v4l2-ctl", "-d", node, "--stream-mmap=3", "--stream-count=0"],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            time.sleep(2)
            if stream.poll() is not None:
                log.seek(0)
                raise RuntimeError(f"Temporary stream failed: {log.read()}")
            run(command)
        finally:
            if stream.poll() is None:
                stream.terminate()
                try:
                    stream.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    stream.kill()
                    stream.wait(timeout=10)


def remote_setup(args: argparse.Namespace) -> int:
    """@brief Deploy a temporary worker and configure the Jetson over SSH.

    @param args Parsed SSH destination, authentication, and install options.
    @return Remote worker exit status.
    @throws ValueError On invalid connection options or temporary paths.
    @throws OSError On missing local executables or inaccessible files.
    @throws subprocess.SubprocessError On SSH, transfer, or timeout failures.
    @details Requires OpenSSH locally. Optional --ask-password requires
    sshpass and uses one prompted password for SSH and sudo. Credentials
    are passed through memory, never files or command arguments. Without
    that option, SSH and sudo use their normal interactive authentication.
    Host-key verification stays enabled. Removes its uploaded worker on exit;
    leaves installed packages and persistent camera settings on the Jetson.
    """
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.host):
        raise ValueError("Host must be an IPv4 address or hostname.")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", args.user):
        raise ValueError("Invalid SSH username.")
    if not 1 <= args.port <= 65535:
        raise ValueError("SSH port must be between 1 and 65535.")
    environment = os.environ.copy()
    prefix = []
    password = None
    if args.ask_password:
        if not shutil.which("sshpass"):
            raise ValueError("Install the local default sshpass APT package.")
        password = getpass.getpass("Jetson SSH/sudo password: ")
        if not password or "\n" in password or "\r" in password:
            raise ValueError("Password must be nonempty and single-line.")
        environment["SSHPASS"] = password
        prefix = ["sshpass", "-e"]
    ssh = prefix + [
        "ssh",
        "-o",
        "ConnectTimeout=15",
        "-p",
        str(args.port),
        "-l",
        args.user,
    ]
    create = (
        "import os,tempfile; "
        "fd,path=tempfile.mkstemp(prefix='camera-',suffix='.py'); "
        "os.close(fd); print(path)"
    )
    remote_path = subprocess.check_output(
        ssh + [args.host, shlex.join(["python3", "-c", create])],
        env=environment,
        text=True,
        timeout=120,
    ).strip()
    if not re.fullmatch(r"/tmp/camera-[A-Za-z0-9_]+\.py", remote_path):
        raise ValueError("SSH returned an unexpected temporary path.")
    try:
        subprocess.run(
            prefix
            + [
                "scp",
                "-o",
                "ConnectTimeout=15",
                "-P",
                str(args.port),
                str(Path(__file__).resolve()),
                f"{args.user}@{args.host}:{remote_path}",
            ],
            env=environment,
            check=True,
            timeout=120,
        )
        command = ["sudo"]
        if password is not None:
            command += ["-S", "-p", ""]
        command += ["python3", "-u", remote_path, "--on-device"]
        if args.install:
            command.append("--install")
        connection = ssh if password is not None else ssh + ["-t"]
        return subprocess.run(
            connection + [args.host, shlex.join(command)],
            input=password + "\n" if password is not None else None,
            text=True,
            env=environment,
            check=False,
            timeout=2400,
        ).returncode
    finally:
        try:
            subprocess.run(
                ssh + [args.host, shlex.join(["rm", "-f", "--", remote_path])],
                env=environment,
                check=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"Temporary worker cleanup failed: {exc}", file=sys.stderr)


def main() -> int:
    """@brief Connect remotely or execute the internal Jetson worker.

    @return Zero on complete success; one if installation or any camera fails.
    @details Local mode needs no root; remote worker requires sudo.
    Accepts --install to refresh the default package on the Jetson.
    All SDK-listed devices are processed. A failure on one camera does not
    skip remaining cameras. The final SDK command dumps device 0 even after
    a configuration failure. Hardware and OSP changes are not rolled back.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="10.8.140.119")
    parser.add_argument("--user", default="syncrobotic")
    parser.add_argument("--port", type=int, default=22)
    parser.add_argument(
        "--ask-password",
        action="store_true",
        help="prompt once for the shared SSH/sudo password (uses sshpass)",
    )
    parser.add_argument(
        "--on-device",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="refresh APT and install the default package even if present",
    )
    args = parser.parse_args()
    if not args.on_device:
        try:
            return remote_setup(args)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Remote setup failed: {exc}", file=sys.stderr)
            return 1
    if os.geteuid() != 0:
        print("The remote worker requires sudo.", file=sys.stderr)
        return 1
    errors = []
    try:
        install_sdk(args.install)
        listing = run(["vizion-ctl", "--list-devices"])
        indices = re.findall(r"(?m)^\s*(?:Info:\s*)?\[(\d+)\]\s+", listing)
        count = re.search(r"Found\s+(\d+)\s+camera", listing)
        if not indices or not count or int(count.group(1)) != len(indices):
            raise RuntimeError("No cameras found or unrecognized device list.")
        if len(set(indices)) != len(indices) or "0" not in indices:
            raise RuntimeError("Duplicate indices or missing device 0.")
        node = re.search(r"\[0\].*\((/dev/video\d+)\)", listing)
        if not node:
            raise RuntimeError("Cannot determine the video node for device 0.")
        for index in indices:
            try:
                configure(index)
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                errors.append(f"Device {index}: {exc}")
        dump_camera(node.group(1))
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        errors.append(str(exc))
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
