#!/usr/bin/env python3
"""Provision one selected board, run existing MicroPython tests and preserve evidence.

The driver changes private board fixtures and Wi-Fi state, but does not flash firmware.
"""

import argparse
import fcntl
import json
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from prepare import MODES, ROOT
from update_hardware_report import update_report

MICROPYTHON = ROOT.parent / "micropython"
EXPECTED_MPREMOTE_VERSION = "1.29.0"


def checked_mpremote() -> str:
    """Return the PATH-selected mpremote after validating its exact version."""
    executable = shutil.which("mpremote")
    if executable is None:
        raise RuntimeError(
            f"mpremote {EXPECTED_MPREMOTE_VERSION} is required but was not found on PATH"
        )
    version = subprocess.run(
        [executable, "--version"], capture_output=True, text=True, timeout=10
    )
    output = (version.stdout + version.stderr).strip()
    if version.returncode != 0:
        raise RuntimeError(
            f"Cannot determine mpremote version from {executable}: {output or 'no output'}"
        )
    expected_output = f"mpremote {EXPECTED_MPREMOTE_VERSION}"
    if output != expected_output:
        raise RuntimeError(
            f"Unsupported mpremote at {executable}: found {output!r}, expected {expected_output!r}.\n"
            f"This test is written for {EXPECTED_MPREMOTE_VERSION}"
        )
    return executable


def load_previous_results(report: Path, board: str, serial: str) -> tuple[list[dict], list[str]]:
    """Load retained outcomes while allowing a board's device node to change."""
    if not report.exists():
        return [], [serial]
    previous = json.loads(report.read_text())
    if previous.get("board") != board or not isinstance(previous.get("results"), list):
        raise RuntimeError("Existing test report has incompatible board identity or format")
    serial_history = previous.get("serial_history", [previous.get("serial")])
    if not isinstance(serial_history, list) or not all(isinstance(item, str) for item in serial_history):
        raise RuntimeError("Existing test report has incompatible serial history")
    serial_history = [item for item in serial_history if item]
    if serial not in serial_history:
        serial_history.append(serial)
    return previous["results"], serial_history


def report_payload(board: str, serial: str, serial_history: list[str], outcomes: list[dict]) -> dict:
    """Create the cumulative report while retaining transient device-node history."""
    return {"board": board, "serial": serial, "serial_history": serial_history, "results": outcomes}


