#!/usr/bin/env python3
"""Validate the existing LAN and prepare private RADIUS, PKI and client fixtures.

This writes lab configuration but does not configure host interfaces or the AP.
"""

import argparse
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "freeradius/freeradius-server:3.2.11@sha256:41846934e7c38c17ac43be6a9e66413849a63d76d6457c1683822063f8392219"
MODES = ("pwd", "peap", "ttls-eap", "ttls-mschapv2", "ttls-mschap", "ttls-pap", "ttls-chap", "tls", "tls-encrypted")


def run(arguments: list[str]) -> bytes:
    """Run a command, returning stdout bytes and raising on failure."""
    result = subprocess.run(arguments, check=True, capture_output=True)
    return result.stdout


def route_check(topology: dict) -> None:
    """Reject route/network conflicts and require the selected LAN on eno1."""
    lab = ipaddress.ip_network(topology["lab"]["subnet"], strict=True)
    container = ipaddress.ip_network("172.30.77.0/24")
    if not lab.is_private or lab.overlaps(container):
        raise ValueError("Use a private LAN that does not overlap the container network")
    excluded = [(item["cidr"], item["reason"]) for item in topology["excludedSubnets"]]
    routes = json.loads(run(["ip", "-j", "-4", "route", "show", "table", "all"]))
    attached = False
    for route in routes:
        prefix = route.get("dst")
        if prefix and prefix != "default":
            physical = route.get("dev") != "tailscale0" and route.get("table") != 52
            reserved = ipaddress.ip_network(prefix, strict=False)
            if physical:
                # Reusing a connected LAN is intentional; VPN/Docker overlaps are not.
                if route.get("protocol") == "kernel" and route.get("scope") == "link" and lab.subnet_of(reserved):
                    if prefix == str(lab) and route.get("dev") == "eno1" and route.get("prefsrc") == topology["lab"]["host"]:
                        attached = True
                    continue
                if route.get("type") in ("local", "broadcast") and reserved.network_address in lab:
                    continue
            excluded.append((prefix, "current host route"))
    networks = [
        json.loads(line) for line in run(["docker", "--context", "desktop-linux", "network", "ls", "--format", "json"]).splitlines()
    ]
    for network in networks:
        details = json.loads(run(["docker", "--context", "desktop-linux", "network", "inspect", network["ID"]]))[0]
        for config in details["IPAM"].get("Config") or []:
            prefix = config.get("Subnet")
            if prefix and ":" not in prefix:
                reason = "lab container network" if network["Name"] == "micropython-wpa2-lab_lab" else "current Docker network"
                excluded.append((prefix, reason))
    for prefix, reason in excluded:
        reserved = ipaddress.ip_network(prefix, strict=False)
        if lab.overlaps(reserved):
            raise ValueError(f"Lab LAN overlaps {prefix} ({reason})")
        if container.overlaps(reserved) and not (reserved == container and reason == "lab container network"):
            raise ValueError(f"Container network overlaps {prefix} ({reason})")
    for field in ("gateway", "host"):
        address = ipaddress.ip_address(topology["lab"][field])
        if address not in lab or address in (lab.network_address, lab.broadcast_address):
            raise ValueError(f"{field} is not a usable lab LAN address")
    if topology["lab"]["gateway"] == topology["lab"]["host"]:
        raise ValueError("Router and host need distinct addresses")
    if not attached:
        raise ValueError("The selected LAN and host IP must already be connected on eno1; this lab does not configure host interfaces")
    ap = topology["lab"]["ap"]
    if ap is not None:
        address = ipaddress.ip_address(ap)
        if address not in lab or address in (lab.network_address, lab.broadcast_address) or ap == topology["lab"]["host"]:
            raise ValueError("ASUS must have a distinct usable address on the existing LAN")


def private_write(path: Path, content: str) -> None:
    """Write text with owner-only read/write permissions."""
    path.write_text(content)
    path.chmod(0o600)


def ensure_traditional_client_key(directory: Path, key_password: Path) -> None:
    """Create the traditional encrypted PEM variant without replacing the PKCS8 key."""
    encrypted = directory / "client-encrypted-traditional.key"
    if not encrypted.exists():
        run(["openssl", "rsa", "-in", str(directory / "client.key"), "-traditional", "-aes256",
             "-passout", f"file:{key_password}", "-out", str(encrypted)])
        encrypted.chmod(0o600)


