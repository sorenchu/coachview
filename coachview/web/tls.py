"""HTTPS for the web server with a local certificate authority (uses the `openssl` command).

Safari only gives a page the microphone (for dictation) over HTTPS. `ensure_certificates()`
creates, in `<data dir>/tls`:

* `coachview-ca.crt` / `.key`: a certificate authority of this server, valid 10 years. It is
  installed once on the iPad (it is served at /ca.crt) and trusted in Settings.
* `server.crt` / `.key`: the server's certificate, signed by that authority, for its LAN
  addresses and names. iOS accepts at most 825 days; it is renewed before it expires, and
  whenever the addresses change, without having to install anything again on the iPad.
"""

import ipaddress
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

CA_NAME = "coachview-ca"
SERVER_DAYS = 800        # iOS rejects server certificates valid for more than 825 days
CA_DAYS = 3650
RENEW_BEFORE_DAYS = 30


class TlsError(RuntimeError):
    pass


def default_hosts(addresses=()) -> list[str]:
    """Names and addresses the iPad may use to reach this machine."""
    name = socket.gethostname()
    hosts = {"localhost", "127.0.0.1", name, f"{name}.local", *addresses}
    return sorted(h for h in hosts if h)


def _openssl(*args, cwd=None):
    openssl = shutil.which("openssl")
    if openssl is None:
        raise TlsError("Falta el programa openssl (sudo apt install openssl)")
    result = subprocess.run([openssl, *args], cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise TlsError(f"openssl {args[0]}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def _san(hosts) -> str:
    entries = []
    for host in hosts:
        try:
            ipaddress.ip_address(host)
            entries.append(f"IP:{host}")
        except ValueError:
            entries.append(f"DNS:{host}")
    return ",".join(entries)


def _create_ca(folder: Path):
    config = folder / "ca.cnf"
    config.write_text(
        "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=v3\n"
        "[dn]\nCN=CoachView (autoridad local)\nO=CoachView\n"
        "[v3]\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\n")
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes", "-days", str(CA_DAYS),
             "-keyout", f"{CA_NAME}.key", "-out", f"{CA_NAME}.crt", "-config", "ca.cnf", cwd=folder)
    config.unlink()
    (folder / f"{CA_NAME}.key").chmod(0o600)


def _create_server(folder: Path, hosts):
    extensions = folder / "server.ext"
    extensions.write_text(
        "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        f"extendedKeyUsage=serverAuth\nsubjectAltName={_san(hosts)}\n")
    _openssl("req", "-newkey", "rsa:2048", "-sha256", "-nodes", "-keyout", "server.key", "-out", "server.csr",
             "-subj", f"/CN={hosts[0] if hosts else 'coachview'}/O=CoachView", cwd=folder)
    _openssl("x509", "-req", "-in", "server.csr", "-CA", f"{CA_NAME}.crt", "-CAkey", f"{CA_NAME}.key",
             "-CAcreateserial", "-days", str(SERVER_DAYS), "-sha256", "-extfile", "server.ext",
             "-out", "server.crt", cwd=folder)
    for name in ("server.csr", "server.ext"):
        (folder / name).unlink(missing_ok=True)
    (folder / "server.key").chmod(0o600)
    (folder / "server.json").write_text(json.dumps({"hosts": list(hosts), "created": time.time()}))


def _server_valid(folder: Path, hosts) -> bool:
    try:
        info = json.loads((folder / "server.json").read_text())
    except (OSError, ValueError):
        return False
    if not (folder / "server.crt").exists() or not (folder / "server.key").exists():
        return False
    if set(info.get("hosts", [])) != set(hosts):
        return False
    age_days = (time.time() - info.get("created", 0)) / 86400
    return age_days < SERVER_DAYS - RENEW_BEFORE_DAYS


def ensure_certificates(folder, hosts) -> tuple[Path, Path, Path]:
    """(CA certificate, server certificate, server key), created or renewed as needed."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    hosts = sorted(set(hosts))
    if not (folder / f"{CA_NAME}.crt").exists() or not (folder / f"{CA_NAME}.key").exists():
        _create_ca(folder)
        for name in ("server.crt", "server.key", "server.json"):
            (folder / name).unlink(missing_ok=True)
    if not _server_valid(folder, hosts):
        _create_server(folder, hosts)
    return folder / f"{CA_NAME}.crt", folder / "server.crt", folder / "server.key"
