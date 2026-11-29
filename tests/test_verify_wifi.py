import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_wifi", ROOT / "scripts/verify_wifi.py")
if spec is None or spec.loader is None:
    raise RuntimeError("Cannot load the Wi-Fi verifier")
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class CleanupTest(unittest.TestCase):
    def test_failed_authentication_deletes_only_test_profile_and_restores_previous_connection(self):
        previous = "11111111-1111-1111-1111-111111111111"
        created = []
        deleted = []
        restored = []

        def execute(arguments, password, timeout=60):
            if arguments[:4] == ["nmcli", "-g", "GENERAL.CON-UUID", "device"]:
                return previous + "\n"
            if arguments[:4] == ["nmcli", "-g", "IP4.ADDRESS", "device"]:
                return "192.168.1.58/24\n"
            if arguments[:3] == ["nmcli", "connection", "add"]:
                created.append(arguments[arguments.index("connection.uuid") + 1])
                return ""
            if arguments[:3] == ["nmcli", "connection", "delete"]:
                deleted.append(arguments[-1])
                return ""
            if "up" in arguments:
                profile = arguments[arguments.index("uuid") + 1]
                if profile == previous:
                    restored.append(profile)
                    return ""
                raise verifier.VerificationError("Authentication failed")
            raise AssertionError(arguments)

        with tempfile.TemporaryDirectory(prefix="wpa2-verifier-test-") as directory:
            ca = Path(directory) / "ca.pem"
            ca.write_text("not used by the mocked supplicant")
            with patch.object(verifier, "run", side_effect=execute):
                with self.assertRaisesRegex(verifier.VerificationError, "Authentication failed"):
                    verifier.verify_wifi(
                        "wlp0s20f3",
                        {"ssid": "MPY-Enterprise-Lab", "subnet": "192.168.1.0/24", "domain": "radius.wpa2-lab.test", "ap": "192.168.1.253"},
                        {"username": "mpy", "password": "private-test-password"},
                        ca,
                    )
        self.assertEqual(deleted, created)
        self.assertEqual(len(created), 1)
        self.assertNotIn(previous, deleted)
        self.assertEqual(restored, [previous])

    def test_verifies_lan_when_router_root_only_serves_a_javascript_redirect(self):
        previous = "11111111-1111-1111-1111-111111111111"
        state = {"active": previous}

        def execute(arguments, password, timeout=60):
            if arguments[:4] == ["nmcli", "-g", "GENERAL.CON-UUID", "device"]:
                return (state["active"] or "--") + "\n"
            if arguments[:4] == ["nmcli", "-g", "IP4.ADDRESS", "device"]:
                return "192.168.1.58/24\n" if arguments[-1] == "eno1" else "192.168.1.30/24\n"
            if arguments[:3] == ["nmcli", "connection", "add"]:
                return ""
            if arguments[:3] == ["nmcli", "connection", "delete"]:
                state["active"] = None
                return ""
            if "up" in arguments:
                state["active"] = arguments[arguments.index("uuid") + 1]
                return ""
            if arguments[0] == "iw":
                return "Connected\n\tSSID: MPY-Enterprise-Lab\n"
            if arguments[0] == "curl":
                if arguments[-1].endswith("/Main_Login.asp"):
                    return "<html>Sign In: RT-AC68U</html>"
                if arguments[-1].endswith("example.com/"):
                    return ""
                return "<HTML><script>top.location.href='/Main_Login.asp';</script></HTML>"
            raise AssertionError(arguments)

        with tempfile.TemporaryDirectory(prefix="wpa2-verifier-test-") as directory:
            ca = Path(directory) / "ca.pem"
            ca.write_text("not used by the mocked supplicant")
            with patch.object(verifier, "run", side_effect=execute):
                result = verifier.verify_wifi(
                    "wlp0s20f3",
                    {"ssid": "MPY-Enterprise-Lab", "subnet": "192.168.1.0/24", "domain": "radius.wpa2-lab.test", "ap": "192.168.1.253"},
                    {"username": "mpy", "password": "private-test-password"},
                    ca,
                )
        self.assertTrue(result["wired_address_unchanged"])
        self.assertTrue(result["previous_connection_restored"])
        self.assertEqual(state["active"], previous)


if __name__ == "__main__":
    unittest.main()
