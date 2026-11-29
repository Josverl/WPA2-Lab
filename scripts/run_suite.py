#!/usr/bin/env python3
"""Flash Default, Enterprise-only and EAP-TLS Experimental firmware."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

from serial.tools import list_ports

ROOT = Path(__file__).resolve().parents[1]
RUN_TESTS = ROOT / "scripts/run_firmware_tests.py"
UPDATE_REPORT = ROOT / "scripts/update_hardware_report.py"
VERSION = "v1.30.0-preview"
CORE_EAP_MODES = ("pwd", "peap", "ttls-eap", "ttls-mschapv2", "ttls-mschap", "ttls-pap", "ttls-chap")

FIRMWARE_TESTS = {
    "default": [],
    "enterprise-only": [
        {"eap_modes": CORE_EAP_MODES, "skip_args": False},
        {"eap_modes": ("peap",), "case": "wrong-password"},
        {"eap_modes": ("peap",), "case": "wrong-ca"},
        {"eap_modes": ("peap",), "case": "reconnect"},
        {"eap_modes": ("peap",), "case": "credential-change"},
    ],
    "eap-tls": [
        {"eap_modes": CORE_EAP_MODES + ("tls", "tls-encrypted"), "skip_args": False},
        {"eap_modes": ("peap",), "case": "wrong-password"},
        {"eap_modes": ("peap",), "case": "wrong-ca"},
        {"eap_modes": ("peap",), "case": "reconnect"},
        {"eap_modes": ("peap",), "case": "credential-change"},
        {"eap_modes": ("tls-encrypted",), "encrypted_key_format": "traditional"},
        {"eap_modes": ("tls",), "case": "wrong-ca"},
        {"eap_modes": ("tls-encrypted",), "case": "wrong-key-password"},
        {"eap_modes": ("tls",), "case": "expired-time"},
        {"eap_modes": ("tls",), "case": "reconnect"},
    ],
}

BOARDS = {
    "ESP32_GENERIC": {"serial_number": "01C90AE7", "chip": "esp32"},
    "ESP32_GENERIC_S3": {"serial_number": "82e976144585ec11b88b012c19c2d21c", "chip": "esp32s3"},
    "ESP32_GENERIC_C3": {"serial_number": "18:8B:0E:03:1B:54", "chip": "esp32c3"},
    "ESP32_GENERIC_C5": {
        "path": "/dev/serial/by-path/pci-0000:6c:00.0-usbv2-0:1.3.3:1.0-port0",
        "chip": "esp32c5",
    },
    "ESP32_GENERIC_C6": {"serial_number": "5728030136", "chip": "esp32c6"},
}


def run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run one visible command and optionally require success."""
    print(f"\n$ {shlex.join(command)}", flush=True)
    return subprocess.run(command, cwd=ROOT, check=check)


def require_mpflash() -> str:
    """Find the supported mpflash CLI before any board is opened."""
    executable = shutil.which("mpflash")
    if executable is None:
        raise RuntimeError("mpflash 1.29.3 is not available on PATH")
    result = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, timeout=10, check=False
    )
    output = (result.stdout + result.stderr).strip()
    if result.returncode or output != "mpflash, version 1.29.3":
        raise RuntimeError(
            f"Unsupported mpflash at {executable}: found {output!r}, "
            "expected 'mpflash, version 1.29.3'"
        )
    return executable


def require_mpremote() -> None:
    """Reject an incompatible PATH-selected mpremote before flashing begins."""
    executable = shutil.which("mpremote")
    if executable is None:
        raise RuntimeError("mpremote 1.29.0 is not available on PATH")
    result = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, timeout=10, check=False
    )
    output = (result.stdout + result.stderr).strip()
    if result.returncode or output != "mpremote 1.29.0":
        raise RuntimeError(
            f"Unsupported mpremote at {executable}: found {output!r}, expected 'mpremote 1.29.0'"
        )


def resolve_device(board: str) -> str:
    """Resolve one configured board without selecting the first serial device."""
    identity = BOARDS[board]
    if "path" in identity:
        path = Path(identity["path"])
        if path.exists():
            return str(path)
        raise RuntimeError(f"{board} is not connected at {path}")
    matches = [
        port.device for port in list_ports.comports()
        if port.serial_number == identity["serial_number"]
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one connected {board} with USB serial "
            f"{identity['serial_number']}, found {matches}"
        )
    return matches[0]


