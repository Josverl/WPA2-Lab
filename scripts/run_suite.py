#!/usr/bin/env python3
"""Flash Default, Enterprise-only and EAP-TLS Experimental firmware."""

import argparse
import fcntl
import hashlib
import json
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_TESTS = ROOT / "scripts/run_firmware_tests.py"
UPDATE_REPORT = ROOT / "scripts/update_hardware_report.py"
CORE_EAP_MODES = ("pwd", "peap", "ttls-eap", "ttls-mschapv2", "ttls-mschap", "ttls-pap", "ttls-chap")

FIRMWARE_TESTS = {
    # "default": [],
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
    "ESP32_GENERIC": "esp32",
    "ESP32_GENERIC_C2": "esp32c2",
    "ESP32_GENERIC_S3": "esp32s3",
    "ESP32_GENERIC_C3": "esp32c3",
    "ESP32_GENERIC_C5": "esp32c5",
    "ESP32_GENERIC_C6": "esp32c6",
    "ESP32_GENERIC_S2": "esp32s2",
}


@contextmanager
def exclusive_lock(filename: str, busy_message: str):
    """Own one non-blocking process lock for a hardware operation."""
    lock_path = ROOT / "local" / filename
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(busy_message) from error
        yield


def run(command: list[str], check: bool = True) -> subprocess.CompletedProcess:
    """Run one visible command and optionally require success."""
    print(f"\n$ {shlex.join(command)}", flush=True)
    return subprocess.run(command, cwd=ROOT, check=check)


def require_mpflash() -> str:
    """Find the supported mpflash CLI before any board is opened."""
    try:
        library_version = version("mpflash")
    except PackageNotFoundError as error:
        raise RuntimeError("Install mpflash 1.29.3 in the suite's Python environment") from error
    if library_version != "1.29.3":
        raise RuntimeError(
            f"Unsupported mpflash library {library_version!r}; expected '1.29.3'"
        )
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


def parse_devices(values: list[str]) -> dict[str, str]:
    """Parse explicit BOARD=DEVICE selections."""
    devices = {}
    for value in values:
        board, separator, device = value.partition("=")
        if not separator or board not in BOARDS or not device:
            raise ValueError(f"Invalid device selection {value!r}; expected BOARD=DEVICE")
        if board in devices:
            raise ValueError(f"Duplicate device selection for {board}")
        devices[board] = device
    return devices


