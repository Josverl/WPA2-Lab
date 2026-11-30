#!/usr/bin/env python3
"""Build pinned ESP-IDF firmware profiles and record provenance; never flash a board."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MICROPYTHON = ROOT.parent / "micropython"
IMAGE = "espressif/idf:v5.5.5@sha256:a9231d0697ab8f7517cc072e93b7c83e04907bfbfba80b6440d7dbbf90665cf2"
BOARDS = (
    # "ESP32_GENERIC",
    # "ESP32_GENERIC_C3",
    # "ESP32_GENERIC_S3",
    # "ESP32_GENERIC_C5",
    # "ESP32_GENERIC_C6",
    "ESP32_GENERIC_C2",
    "ESP32_GENERIC_H2",
    "ESP32_GENERIC_S2",
    )


def main() -> None:
    """Build the selected board/profile with lab-only overlays and retain its manifest."""
    parser = argparse.ArgumentParser(description="Build a pinned-IDF firmware with lab-only feature overrides.")
    parser.add_argument("--board", choices=BOARDS, default="ESP32_GENERIC")
    parser.add_argument("--profile", choices=("default", "enterprise", "tls"), default="enterprise")
    args = parser.parse_args()
    base = MICROPYTHON / "ports/esp32/boards" / args.board
    if not (base / "mpconfigboard.cmake").is_file() or not (base / "mpconfigboard.h").is_file():
        raise SystemExit(f"Board definition is missing: {base}")
    name = f"{args.board}-{args.profile}-idf5.5.5"
    build = ROOT / "builds" / name
    results = ROOT / "results"
    build.mkdir(parents=True, exist_ok=True)
    results.mkdir(exist_ok=True)
    make_arguments = [f"BOARD={args.board}", f"BUILD=/workspace/WPA2-Lab/builds/{name}"]
    if args.profile != "default":
        # Include the production board first so lab flags do not discard its defaults.
        overlay = ROOT / "local/boards" / name
        overlay.mkdir(parents=True, exist_ok=True)
        original = f"/workspace/micropython/ports/esp32/boards/{args.board}"
        (overlay / "mpconfigboard.cmake").write_text(f'include("{original}/mpconfigboard.cmake")\n')
        definitions = f'#include "{original}/mpconfigboard.h"\n\n#define MICROPY_PY_NETWORK_WPA_ENTERPRISE (1)\n'
        if args.profile == "tls":
            definitions += "#define MICROPY_PY_NETWORK_WPA_ENTERPRISE_EAP_TLS_EXPERIMENTAL (1)\n"
        (overlay / "mpconfigboard.h").write_text(definitions)
        board_init = base / "board_init.c"
        if board_init.is_file():
            shutil.copy2(board_init, overlay / board_init.name)
        make_arguments.append(f"BOARD_DIR=/workspace/WPA2-Lab/local/boards/{name}")
    common = " ".join(shlex.quote(argument) for argument in make_arguments)
    build_commands = (
        "make -C mpy-cross -j4"
        f" && make -C ports/esp32 {common} submodules"
        f" && make -C ports/esp32 {common}"
    )
    command = [
        "docker", "--context", "desktop-linux", "run", "--rm",
        "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
        "-e", "IDF_GIT_SAFE_DIR=/workspace/micropython",
        "--mount", f"type=bind,src={MICROPYTHON},dst=/workspace/micropython",
        "--mount", f"type=bind,src={ROOT},dst=/workspace/WPA2-Lab",
        "-w", "/workspace/micropython", IMAGE, "bash", "-c", build_commands,
    ]
    log = results / f"build-{name}.log"
    print(f"Building {name}; log: {log}", flush=True)
    with log.open("w") as output:
        result = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        print("\n".join(log.read_text(errors="replace").splitlines()[-70:]))
        raise SystemExit(f"Firmware build failed (exit {result.returncode}); see {log}")
    firmware = build / "firmware.bin"
    application = build / "micropython.bin"
    if not firmware.is_file() or not application.is_file():
        raise SystemExit(f"Build did not produce required firmware files in {build}")
    commit = subprocess.check_output(["git", "-C", str(MICROPYTHON), "rev-parse", "HEAD"], text=True).strip()
    diff = subprocess.run(["git", "-C", str(MICROPYTHON), "diff", "--quiet"])
    if diff.returncode not in (0, 1):
        raise SystemExit("Cannot inspect source worktree state")
    dirty = diff.returncode == 1
    manifest = {
        "board": args.board, "profile": args.profile, "idf": "v5.5.5", "image": IMAGE,
        "source_commit": commit, "source_worktree_dirty": dirty,
        "network_binding_sha256": hashlib.sha256((MICROPYTHON / "ports/esp32/network_wlan.c").read_bytes()).hexdigest(),
        "enterprise": args.profile != "default", "experimental_tls": args.profile == "tls",
        "firmware": str(firmware), "firmware_bytes": firmware.stat().st_size,
        "application_bytes": application.stat().st_size,
        "sha256": hashlib.sha256(firmware.read_bytes()).hexdigest(),
        "command": command, "status": "build passed; hardware tests not implied",
    }
    (build / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
