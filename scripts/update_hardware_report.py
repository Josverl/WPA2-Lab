#!/usr/bin/env python3
"""Aggregate board results into one atomic Markdown report with preserved failure evidence."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import shlex
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
BOARDS = (
    "ESP32_GENERIC",
    "ESP32_GENERIC_S3",
    "ESP32_GENERIC_C3",
    "ESP32_GENERIC_C6",
    "ESP32_GENERIC_C5",
    "ESP32_GENERIC_C2",
    "ESP32_GENERIC_S2",
)
MODES = ("pwd", "peap", "ttls-eap", "ttls-mschapv2", "ttls-mschap", "ttls-pap", "ttls-chap", "tls", "tls-encrypted", "tls-encrypted-traditional")
CORE_ARGUMENTS = ("missing_min_sec", "missing_eap_method", "invalid_min_sec", "invalid_eap_method",
                  "method_type", "missing_username", "missing_password", "missing_identity", "missing_ca")
TLS_ARGUMENTS = ("tls_identity", "tls_certificate", "tls_private_key")
OMITTED_LOG = "usb-kernel-history-1.log"
PROFILE_LABELS = (
    ("default", "Default"),
    ("enterprise-only", "Enterprise-only"),
    ("eap-tls", "EAP-TLS Experimental"),
)
FIRMWARE_PROFILES = tuple(label for _, label in PROFILE_LABELS)


def text(path: Path) -> str:
    """Read an artifact and redact known JSON credential fields."""
    content = path.read_text(errors="replace")
    return re.sub(r'("(?:password|radius_secret|key_password)"\s*:\s*")[^"]*(")', r"\1[redacted]\2", content)


def group(path: Path, files: list[str], metadata: dict | None = None) -> str:
    """Classify a run from its selected tests, case metadata and directory name."""
    if any("esp32_validate_eap" in file for file in files):
        return "args"
    case = (metadata or {}).get("case", "positive")
    experimental = (metadata or {}).get("mode", "").startswith("tls")
    if case in ("wrong-password", "wrong-ca", "wrong-key-password", "expired-time"):
        return "tls-negative" if experimental else "negative"
    if case in ("reconnect", "credential-change"):
        return "tls-lifecycle" if experimental else "lifecycle"
    for mode in sorted(MODES, key=len, reverse=True):
        # Match encrypted TLS variants before their shorter plain-TLS prefix.
        if path.parent.name.startswith(mode + "-"):
            return mode
    return "regression"


def command(arguments: dict) -> str:
    """Reconstruct a display command from saved runner argument metadata."""
    participants = arguments.get("test_instance")
    multi = isinstance(participants, list)
    runner = "run-multitests.py" if multi else "run-tests.py"
    values = ["python", runner]
    for participant in participants if multi else [participants]:
        if participant:
            values += ["-t", participant]
    values += ["-r", arguments.get("result_dir", "")]
    values += arguments.get("files") or []
    return shlex.join(values)


def status(run: dict | None) -> str:
    """Format a result while distinguishing missing, invalid, incomplete and failed runs."""
    if run is None:
        return "-"
    if run.get("metadata", {}).get("invalid_reason"):
        return "INVALID (scheduling)"
    counts = run["counts"]
    requested = run.get("requested_trials", run.get("metadata", {}).get("requested_trials", 1))
    completed = sum(counts.values())
    if requested > 1 and completed < requested:
        return f"INCOMPLETE ({completed}/{requested})"
    if counts.get("fail"):
        return f"FAIL ({counts['fail']})" + (f", PASS ({counts['pass']})" if counts.get("pass") else "")
    if counts.get("pass"):
        return f"PASS ({counts['pass']})"
    return "SKIPPED / INCOMPLETE"


def argument_status(run: dict | None, experimental: bool) -> str:
    """Separate core and TLS checks even though the runner executes one shared script."""
    if run is None or run["metadata"].get("invalid_reason"):
        return status(run)
    names = TLS_ARGUMENTS if experimental else CORE_ARGUMENTS
    if run["counts"].get("pass") and not run["counts"].get("fail"):
        return f"PASS ({len(names)})"
    outputs = list(run["path"].parent.glob("*.out"))
    if not outputs:
        return "INCOMPLETE (shared script)" if run["counts"].get("fail") else status(run)
    actual = {line.strip() for path in outputs for line in text(path).splitlines()}
    matched = sum(f"{name} rejected" in actual for name in names)
    if matched == len(names):
        return f"PASS ({matched})"
    if experimental and not matched and not all(f"{name} rejected" in actual for name in CORE_ARGUMENTS):
        return "-"
    return f"FAIL / INCOMPLETE ({matched}/{len(names)} rejected)"


def build_status(value: str, experimental: bool) -> str:
    """Separate experimental EAP-TLS build status from the other profiles."""
    parts = [part.strip() for part in value.split(";") if part.strip()]
    selected = [part for part in parts if ("tls" in part.lower()) == experimental]
    result = "; ".join(selected) if selected else "NOT REPORTED"
    return re.sub(r"full tls", "EAP-TLS Experimental", result, flags=re.IGNORECASE)


def profile_build_status(value: str, profile: str) -> str:
    """Return one firmware profile's build result without its repeated profile name."""
    for part in (item.strip() for item in value.split(";")):
        if part.lower().startswith(profile.lower() + " "):
            return part[len(profile):].strip()
    return "NOT REPORTED"