def detect_devices(mpflash: str) -> dict[str, str]:
    """Actively identify connected supported boards through mpflash."""
    result = subprocess.run(
        [
            mpflash, "--no-interactive", "list", "--json",
            "--no-progress", "--no-reset",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"Automatic board detection failed (exit {result.returncode}): "
            f"{(result.stdout + result.stderr).strip()}"
        )
    if not result.stdout.strip():
        detail = result.stderr.strip() or "no diagnostic output"
        raise RuntimeError(
            "Automatic board detection returned no JSON on stdout: "
            f"{detail}"
        )
    try:
        detected = json.loads(result.stdout, strict=False)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Automatic board detection returned invalid JSON: {error}") from error
    devices = {}
    for item in detected:
        board = item.get("board")
        if board not in BOARDS:
            continue
        serialport = item.get("serialport")
        if not serialport:
            raise RuntimeError(f"Detected {board} without a serial port")
        if board in devices:
            raise RuntimeError(f"Multiple connected devices identify as {board}")
        devices[board] = serialport
    if not devices:
        found = sorted({item.get("board_id", "unknown") for item in detected})
        raise RuntimeError(f"No supported boards detected; mpflash found: {found}")
    return devices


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


def wait_for_device(
    board: str,
    device: str,
    mpflash: str,
    automatic: bool,
    timeout: int = 20,
) -> str:
    """Wait for an explicit path or re-detect an automatically selected board."""
    deadline = time.monotonic() + timeout
    while True:
        if not automatic and Path(device).exists():
            return device
        if automatic:
            try:
                detected = detect_devices(mpflash)
            except RuntimeError:
                detected = {}
            if board in detected:
                return detected[board]
        if time.monotonic() >= deadline:
            break
        time.sleep(1)
    if timeout == 0:
        raise RuntimeError(f"{board} is no longer available on {device}")
    raise RuntimeError(f"{board} did not reconnect after flashing")


def flash(
    board: str,
    device: str,
    profile: str,
    mpflash: str,
    automatic: bool = False,
) -> str:
    """Flash one exact local image through mpflash's board-scoped backend."""
    from mpflash.common import FlashMethod
    from mpflash.errors import MPFlashError
    from mpflash.flash import flash_mcu
    from mpflash.logger import set_loglevel as mp_set_loglevel
    from mpflash.mpremoteboard import MPRemoteBoard

    mp_set_loglevel("INFO")

    with exclusive_lock(
        "hardware-tests.lock",
        "Hardware is busy with another flash or test; wait for it to finish",
    ):
        firmware = firmware_path(board, profile)
        serial = wait_for_device(board, device, mpflash, automatic, timeout=0)
        target = MPRemoteBoard(serial, update=False)
        target.board_id = board
        target.port = "esp32"
        target.cpu = BOARDS[board]
        try:
            flashed = flash_mcu(
                target,
                fw_file=firmware.resolve(),
                method=FlashMethod.ESPTOOL,
                erase=False,
                flash_mode="keep",
                flash_size="detect",
            )
        except MPFlashError as error:
            raise RuntimeError(f"mpflash failed for {board} on {serial}: {error}") from error
        if flashed is None:
            raise RuntimeError(f"mpflash did not flash {board} on {serial}")
        serial = wait_for_device(board, flashed.serialport, mpflash, automatic)
    metadata = {
        "board": board,
        "profile": profile,
        "serial": serial,
        "firmware": str(firmware),
        "sha256": hashlib.sha256(firmware.read_bytes()).hexdigest(),
        "flashed_at": datetime.now(timezone.utc).isoformat(),
    }
    identity_directory = ROOT / f"results/{board}/firmware-identities"
    identity_directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(metadata, indent=2) + "\n"
    (identity_directory / f"{profile}.json").write_text(payload)
    (ROOT / f"results/{board}/current-firmware.json").write_text(
        payload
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
    parser.add_argument(
        "--device",
        action="append",
        default=[],
        metavar="BOARD=DEVICE",
        help="Explicit board and serial device; omit to detect connected boards",
    )
    parser.add_argument(
        "--profile",
        action="append",
        choices=FIRMWARE_TESTS,
        help="Firmware profile to flash and test; repeat or omit for all profiles",
    )
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        raise SystemExit("--repeat must be at least 1")
    require_mpremote()
    mpflash = require_mpflash()
    automatic = not args.device
    if args.device:
        try:
            devices = parse_devices(args.device)
        except ValueError as error:
            parser.error(str(error))
    else:
        with exclusive_lock(
            "hardware-tests.lock",
            "Hardware is busy with another flash or test; wait for it to finish",
        ):
            devices = detect_devices(mpflash)
    profiles = args.profile or list(FIRMWARE_TESTS)
    failures = []
    for board, device in devices.items():
        try:
            for profile in profiles:
                serial = flash(board, device, profile, mpflash, automatic)
                if not run_profile_tests(board, serial, profile, args.repeat):
                    failures.append(f"{board} {profile} tests")
        except (RuntimeError, subprocess.CalledProcessError, OSError) as error:
            failures.append(f"{board}: {error}")
        finally:
            run([sys.executable, str(UPDATE_REPORT)], check=False)
    if failures:
        raise SystemExit("Suite completed with failures:\n- " + "\n- ".join(failures))


if __name__ == "__main__":
    try:
        with exclusive_lock(
            "run-suite.lock",
            "Another firmware suite is already running; wait for it to finish",
        ):
            main()
    except RuntimeError as error:
        raise SystemExit(f"Suite failed: {error}") from error