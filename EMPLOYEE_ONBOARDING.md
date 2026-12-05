# Synergia: employee onboarding

This connects your own Claude Code to INGSOL's Synergia usage monitoring. You need one file from
your administrator and about five minutes. No SSH account, password, or command line is needed.
You do it yourself, on your own computer, signed in to your own Claude account.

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
default. You can stop at any time (see "Stopping"), which also revokes your computer's access.
The setup shows this text and continues only after you type `YES`.

## Before you start

1. **Be on the office network** (192.168.20.x or 192.168.70.x; the setup talks to the Synergia
   server over the office LAN, encrypted with HTTPS). Nothing to configure on your computer.
2. **Claude Code is installed and signed in with your work account.** Open it once; if it asks
   you to log in, do so with your work email.
3. **Your setup file** from the Synergia administrator: `Synergia-Setup.cmd` (Windows) or
   `synergia-setup.sh` (macOS, Linux). It works once and expires after 24 hours. Do not forward
   it. If it expired, ask for a new one.

## Windows

1. Save `Synergia-Setup.cmd` to your **Downloads** folder (from Teams, OneDrive or the shared
   folder your administrator used).
2. Open **Downloads** and **double-click** `Synergia-Setup.cmd`.
   - If Windows says *"Windows protected your PC"*, click **More info**, check the file name is
     `Synergia-Setup.cmd`, then click **Run anyway**.
   - If it says *"The publisher could not be verified"*, click **Run**.
   - Do not right-click "Run as administrator". It must run as you.
3. A black window opens and checks your computer.
   - If Python is missing it asks: *"Install Python 3.12 for your Windows account now?"*
     Type `Y` and press Enter. This installs Python for you only (no administrator rights).
4. It checks everything before asking you anything: Claude Code is signed in with the account
   this file is for, the Synergia server answers securely, and the invitation is valid. If a check
   fails it says exactly what to do, and nothing is changed.
5. It shows what is collected (the text above). Type `YES` (capital letters) and press **Enter**.
6. Wait about a minute. It ends with a summary (connected, enrolled, first report sent, reports
   every 15 minutes) and **Setup finished. You can close this window.** Press any key.
7. **Close and reopen Claude Code** (all its windows) so it starts sending usage data.

Afterwards, the Start menu has a **Synergia** folder with:

- **Synergia - Check status**: shows whether your computer is connected.
- **Synergia - Repair**: fixes the setup if something stopped working.
- **Synergia - Stop monitoring**: removes Synergia and revokes your computer's access.

A scheduled task named **Synergia Agent** sends the limits report every 15 minutes while you are
signed in. Files are in `%LOCALAPPDATA%\Synergia\`, readable only by you.

## macOS and Linux

1. Save `synergia-setup.sh` to your Downloads folder.
2. Open **Terminal** and run:

   ```bash
   bash ~/Downloads/synergia-setup.sh
   ```

3. Check the Claude account shown is yours, type `YES` and press Enter.
4. Wait for **Installation complete**, then restart any open Claude Code sessions.

Later commands (the setup keeps a copy without the one-time token):

| Purpose | Command |
|---|---|
| Check status | `bash ~/.config/synergia-agent/bin/synergia-install.sh status` (macOS: `bash ~/Library/Application\ Support/Synergia/bin/synergia-install.sh status`) |
| Repair | same, with `repair` |
| Pause / resume | same, with `disable` / `enable` |
| Stop monitoring | same, with `uninstall` |

The report runs every 15 minutes through a systemd user timer (Linux) or a launchd agent (macOS).
Python 3.9 or later is required (`python3 --version`).

## Stopping

Windows: Start menu > Synergia > **Synergia - Stop monitoring**. macOS/Linux: the `uninstall`
command above. Either way your previous Claude Code settings are restored and the server revokes
this computer's access immediately.

## If something goes wrong

| What you see | What to do |
|---|---|
| `Could not reach the Synergia server` (after 3 tries) | Connect to the office network and run the file again. The message shows your computer's address and the office networks. |
| `Your computer (...) is not on an approved office network` | You are on another network (home, guest Wi-Fi, mobile hotspot). Connect to the office network and run the same file again. |
| `certificate verify failed` | Do not continue. Tell your administrator: the computer reached a server that is not Synergia. |
| `Enrollment token not accepted (expired)` or `(used)` | Ask your administrator for a new setup file. |
| `signed in as ..., but this setup file is for a different account` | In Claude Code, run `/logout`, sign in with your work account, then run the same file again. |
| `Python 3.9+ is required` | Install Python from python.org (tick "Add python.exe to PATH"), then run the file again. |
| The window closes or a policy message says scripts are blocked | Your computer's security policy blocks setup scripts. Contact IT or your Synergia administrator. |
| Status shows `stale` | Your computer was off or away from the office. Reports resume on their own; use **Repair** if not. |

Running the setup file again is always safe. Every check happens before the invitation is used,
so after any failure you fix the problem and run the same file. If the network drops in the
middle of setup, running the same file within 15 minutes finishes it. If this computer is already
connected, it says so and keeps the existing connection.

## Away from the office (technical fallback)

The setup needs the office network. Technical users who have an SSH account on the Synergia
server can instead open a tunnel and point the same setup file at it:

```bash
ssh -N -L 127.0.0.1:8787:127.0.0.1:8787 YOUR_SSH_USER@192.168.70.32   # keep open
bash ~/Downloads/synergia-setup.sh --server http://127.0.0.1:8787
```

Reports then reach the server only while the tunnel is open. Most employees should simply run
the setup at the office.

## Moving to a new computer or leaving

Stop monitoring on the old computer, then ask your administrator for a new setup file for the
new one. When you leave INGSOL, the administrator offboards you, which revokes all your
credentials.