def table_row(cells: list[str]) -> str:
    """Render a Markdown table row with every failure marker emphasized."""
    return "| " + " | ".join(cell.replace("FAIL", "**FAIL**") for cell in cells) + " |"


def run_profile(run: dict) -> str:
    """Return the stable recorded profile key used for result attribution."""
    return run["metadata"].get("firmware_profile", "eap-tls")


def profile_label(profile: str) -> str:
    """Return the human-facing profile name without changing stored metadata."""
    return dict(PROFILE_LABELS).get(profile, profile)


def is_experimental(run: dict) -> bool:
    """Keep TLS-only argument failures out of the core PR failure section."""
    return run["group"].startswith("tls") or (
        run["group"] == "args" and run["counts"].get("fail", 0) > 0
        and argument_status(run, False).startswith("PASS")
    )


def update_report(board: str | None = None, build: str | None = None, flash: str | None = None,
                  firmware: str | None = None, sha256: str | None = None) -> Path:
    """Merge optional board metadata and recorded runs into the authoritative report."""
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / ".hardware-report.lock").open("a") as lock:
        # Concurrent workers must not overwrite each other's metadata/report updates.
        fcntl.flock(lock, fcntl.LOCK_EX)
        if board:
            directory = RESULTS / board
            directory.mkdir(exist_ok=True)
            meta_path = directory / "hardware-meta.json"
            metadata = json.loads(meta_path.read_text()) if meta_path.exists() else {"board": board}
            if metadata.get("board") != board:
                raise ValueError("Hardware metadata board mismatch")
            for key, value in (("build", build), ("flash", flash), ("firmware", firmware), ("sha256", sha256)):
                if value is not None:
                    metadata[key] = value
            meta_path.write_text(json.dumps(metadata, indent=2) + "\n")
        runs = []
        aborted = []
        issues = []
        metadata = {}
        firmware_identities = {}
        for label in BOARDS:
            directory = RESULTS / label
            meta_path = directory / "hardware-meta.json"
            metadata[label] = json.loads(meta_path.read_text()) if meta_path.exists() else {}
            firmware_path = directory / "current-firmware.json"
            if firmware_path.is_file():
                metadata[label].update(json.loads(firmware_path.read_text()))
            firmware_identities[label] = {}
            for profile, _ in PROFILE_LABELS:
                identity_path = directory / "firmware-identities" / f"{profile}.json"
                if identity_path.is_file():
                    firmware_identities[label][profile] = json.loads(identity_path.read_text())
                elif metadata[label].get("profile") == profile:
                    firmware_identities[label][profile] = metadata[label]
            for catalog in directory.rglob("failure-catalog.json"):
                entries = json.loads(catalog.read_text())
                for failure in entries.get("failures", []):
                    if Path(failure.get("log", "")).name == OMITTED_LOG:
                        continue
                    aborted.append({"board": label, "catalog": catalog, **failure})
            for path in directory.rglob("_results.json"):
                try:
                    report = json.loads(path.read_text())
                except json.JSONDecodeError:
                    issues.append(f"Incomplete or invalid runner report: {path}")
                    continue
                counts = {}
                for item in report["results"]:
                    counts[item[1]] = counts.get(item[1], 0) + 1
                files = report["args"].get("files") or [item[0] for item in report["results"]]
                run_metadata = json.loads((path.parent / "run-meta.json").read_text()) if (path.parent / "run-meta.json").is_file() else {}
                runs.append({
                    "board": label, "group": group(path, files, run_metadata), "path": path,
                    "time": path.stat().st_mtime, "counts": counts, "report": report,
                    "command": command(report["args"]),
                    "metadata": run_metadata,
                })
        runs.sort(key=lambda run: run["time"])
        latest = {}
        for run in runs:
            latest[(run["board"], run_profile(run), run["group"])] = run
        lines = [
            "# WPA hardware test report", "",
            f"Updated: {datetime.now(timezone.utc).isoformat()}", "",
            "This report is regenerated after each test invocation. PASS refers only to",
            "the listed executed tests, not unrun coverage or a firmware build.", "",
            "The shared argument script contains nine core checks and three experimental TLS checks;",
            "argument results remain available in run history; TLS checks are also summarized below.",
            "Each initial EAP `PASS (1)` is one physical authentication and TCP data-transfer",
            "trial; it does not establish ten-trial reliability.",
            "Each board has separate Default, Enterprise-only and EAP-TLS Experimental firmware builds.",
            "Results are attributed to the firmware profile that was flashed for that run;",
            "`-` means no retained execution exists for that board/profile combination.", "",
        ]
        sections = (
            (False, "Core PR results", ("negative", "lifecycle", *[mode for mode in MODES if not mode.startswith("tls")]),
             ("Negative cases", "Lifecycle", "PWD", "PEAP", "TTLS EAP", "TTLS MSCHAPv2", "TTLS MSCHAP", "TTLS PAP", "TTLS CHAP")),
            (True, "EXPERIMENTAL EAP-TLS results - non-blocking for the PR",
             ("tls-negative", "tls-lifecycle", *[mode for mode in MODES if mode.startswith("tls")]),
             ("TLS negative cases", "TLS lifecycle", "TLS", "TLS encrypted PKCS8", "TLS encrypted traditional")),
        )
        for experimental, heading, groups, headings in sections:
            lines += ["", f"## {heading}", ""]
            if experimental:
                lines += ["Experimental TLS outcomes are informational and do not block this PR.",
                          "Core password-based EAP results above remain separate.", ""]
            columns = (
                ["Board", "TLS build", "TLS argument checks", *headings]
                if experimental
                else ["Board", "Firmware profile", "Build", *headings]
            )
            lines += ["| " + " | ".join(columns) + " |", "| " + " | ".join("---" for _ in columns) + " |"]
            for label in BOARDS:
                meta = metadata[label]
                if experimental:
                    args_run = latest.get((label, "eap-tls", "args"))
                    cells = [label, build_status(meta.get("build", ""), True), argument_status(args_run, True)]
                    cells.extend(summary_status(label, "eap-tls", name, runs, latest) for name in groups)
                    lines.append(table_row(cells))
                    continue
                for profile in FIRMWARE_PROFILES:
                    build_profile = "full TLS" if profile == "EAP-TLS Experimental" else profile
                    cells = [label, profile, profile_build_status(meta.get("build", ""), build_profile)]
                    if profile == "Default":
                        cells.extend(["-"] * len(groups))
                    else:
                        key = "enterprise-only" if profile == "Enterprise-only" else "eap-tls"
                        cells.extend(summary_status(label, key, name, runs, latest) for name in groups)
                    lines.append(table_row(cells))
            if not experimental:
                lines += [
                    "",
                    "**Negative cases** verify that invalid credentials or trust settings, such as a",
                    "wrong password or untrusted CA, are rejected. **Lifecycle** verifies reconnect",
                    "and credential-change behavior. `-` identifies coverage still missing for",
                    "that firmware profile and board; it is not a failure result.",
                ]
        lines += [
            "", "## Firmware identities", "",
            "| Board | Firmware profile | Firmware | SHA-256 |",
            "| --- | --- | --- | --- |",
        ]
        for label in BOARDS:
            for profile, profile_name in PROFILE_LABELS:
                identity = firmware_identities[label].get(profile, {})
                lines.append(table_row([
                    label,
                    profile_name,
                    identity.get("firmware", "not reported"),
                    f"`{identity.get('sha256', 'not reported')}`",
                ]))
        for experimental in (False, True):
            heading = "Experimental run history (non-blocking)" if experimental else "Core / shared run history"
            lines += ["", f"## {heading}", "",
                      "| Board | Firmware profile | Test group | Result | Run output |",
                      "| --- | --- | --- | --- | --- |"]
            for run in runs:
                if is_experimental(run) != experimental:
                    continue
                relative = run["path"].parent.relative_to(RESULTS)
                lines.append(table_row([
                    run["board"], profile_label(run_profile(run)), run["group"],
                    status({**run, "requested_trials": 1}),
                    f"[{relative}]({relative}/)",
                ]))
        for run in runs:
            if run["metadata"].get("invalid_reason"):
                lines += ["", f"Invalidated {run['board']} {run['group']}: {run['metadata']['invalid_reason']}", ""]
        for experimental in (False, True):
            heading = "Experimental failure details (non-blocking)" if experimental else "Core / shared failure details"
            lines += ["", f"## {heading}", ""]
            failures = [run for run in runs if run["counts"].get("fail")
                        and is_experimental(run) == experimental]
            if not failures:
                lines.append("No failed runner reports are currently recorded in this section.")
            for number, run in enumerate(failures, 1):
                append_failure(lines, number, run, latest)
        if aborted:
            lines += ["", "## Aborted runs and operation failures without runner reports", ""]
        for number, failure in enumerate(aborted, 1):
            lines += [
                f"### A{number}. {failure['board']} — {failure.get('phase', 'unknown phase')}", "",
                f"Exit status: `{failure.get('exit_status', 'not captured')}`",
                f"Firmware SHA-256: `{failure.get('firmware_sha256', metadata[failure['board']].get('sha256', 'not captured'))}`",
                failure.get("failure", failure.get("detail", "")), "",
            ]
            if failure.get("command"):
                lines += ["```text", failure["command"], "```", ""]
            for key in ("command_file", "log"):
                if failure.get(key):
                    artifact = Path(failure[key])
                    if artifact.name == OMITTED_LOG:
                        continue
                    if artifact.is_file():
                        lines += [f"#### {artifact.name}", "", "```text", text(artifact), "```", ""]
                    else:
                        lines += [f"**Missing {key}: `{artifact}`**", ""]
        lines += ["", "## Missing coverage / reporting issues", ""]
        lines += ["- Ten-trial repetition, negative credential/certificate/time cases, lifecycle transitions and C5 band modes are not implied by initial single trials.",
                  "- WPA3 positive coverage requires a suitable AP.",
                  "- Historical failures remain visible even when a later run passes.",
                  "- Multi-tests are serialized; single-board tests may run in parallel.",
                  "- Experimental EAP-TLS failures are non-blocking for this PR."]
        lines += ["- " + issue for issue in issues]
        destination = RESULTS / "hardware-status.md"
        with tempfile.NamedTemporaryFile("w", dir=RESULTS, prefix=".hardware-report-", suffix=".tmp", delete=False) as output:
            output.write("\n".join(lines) + "\n")
            temporary = Path(output.name)
        os.replace(temporary, destination)
        return destination


