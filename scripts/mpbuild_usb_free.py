#!/usr/bin/env python3
"""Run the pinned mpbuild workflow without exposing USB or serial devices to Docker."""

import argparse
from pathlib import Path
import shlex
import subprocess

from mpbuild import board_database
from mpbuild.build import BUILD_CONTAINERS, docker_build_cmd

IMAGE = "espressif/idf:v5.5.5@sha256:a9231d0697ab8f7517cc072e93b7c83e04907bfbfba80b6440d7dbbf90665cf2"


def main() -> None:
    """Validate the selected source/board and execute a USB-free build command."""
    parser = argparse.ArgumentParser(description="Run the verified mpbuild 1.2 API without forwarding USB devices.")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--board", required=True)
    parser.add_argument("--variant", default="")
    parser.add_argument("make_args", nargs="*")
    args = parser.parse_args()
    source = args.source.resolve()
    if any(character in str(source) for character in " \t\n;&|<>$`"):
        raise SystemExit("mpbuild source paths must not contain spaces or shell metacharacters")
    if any(any(character in argument for character in "\n;&|<>$`") for argument in args.make_args):
        raise SystemExit("Unsafe Make argument")
    database = board_database(source)
    if args.board not in database.boards:
        raise SystemExit(f"Board not found in this checkout: {args.board}")
    board = database.boards[args.board]
    if board.port.name not in BUILD_CONTAINERS:
        raise SystemExit(f"mpbuild does not support port {board.port.name}")
    command = shlex.split(docker_build_cmd(
        board, variant=args.variant or None, extra_args=args.make_args,
        build_container_override=IMAGE, docker_interactive=False,
    ))
    if command[:3] != ["docker", "run", "--rm"]:
        raise SystemExit("Unexpected mpbuild command shape")
    filtered = []
    # mpbuild forwards visible devices by default, although compilation needs no hardware.
    index = 0
    while index < len(command):
        if command[index] == "--device":
            if index + 1 >= len(command):
                raise SystemExit("Incomplete device mapping")
            index += 2
        else:
            filtered.append(command[index])
            index += 1
    if any(argument == "--privileged" or argument.startswith("--device") for argument in filtered):
        raise SystemExit("Unexpected device privileges in build command")
    common = Path(subprocess.check_output(
        ["git", "-C", str(source), "rev-parse", "--git-common-dir"], text=True,
    ).strip())
    if not common.is_absolute():
        common = (source / common).resolve()
    if not common.is_dir():
        raise SystemExit("Git metadata directory is unavailable")
    # Detached worktrees may refer to Git metadata outside their source bind mount.
    image_index = filtered.index(IMAGE)
    filtered[image_index:image_index] = ["--mount", f"type=bind,src={common},dst={common}"]
    print("USB-free mpbuild command:", shlex.join(filtered), flush=True)
    subprocess.run(filtered, check=True)


if __name__ == "__main__":
    main()
