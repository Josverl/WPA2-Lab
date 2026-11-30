import hashlib
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run_suite", ROOT / "scripts/run_suite.py")
if spec is None or spec.loader is None:
    raise RuntimeError("Cannot load suite driver")
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)


class SuiteTest(unittest.TestCase):
    def test_exclusive_lock_rejects_a_concurrent_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(suite, "ROOT", Path(directory)),
                suite.exclusive_lock("suite.lock", "already running"),
            ):
                with self.assertRaisesRegex(RuntimeError, "already running"):
                    with suite.exclusive_lock("suite.lock", "already running"):
                        self.fail("A second owner acquired the same lock")

    @patch.object(suite, "version", return_value="1.29.3")
    @patch.object(suite.shutil, "which", return_value="/tools/mpflash")
    @patch.object(suite.subprocess, "run")
    def test_mpflash_1_29_3_is_supported(self, execute, _which, _version):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "--version"], 0, stdout="mpflash, version 1.29.3\n", stderr=""
        )

        self.assertEqual(suite.require_mpflash(), "/tools/mpflash")

    @patch.object(suite, "version", return_value="1.29.3")
    @patch.object(suite.shutil, "which", return_value="/tools/mpflash")
    @patch.object(suite.subprocess, "run")
    def test_mpflash_version_with_known_c3_defect_is_rejected(self, execute, _which, _version):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "--version"], 0, stdout="mpflash, version 1.29.1\n", stderr=""
        )

        with self.assertRaisesRegex(RuntimeError, r"1\.29\.3"):
            suite.require_mpflash()

    @patch.object(suite, "version", return_value="1.29.1")
    def test_incompatible_mpflash_library_is_rejected(self, _version):
        with self.assertRaisesRegex(RuntimeError, "Unsupported mpflash library"):
            suite.require_mpflash()

    def test_flash_uses_mpflash_with_exact_image_board_and_device(self):
        from mpflash.common import FlashMethod
        from mpflash.mpremoteboard import MPRemoteBoard

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            firmware = root / "firmware.bin"
            firmware.write_bytes(b"firmware")
            with (
                patch.object(suite, "ROOT", root),
                patch.object(suite, "firmware_path", return_value=firmware),
                patch.object(
                    suite, "wait_for_device", return_value="/dev/ttyACM0"
                ) as wait,
                patch("mpflash.mpremoteboard.MPRemoteBoard", spec=MPRemoteBoard) as remote,
                patch("mpflash.flash.flash_mcu", return_value=remote.return_value) as execute,
                patch.object(suite, "run") as command,
            ):
                remote.return_value.serialport = "/dev/ttyACM1"
                for board, cpu in suite.BOARDS.items():
                    with self.subTest(board=board):
                        suite.flash(
                            board, "/dev/ttyACM0", "enterprise-only", "/tools/mpflash"
                        )
                        remote.assert_called_with("/dev/ttyACM0", update=False)
                        self.assertEqual(remote.return_value.board_id, board)
                        self.assertEqual(remote.return_value.cpu, cpu)
                        self.assertEqual(remote.return_value.port, "esp32")
                        execute.assert_called_with(
                            remote.return_value,
                            fw_file=firmware.resolve(),
                            method=FlashMethod.ESPTOOL,
                            erase=False,
                            flash_mode="keep",
                            flash_size="detect",
                        )
                        wait.assert_called_with(
                            board, "/dev/ttyACM1", "/tools/mpflash", False
                        )
                command.assert_not_called()
            identity = json.loads(
                (root / "results/ESP32_GENERIC_C3/firmware-identities/enterprise-only.json").read_text()
            )
            self.assertEqual(identity["profile"], "enterprise-only")
            self.assertEqual(identity["sha256"], hashlib.sha256(b"firmware").hexdigest())

    def test_failed_mpflash_does_not_record_success_or_wait_for_reconnection(self):
        from mpflash.errors import MPFlashError

        for failure in (None, MPFlashError("programming failed")):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with (
                    patch.object(suite, "ROOT", root),
                    patch.object(suite, "firmware_path", return_value=root / "firmware.bin"),
                    patch.object(suite, "wait_for_device", return_value="/dev/ttyUSB0") as wait,
                    patch("mpflash.mpremoteboard.MPRemoteBoard"),
                    patch(
                        "mpflash.flash.flash_mcu",
                        return_value=None,
                        side_effect=failure,
                    ),
                ):
                    with self.assertRaisesRegex(RuntimeError, "mpflash"):
                        suite.flash(
                            "ESP32_GENERIC", "/dev/ttyUSB0",
                            "enterprise-only", "/tools/mpflash",
                        )
                    self.assertEqual(wait.call_count, 1)
                    self.assertFalse((root / "results").exists())

    def test_mpflash_backend_uses_chip_specific_offsets_without_erasing(self):
        from mpflash.flash.builtins import esp
        from mpflash.mpremoteboard import MPRemoteBoard

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            firmware = root / "firmware.bin"
            firmware.write_bytes(b"firmware")
            with (
                patch.object(suite, "ROOT", root),
                patch.object(suite, "firmware_path", return_value=firmware),
                patch.object(suite, "wait_for_device", return_value="/dev/ttyUSB0"),
                patch("serial.tools.list_ports.grep", return_value=[]),
                patch.object(MPRemoteBoard, "wait_for_restart"),
                patch.object(esp.time, "sleep"),
                patch.object(esp, "_attempt_flash") as program,
            ):
                for board, chip, offset in (
                    ("ESP32_GENERIC", "esp32", "0x1000"),
                    ("ESP32_GENERIC_C3", "esp32c3", "0x0"),
                    ("ESP32_GENERIC_S3", "esp32s3", "0x0"),
                    ("ESP32_GENERIC_C6", "esp32c6", "0x0"),
                ):
                    with self.subTest(board=board):
                        suite.flash(
                            board, "/dev/ttyUSB0", "enterprise-only", "/tools/mpflash"
                        )
                        self.assertEqual(program.call_args.args[1:3], (chip, offset))
                        self.assertEqual(program.call_args.args[4], firmware)
                        self.assertFalse(program.call_args.kwargs["erase"])

    def test_explicit_device_connections_are_parsed(self):
        self.assertEqual(
            suite.parse_devices([
                "ESP32_GENERIC_C3=/dev/ttyACM0",
                "ESP32_GENERIC_S3=/dev/ttyUSB1",
            ]),
            {
                "ESP32_GENERIC_C3": "/dev/ttyACM0",
                "ESP32_GENERIC_S3": "/dev/ttyUSB1",
            },
        )
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            suite.parse_devices([
                "ESP32_GENERIC_C3=/dev/ttyACM0",
                "ESP32_GENERIC_C3=/dev/ttyACM1",
            ])

    @patch.object(suite.subprocess, "run")
    def test_connected_supported_boards_are_detected_when_devices_are_omitted(self, execute):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "list"],
            0,
            stdout=json.dumps([
                {
                    "board": "ESP32_GENERIC_C3",
                    "board_id": "ESP32_GENERIC_C3",
                    "serialport": "/dev/ttyACM0",
                },
                {
                    "board": "OTHER_BOARD",
                    "board_id": "OTHER_BOARD",
                    "serialport": "/dev/ttyACM1",
                },
            ]),
            stderr="",
        )

        self.assertEqual(
            suite.detect_devices("/tools/mpflash"),
            {"ESP32_GENERIC_C3": "/dev/ttyACM0"},
        )
        self.assertEqual(
            execute.call_args.args[0],
            [
                "/tools/mpflash", "--no-interactive", "list", "--json",
                "--no-progress", "--no-reset",
            ],
        )

    @patch.object(suite.subprocess, "run")
    def test_detection_accepts_mpflash_unescaped_metadata_newline(self, execute):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "list"],
            0,
            stdout=(
                '[{"board":"ESP32_GENERIC_C6","serialport":"/dev/ttyACM0",'
                '"toml":{"description":"line one\nline two"}}]'
            ),
            stderr="",
        )

        self.assertEqual(
            suite.detect_devices("/tools/mpflash"),
            {"ESP32_GENERIC_C6": "/dev/ttyACM0"},
        )

    @patch.object(suite.subprocess, "run")
    def test_detection_reports_empty_mpflash_output(self, execute):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "list"],
            0,
            stdout="",
            stderr="Error: Failed to parse mcu_info for /dev/ttyACM0\n",
        )

        with self.assertRaisesRegex(
            RuntimeError,
            "returned no JSON on stdout.*Failed to parse mcu_info",
        ):
            suite.detect_devices("/tools/mpflash")

    def test_automatically_selected_board_is_redetected_after_reenumeration(self):
        with patch.object(
            suite,
            "detect_devices",
            return_value={"ESP32_GENERIC_C3": "/dev/ttyACM1"},
        ):
            self.assertEqual(
                suite.wait_for_device(
                    "ESP32_GENERIC_C3",
                    "/dev/ttyACM0",
                    "/tools/mpflash",
                    automatic=True,
                    timeout=0,
                ),
                "/dev/ttyACM1",
            )

    def test_enterprise_profile_runs_all_core_cases_after_a_failure(self):
        failure = subprocess.CompletedProcess(["test"], 1)
        success = subprocess.CompletedProcess(["test"], 0)
        with patch.object(
            suite,
            "run",
            side_effect=[failure, success, success, success, success],
        ) as execute:
            self.assertFalse(suite.run_profile_tests(
                "ESP32_GENERIC_C3", "/dev/ttyACM0", "enterprise-only", 1
            ))

        commands = [call.args[0] for call in execute.call_args_list]
        self.assertEqual(len(commands), 5)
        self.assertNotIn("--skip-args", commands[0])
        self.assertTrue(
            all(eap_mode in commands[0] for eap_mode in suite.CORE_EAP_MODES)
        )
        self.assertEqual(
            {command[command.index("--case") + 1] for command in commands[1:]},
            {"wrong-password", "wrong-ca", "reconnect", "credential-change"},
        )

    def test_available_firmware_profiles_are_explicit(self):
        self.assertEqual(
            list(suite.FIRMWARE_TESTS),
            ["enterprise-only", "eap-tls"],
        )


if __name__ == "__main__":
    unittest.main()