def summary_status(label: str, profile: str, name: str, runs: list[dict], latest: dict) -> str:
    """Summarize current cases or a complete trial batch within one result category."""
    run = latest.get((label, profile, name))
    if run is not None:
        selected = [run]
        if name in ("negative", "lifecycle", "tls-negative", "tls-lifecycle"):
            cases = {}
            for candidate in runs:
                if (candidate["board"] == label and run_profile(candidate) == profile
                        and candidate["group"] == name):
                    cases[(candidate["metadata"].get("case"), candidate["metadata"].get("mode"),
                           candidate["metadata"].get("encrypted_key_format"))] = candidate
            selected = list(cases.values())
        elif run["metadata"].get("requested_trials", 1) > 1:
            selected = [candidate for candidate in runs
                        if candidate["board"] == label and run_profile(candidate) == profile
                        and candidate["group"] == name
                        and candidate["metadata"].get("batch") == run["metadata"].get("batch")]
        if len(selected) > 1:
            counts = {}
            for candidate in selected:
                for outcome, count in candidate["counts"].items():
                    counts[outcome] = counts.get(outcome, 0) + count
            run = {"counts": counts, "requested_trials": run["metadata"].get("requested_trials", 1)}
    return status(run)


def append_failure(lines: list[str], number: int, run: dict, latest: dict) -> None:
    """Render the complete evidence for one failure without duplicating section logic."""
    resolved = latest[(run["board"], run_profile(run), run["group"])] is not run
    lines += [
        f"### {number}. {run['board']} — {profile_label(run_profile(run))} — {run['group']}"
        + (" (historical)" if resolved else ""),
        "", f"Command reconstructed from runner metadata: `{run['command']}`",
        f"Report: `{run['path']}`",
        f"Failed tests: {', '.join(run['report']['failed_tests'])}", "",
    ]
    if run["metadata"]:
        lines += ["#### Invocation and firmware provenance", "", "```json",
                  json.dumps(run["metadata"], indent=2), "```", ""]
    artifacts = sorted(run["path"].parent.glob("*.out")) + sorted(run["path"].parent.glob("*.exp"))
    sibling = run["path"].parent.with_suffix(".log")
    if sibling.is_file() and sibling.name != OMITTED_LOG:
        artifacts.append(sibling)
    historical = run["path"].parent / "recovered-failure.log"
    if historical.is_file():
        artifacts.append(historical)
    if not artifacts:
        lines.append("**Failure detail log is missing for this historical run; evidence must be recovered.**")
    for artifact in artifacts:
        lines += [f"#### {artifact.name}", "", "```text", text(artifact), "```", ""]


def main() -> None:
    """Apply optional board-status updates and regenerate the hardware report."""
    parser = argparse.ArgumentParser(description="Atomically regenerate the single authoritative hardware Markdown report.")
    parser.add_argument("--board", choices=BOARDS)
    parser.add_argument("--build")
    parser.add_argument("--flash")
    parser.add_argument("--firmware")
    parser.add_argument("--sha256")
    args = parser.parse_args()
    print(update_report(args.board, args.build, args.flash, args.firmware, args.sha256))


if __name__ == "__main__":
    main()