def execute(command: list[str], timeout: int = 120, cwd: Path | None = None, log: Path | None = None,
            board: str | None = None) -> str:
    """Capture command output, retain failed/aborted evidence and refresh the report."""
    runner = any(Path(argument).name in ("run-tests.py", "run-multitests.py") for argument in command)
    result_directory = Path(command[command.index("-r") + 1]) if runner else None
    if runner and log is None:
        log = result_directory.with_suffix(".log")
    try:
        for attempt in range(3):
            result = subprocess.run(
                command,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            output = result.stdout + result.stderr
            if (
                result.returncode == 0
                or "failed to access" not in output
                or attempt == 2
            ):
                break
            time.sleep(1)
    except subprocess.TimeoutExpired as error:
        if result_directory is None and board is not None:
            result_directory = ROOT / "results" / board / f"fixture-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
            result_directory.mkdir()
            log = result_directory / "operation.log"
        if log is not None:
            # TimeoutExpired can carry bytes even when subprocess text mode was requested.
            stdout = error.stdout.decode(errors="replace") if isinstance(error.stdout, bytes) else error.stdout or ""
            stderr = error.stderr.decode(errors="replace") if isinstance(error.stderr, bytes) else error.stderr or ""
            log.write_text(stdout + stderr + f"\nCommand timed out after {timeout} seconds.\n")
        if result_directory is not None:
            result_directory.mkdir(parents=True, exist_ok=True)
            (result_directory / "failure-catalog.json").write_text(json.dumps({"failures": [{
                "phase": "multi-test" if "run-multitests.py" in [Path(item).name for item in command] else "single-board" if runner else "fixture",
                "command": shlex.join(command), "cwd": str(cwd), "exit_status": "timeout",
                "log": str(log), "detail": f"Runner exceeded the {timeout}-second process deadline.",
            }]}))
            update_report()
        raise
    if log is not None:
        log.write_text(result.stdout + result.stderr)
    if result_directory is not None:
        if result.returncode and not (result_directory / "_results.json").is_file():
            result_directory.mkdir(parents=True, exist_ok=True)
            (result_directory / "failure-catalog.json").write_text(json.dumps({"failures": [{
                "phase": "multi-test" if "run-multitests.py" in [Path(item).name for item in command] else "single-board",
                "command": shlex.join(command), "cwd": str(cwd), "exit_status": result.returncode,
                "log": str(log), "detail": "Runner aborted before producing _results.json.",
            }]}))
        update_report()
    if result.returncode:
        if board is not None and result_directory is None:
            operation = ROOT / "results" / board / f"fixture-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
            operation.mkdir()
            operation_log = operation / "operation.log"
            operation_log.write_text(result.stdout + result.stderr)
            (operation / "failure-catalog.json").write_text(json.dumps({"failures": [{
                "phase": "fixture", "command": shlex.join(command), "exit_status": result.returncode,
                "log": str(operation_log), "detail": "Device preparation failed before a test could be started.",
            }]}))
            update_report()
        print(result.stdout)
        print(result.stderr)
        raise RuntimeError(f"{command[0]} failed (exit {result.returncode})")
    return result.stdout


def load_current_firmware(results: Path, board: str, profile: str) -> dict:
    """Load and validate the firmware record written by the suite after flashing."""
    path = results / "current-firmware.json"
    if not path.is_file():
        raise RuntimeError(f"Current firmware metadata is missing: {path}")
    metadata = json.loads(path.read_text())
    if metadata.get("board") != board or metadata.get("profile") != profile:
        raise RuntimeError(
            f"Current firmware metadata does not match {board} {profile}: {path}"
        )
    if not metadata.get("sha256"):
        raise RuntimeError(f"Current firmware metadata has no SHA-256: {path}")
    return metadata


def main() -> None:
    """Run selected EAP cases/trials on an explicit board using private lab fixtures."""
    parser = argparse.ArgumentParser(description="Run existing MicroPython Enterprise tests on one explicitly selected device.")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--board", required=True)
    parser.add_argument("--firmware-profile", choices=("enterprise-only", "eap-tls"), default="eap-tls")
    parser.add_argument("--eap-modes", nargs="+", choices=MODES, default=["peap"])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--skip-args", action="store_true")
    parser.add_argument("--encrypted-key-format", choices=("pkcs8", "traditional"), default="pkcs8")
    parser.add_argument("--case", choices=("positive", "wrong-password", "wrong-ca", "wrong-key-password",
                                         "expired-time", "reconnect", "credential-change"), default="positive")
    parser.add_argument("--keep-going", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.board) or args.repeat < 1:
        raise SystemExit("Invalid board label or repeat count")
    if args.case in ("wrong-password", "credential-change") and any(
        eap_mode.startswith("tls") for eap_mode in args.eap_modes
    ):
        raise SystemExit("Password cases require a password-based EAP mode")
    if args.case == "wrong-key-password" and args.eap_modes != ["tls-encrypted"]:
        raise SystemExit("Key-password rejection requires tls-encrypted")
    if args.case in ("wrong-ca", "expired-time") and "pwd" in args.eap_modes:
        raise SystemExit("Certificate cases do not apply to PWD")
    credentials = json.loads((ROOT / "local/credentials.json").read_text())
    lab = json.loads((ROOT / "topology.json").read_text())["lab"]
    directory = ROOT / "local/device-fixtures" / args.board
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    results = ROOT / "results" / args.board
    results.mkdir(parents=True, exist_ok=True)
    report = results / "enterprise.json"
    outcomes, serial_history = load_previous_results(report, args.board, args.serial)
    remote = [checked_mpremote(), "connect", args.serial]
    def remote_execute(command: list[str]) -> str:
        """Run scoped device preparation and audit failures before the test starts."""
        return execute(command, board=args.board)

    expected_tls = args.firmware_profile == "eap-tls"
    features = remote_execute(remote + [
        "exec",
        "import network; "
        "assert hasattr(network.WLAN, 'EAP_PWD'), 'Enterprise firmware required'; "
        f"assert hasattr(network.WLAN, 'EAP_TLS') is {expected_tls}, "
        f"'Expected {args.firmware_profile} firmware'",
    ])
    if features.strip():
        print(features)
    remote_execute(remote + ["exec", "import os\ntry:\n os.mkdir('/wpa-enterprise-test')\nexcept OSError as error:\n if error.args[0] != 17: raise"])
    certdir = ROOT / "local/raddb/certs"
    for source, destination in (
        ("ca.pem", "ca.pem"), ("client.pem", "client.pem"),
        ("untrusted.pem", "wrong-ca.pem"),
        ("client.key", "client.key"),
        ("client-encrypted-traditional.key" if args.encrypted_key_format == "traditional" else "client-encrypted.key", "client-encrypted.key"),
    ):
        remote_execute(remote + ["fs", "cp", str(certdir / source), f":/wpa-enterprise-test/{destination}"])
    tests = MICROPYTHON / "tests"
    if not args.skip_args:
        args_run = results / f"args-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        args_run.mkdir()
        (args_run / "run-meta.json").write_text(json.dumps({
            "firmware_profile": args.firmware_profile,
        }, indent=2) + "\n")
        output = execute([
            sys.executable, str(tests / "run-tests.py"), "-t", args.serial, "-r", str(args_run),
            "ports/esp32/esp32_validate_eap.py",
        ], cwd=tests)
        print(output)
        if re.search(r"\bskip\b", output):
            raise RuntimeError("Required Enterprise argument tests were skipped")
    version = remote_execute(remote + ["exec", "import os; print(os.uname().version)"]).strip()
    batch = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    # Unique trial directories preserve failures; the batch ID groups reliability results.
    failed = False
    firmware_metadata = load_current_firmware(results, args.board, args.firmware_profile)
    for eap_mode in args.eap_modes:
        for trial in range(1, args.repeat + 1):
            now = datetime.now(timezone.utc)
            configuration = {
                "ssid": lab["ssid"], "mode": eap_mode,
                "username": credentials["username"], "password": credentials["password"],
                "ca_cert": "/wpa-enterprise-test/ca.pem", "client_cert": "/wpa-enterprise-test/client.pem",
                "private_key": "/wpa-enterprise-test/client-encrypted.key" if eap_mode == "tls-encrypted" else "/wpa-enterprise-test/client.key",
                "key_password": credentials["key_password"],
                "case": args.case, "wrong_ca": "/wpa-enterprise-test/wrong-ca.pem",
                "rtc": [now.year, now.month, now.day, now.weekday(), now.hour, now.minute, now.second, 0],
            }
            config = directory / "config.json"
            config.write_text(json.dumps(configuration))
            config.chmod(0o600)
            remote_execute(remote + ["fs", "cp", str(config), ":/wpa-enterprise-test/config.json"])
            label = "tls-encrypted-traditional" if eap_mode == "tls-encrypted" and args.encrypted_key_format == "traditional" else eap_mode
            if args.case != "positive":
                label = f"{args.case}-{label}"
            run_name = f"{label}-{now.strftime('%Y%m%dT%H%M%S%fZ')}-{trial}"
            log = results / f"{run_name}.log"
            record = {"mode": eap_mode, "trial": trial, "firmware": version, "timestamp": now.isoformat(), "log": str(log),
                      "firmware_profile": args.firmware_profile,
                      "encrypted_key_format": args.encrypted_key_format if eap_mode == "tls-encrypted" else None}
            run_directory = results / run_name
            run_directory.mkdir()
            (run_directory / "run-meta.json").write_text(json.dumps({
                **record, "case": args.case, "batch": batch, "requested_trials": args.repeat,
                "firmware_sha256": firmware_metadata["sha256"],
            }, indent=2) + "\n")
            try:
                output = execute([
                    sys.executable, str(tests / "run-multitests.py"),
                    "-t", f"cpython,MICROPY_WPA_HOST={lab['host']},MICROPY_WPA_CASE={args.case}", "-t", args.serial,
                    "-r", str(results / run_name), "multi_wlan/enterprise.py",
                ], cwd=tests, log=log)
                if re.search(r"\bskip\b", output):
                    raise RuntimeError(f"Required {eap_mode} connection test was skipped")
            except (RuntimeError, subprocess.TimeoutExpired) as error:
                outcomes.append({**record, "status": "failed", "error": str(error)})
                report.write_text(json.dumps(
                    report_payload(args.board, args.serial, serial_history, outcomes), indent=2
                ) + "\n")
                failed = True
                if not args.keep_going:
                    raise
                print(
                    f"{args.board} {eap_mode} trial {trial}/{args.repeat}: "
                    f"failed: {error}",
                    flush=True,
                )
                continue
            print(
                f"{args.board} {eap_mode} trial {trial}/{args.repeat}: passed",
                flush=True,
            )
            outcomes.append({**record, "status": "passed"})
            report.write_text(json.dumps(
                report_payload(args.board, args.serial, serial_history, outcomes), indent=2
            ) + "\n")
    if failed:
        raise RuntimeError("One or more required firmware trials failed; all invocation evidence was preserved")


if __name__ == "__main__":
    try:
        # Own the global fixture/multi-test barrier before opening any serial device.
        with (ROOT / "local/hardware-tests.lock").open("a") as hardware_lock:
            try:
                fcntl.flock(hardware_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("Another hardware driver owns the global test/fixture barrier; wait for it to finish") from error
            main()
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        raise SystemExit(f"Firmware tests failed: {error}")
    finally:
        update_report()
