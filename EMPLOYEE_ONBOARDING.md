# Synergia: employee onboarding

This guide connects your own Claude Code to INGSOL's Synergia usage monitoring. It takes about
five minutes. You do it yourself, on your own computer, signed in to your own Claude account.
Nobody else can enroll your account for you, and nobody needs your password.

## What is collected, and what is not

Collected, for your own signed-in Claude account only:

- Subscription limits from Claude Code's `/usage` report: five-hour and weekly percent used,
  reset times. Checked about every 15 minutes.
- Claude Code OpenTelemetry **metrics**: token counts, estimated cost, session counts, active
  time, model names, your Claude account and organization IDs.
- Your work email, organization, plan type, hostname and OS, to match reports to your enrollment.

Never collected: prompts, responses, code, file contents, tool inputs, Claude passwords, OAuth
tokens, browser cookies or SSH passwords. Prompt and event logging stay disabled.

Administrators and authorized viewers can see the data. Quota history is kept for 90 days by
default. You can stop at any time with `uninstall`, which also revokes your computer's access.
The installer shows this disclosure and continues only after you type `YES`.

## Before you start

You need:

1. **Your enrollment invitation** from a Synergia administrator: a single-use token
   (`syn_enr_...`), valid for 24 hours, or a personalized installer file. Treat it like a
   password until it is used. If it expires, ask for a new one.
2. **Claude Code** installed and signed in with your **work** account
   (`claude`, then `/login` if needed). The installer checks that the signed-in account matches
   your enrollment and stops if it does not.
3. **Python 3.8 or later** (`python3 --version`; on Windows `py -3 --version`).
4. **Pilot only: an SSH tunnel.** Until the server has an approved TLS certificate, the
   installer talks to Synergia through an SSH tunnel using your own SSH account on the server.
   Open it in a separate terminal and keep it open during installation and whenever you want
   reports to be delivered:

   ```bash
   ssh -N -L 127.0.0.1:8787:127.0.0.1:8787 YOUR_SSH_USER@192.168.70.32
   ```

   The server URL is then `http://127.0.0.1:8787`. When TLS is in place, your administrator
   will give you an `https://` URL instead and no tunnel is needed.

Do not run the installer as root or Administrator. It installs only for your user.

## Linux and macOS

In a normal terminal (replace the token with yours; the administrator's onboarding page shows
this command ready to copy):

```bash
curl -fsSL http://127.0.0.1:8787/ingest/v1/install.sh -o synergia-install.sh
SYNERGIA_ENROLL_TOKEN='syn_enr_...' bash synergia-install.sh install --server http://127.0.0.1:8787
```

With a private CA certificate in production, add `--ca-file /path/to/ingsol-ca.pem`.

The installer:

1. Checks Claude Code and Python.
2. Reads your signed-in account from Claude Code and checks it against your enrollment.
3. Shows the disclosure and asks you to type `YES`.
4. Installs the agent (checksum-verified) and exchanges the single-use token for a credential
   bound to your account. The credential is stored in a file only you can read.
5. Merges telemetry settings into `~/.claude/settings.json`, keeping all your other settings and
   making a backup first.
6. Sends a first quota report and checks that telemetry is accepted.
7. Schedules a report every 15 minutes: a systemd user timer on Linux
   (`synergia-agent.timer`), a launchd agent on macOS (`in.ingsol.synergia-agent`).

When you see **Installation complete**, restart any open Claude Code sessions.

Files: Linux `~/.config/synergia-agent/`, macOS `~/Library/Application Support/Synergia/`.

## Windows

In a normal (non-administrator) PowerShell window:

```powershell
iwr http://127.0.0.1:8787/ingest/v1/install.ps1 -OutFile synergia-install.ps1
$env:SYNERGIA_ENROLL_TOKEN='syn_enr_...'
powershell -NoProfile -ExecutionPolicy Bypass -File .\synergia-install.ps1 install -Server http://127.0.0.1:8787
```

For the pilot tunnel on Windows, use the built-in OpenSSH client in a separate PowerShell window
with the same `ssh -N -L ...` command as above. With a private CA certificate add
`-CaFile C:\path\to\ingsol-ca.pem`.

The steps are the same as on Linux and macOS. The schedule is a Task Scheduler task named
**Synergia Agent** (every 15 minutes and at logon, runs only as you). Files are in
`%LOCALAPPDATA%\Synergia\`, readable only by you.

## Day-to-day commands

Run from the folder where you saved the installer.

| Purpose | Linux / macOS | Windows |
|---|---|---|
| Check status (local, server, schedule) | `bash synergia-install.sh status` | `.\synergia-install.ps1 status` |
| Repair (reinstall agent, settings, schedule; send a report) | `bash synergia-install.sh repair` | `.\synergia-install.ps1 repair` |
| Pause monitoring (keeps enrollment) | `bash synergia-install.sh disable` | `.\synergia-install.ps1 disable` |
| Resume | `bash synergia-install.sh enable` | `.\synergia-install.ps1 enable` |
| Stop and remove (revokes server access) | `bash synergia-install.sh uninstall` | `.\synergia-install.ps1 uninstall` |

Running `install` again is safe: it detects the existing installation and repairs it.
`disable` and `uninstall` restore the telemetry settings you had before installation.

## Troubleshooting

| Message | Meaning and fix |
|---|---|
| Enrollment refused because the account does not match, or `Claude Code is now signed in as ...` | Sign in to Claude Code with the work account your enrollment was registered with, or ask the administrator to correct the enrollment. |
| `Enrollment token not accepted (expired)` / `(used)` / `already used` | Ask the administrator to regenerate your invitation. |
| `Could not reach ...` | Pilot: check the SSH tunnel is open. Production: check VPN and the server URL. |
| `Refusing plaintext HTTP to a non-loopback server` | Use the `https://` URL, or the tunnel (`http://127.0.0.1:8787`). |
| `Cannot ask for authorization without a terminal` | Run the installer in an interactive terminal so you can type `YES`. |
| Status shows `stale` | Your computer was off or the tunnel was closed. Reports resume automatically; run `repair` if not. |

## Moving to a new computer or leaving

Run `uninstall` on the old computer, then ask the administrator for a new invitation for the new
one. When you leave INGSOL, the administrator offboards you, which revokes all your credentials.
