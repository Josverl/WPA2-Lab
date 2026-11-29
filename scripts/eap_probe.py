#!/usr/bin/env python3
"""Probe RADIUS with eapol_test inside the client container, without using a Wi-Fi radio."""

import argparse
import json
from pathlib import Path
import socket
import subprocess
import tempfile

ROOT = Path("/lab")


def main() -> None:
    """Run one positive or rejection case with a private temporary supplicant profile."""
    parser = argparse.ArgumentParser(description="Test real EAP against the RADIUS container without printing private credentials.")
    parser.add_argument("--mode", required=True, choices=("pwd", "peap", "ttls-eap", "ttls-mschapv2", "ttls-mschap", "ttls-pap", "ttls-chap", "tls", "tls-encrypted"))
    parser.add_argument("--server", default="radius")
    parser.add_argument("--expect-reject", choices=("password", "domain", "ca"))
    args = parser.parse_args()
    credentials = json.loads((ROOT / "local/credentials.json").read_text())
    configuration = (ROOT / f"local/eap-{args.mode}.conf").read_text()
    if args.expect_reject == "password":
        if args.mode.startswith("tls"):
            raise SystemExit("Password rejection is not applicable to EAP-TLS")
        configuration = configuration.replace(f'password="{credentials["password"]}"', 'password="deliberately-wrong"')
    elif args.expect_reject == "domain":
        if args.mode == "pwd":
            raise SystemExit("Domain validation is not applicable to EAP-PWD")
        domain = json.loads((ROOT / "topology.json").read_text())["lab"]["domain"]
        configuration = configuration.replace(f'domain_suffix_match="{domain}"', 'domain_suffix_match="wrong.invalid"')
    elif args.expect_reject == "ca":
        if args.mode == "pwd":
            raise SystemExit("CA validation is not applicable to EAP-PWD")
        configuration = configuration.replace("/certs/ca.pem", "/certs/untrusted.pem")
    with tempfile.TemporaryDirectory(prefix="wpa2-eap-") as directory:
        # The generated profile contains credentials and must not become a public artifact.
        path = Path(directory) / "supplicant.conf"
        path.write_text(configuration)
        path.chmod(0o600)
        try:
            result = subprocess.run(
                ["eapol_test", "-c", str(path), "-a", socket.gethostbyname(args.server),
                 "-p", "1812", "-s", credentials["radius_secret"], "-t", "30"],
                capture_output=True, text=True, timeout=40,
            )
        except subprocess.TimeoutExpired:
            raise SystemExit(f"{args.mode}: EAP FAILED (client timed out, not an authentication rejection)")
    output = result.stdout + result.stderr
    if args.expect_reject:
        # A timeout or unrelated transport error is not proof of authentication rejection.
        if result.returncode != 0 and "CTRL-EVENT-EAP-FAILURE" in output:
            print(f"{args.mode}: expected {args.expect_reject} rejection received")
            return
    elif result.returncode == 0 and "SUCCESS" in output.splitlines():
        print(f"{args.mode}: EAP SUCCESS (server={args.server})")
        return
    for value in credentials.values():
        output = output.replace(value, "[redacted]")
    print("\n".join(line if "hexdump" not in line else "[cryptographic debug data omitted]" for line in output.splitlines()[-20:]))
    raise SystemExit(f"{args.mode}: EAP FAILED (exit {result.returncode})")


if __name__ == "__main__":
    main()