def firmware_path(board: str, profile: str) -> Path:
    """Use a retained profile image, building the standard artifact only if absent."""
    build_profile = {
        "default": "default",
        "enterprise-only": "enterprise",
        "eap-tls": "tls",
    }[profile]
    legacy_profile = {
        "default": "default",
        "enterprise-only": "enterprise-only",
        "eap-tls": "tls",
    }[profile]
    standard = ROOT / f"builds/{board}-{build_profile}-idf5.5.5/firmware.bin"
    legacy = ROOT / (
        f"local/mpbuild-sources/{board}/ports/esp32/"
        f"build-{board}-wpa-{legacy_profile}/firmware.bin"
    )
    if standard.is_file():
        return standard
    if legacy.is_file():
        return legacy
    run([sys.executable, str(ROOT / "scripts/build_firmware.py"), "--board", board, "--profile", build_profile])
    if not standard.is_file():
        raise RuntimeError(f"Build completed without producing {standard}")
    return standard


def wait_for_device(board: str, timeout: int = 20) -> str:
    """Wait for the selected board to re-enumerate after programming."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return resolve_device(board)
        except RuntimeError:
            time.sleep(1)
    return resolve_device(board)


def flash(board: str, profile: str, mpflash: str) -> str:
    """Register and flash one profile, falling back to esptool on mpflash failure."""
    firmware = firmware_path(board, profile)
    cache = ROOT / f"results/{board}/suite-firmware/{profile}"
    cache.mkdir(parents=True, exist_ok=True)
    run([
        mpflash, "--dir", str(cache), "add", "--force",
        "--path", str(firmware), "--description", f"WPA2 {profile}",
    ])
    serial = resolve_device(board)
    result = run([
        mpflash, "--dir", str(cache), "--no-interactive", "flash",
        "--serial", serial, "--board", board, "--port", "esp32",
        "--cpu", BOARDS[board]["chip"], "--version", VERSION, "--custom",
        "--method", "esptool", "--bootloader", "auto",
        "--no-erase", "--no-format", "--no-retry",
    ], check=False)
    if result.returncode:
        serial = wait_for_device(board)
        run([
            sys.executable, "-m", "esptool", "--chip", BOARDS[board]["chip"],
            "--port", serial, "--baud", "921600", "write_flash",
            "--flash_mode", "keep", "--flash_size", "detect", "--compress",
            "0x0", str(firmware),
        ])
    serial = wait_for_device(board)
    metadata = {
        "board": board,
        "profile": profile,
        "serial": serial,
        "firmware": str(firmware),
        "sha256": hashlib.sha256(firmware.read_bytes()).hexdigest(),
        "flashed_at": datetime.now(timezone.utc).isoformat(),
    }
    (ROOT / f"results/{board}/current-firmware.json").write_text(
        json.dumps(metadata, indent=2) + "\n"
    )
    return serial


def test_command(board: str, serial: str, profile: str, repeat: int,
                 eap_modes: tuple[str, ...], case: str = "positive",
                 encrypted_key_format: str = "pkcs8", skip_args: bool = True) -> list[str]:
    """Build one invocation of the existing firmware test driver."""
    command = [
        sys.executable, str(RUN_TESTS), "--serial", serial, "--board", board,
        "--firmware-profile", profile, "--eap-modes", *eap_modes, "--repeat", str(repeat),
        "--case", case, "--encrypted-key-format", encrypted_key_format, "--keep-going",
    ]
    if skip_args:
        command.append("--skip-args")
    return command


def run_profile_tests(board: str, serial: str, profile: str, repeat: int) -> bool:
    """Run every applicable positive, rejection and lifecycle case for one profile."""
    failed = False
    for test in FIRMWARE_TESTS[profile]:
        command = test_command(board, serial, profile, repeat, **test)
        if run(command, check=False).returncode:
            failed = True
    return not failed


def main() -> None:
    """Run selected boards sequentially because all physical network multi-tests are serialized."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boards", nargs="+", choices=BOARDS, default=list(BOARDS))
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        raise SystemExit("--repeat must be at least 1")
    require_mpremote()
    mpflash = require_mpflash()
    failures = []
    for board in args.boards:
        try:
            for profile in FIRMWARE_TESTS:
                serial = flash(board, profile, mpflash)
                if not run_profile_tests(board, serial, profile, args.repeat):
                    failures.append(f"{board} {profile} tests")
        except (RuntimeError, subprocess.CalledProcessError, OSError) as error:
            failures.append(f"{board}: {error}")
        finally:
            run([sys.executable, str(UPDATE_REPORT)], check=False)
    if failures:
        raise SystemExit("Suite completed with failures:\n- " + "\n- ".join(failures))


if __name__ == "__main__":
    main()