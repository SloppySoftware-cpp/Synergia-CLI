"""Onboarding packages: installer scripts, the agent, and copyable commands.

Installers are templates in telemetry/setup/. Placeholders are filled per
request. A personalised script may embed a short-lived, single-use enrollment
token; it never contains admin or viewer keys or a reporter credential.
"""
import hashlib
import re
from pathlib import Path

from .config import settings

SETUP_DIR = Path(__file__).resolve().parents[2] / "telemetry" / "setup"
AGENT = SETUP_DIR / "synergia-quota-agent.py"
INSTALLERS = {"linux": SETUP_DIR / "install.sh", "macos": SETUP_DIR / "install.sh",
              "windows": SETUP_DIR / "install.ps1"}
DISCLOSURE_VERSION = "2026-12-04"

_SAFE = re.compile(r"^[A-Za-z0-9._:/\-]*$")


def agent_bytes() -> bytes:
    return AGENT.read_bytes()


def agent_sha256() -> str:
    return hashlib.sha256(agent_bytes()).hexdigest()


def render_installer(os_name: str, server: str | None = None, token: str = "") -> str:
    server = (server or settings.public_ingest_url).rstrip("/")
    # Values are interpolated into shell/PowerShell string literals: allow only
    # characters that cannot break out of quoting.
    if not _SAFE.match(server) or not re.match(r"^[A-Za-z0-9_.\-]*$", token):
        raise ValueError("unsafe characters in server URL or token")
    text = INSTALLERS[os_name].read_text(encoding="utf-8")
    return (text.replace("__SYNERGIA_SERVER__", server)
                .replace("__SYNERGIA_TOKEN__", token)
                .replace("__SYNERGIA_AGENT_SHA256__", agent_sha256()))


def commands(server: str | None = None, token: str = "") -> dict:
    """Copyable one-line commands. The token, if given, is single use and short-lived."""
    server = (server or settings.public_ingest_url).rstrip("/")
    tok = token or "<ENROLLMENT_TOKEN>"
    posix = (f"curl -fsSL {server}/ingest/v1/install.sh -o synergia-install.sh && "
             f"SYNERGIA_ENROLL_TOKEN='{tok}' bash synergia-install.sh install --server {server}")
    win = (f"iwr {server}/ingest/v1/install.ps1 -OutFile synergia-install.ps1; "
           f"$env:SYNERGIA_ENROLL_TOKEN='{tok}'; "
           f"powershell -NoProfile -ExecutionPolicy Bypass -File .\\synergia-install.ps1 install -Server {server}")
    return {"linux": posix, "macos": posix, "windows": win}


def tunnel_command(ssh_user: str = "YOUR_SSH_USER") -> str:
    port = settings.public_ingest_url.rsplit(":", 1)[-1].split("/")[0]
    return f"ssh -N -L 127.0.0.1:{port}:127.0.0.1:8787 {ssh_user}@192.168.70.32"


def instructions(os_name: str) -> list[str]:
    tunnel = settings.public_ingest_url.startswith(("http://127.0.0.1", "http://localhost"))
    steps = []
    if tunnel:
        steps.append("Pilot network path: open the SSH tunnel to the Synergia server in a separate terminal "
                     "and keep it open while installing (see the tunnel command).")
    steps += [
        "Sign in to Claude Code with your own work account: run `claude`, then `/login` if needed.",
        "Run the installation command below in a normal (non-administrator) terminal."
        if os_name != "windows" else
        "Run the installation command below in a normal (non-administrator) PowerShell window.",
        "Read the monitoring disclosure and type YES to authorize collection.",
        "Wait for 'Installation complete'. The installer sends a first quota report and checks telemetry.",
        "Restart any open Claude Code sessions so they pick up the telemetry settings.",
    ]
    return steps
