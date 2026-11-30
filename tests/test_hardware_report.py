import importlib.util
import json
import fcntl
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hardware_report", ROOT / "scripts/update_hardware_report.py")
if spec is None or spec.loader is None:
    raise RuntimeError("Cannot load hardware report generator")
reporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reporter)


class ReportTest(unittest.TestCase):
    def test_report_lists_firmware_identity_for_each_profile(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-firmware-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            board = results / "ESP32_GENERIC_C3"
            board.mkdir(parents=True)
            firmware = board / "firmware.bin"
            identities = board / "firmware-identities"
            identities.mkdir()
            (identities / "enterprise-only.json").write_text(json.dumps({
                "board": "ESP32_GENERIC_C3",
                "profile": "enterprise-only",
                "firmware": str(firmware),
                "sha256": "abc123",
            }))

            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                content = reporter.update_report().read_text()

            identities_section = content.split("## Firmware identities")[1].split(
                "## Core / shared run history"
            )[0]
            self.assertIn(
                f"| ESP32_GENERIC_C3 | Enterprise-only | {firmware} | `abc123` |",
                identities_section,
            )
            self.assertIn(
                "| ESP32_GENERIC_C3 | Default | not reported | `not reported` |",
                identities_section,
            )
            self.assertIn(
                "| ESP32_GENERIC_C3 | EAP-TLS Experimental | not reported | `not reported` |",
                identities_section,
            )

    def test_firmware_profile_results_are_not_mixed(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-profile-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            board = results / "ESP32_GENERIC_C3"
            board.mkdir(parents=True)
            (board / "hardware-meta.json").write_text(json.dumps({
                "board": "ESP32_GENERIC_C3",
                "build": "default PASS; Enterprise-only PASS; full TLS PASS",
            }))
            for profile, outcome in (("enterprise-only", "pass"), ("eap-tls", "fail")):
                run = board / f"peap-{profile}"
                run.mkdir()
                (run / "_results.json").write_text(json.dumps({
                    "args": {
                        "test_instance": ["cpython", "/dev/ttyACM0"],
                        "files": ["multi_wlan/enterprise.py"],
                        "result_dir": str(run),
                    },
                    "results": [["multi_wlan/enterprise.py", outcome, ""]],
                    "failed_tests": ["multi_wlan/enterprise.py"] if outcome == "fail" else [],
                }))
                (run / "run-meta.json").write_text(json.dumps({"firmware_profile": profile}))
            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                core = reporter.update_report().read_text().split("## Core PR results")[1].split("## EXPERIMENTAL")[0]
            self.assertIn(
                "| ESP32_GENERIC_C3 | Enterprise-only | PASS | - | - | - | PASS (1) |",
                core,
            )
            self.assertIn(
                "| ESP32_GENERIC_C3 | EAP-TLS Experimental | PASS | - | - | - | **FAIL** (1) |",
                core,
            )

    def test_driver_rejects_unexpected_mpremote_version(self):
        prepare = ModuleType("prepare")
        prepare.ROOT = ROOT
        prepare.MODES = reporter.MODES
        driver_spec = importlib.util.spec_from_file_location("firmware_tests_mpremote_version", ROOT / "scripts/run_firmware_tests.py")
        if driver_spec is None or driver_spec.loader is None:
            raise RuntimeError("Cannot load firmware test driver")
        driver = importlib.util.module_from_spec(driver_spec)
        with patch.dict(sys.modules, {"prepare": prepare, "update_hardware_report": reporter}):
            driver_spec.loader.exec_module(driver)
        detected = subprocess.CompletedProcess(
            ["/venv/bin/mpremote", "--version"],
            0,
            stdout="mpremote 1.30.0rc0.post128+g67debfc01\n",
            stderr="",
        )

        with patch.object(driver.shutil, "which", return_value="/venv/bin/mpremote"):
            with patch.object(driver.subprocess, "run", return_value=detected):
                with self.assertRaisesRegex(
                    RuntimeError,
                    r"found 'mpremote 1\.30\.0rc0\.post128\+g67debfc01'.*expected 'mpremote 1\.29\.0'",
                ):
                    driver.checked_mpremote()

    def test_driver_accepts_device_node_change_and_retains_port_history(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-driver-test-") as temporary:
            root = Path(temporary)
            report = root / "enterprise.json"
            report.write_text(json.dumps({
                "board": "ESP32_GENERIC_C3",
                "serial": "/dev/ttyACM1",
                "results": [{"mode": "peap", "status": "failed"}],
            }))
            prepare = ModuleType("prepare")
            prepare.ROOT = root
            prepare.MODES = reporter.MODES
            driver_spec = importlib.util.spec_from_file_location("firmware_tests_port_change", ROOT / "scripts/run_firmware_tests.py")
            if driver_spec is None or driver_spec.loader is None:
                raise RuntimeError("Cannot load firmware test driver")
            driver = importlib.util.module_from_spec(driver_spec)
            with patch.dict(sys.modules, {"prepare": prepare, "update_hardware_report": reporter}):
                driver_spec.loader.exec_module(driver)

            outcomes, serial_history = driver.load_previous_results(
                report, "ESP32_GENERIC_C3", "/dev/ttyACM0"
            )

            self.assertEqual(outcomes, [{"mode": "peap", "status": "failed"}])
            self.assertEqual(serial_history, ["/dev/ttyACM1", "/dev/ttyACM0"])
            payload = driver.report_payload(
                "ESP32_GENERIC_C3", "/dev/ttyACM0", serial_history, outcomes
            )
            self.assertEqual(payload["serial"], "/dev/ttyACM0")
            self.assertEqual(payload["serial_history"], ["/dev/ttyACM1", "/dev/ttyACM0"])

    def test_driver_uses_current_firmware_without_legacy_hardware_metadata(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-driver-firmware-test-") as temporary:
            results = Path(temporary)
            (results / "current-firmware.json").write_text(json.dumps({
                "board": "ESP32_GENERIC_C3",
                "profile": "enterprise-only",
                "sha256": "abc123",
            }))
            prepare = ModuleType("prepare")
            prepare.ROOT = results
            prepare.MODES = reporter.MODES
            driver_spec = importlib.util.spec_from_file_location(
                "firmware_tests_current_firmware", ROOT / "scripts/run_firmware_tests.py"
            )
            if driver_spec is None or driver_spec.loader is None:
                raise RuntimeError("Cannot load firmware test driver")
            driver = importlib.util.module_from_spec(driver_spec)
            with patch.dict(sys.modules, {"prepare": prepare, "update_hardware_report": reporter}):
                driver_spec.loader.exec_module(driver)

            metadata = driver.load_current_firmware(
                results, "ESP32_GENERIC_C3", "enterprise-only"
            )

            self.assertEqual(metadata["sha256"], "abc123")
            self.assertFalse((results / "hardware-meta.json").exists())

    def test_experimental_results_are_separate_and_kernel_log_stays_omitted(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            board = results / "ESP32_GENERIC_C6"
            board.mkdir(parents=True)
            (board / "hardware-meta.json").write_text(json.dumps({
                "board": "ESP32_GENERIC_C6", "build": "full TLS FAIL; default PASS; Enterprise-only PASS",
            }))
            for name, metadata, failure in (
                ("peap-one", {}, "Core authentication failure"),
                ("tls-one", {}, "Experimental TLS failure"),
                ("wrong-key-password-tls-one", {"case": "wrong-key-password", "mode": "tls-encrypted"}, "Experimental key failure"),
                ("args-one", {}, None),
            ):
                run = board / name
                run.mkdir()
                file = "ports/esp32/esp32_validate_eap.py" if name.startswith("args") else "multi_wlan/enterprise.py"
                (run / "_results.json").write_text(json.dumps({
                    "args": {"test_instance": ["cpython", "/dev/ttyACM0"], "files": [file], "result_dir": str(run)},
                    "results": [[file, "fail", ""]], "failed_tests": [file],
                }))
                (run / "run-meta.json").write_text(json.dumps(metadata))
                if failure:
                    run.with_suffix(".log").write_text(failure)
                else:
                    (run / "arguments.out").write_text("\n".join(f"{case} rejected" for case in reporter.CORE_ARGUMENTS))
            kernel = board / "usb-kernel-history-1.log"
            kernel.write_text("Unhelpful kernel output")
            useful = board / "device-failure.log"
            useful.write_text("Useful device failure evidence")
            (board / "failure-catalog.json").write_text(json.dumps({"failures": [
                {"phase": "kernel evidence", "command": str(kernel), "log": str(kernel)},
                {"phase": "fixture", "log": str(useful), "detail": "Device setup failed"},
            ]}))
            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                for _ in range(2):
                    content = reporter.update_report().read_text()
                    core = content.split("## Core PR results")[1].split("## EXPERIMENTAL")[0]
                    experimental = content.split("## EXPERIMENTAL EAP-TLS results")[1].split("## Firmware identities")[0]
                    self.assertIn("| Board | Firmware profile | Build | Negative cases | Lifecycle |", core)
                    self.assertNotIn("| Flash |", core)
                    self.assertNotIn("Core argument checks", core)
                    self.assertNotIn("| Regression |", core)
                    self.assertIn("| ESP32_GENERIC_C6 | Default | PASS | - |", core)
                    self.assertIn("| ESP32_GENERIC_C6 | Enterprise-only | PASS | - |", core)
                    self.assertIn("| ESP32_GENERIC_C6 | EAP-TLS Experimental | **FAIL** |", core)
                    self.assertIn("**Negative cases** verify that invalid credentials", core)
                    self.assertIn("**Lifecycle** verifies reconnect", core)
                    self.assertEqual(core.count("| ESP32_GENERIC_C6 |"), 3)
                    self.assertNotIn("full TLS FAIL", core)
                    self.assertIn("EAP-TLS Experimental **FAIL**", experimental)
                    self.assertIn("**FAIL** / INCOMPLETE (0/3 rejected)", experimental)
                    core_failures = content.split("## Core / shared failure details")[1].split("## Experimental failure details")[0]
                    experimental_failures = content.split("## Experimental failure details")[1].split("## Aborted runs")[0]
                    self.assertIn("Core authentication failure", core_failures)
                    self.assertNotIn("Experimental TLS failure", core_failures)
                    self.assertIn("Experimental TLS failure", experimental_failures)
                    self.assertIn("Experimental key failure", experimental_failures)
                    self.assertIn("do not block this PR", content)
                    self.assertNotIn(kernel.name, content)
                    self.assertNotIn("Unhelpful kernel output", content)
                    self.assertIn("Useful device failure evidence", content)
            self.assertTrue(kernel.exists())

    def test_concurrent_driver_is_rejected_before_device_access(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            (root / "local").mkdir()
            prepare = ModuleType("prepare")
            prepare.ROOT = root
            prepare.MODES = reporter.MODES
            with (root / "local/hardware-tests.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch.dict(sys.modules, {"prepare": prepare, "update_hardware_report": reporter}):
                    with patch.object(reporter, "update_report"), patch("subprocess.run") as execute:
                        with self.assertRaisesRegex(SystemExit, "global test/fixture barrier"):
                            runpy.run_path(str(ROOT / "scripts/run_firmware_tests.py"), run_name="__main__")
                        execute.assert_not_called()

    def test_trial_batch_does_not_hide_an_earlier_failure(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            for trial, outcome in ((1, "fail"), (2, "pass")):
                run = results / f"ESP32_GENERIC_C6/peap-batch-{trial}"
                run.mkdir(parents=True)
                (run / "_results.json").write_text(json.dumps({
                    "args": {"test_instance": ["cpython", "/dev/ttyACM0"], "files": ["multi_wlan/enterprise.py"], "result_dir": str(run)},
                    "results": [["multi_wlan/enterprise.py", outcome, ""]],
                    "failed_tests": ["multi_wlan/enterprise.py"] if outcome == "fail" else [],
                }))
                (run / "run-meta.json").write_text(json.dumps({"batch": "same-invocation", "requested_trials": 2}))
                if outcome == "fail":
                    run.with_suffix(".log").write_text("Actual authentication failure\n")
                with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                    content = reporter.update_report().read_text()
                self.assertIn(
                    "INCOMPLETE (1/2)" if trial == 1 else "**FAIL** (1), PASS (1)",
                    content,
                )
                expected = "**FAIL** (1)" if trial == 1 else "PASS (1)"
                self.assertIn(
                    f"| ESP32_GENERIC_C6 | EAP-TLS Experimental | peap | {expected} |",
                    content,
                )

    def test_runner_timeout_retains_partial_output_and_updates_report(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            run = results / "ESP32_GENERIC_C6/args-timeout"
            run.parent.mkdir()
            prepare = ModuleType("prepare")
            prepare.ROOT = root
            prepare.MODES = reporter.MODES
            driver_spec = importlib.util.spec_from_file_location("firmware_tests", ROOT / "scripts/run_firmware_tests.py")
            if driver_spec is None or driver_spec.loader is None:
                raise RuntimeError("Cannot load firmware test driver")
            driver = importlib.util.module_from_spec(driver_spec)
            with patch.dict(sys.modules, {"prepare": prepare, "update_hardware_report": reporter}):
                driver_spec.loader.exec_module(driver)
            command = ["python", "run-tests.py", "-t", "/dev/ttyACM0", "-r", str(run)]
            failure = subprocess.TimeoutExpired(command, 1, output=b"partial test output\n", stderr=b"failure detail\n")
            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                with patch.object(driver.subprocess, "run", side_effect=failure):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        driver.execute(command, timeout=1)
            content = (results / "hardware-status.md").read_text()
            self.assertIn("## Aborted runs and operation failures without runner reports", content)
            self.assertIn("partial test output\nfailure detail", content)
            self.assertIn("Command timed out after 1 seconds", content)
            self.assertEqual(json.loads((run / "failure-catalog.json").read_text())["failures"][0]["exit_status"], "timeout")

    def test_full_failure_output_survives_every_regeneration(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            run = results / "ESP32_GENERIC_C6/peap-test"
            run.mkdir(parents=True)
            report = {
                "args": {"test_instance": ["cpython", "/dev/ttyACM0"], "files": ["multi_wlan/enterprise.py"], "result_dir": str(run)},
                "results": [["multi_wlan/enterprise.py", "fail", ""]],
                "failed_tests": ["multi_wlan/enterprise.py"],
            }
            (run / "_results.json").write_text(json.dumps(report))
            failure = "Traceback (most recent call last):\nRuntimeError: actual EAP failure\n"
            run.with_suffix(".log").write_text(failure)
            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                for iteration in range(2):
                    if iteration:
                        (run / "run-meta.json").write_text(json.dumps({"invalid_reason": "Overlapping device work"}))
                    content = reporter.update_report().read_text()
                    self.assertIn("INVALID (scheduling)" if iteration else "**FAIL** (1)", content)
                    self.assertIn(failure, content)
                    self.assertIn("python run-multitests.py", content)

    def test_aborted_runner_without_results_is_reported_with_complete_log(self):
        with tempfile.TemporaryDirectory(prefix="wpa2-report-test-") as temporary:
            root = Path(temporary)
            results = root / "results"
            directory = results / "ESP32_GENERIC_C5/patched"
            directory.mkdir(parents=True)
            log = directory / "failed-start.log"
            log.write_text("OSError: [Errno 5] Input/output error\n")
            (directory / "failure-catalog.json").write_text(json.dumps({"failures": [{
                "phase": "single-board", "exit_status": 1, "command": "python run-tests.py --jobs 1 -t /dev/ttyUSB2",
                "log": str(log), "failure": "Aborted before a runner report was produced",
            }]}))
            with patch.object(reporter, "ROOT", root), patch.object(reporter, "RESULTS", results):
                content = reporter.update_report().read_text()
            self.assertIn("## Aborted runs and operation failures without runner reports", content)
            self.assertIn(log.read_text(), content)
            self.assertIn("Aborted before a runner report was produced", content)


if __name__ == "__main__":
    unittest.main()
