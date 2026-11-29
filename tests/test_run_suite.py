import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("run_suite", ROOT / "scripts/run_suite.py")
if spec is None or spec.loader is None:
    raise RuntimeError("Cannot load suite driver")
suite = importlib.util.module_from_spec(spec)
spec.loader.exec_module(suite)


class SuiteTest(unittest.TestCase):
    @patch.object(suite.shutil, "which", return_value="/tools/mpflash")
    @patch.object(suite.subprocess, "run")
    def test_mpflash_1_29_3_is_supported(self, execute, _which):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "--version"], 0, stdout="mpflash, version 1.29.3\n", stderr=""
        )

        self.assertEqual(suite.require_mpflash(), "/tools/mpflash")

    @patch.object(suite.shutil, "which", return_value="/tools/mpflash")
    @patch.object(suite.subprocess, "run")
    def test_mpflash_version_with_known_c3_defect_is_rejected(self, execute, _which):
        execute.return_value = subprocess.CompletedProcess(
            ["mpflash", "--version"], 0, stdout="mpflash, version 1.29.1\n", stderr=""
        )

        with self.assertRaisesRegex(RuntimeError, r"1\.29\.3"):
            suite.require_mpflash()

    def test_flash_uses_mpflash_1_29_3_add_options(self):
        success = subprocess.CompletedProcess(["mpflash"], 0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            firmware = root / "firmware.bin"
            firmware.write_bytes(b"firmware")
            with (
                patch.object(suite, "ROOT", root),
                patch.object(suite, "firmware_path", return_value=firmware),
                patch.object(suite, "resolve_device", return_value="/dev/ttyACM0"),
                patch.object(suite, "wait_for_device", return_value="/dev/ttyACM0"),
                patch.object(suite, "run", return_value=success) as execute,
            ):
                suite.flash("ESP32_GENERIC_C3", "enterprise-only", "/tools/mpflash")

        add_command = execute.call_args_list[0].args[0]
        self.assertEqual(
            add_command,
            [
                "/tools/mpflash", "--dir",
                str(root / "results/ESP32_GENERIC_C3/suite-firmware/enterprise-only"),
                "add", "--force", "--path", str(firmware),
                "--description", "WPA2 enterprise-only",
            ],
        )

    def test_enterprise_profile_runs_all_core_cases_after_a_failure(self):
        failure = subprocess.CompletedProcess(["test"], 1)
        success = subprocess.CompletedProcess(["test"], 0)
        with patch.object(suite, "run", side_effect=[failure, success, success, success, success]) as execute:
            self.assertFalse(suite.run_profile_tests("ESP32_GENERIC_C3", "/dev/ttyACM0", "enterprise-only", 1))

        commands = [call.args[0] for call in execute.call_args_list]
        self.assertEqual(len(commands), 5)
        self.assertNotIn("--skip-args", commands[0])
        self.assertTrue(all(eap_mode in commands[0] for eap_mode in suite.CORE_EAP_MODES))
        self.assertEqual(
            {command[command.index("--case") + 1] for command in commands[1:]},
            {"wrong-password", "wrong-ca", "reconnect", "credential-change"},
        )

    def test_default_profile_runs_no_eap_mode_tests(self):
        self.assertEqual(
            list(suite.FIRMWARE_TESTS),
            ["default", "enterprise-only", "eap-tls"],
        )
        with patch.object(suite, "run") as execute:
            self.assertTrue(suite.run_profile_tests(
                "ESP32_GENERIC_C3", "/dev/ttyACM0", "default", 1
            ))

        execute.assert_not_called()

    def test_eap_tls_profile_adds_all_tls_cases(self):
        success = subprocess.CompletedProcess(["test"], 0)
        with patch.object(suite, "run", return_value=success) as execute:
            self.assertTrue(suite.run_profile_tests("ESP32_GENERIC_C3", "/dev/ttyACM0", "eap-tls", 1))

        commands = [call.args[0] for call in execute.call_args_list]
        self.assertEqual(len(commands), 10)
        self.assertIn("tls", commands[0])
        self.assertIn("tls-encrypted", commands[0])
        self.assertTrue(any(
            command[command.index("--encrypted-key-format") + 1] == "traditional"
            for command in commands
        ))
        self.assertTrue(any(
            command[command.index("--case") + 1] == "wrong-key-password"
            for command in commands
        ))
        self.assertTrue(any(
            command[command.index("--case") + 1] == "expired-time"
            for command in commands
        ))


if __name__ == "__main__":
    unittest.main()