def generate_certificates(directory: Path, domain: str, key_password: Path) -> None:
    """Create or verify reusable lab PKI, rejecting partially generated credentials."""
    marker = directory / "client-encrypted.key"
    if marker.exists():
        run(["openssl", "verify", "-purpose", "sslserver", "-verify_hostname", domain, "-CAfile", str(directory / "ca.pem"), str(directory / "server.pem")])
        run(["openssl", "verify", "-purpose", "sslclient", "-CAfile", str(directory / "ca.pem"), str(directory / "client.pem")])
        ensure_traditional_client_key(directory, key_password)
        return
    if (directory / "ca.key").exists():
        raise ValueError("Partial certificate generation exists; inspect local/raddb/certs before retrying")
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1825",
         "-subj", "/CN=MicroPython WPA2 Lab CA", "-keyout", str(directory / "ca.key"), "-out", str(directory / "ca.pem"),
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign"])
    for name, purpose in (("server", "serverAuth"), ("client", "clientAuth")):
        subject = domain if name == "server" else "mpy-lab-client"
        run(["openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={subject}",
             "-keyout", str(directory / f"{name}.key"), "-out", str(directory / f"{name}.csr")])
        extensions = "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        extensions += f"extendedKeyUsage={purpose}\n"
        if name == "server":
            extensions += f"subjectAltName=DNS:{domain}\n"
        extension_file = directory / f"{name}.ext"
        extension_file.write_text(extensions)
        run(["openssl", "x509", "-req", "-in", str(directory / f"{name}.csr"), "-CA", str(directory / "ca.pem"),
             "-CAkey", str(directory / "ca.key"), "-CAcreateserial", "-days", "365",
             "-extfile", str(extension_file), "-out", str(directory / f"{name}.pem")])
    run(["openssl", "pkey", "-in", str(directory / "client.key"), "-aes-256-cbc", "-passout", f"file:{key_password}",
         "-out", str(marker)])
    run(["openssl", "pkcs12", "-export", "-in", str(directory / "client.pem"), "-inkey", str(directory / "client.key"),
         "-certfile", str(directory / "ca.pem"), "-passout", f"file:{key_password}", "-out", str(directory / "android-client.p12")])
    for path in directory.glob("*.key"):
        path.chmod(0o600)
    ensure_traditional_client_key(directory, key_password)


def eap_configuration(mode: str) -> str:
    """Render the RADIUS EAP module with the selected default authentication method."""
    default = "ttls" if mode.startswith("ttls-") else "tls" if mode.startswith("tls") else mode
    # Disable server TLS resumption so cached sessions cannot mask authentication failures.
    return f"""eap {{
    default_eap_type = {default}
    timer_expire = 60
    ignore_unknown_eap_types = no
    tls-config tls-common {{
        private_key_file = ${{certdir}}/server.key
        certificate_file = ${{certdir}}/server.pem
        ca_file = ${{certdir}}/ca.pem
        tls_min_version = "1.2"
        tls_max_version = "1.2"
        fragment_size = 1024
        cache {{
            enable = no
        }}
    }}
    tls {{
        tls = tls-common
    }}
    peap {{
        tls = tls-common
        default_eap_type = mschapv2
        virtual_server = "inner-tunnel"
    }}
    ttls {{
        tls = tls-common
        default_eap_type = mschapv2
        virtual_server = "inner-tunnel"
    }}
    pwd {{
        group = 19
        server_id = "radius.wpa2-lab.test"
        virtual_server = "inner-tunnel"
    }}
    mschapv2 {{
    }}
}}
"""


def supplicant_configuration(mode: str, credentials: dict, domain: str) -> str:
    """Render a private eapol_test profile for the chosen method and server domain."""
    certdir = "/lab/local/raddb/certs"
    eap = "TTLS" if mode.startswith("ttls-") else "TLS" if mode.startswith("tls") else mode.upper()
    lines = ["network={", "    key_mgmt=WPA-EAP", f"    eap={eap}", f'    identity="{credentials["username"]}"']
    if mode != "pwd":
        lines += [f'    ca_cert="{certdir}/ca.pem"', f'    domain_suffix_match="{domain}"']
    if mode.startswith("tls"):
        key = "client-encrypted.key" if mode == "tls-encrypted" else "client.key"
        lines += [f'    client_cert="{certdir}/client.pem"', f'    private_key="{certdir}/{key}"']
        if mode == "tls-encrypted":
            lines.append(f'    private_key_passwd="{credentials["key_password"]}"')
    else:
        lines.append(f'    password="{credentials["password"]}"')
        if mode != "pwd":
            lines.append('    anonymous_identity="anonymous"')
        if mode == "peap":
            lines.append('    phase2="auth=MSCHAPV2"')
        elif mode.startswith("ttls-"):
            # Inner EAP uses autheap; non-EAP TTLS phase-2 methods use auth.
            phase = mode.removeprefix("ttls-")
            method = "autheap=MSCHAPV2" if phase == "eap" else f"auth={phase.upper()}"
            lines.append(f'    phase2="{method}"')
    return "\n".join(lines + ["}", ""])


