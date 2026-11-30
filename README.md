# MicroPython WPA-Enterprise lab

Reusable infrastructure for [micropython/micropython#17234](https://github.com/micropython/micropython/pull/17234).
The real ASUS radio serves the phone and ESP32 boards. FreeRADIUS runs in Docker Desktop.
Virtual-radio WPA2-PSK/handshake labs cannot verify these physical Enterprise clients.

## Current status

| Component | Evidence / status |
| --- | --- |
| Docker Desktop | Repaired and verified: API, container execution and bind mounts work |
| Route protection | Reuse existing `192.168.1.0/24`; reject conflicting Tailscale/Docker routes |
| FreeRADIUS | Pinned 3.2.11 image, non-root process, private generated CA/certs |
| Backend authentication | PWD, PEAP, all five TTLS phase-2 methods, TLS and encrypted-key TLS pass |
| Backend negative cases | PEAP wrong password, wrong domain and untrusted CA are rejected |
| Desktop published UDP | PEAP succeeds via `host.docker.internal`; observed proxy source is `172.30.77.1` |
| HTTP endpoint | Running on `http://192.168.1.58:8080/`, serving only public files |
| ASUS network setup | AP mode and static `192.168.1.253/24` confirmed after reboot |
| Enterprise SSID | `MPY-Enterprise-Lab` on 2.4 GHz; verified over the air as `WPA2 802.1X` |
| Independent authentication | Windows 11 login confirmed; Linux PEAP/CA/domain, DHCP and Wi-Fi-bound LAN/HTTPS checks pass |
| Android authentication | Optional additional client verification |
| Firmware builds and tests | **Not yet started**; require independently verified Wi-Fi |
| Canvas | Implemented; six focused tests pass. Runtime activation awaits using WPA2-Lab as the chat workspace |
| WPA3/PMF | **Blocked** until a suitable supplemental AP is selected |

Backend results are in [results/backend.json](results/backend.json). They do **not** prove
802.11 association, the four-way handshake, DHCP, or MicroPython behavior.

## Addressing: avoid existing and Tailscale routes

See [topology.json](topology.json) for the editable design:

```text
Existing LAN / internet: 192.168.1.0/24, existing gateway 192.168.1.254
        +-- unchanged wired host: 192.168.1.58
        |      +-- Docker Desktop: UDP 1812 RADIUS, TCP 8080 public HTTP
        |      +-- host USB: ESP32 / C3 / S3 / C5 / C6
        |
        +-- ASUS RT-AC68U / Merlin access point: 192.168.1.253
               +-- 2.4 GHz Enterprise SSID: Android and ESP32s
               +-- later 5 GHz Enterprise SSID: C5 band-selection tests
```

**Keep the existing LAN and host address.** There is no new lab subnet, NAT, DHCP
pool, or host-interface reconfiguration. The earlier isolated-network proposals
are superseded.

Do not overlap Tailscale's `192.168.50.0/24` or `100.64.0.0/10`, Docker's current
bridge/VM ranges, or the internal container subnet `172.30.77.0/24`. The existing
physical LAN routes are intentionally permitted: this setup reuses that LAN,
not a new network carved out of it.
IPv6 lab addressing is not configured.

Recheck before applying changes; this lab does not change host interfaces or Tailscale:

```sh
cd /home/jos/mypython/WPA2-Lab
ip -4 route show table all
ip -6 route show table all
ip rule show
python3 scripts/prepare.py --check-routes
```

The check requires the selected LAN/host IP to be already connected on `eno1`.
It permits existing physical connected routes but still rejects conflicting
Tailscale routes, including an exact prefix match.

## Preparation and local backend verification

Requirements: working Docker Desktop, Python 3 and OpenSSL on the host. Client tools
are built into a container; host installation of `eapol_test` is not required.

```sh
cd /home/jos/mypython/WPA2-Lab
python3 scripts/prepare.py --mode peap

# Initial verification deliberately exposes services only on localhost.
LAB_BIND_IP=127.0.0.1 docker --context desktop-linux compose \
  --env-file local/compose.env up -d --build radius http

curl --fail http://127.0.0.1:8080/
python3 scripts/check_backend.py
```

The backend suite switches server profiles, recreates the lab RADIUS container, runs
real `eapol_test` exchanges, verifies three PEAP rejections, records results, and
restores PEAP. **Run it only during initial/local verification, not while physical
clients depend on the lab.** A config health check is not an authentication test.

All private state is generated under ignored [local/](local/), with restrictive
permissions. Open [local/credentials.json](local/credentials.json) locally to obtain:

- `username` and `password`: phone/board login;
- `radius_secret`: ASUS-to-RADIUS shared secret, not the user's password;
- `key_password`: encrypted client key / Android PKCS#12 import password.

Do not paste those values in chat or commit them. The image build context excludes
private state. The HTTP service mounts only [public/](public/), never private keys.

Certificates have a private lab CA, server DNS SAN `radius.wpa2-lab.test`, appropriate
server/client EKUs and real validity dates. The server uses TLS 1.2 for reproducible
initial EAP interoperability. Legacy inner methods are lab coverage, not a production
security recommendation.

## Configure the ASUS Enterprise SSID on the existing LAN

Keep a working management connection and record the current router configuration first.
The actual Merlin UI may differ from ASUS screenshots.

The router was originally at `192.168.2.1/16` in Wireless router mode. With the
user's backup and approval, it now runs **Access Point mode**, verified after
reboot at static **`192.168.1.253/24`**, with gateway/DNS `192.168.1.254`.
Host Ethernet remains `192.168.1.58/24`. Reserve the ASUS address and the host's
existing address in the DHCP server to prevent future lease conflicts or changes.
The 2.4 GHz test SSID now uses WPA2-Enterprise/AES and RADIUS at
`192.168.1.58:1812`; 5 GHz settings remain unchanged.

1. If the ASUS already provides this LAN, preserve its operating mode and addresses.
   Otherwise use the spare ASUS in **Access Point / bridge mode**, not AiMesh.
2. For this spare router, connect an existing-LAN router/switch port to the ASUS
   **WAN** port first. Then use **Administration > Operation Mode > Access Point(AP)**
   and obtain its management address from the existing DHCP service. Do not merge
   LAN ports while the ASUS is still running a competing DHCP server.
   Switching mode will temporarily disconnect its Wi-Fi clients; reconnect afterward.
   These mode/address changes have now been applied and verified on this router.
3. Keep the existing gateway/DHCP service. Leave host Ethernet at `192.168.1.58`.
4. Confirm the ASUS management address on `192.168.1.0/24`, using its current
   address or an existing DHCP reservation. Do not guess an unused address.
5. Set that confirmed address in the topology's **ASUS management IP** field.
   Until then, the ASUS RADIUS client is deliberately unconfigured.
6. Verify the existing host/ASUS management connectivity without moving interfaces.
7. Under **Wireless > General**, select 2.4 GHz and a unique SSID
   `MPY-Enterprise-Lab`. Choose **WPA2-Enterprise**, AES/CCMP, not Personal/mixed PSK.
8. Under **Wireless > RADIUS Setting**, enter server `192.168.1.58`, port `1812`,
   and the private `radius_secret`. Apply.
9. Do not add WAN port forwarding or advertise this subnet through Tailscale.

The services now use the existing-LAN binding. For subsequent setup, confirm the
ASUS address and appropriate ingress restrictions, then start that binding:

```sh
docker --context desktop-linux compose --env-file local/compose.env down
python3 scripts/prepare.py --mode peap
docker --context desktop-linux compose --env-file local/compose.env up -d radius http
docker --context desktop-linux compose --env-file local/compose.env ps
curl --fail http://192.168.1.58:8080/
```

Allow only the lab router's ingress to UDP 1812 on the lab interface, using the
host's existing firewall conventions. Allow lab clients to TCP 8080 for verification.
Do not expose RADIUS on the WAN or all host interfaces. UDP 1813/accounting is not
needed for these authentication checks.

### Docker Desktop UDP source translation

The server trusts exact addresses, not a broad Docker subnet. Its initial clients
are localhost, the internal test client at `172.30.77.3`, and the ASUS management
address once confirmed.
Docker Desktop may translate the source of a real router request.

If the phone fails and RADIUS logs report an unknown client:

```sh
docker --context desktop-linux compose --env-file local/compose.env logs --tail 30 radius
```

Determine the **actual observed** proxy address. Only then run:

```sh
python3 scripts/prepare.py --mode peap --proxy-ip <observed-IPv4-address>
docker --context desktop-linux compose --env-file local/compose.env \
  up -d --force-recreate radius
```

That address is persisted for subsequent profile changes. Keep the router-only host
ingress restriction, because a proxy address alone cannot identify the original NAS.
A local/internal EAP success is not evidence that real router UDP reaches the server.

## Independent local Wi-Fi verification

```sh
python3 scripts/verify_wifi.py
```

This creates a temporary NetworkManager PEAP/MSCHAPv2 profile with the lab CA and
server-domain validation. It checks association and DHCP, then forces LAN and HTTPS
requests through the physical Wi-Fi interface, not Ethernet or loopback. The previous
Wi-Fi profile is restored and the temporary profile deleted even if verification fails.
Results are saved in [results/wifi.json](results/wifi.json).

The local verification passed, and Windows 11 also connected using the test login.
RADIUS information belongs on the ASUS authenticator, not the client. Android is
optional when this independent local verification succeeds.

## Optional Android 14 verification

First obtain the public CA from [public/ca.pem](public/ca.pem), via USB or
`http://192.168.1.58:8080/ca.pem`. Verify its fingerprint locally:

```sh
openssl x509 -in public/ca.pem -noout -fingerprint -sha256 -subject -dates
```

On the phone (labels vary by manufacturer):

1. **Security & privacy > More security settings > Encryption & credentials >
   Install a certificate > Wi-Fi certificate**. Install the public CA and name it
   `MicroPython WPA2 Lab`.
2. Add/join `MPY-Enterprise-Lab`.
3. EAP method: **PEAP**. Phase 2: **MSCHAPV2**.
4. CA certificate: the installed lab CA. Domain: **`radius.wpa2-lab.test`**.
   Android no longer offers "Do not validate" for new TLS-based Enterprise profiles.
5. Identity/password: private `username`/`password`. Anonymous identity: `anonymous`.
6. Confirm an existing-LAN DHCP address, open `http://192.168.1.58:8080/`,
   and separately test internet.
7. Correlate the phone attempt with RADIUS authentication evidence. An IP or web page
   alone does not prove the intended EAP method.
8. Verify incorrect password and incorrect domain/untrusted CA are rejected.
   Forget/recreate the profile or otherwise eliminate cached sessions between tests.
9. Restore the correct profile. Report the observed outcome before firmware diagnosis.

For detailed local debugging, run only the lab service in foreground debug mode:

```sh
docker --context desktop-linux compose --env-file local/compose.env stop radius
docker --context desktop-linux compose --env-file local/compose.env rm -f radius
docker --context desktop-linux compose --env-file local/compose.env run \
  --rm --service-ports radius -X
```

Raw debug logs may contain credentials and derived keys. Do not publish them.
Exit debug mode and restore `up -d radius` afterward.

## Firmware and existing test integration

The physical lab has been verified from Windows and Linux. All five full-feature
board images have been built and flashed. The authoritative, continuously updated
results are in [the hardware test report](results/hardware-status.md); compilation
and flashing are not substitutes for passing runtime tests.

- Identify each chip, flash size and exact serial identity. The owner waived backups
  for these five disposable test devices; do not perform full-chip erase or format.
- Use repository-supported ESP-IDF **v5.5.5**, initially with `espressif/idf:v5.5.5`.
- Build `mpy-cross`; use lab-only `BOARD_DIR` overlays rather than editing production defaults.
- Build default, Enterprise-enabled, and experimental-TLS-enabled profiles separately:
  `MICROPY_PY_NETWORK_WPA_ENTERPRISE=1`, with
  `MICROPY_PY_NETWORK_WPA_ENTERPRISE_EAP_TLS_EXPERIMENTAL=1` only in the TLS profile.
- Build in Docker Desktop but flash/test via host USB; do not assume Desktop USB passthrough.
- Check firmware fits its application partition. Add IDF v5.3 compile checks only for supported targets.
- Add focused validation tests to the existing `tests/ports/esp32` runner and physical
  integration tests alongside `tests/multi_wlan`, using `run-multitests.py` with a CPython host
  endpoint and serial board. These are real radio/data-path tests, not the backend suite.
- Use `mpflash` first. If programming or verification fails, use direct `esptool`
  with the same board-matched image, exact port and build-recorded flash offset.
  Do not guess offsets or erase the whole chip. A reconnect failure after a
  hash-verified write is not a reason to repeat an already verified flash.

Build helpers (the profiles preserve production defaults):

```sh
python3 scripts/build_firmware.py --board ESP32_GENERIC_C6 --profile tls
python3 scripts/build_firmware.py --board ESP32_GENERIC_C6 --profile enterprise
python3 scripts/build_firmware.py --board ESP32_GENERIC_C6 --profile default
```

Builds and identity manifests remain in ignored [builds/](builds/). The helper generates
private, out-of-tree board overrides and never embeds Wi-Fi credentials in firmware.
Host flashing/test dependencies are isolated under `local/firmware-env`:

```sh
uv venv --python /usr/bin/python3 local/firmware-env
uv pip install --python local/firmware-env/bin/python -r requirements-tools.txt
```

The firmware driver resolves `mpremote` from `PATH` and requires exactly version
1.29.0 before opening a board. Put `local/firmware-env/bin` first on `PATH` when
another active environment supplies a different version:

```sh
PATH="$PWD/local/firmware-env/bin:$PATH" \
  local/firmware-env/bin/python scripts/run_firmware_tests.py --help
```

The explicit version check avoids the C3 raw-REPL regression reproduced with
development `mpremote 1.30.0rc0.post128`.

- Keep test credentials/certificates out of tracked fixtures. Missing lab hardware is a
  normal explicit skip in ordinary test runs, but prevents a full-coverage lab success claim.

Use the current binding, not the older `eap_connect()` PR-body example:

```python
import network

wlan = network.WLAN(network.WLAN.IF_STA)
wlan.active(True)
with open("ca.pem", "rb") as certificate:
    ca = certificate.read()
wlan.connect(
    "MPY-Enterprise-Lab",
    min_sec=wlan.SEC_WPA2_ENT,
    eap_method=wlan.EAP_PEAP,
    username=username,
    password=password,
    identity="anonymous",
    ca_cert=ca,
)
```

The current C binding expects PEM **contents**, although current PR docs label these
arguments as filenames. Set the board RTC from current host UTC before TLS authentication;
do not disable time validation as the standard workaround.

The two new MicroPython tests serve different purposes:

- `tests/ports/esp32/esp32_validate_eap.py` checks twelve invalid API
  configurations and the experimental-TLS argument gate. Expected exceptions are
  the success criterion; no AP or RADIUS server is required.
- `tests/multi_wlan/enterprise.py` runs a CPython TCP server and one MicroPython
  station. The selected EAP method must connect within thirty seconds and exchange
  checked data in both directions. Its private device configuration selects the
  method, certificates, clock and case; one pass covers only that case/trial.

Negative cases first require a valid connection, then test explicit rejection
of a wrong password, untrusted CA, wrong encrypted-key password or expired clock.
Lifecycle cases test reconnecting and restoring correct credentials after rejection.
If the valid baseline cannot connect, the negative case is incomplete, not a proven
authentication rejection.

On C6, traditional encrypted PEM succeeds with the same key/password for which
encrypted PKCS8 currently fails. Preserve these as separate results:

```sh
local/firmware-env/bin/python scripts/run_firmware_tests.py \
  --serial /dev/ttyACM0 --board ESP32_GENERIC_C6 --skip-args \
  --eap-modes tls-encrypted --encrypted-key-format traditional --repeat 1
```

Required physical coverage includes PWD; PEAP; TTLS EAP/MSCHAPv2/MSCHAP/PAP/CHAP;
TLS plain/encrypted key, optional parameters and failure cases; certificate/time behavior;
reconnect/reboot/credential changes; Personal/Enterprise transitions; security minimum and
BSSID behavior; all C5 band modes on the ASUS dual-band SSID; and WPA3/transition/PMF on
the deferred additional AP. Use ten fresh-EAP trials per applicable mode with a 30-second
connection deadline, distinguishing cache-assisted reconnects. Keep output compatible with
the existing multitest runner's ten-second progress expectation.

### One authoritative report after every run

[results/hardware-status.md](results/hardware-status.md) separates core PR results
from **EXPERIMENTAL EAP-TLS results**, which are informative and non-blocking for
this PR. Each section has its own matrix, history and complete failure details;
the optional TLS identity-fix diff is retained in the experimental section.
The core matrix has separate Default, Enterprise-only and EAP-TLS Experimental rows for each
board. Build-only profiles remain `-`; physical results belong only to the
EAP-TLS Experimental profile currently flashed on the board.
Argument and general regression evidence remain in run history rather than the
core summary matrix. The experimental summary still separates the three TLS
argument checks. The unhelpful USB kernel-history log is excluded from report
rendering, without deleting the original diagnostic artifact.

The firmware driver uploads private fixtures with explicitly scoped `mpremote`,
invokes the existing MicroPython runners, retains each invocation in a unique
directory, and regenerates the report after success, failure or timeout:

```sh
local/firmware-env/bin/python scripts/run_firmware_tests.py \
  --serial /dev/ttyACM0 --board ESP32_GENERIC_C6 --skip-args \
  --eap-modes peap ttls-eap ttls-mschapv2 ttls-mschap ttls-pap ttls-chap tls --repeat 1
```

Use `--repeat 10 --keep-going` for the agreed reliability batch: every requested
trial is retained even after a failure, and the command still fails if any trial
fails. The report aggregates the whole latest batch rather than hiding failures
behind its last successful trial. `--case wrong-password`, `wrong-ca`,
`wrong-key-password`, `expired-time`, `reconnect` or `credential-change` selects
an additional case; use only applicable EAP modes.

The suite driver supports Enterprise-only and EAP-TLS Experimental firmware.
Use `--profile` to run only one profile, repeat it to select both, or omit it
to run every configured profile.
The driver uses mpflash for board discovery and its Python flashing API for
board-scoped programming of the exact retained local image, without downloading
or selecting cached release firmware. mpflash selects the chip-specific flash
offset and baud rate and handles bootloader entry and retries through its esptool
backend. Its initial cross-board gate runs the ESP32 Enterprise argument
validation followed by positive physical tests for PWD, PEAP, and all supported
TTLS phase-2 methods. It then runs PEAP wrong-password, wrong-CA, reconnect,
and credential-change cases. Every successful connection verifies
bidirectional TCP data. The report is refreshed after every board.
It never requests a full erase or filesystem format. The tested version is
`mpflash 1.29.3`, required both in the suite's Python environment and on PATH
(install `requirements-tools.txt` into that environment). Older versions contain the C3 USB re-enumeration defect
encountered in this lab:

```sh
PATH="$PWD/local/firmware-env/bin:$PATH" \
  local/firmware-env/bin/python scripts/run_suite.py \
  --profile eap-tls --repeat 1
```

The suite uses `mpflash list --json` to actively identify all connected
supported boards. It opens candidate serial devices to identify them. To
override detection, repeat `--device BOARD=DEVICE` for each explicitly selected
board. Physical tests remain globally sequential. Use `--repeat 10` for the
reliability batch.

Use only the currently verified port belonging to that board. Run all multi-tests
globally sequentially after single-board workers release their ports. Do not
change RADIUS profiles or run discovery/fixture jobs concurrently with a multi-test.
The server enables all configured EAP methods; PWD clients can negotiate PWD while
the default remains PEAP. Any server-profile change must still be coordinated.
The suite holds a process lock for its complete run and the global hardware lock
while discovering or flashing. The firmware-test driver holds the same hardware
lock across preparation and tests. A concurrent suite, flash or test is rejected
before opening a device. Direct diagnostics/runners must still respect the same
scheduling barrier.

For independently invoked runners, preserve stdout/stderr, the exact command,
firmware identity/hash and `_results.json`, then run the updater immediately,
including when the runner exits unsuccessfully:

```sh
local/firmware-env/bin/python scripts/update_hardware_report.py
local/firmware-env/bin/python -m unittest discover -s tests -p test_hardware_report.py -v
```

If a runner aborts before `_results.json`, preserve a `failure-catalog.json` under
its board result directory with a `failures` list containing the phase, exact
command, exit status, log path and failure detail. Never place credentials or
private-key contents in these artifacts. A stopped/cancelled invocation also
requires an explicit aborted record and report update.

## Editable infrastructure canvas

Source: [.github/extensions/micropython-wpa2-network](.github/extensions/micropython-wpa2-network).
Scope: **workspace**. Canvas ID: `micropython-wpa2-network`.
Actions: `get_topology`, `update_topology`.

Use **WPA2-Lab as the chat's workspace root**, then reload extensions and open the canvas.
Adding this folder to a multi-root editor workspace did not make it discoverable from
the current MicroPython-root chat. Runtime activation is therefore still pending.
Do not copy the extension into another scope to bypass that selection.

The canvas starts on first use. It edits [topology.json](topology.json) atomically,
checks saved revisions and excluded subnets, and exposes planned/verified/blocked status.
Changing the design **does not** configure real networking. Reload saved state after
agent edits; recheck routes before applying any design.
The current Compose template uses ports 1812/8080; preparation rejects other design
ports until the deployment template is explicitly updated.

The UI was independently exercised in a temporary browser preview: conflicting-route
edits were rejected, an SSID edit was saved, and reloading retained the saved state.
This does not substitute for the still-pending Copilot canvas discovery/open/action checks.

Validation:

```sh
python3 -m unittest discover -s tests -v
node --check .github/extensions/micropython-wpa2-network/extension.mjs
node --test .github/extensions/micropython-wpa2-network/topology.test.mjs
```

On this host, Node CLI was absent; the syntax and six canvas tests were run successfully
with VS Code's bundled Node using
`ELECTRON_RUN_AS_NODE=1 /snap/code/current/usr/share/code/code` in place of `node`.
The four Python route-protection tests pass.

## Stop, rollback and troubleshooting

```sh
docker --context desktop-linux compose --env-file local/compose.env down
```

This stops only this Compose project and preserves the private generated files.
Restore the saved ASUS Wi-Fi configuration when retiring the lab. Host Ethernet,
gateway, DHCP and Tailscale settings are unchanged. Remove only the phone's lab
certificate/profile, not unrelated credentials.
Remove only specifically named local lab secrets if deliberately regenerating the PKI.

Docker Desktop was repaired by backing up
`~/.docker/desktop/settings-store.json` to its `.pre-wpa2-lab` sibling, stopping Desktop,
removing only the stale `NetworkType: gvisor` override, and restarting with the Linux
default. The API and containers then recovered; no images/volumes were reset.
Do not restore the stale override unless investigating that exact configuration.

Host `sudo -A` installation of client tools could not run because the askpass helper was
unavailable. The client-image build is the tested alternative; no host packages were installed.

References: [ASUS RADIUS setup](https://rog.asus.com/us/support/faq/1000813/),
[FreeRADIUS image](https://hub.docker.com/r/freeradius/freeradius-server/),
[Android Enterprise trust](https://developer.android.com/guide/topics/connectivity/wifi-enterprise),
[ESP-IDF Docker builds](https://docs.espressif.com/projects/esp-idf/en/v5.5.5/esp32/api-guides/tools/idf-docker-image.html).
