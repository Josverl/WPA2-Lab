# WPA hardware test report

Updated: 2026-11-29T21:41:25.589661+00:00

This report is regenerated after each test invocation. PASS refers only to
the listed executed tests, not unrun coverage or a firmware build.

The shared argument script contains nine core checks and three experimental TLS checks;
argument results remain available in run history; TLS checks are also summarized below.
Each initial EAP `PASS (1)` is one physical authentication and TCP data-transfer
trial; it does not establish ten-trial reliability.
Each board has separate Default, Enterprise-only and EAP-TLS Experimental firmware builds.
Results are attributed to the firmware profile that was flashed for that run;
`NOT RUN` means no retained execution exists for that board/profile combination.


## Core PR results

| Board | Firmware profile | Build | Negative cases | Lifecycle | PWD | PEAP | TTLS EAP | TTLS MSCHAPv2 | TTLS MSCHAP | TTLS PAP | TTLS CHAP |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ESP32_GENERIC | Default | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC | Enterprise-only | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC | EAP-TLS Experimental | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_S3 | Default | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_S3 | Enterprise-only | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_S3 | EAP-TLS Experimental | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C3 | Default | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C3 | Enterprise-only | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C3 | EAP-TLS Experimental | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C6 | Default | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C6 | Enterprise-only | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C6 | EAP-TLS Experimental | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C5 | Default | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C5 | Enterprise-only | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C5 | EAP-TLS Experimental | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |

**Negative cases** verify that invalid credentials or trust settings, such as a
wrong password or untrusted CA, are rejected. **Lifecycle** verifies reconnect
and credential-change behavior. `NOT RUN` identifies coverage still missing for
that firmware profile and board; it is not a failure result.

## EXPERIMENTAL EAP-TLS results - non-blocking for the PR

Experimental TLS outcomes are informational and do not block this PR.
Core password-based EAP results above remain separate.

| Board | TLS build | TLS argument checks | TLS negative cases | TLS lifecycle | TLS | TLS encrypted PKCS8 | TLS encrypted traditional |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ESP32_GENERIC | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_S3 | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C3 | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C6 | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |
| ESP32_GENERIC_C5 | NOT REPORTED | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN | NOT RUN |

## Firmware identities

- **ESP32_GENERIC**: not reported; SHA-256 `not reported`.
- **ESP32_GENERIC_S3**: not reported; SHA-256 `not reported`.
- **ESP32_GENERIC_C3**: not reported; SHA-256 `not reported`.
- **ESP32_GENERIC_C6**: not reported; SHA-256 `not reported`.
- **ESP32_GENERIC_C5**: not reported; SHA-256 `not reported`.

## Core / shared run history

| Board | Firmware profile | Test group | Result | Run output |
| --- | --- | --- | --- | --- |

## Experimental run history (non-blocking)

| Board | Firmware profile | Test group | Result | Run output |
| --- | --- | --- | --- | --- |

## Core / shared failure details

No failed runner reports are currently recorded in this section.

## Experimental failure details (non-blocking)

No failed runner reports are currently recorded in this section.

## Missing coverage / reporting issues

- Ten-trial repetition, negative credential/certificate/time cases, lifecycle transitions and C5 band modes are not implied by initial single trials.
- WPA3 positive coverage requires a suitable AP.
- Historical failures remain visible even when a later run passes.
- Multi-tests are serialized; single-board tests may run in parallel.
- Experimental EAP-TLS failures are non-blocking for this PR.
