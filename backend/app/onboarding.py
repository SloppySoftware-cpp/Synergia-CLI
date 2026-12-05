"""Onboarding packages: installer scripts, the agent, and copyable commands.

Installers are templates in telemetry/setup/. Placeholders are filled per
request. Every rendered installer embeds the agent (checksum-verified) and, for
the HTTPS gateway, the pinned server certificate, so one file is all an employee
needs. A personalised setup file may embed a short-lived, single-use enrollment
token; it never contains admin or viewer keys or a reporter credential.
"""
import base64
import hashlib
import re
from pathlib import Path

from .config import settings

SETUP_DIR = Path(__file__).resolve().parents[2] / "telemetry" / "setup"
AGENT = SETUP_DIR / "synergia-quota-agent.py"
INSTALLERS = {"linux": SETUP_DIR / "install.sh", "macos": SETUP_DIR / "install.sh",
              "windows": SETUP_DIR / "install.ps1"}
DISCLOSURE_VERSION = "2026-12-04"
WINDOWS_SETUP_NAME = "Synergia-Setup.cmd"
POSIX_SETUP_NAME = "synergia-setup.sh"
PS1_MARKER = "#SYNERGIA-PS1-BEGIN"

_SAFE = re.compile(r"^[A-Za-z0-9._:/\-]*$")
_PEM = re.compile(r"^-----BEGIN CERTIFICATE-----\n[A-Za-z0-9+/=\n]+-----END CERTIFICATE-----\n?$")


def agent_bytes() -> bytes:
    return AGENT.read_bytes()


def agent_sha256() -> str:
    return hashlib.sha256(agent_bytes()).hexdigest()


def tunnel_mode(server: str | None = None) -> bool:
    server = server or settings.public_ingest_url
    return server.startswith(("http://127.0.0.1", "http://localhost"))


def trust_pem() -> str:
    """The pinned gateway certificate for installers, or '' when machines already trust it."""
    path = settings.ingest_trust_file
    if not path or not settings.public_ingest_url.startswith("https://"):
        return ""
    text = Path(path).read_text(encoding="ascii").replace("\r\n", "\n").strip() + "\n"
    if not _PEM.match(text):
        raise ValueError("SYNERGIA_INGEST_TRUST_FILE must contain exactly one PEM certificate")
    return text


def trust_sha256() -> str | None:
    pem = trust_pem()
    if not pem:
        return None
    der = base64.b64decode("".join(pem.strip().splitlines()[1:-1]))
    return hashlib.sha256(der).hexdigest()


def render_installer(os_name: str, server: str | None = None, token: str = "") -> str:
    server = (server or settings.public_ingest_url).rstrip("/")
    # Values are interpolated into shell/PowerShell string literals: allow only
    # characters that cannot break out of quoting (base64 is safe by construction).
    if not _SAFE.match(server) or not re.match(r"^[A-Za-z0-9_.\-]*$", token):
        raise ValueError("unsafe characters in server URL or token")
    text = INSTALLERS[os_name].read_text(encoding="utf-8")
    return (text.replace("__SYNERGIA_SERVER__", server)
                .replace("__SYNERGIA_TOKEN__", token)
                .replace("__SYNERGIA_AGENT_SHA256__", agent_sha256())
                .replace("__SYNERGIA_AGENT_B64__", base64.b64encode(agent_bytes()).decode())
                .replace("__SYNERGIA_TRUST_B64__", base64.b64encode(trust_pem().encode()).decode())
                .replace("__SYNERGIA_NETWORKS__", approved_networks_text()))


def approved_networks_text() -> str:
    """Approved office networks, embedded for the installer's diagnostics (not used for security)."""
    nets = ",".join(settings.gateway_allowed_cidrs)
    return nets if re.match(r"^[0-9./,:a-fA-F]*$", nets) else ""