def main() -> None:
    """Validate topology and prepare private fixtures without deploying network changes."""
    parser = argparse.ArgumentParser(description="Prepare private RADIUS fixtures and validate lab routes; does not change host/router networking.")
    parser.add_argument("--mode", choices=MODES, default="peap")
    parser.add_argument("--check-routes", action="store_true")
    parser.add_argument("--proxy-ip", type=ipaddress.IPv4Address, help="Only an observed Docker UDP proxy source; never an arbitrary CIDR")
    args = parser.parse_args()
    topology = json.loads((ROOT / "topology.json").read_text())
    if topology["lab"]["radiusPort"] != 1812 or topology["lab"]["httpPort"] != 8080:
        raise ValueError("This Compose template uses UDP 1812 and HTTP 8080; update it explicitly before deploying different design ports")
    route_check(topology)
    print("Route check passed for lab LAN and container subnet")
    if args.check_routes:
        return
    os.umask(0o077)
    local = ROOT / "local"
    local.mkdir(exist_ok=True, mode=0o700)
    credentials_file = local / "credentials.json"
    if credentials_file.exists():
        credentials = json.loads(credentials_file.read_text())
    else:
        credentials = {"username": "mpy", "password": secrets.token_hex(16), "radius_secret": secrets.token_hex(24), "key_password": secrets.token_hex(16)}
        private_write(credentials_file, json.dumps(credentials, indent=2) + "\n")
    raddb = local / "raddb"
    if not raddb.exists():
        archive = run(["docker", "--context", "desktop-linux", "run", "--rm", "--entrypoint", "tar", IMAGE, "-C", "/etc/raddb", "-cf", "-", "."])
        raddb.mkdir(mode=0o700)
        with tarfile.open(fileobj=io.BytesIO(archive)) as contents:
            contents.extractall(raddb, filter="data")
        shutil.rmtree(raddb / "certs")
        (raddb / "certs").mkdir(mode=0o700)
    key_password = local / "key-password.txt"
    daemon_file = raddb / "radiusd.conf"
    daemon = daemon_file.read_text()
    daemon, changed = re.subn(
        r"(?m)^(\s*)(user|group)\s*=\s*freerad\s*$",
        r"\1# \2 supplied by the non-root Docker user mapping",
        daemon,
    )
    if changed not in (0, 2) or (changed == 0 and daemon.count("supplied by the non-root Docker user mapping") != 2):
        raise ValueError("Unexpected RADIUS user/group configuration; inspect radiusd.conf")
    if not all(re.search(rf"(?m)^[ \t]*{field}[ \t]*=[ \t]*no[ \t]*$", daemon) for field in ("auth_badpass", "auth_goodpass")):
        raise ValueError("Authentication logging must not include passwords")
    daemon, changed = re.subn(r"(?m)^([ \t]*)auth[ \t]*=[ \t]*(?:yes|no)[ \t]*$", r"\1auth = yes", daemon)
    if changed != 1:
        raise ValueError("Unexpected RADIUS authentication logging configuration")
    private_write(daemon_file, daemon)
    private_write(key_password, credentials["key_password"])
    generate_certificates(raddb / "certs", topology["lab"]["domain"], key_password)
    if not (raddb / "certs/untrusted.pem").exists():
        run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "365",
             "-subj", "/CN=Untrusted Negative-Test CA", "-keyout", str(raddb / "certs/untrusted.key"),
             "-out", str(raddb / "certs/untrusted.pem")])
        (raddb / "certs/untrusted.key").chmod(0o600)
    private_write(raddb / "mods-available/eap", eap_configuration(args.mode))
    private_write(raddb / "mods-config/files/authorize", f'{credentials["username"]} Cleartext-Password := "{credentials["password"]}"\n')
    clients = {"labtools": "172.30.77.3", "localhost": "127.0.0.1"}
    if topology["lab"]["ap"] is not None:
        clients["asus"] = topology["lab"]["ap"]
    else:
        print("ASUS RADIUS client not configured: existing-LAN management IP is not yet confirmed")
    proxy_file = local / "proxy-ip.txt"
    if args.proxy_ip:
        private_write(proxy_file, str(args.proxy_ip))
    if proxy_file.exists():
        clients["observed_desktop_proxy"] = str(ipaddress.IPv4Address(proxy_file.read_text().strip()))
    private_write(raddb / "clients.conf", "\n".join(
        f'client {name} {{\n    ipaddr = {address}\n    secret = "{credentials["radius_secret"]}"\n    require_message_authenticator = yes\n}}\n'
        for name, address in clients.items()))
    private_write(local / "compose.env", f"LAB_UID={os.getuid()}\nLAB_GID={os.getgid()}\nLAB_BIND_IP={topology['lab']['host']}\n")
    for mode in MODES:
        private_write(local / f"eap-{mode}.conf", supplicant_configuration(mode, credentials, topology["lab"]["domain"]))
    shutil.copyfile(raddb / "certs/ca.pem", ROOT / "public/ca.pem")
    (ROOT / "public/ca.pem").chmod(0o644)
    print(f"Prepared {args.mode} profile; private credentials: {credentials_file}")
    print("No router, host IP, firewall or Tailscale settings were changed")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        if isinstance(error, subprocess.CalledProcessError):
            print(error.stderr.decode(errors="replace"))
        raise SystemExit(f"Preparation failed: {error}")
