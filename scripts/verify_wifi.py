#!/usr/bin/env python3
"""Verify real PEAP Wi-Fi and interface-bound traffic, restoring the original connection."""

import argparse
import getpass
import ipaddress
import json
from pathlib import Path
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]


class VerificationError(RuntimeError):
    """Report setup, authentication, data-path or restoration failure."""
    pass


def run(arguments: list[str], password: str, timeout: int = 60) -> str:
    """Run a host command with a deadline and password-redacted error reporting."""
    try:
        result = subprocess.run(arguments, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise VerificationError(f"Required command is missing: {arguments[0]}") from None
    except subprocess.TimeoutExpired:
        raise VerificationError(f"{arguments[0]} timed out") from None
    if result.returncode:
        message = (result.stderr or result.stdout).replace(password, "[redacted]").strip()
        raise VerificationError(f"{arguments[0]} failed: {message}")
    return result.stdout


def verify_wifi(interface: str, lab: dict[str, str], credentials: dict[str, str], ca: Path) -> dict[str, object]:
    """Return physical authentication/data-path proof after restoring the selected Wi-Fi."""
    password = credentials["password"]
    if not ca.is_file():
        raise VerificationError("Prepare the lab CA before Wi-Fi verification")
    previous = run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", interface], password).strip()
    previous = previous if previous and previous != "--" else None
    wired_before = run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", "eno1"], password).strip()
    profile = str(uuid.uuid4())
    created = False
    failure = None
    report = None
    try:
        run([
            "nmcli", "connection", "add", "type", "wifi", "ifname", interface,
            "con-name", f"mpy-enterprise-verify-{profile[:8]}", "connection.uuid", profile,
            "connection.autoconnect", "no", "connection.permissions", f"user:{getpass.getuser()}",
            "wifi.ssid", lab["ssid"], "wifi.cloned-mac-address", "preserve",
            "wifi-sec.key-mgmt", "wpa-eap", "wifi-sec.proto", "rsn",
            "802-1x.eap", "peap", "802-1x.phase2-auth", "mschapv2",
            "802-1x.identity", credentials["username"], "802-1x.anonymous-identity", "anonymous",
            "802-1x.password", password, "802-1x.password-flags", "0",
            "802-1x.ca-cert", str(ca), "802-1x.system-ca-certs", "no",
            "802-1x.domain-suffix-match", lab["domain"],
            "ipv4.method", "auto", "ipv4.route-metric", "10000", "ipv4.ignore-auto-dns", "yes",
            "ipv6.method", "ignore",
        ], password)
        created = True
        run(["nmcli", "--wait", "40", "connection", "up", "uuid", profile, "ifname", interface], password)
        active = run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", interface], password).strip()
        if active != profile:
            raise VerificationError("The active Wi-Fi profile is not the test profile")
        link = run(["iw", "dev", interface, "link"], password)
        if f"SSID: {lab['ssid']}\n" not in link:
            raise VerificationError("The Wi-Fi adapter did not associate with the lab SSID")
        addresses = run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", interface], password).splitlines()
        network = ipaddress.ip_network(lab["subnet"])
        if not addresses or not all(ipaddress.ip_interface(address).ip in network for address in addresses):
            raise VerificationError("Wi-Fi DHCP did not provide an address on the existing LAN")
        router_page = run([
            "curl", "-4", "--noproxy", "*", "--interface", interface,
            "--connect-timeout", "5", "--max-time", "15", "--fail", "--silent", "--show-error",
            f"http://{lab['ap']}/Main_Login.asp",
        ], password)
        if "RT-AC68U" not in router_page:
            raise VerificationError("The Wi-Fi-bound LAN request did not reach the expected ASUS")
        run([
            "curl", "-4", "--noproxy", "*", "--interface", interface,
            "--connect-timeout", "5", "--max-time", "20", "--fail", "--silent", "--show-error",
            "--output", "/dev/null", "https://example.com/",
        ], password)
        if run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", "eno1"], password).strip() != wired_before:
            raise VerificationError("Wired addressing changed during verification")
        report = {
            "scope": "Physical WPA2-Enterprise Wi-Fi, not container-only EAP",
            "interface": interface, "ssid": lab["ssid"], "ipv4": addresses,
            "authentication": "PEAP/MSCHAPv2 with CA and domain validation",
            "lan_data": "Verified through Wi-Fi to the non-local ASUS management address",
            "internet_data": "Verified through Wi-Fi using HTTPS",
            "wired_address_unchanged": True,
        }
    except VerificationError as error:
        failure = error
    finally:
        if created:
            # A successful probe is not a success if the user's original link cannot be restored.
            try:
                run(["nmcli", "connection", "delete", "uuid", profile], password)
                if previous:
                    run(["nmcli", "--wait", "40", "connection", "up", "uuid", previous, "ifname", interface], password)
                else:
                    run(["nmcli", "device", "disconnect", interface], password)
                restored = run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", interface], password).strip()
                if (restored if restored and restored != "--" else None) != previous:
                    raise VerificationError("The original Wi-Fi connection was not restored")
            except VerificationError as error:
                failure = VerificationError(f"{failure}; restoration failed: {error}" if failure else f"Restoration failed: {error}")
    if failure:
        raise failure
    if report is None:
        raise VerificationError("Wi-Fi verification did not produce a result")
    report["previous_connection_restored"] = True
    return report


def main() -> None:
    """Load validated lab settings, verify the physical link and save its evidence."""
    parser = argparse.ArgumentParser(description="Verify the real Enterprise Wi-Fi and restore the previous connection.")
    parser.add_argument("--interface", default="wlp0s20f3")
    args = parser.parse_args()
    topology = json.loads((ROOT / "topology.json").read_text())["lab"]
    private = json.loads((ROOT / "local/credentials.json").read_text())
    lab: dict[str, str] = {}
    credentials: dict[str, str] = {}
    for source, destination, keys in (
        (topology, lab, ("ssid", "subnet", "domain", "host", "ap")),
        (private, credentials, ("username", "password")),
    ):
        for key in keys:
            value = source.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Missing or invalid Wi-Fi setting: {key}")
            destination[key] = value
    report = verify_wifi(args.interface, lab, credentials, ROOT / "public/ca.pem")
    directory = ROOT / "results"
    directory.mkdir(exist_ok=True)
    (directory / "wifi.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (VerificationError, ValueError, OSError) as error:
        raise SystemExit(f"Wi-Fi verification failed: {error}")