_CMD_WRAPPER = r"""@echo off
setlocal
title Synergia monitoring setup
rem Synergia setup for Windows. Double-click to run. Runs as you, no administrator rights.
rem It shows what is collected and continues only if you type YES.
set "SYNERGIA_SETUP_FILE=%~f0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $t=[IO.File]::ReadAllText($env:SYNERGIA_SETUP_FILE); $m='#SYNERGIA'+'-PS1-BEGIN'; $i=$t.LastIndexOf($m); if ($i -lt 0) { Write-Host 'This setup file is damaged. Ask your Synergia administrator for a new one.'; exit 1 }; $f=Join-Path $env:TEMP ('synergia-setup-'+[guid]::NewGuid().ToString('N')+'.ps1'); [IO.File]::WriteAllText($f, $t.Substring($i+$m.Length).TrimStart(), (New-Object Text.UTF8Encoding $true)); $rc=1; try { & $f install; $rc=$LASTEXITCODE } finally { Remove-Item -Force -LiteralPath $f -ErrorAction SilentlyContinue }; exit $rc"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (echo Setup finished. You can close this window.) else (echo Setup did not finish. Take a screenshot of this window and send it to your Synergia administrator.)
echo.
pause
exit /b %RC%
"""


def render_package(os_name: str, token: str = "") -> tuple[str, str]:
    """One file an employee downloads and runs: (filename, content)."""
    script = render_installer(os_name, token=token)
    if os_name == "windows":
        body = _CMD_WRAPPER + PS1_MARKER + "\n" + script
        # cmd.exe expects CRLF line endings.
        return WINDOWS_SETUP_NAME, body.replace("\r\n", "\n").replace("\n", "\r\n")
    return POSIX_SETUP_NAME, script


def commands(server: str | None = None, token: str = "") -> dict:
    """Copyable commands. The token, if given, is single use and short-lived."""
    server = (server or settings.public_ingest_url).rstrip("/")
    if not tunnel_mode(server):
        # HTTPS gateway: employees run the single setup file they were given.
        return {"linux": f"bash ~/Downloads/{POSIX_SETUP_NAME}",
                "macos": f"bash ~/Downloads/{POSIX_SETUP_NAME}",
                "windows": f"Double-click {WINDOWS_SETUP_NAME} in your Downloads folder"}
    tok = token or "<ENROLLMENT_TOKEN>"
    posix = (f"curl -fsSL {server}/ingest/v1/install.sh -o synergia-install.sh && "
             f"SYNERGIA_ENROLL_TOKEN='{tok}' bash synergia-install.sh install --server {server}")
    win = (f"iwr {server}/ingest/v1/install.ps1 -OutFile synergia-install.ps1; "
           f"$env:SYNERGIA_ENROLL_TOKEN='{tok}'; "
           f"powershell -NoProfile -ExecutionPolicy Bypass -File .\\synergia-install.ps1 install -Server {server}")
    return {"linux": posix, "macos": posix, "windows": win}


def tunnel_command(ssh_user: str = "YOUR_SSH_USER") -> str | None:
    if not tunnel_mode():
        return None
    port = settings.public_ingest_url.rsplit(":", 1)[-1].split("/")[0]
    return f"ssh -N -L 127.0.0.1:{port}:127.0.0.1:8787 {ssh_user}@192.168.70.32"


def instructions(os_name: str) -> list[str]:
    if tunnel_mode():
        return [
            "Pilot network path: open the SSH tunnel to the Synergia server in a separate terminal "
            "and keep it open while installing (see the tunnel command).",
            "Sign in to Claude Code with your own work account: run `claude`, then `/login` if needed.",
            "Run the installation command below in a normal (non-administrator) terminal."
            if os_name != "windows" else
            "Run the installation command below in a normal (non-administrator) PowerShell window.",
            "Read the monitoring disclosure and type YES to authorize collection.",
            "Wait for 'Installation complete'. The installer sends a first quota report and checks telemetry.",
            "Restart any open Claude Code sessions so they pick up the telemetry settings.",
        ]
    if os_name == "windows":
        return [
            "Be at the office (or on the office network). Open Claude Code once and make sure you are "
            "signed in with your own work account.",
            f"Save the file {WINDOWS_SETUP_NAME} you received to your Downloads folder.",
            "Double-click it. If Windows asks whether to run it, check the name is "
            f"{WINDOWS_SETUP_NAME} and choose Run (or More info, then Run anyway).",
            "Read what is collected, then type YES and press Enter.",
            "Wait for 'Setup finished' (about a minute), press any key to close, then restart Claude Code.",
        ]
    return [
        "Be on the office network. Sign in to Claude Code with your own work account "
        "(run `claude`, then `/login` if needed).",
        f"Save the file {POSIX_SETUP_NAME} you received to your Downloads folder.",
        f"Open Terminal and run: bash ~/Downloads/{POSIX_SETUP_NAME}",
        "Read what is collected, then type YES and press Enter.",
        "Wait for 'Installation complete', then restart any open Claude Code sessions.",
    ]
