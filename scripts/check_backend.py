#!/usr/bin/env python3
"""Run container-only EAP controls, recreating RADIUS and restoring its PEAP profile.

This suite publishes RADIUS on loopback; do not run it during physical board tests.
"""

import json
import os
from pathlib import Path
import subprocess
import sys

from prepare import IMAGE, MODES, ROOT


def compose(*arguments: str) -> list[str]:
    """Construct a Compose command using this lab's context and private environment."""
    return ["docker", "--context", "desktop-linux", "compose", "--env-file", str(ROOT / "local/compose.env"),
            "-f", str(ROOT / "compose.yaml"), *arguments]


def execute(arguments: list[str]) -> str:
    """Run a backend command with loopback publication and propagate failures."""
    result = subprocess.run(arguments, check=True, capture_output=True, text=True, env={**os.environ, "LAB_BIND_IP": "127.0.0.1"})
    return result.stdout.strip()


def select_mode(mode: str) -> None:
    """Prepare and validate an EAP profile, then recreate the RADIUS service."""
    execute([sys.executable, str(ROOT / "scripts/prepare.py"), "--mode", mode])
    execute(["docker", "--context", "desktop-linux", "run", "--rm", "--network", "none",
             "--user", f"{os.getuid()}:{os.getgid()}",
             "--mount", f"type=bind,src={ROOT / 'local/raddb'},dst=/etc/freeradius,readonly",
             IMAGE, "-C", "-l", "stdout"])
    execute(compose("up", "-d", "--force-recreate", "--wait", "radius"))


def main() -> None:
    """Record positive/negative EAP controls and restore PEAP even after failures."""
    results = []
    failed = False
    try:
        for mode in MODES:
            try:
                select_mode(mode)
                output = execute(compose("run", "--rm", "clients", "python3", "scripts/eap_probe.py", "--mode", mode))
                print(output)
                results.append({"mode": mode, "case": "valid credentials", "status": "passed"})
            except subprocess.CalledProcessError as error:
                failed = True
                print(f"{mode}: FAILED\n{error.stdout}\n{error.stderr}")
                results.append({"mode": mode, "case": "valid credentials", "status": "failed"})
        select_mode("peap")
        for negative in ("password", "domain", "ca"):
            try:
                output = execute(compose("run", "--rm", "clients", "python3", "scripts/eap_probe.py", "--mode", "peap", "--expect-reject", negative))
                print(output)
                results.append({"mode": "peap", "case": f"reject {negative}", "status": "passed"})
            except subprocess.CalledProcessError as error:
                failed = True
                print(f"peap/{negative}: FAILED\n{error.stdout}\n{error.stderr}")
                results.append({"mode": "peap", "case": f"reject {negative}", "status": "failed"})
    finally:
        # The next lab operation must not inherit the last probe's default EAP method.
        try:
            select_mode("peap")
        except subprocess.CalledProcessError as error:
            failed = True
            print(f"Restoring PEAP failed:\n{error.stdout}\n{error.stderr}")
            results.append({"mode": "peap", "case": "restore default profile", "status": "failed"})
        directory = ROOT / "results"
        directory.mkdir(exist_ok=True)
        (directory / "backend.json").write_text(json.dumps({
            "scope": "RADIUS EAP backend only; not physical Wi-Fi or MicroPython",
            "published_bind": "127.0.0.1",
            "results": results,
        }, indent=2) + "\n")
    if failed:
        raise SystemExit("Backend suite failed; see results/backend.json")
    print("Backend suite passed; physical router/phone/firmware verification is still required")


if __name__ == "__main__":
    main()
