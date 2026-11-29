import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prepare", ROOT / "scripts/prepare.py")
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)


class RoutesTest(unittest.TestCase):
    def topology(self):
        return json.loads((ROOT / "topology.json").read_text())

    def route_response(self, prefix, device="tailscale0", table=52):
        def execute(arguments):
            if arguments[0] == "ip":
                return json.dumps([{"dst": prefix, "dev": device, "table": table, "protocol": "kernel", "scope": "link",
                                    "prefsrc": self.topology()["lab"]["host"]}]).encode()
            return b""
        return execute

    def test_new_tailscale_route_exactly_matching_lab_is_rejected(self):
        topology = self.topology()
        with patch.object(prepare, "run", side_effect=self.route_response(topology["lab"]["subnet"])):
            with self.assertRaisesRegex(ValueError, "Lab LAN overlaps"):
                prepare.route_check(topology)

    def test_attached_ethernet_lab_route_is_allowed(self):
        topology = self.topology()
        with patch.object(prepare, "run", side_effect=self.route_response(topology["lab"]["subnet"], "eno1", "main")):
            prepare.route_check(topology)

    def test_new_tailscale_route_matching_container_network_is_rejected(self):
        with patch.object(prepare, "run", side_effect=self.route_response("172.30.77.0/24")):
            with self.assertRaisesRegex(ValueError, "Container network overlaps"):
                prepare.route_check(self.topology())

    def test_existing_broad_physical_route_is_allowed_but_tailscale_is_not(self):
        topology = self.topology()
        attached = {"dst": topology["lab"]["subnet"], "dev": "eno1", "protocol": "kernel",
                    "scope": "link", "prefsrc": topology["lab"]["host"]}
        for device, table, rejected in (("wlp0s20f3", "main", False), ("tailscale0", 52, True)):
            routes = [attached, {"dst": "192.168.0.0/16", "dev": device, "table": table,
                                 "protocol": "kernel", "scope": "link"}]
            with patch.object(prepare, "run", side_effect=lambda arguments: json.dumps(routes).encode() if arguments[0] == "ip" else b""):
                if rejected:
                    with self.assertRaisesRegex(ValueError, "Lab LAN overlaps"):
                        prepare.route_check(topology)
                else:
                    prepare.route_check(topology)


if __name__ == "__main__":
    unittest.main()
