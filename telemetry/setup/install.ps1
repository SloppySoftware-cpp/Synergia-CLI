<#
Synergia CLI employee installer for Windows (Windows PowerShell 5.1 or PowerShell 7).

Employees normally receive this inside Synergia-Setup.cmd and just double-click it.
After installation a copy (without the one-time token) is kept at
%LOCALAPPDATA%\Synergia\bin\synergia-install.ps1, with Start menu shortcuts
"Synergia - Check status", "Synergia - Repair" and "Synergia - Stop monitoring".

  powershell -NoProfile -ExecutionPolicy Bypass -File .\synergia-install.ps1 install -Server URL
  ... status | repair | disable | enable | uninstall

Options: -Server URL  -CaFile PATH  -AcceptDisclosure  -Agent PATH  -NoTelemetryCheck
The enrollment token is read from $env:SYNERGIA_ENROLL_TOKEN or asked for (hidden input).

Safe to run again (idempotent). Run in a normal, non-administrator PowerShell window:
the agent must use YOUR Claude Code login. Never collects Claude passwords, OAuth
tokens, cookies, prompts, responses or SSH passwords.
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('install', 'status', 'repair', 'disable', 'enable', 'uninstall')]
    [string]$Action = 'install',
    [string]$Server = '',
    [string]$CaFile = '',
    [switch]$AcceptDisclosure,
    [string]$Agent = '',
    [switch]$NoTelemetryCheck
)

$ErrorActionPreference = 'Stop'
$ServerDefault = '__SYNERGIA_SERVER__'
$TokenDefault = '__SYNERGIA_TOKEN__'
$AgentSha256 = '__SYNERGIA_AGENT_SHA256__'
$AgentB64 = '__SYNERGIA_AGENT_B64__'
$TrustB64 = '__SYNERGIA_TRUST_B64__'
$Networks = '__SYNERGIA_NETWORKS__'
if ($ServerDefault -like '__SYNERGIA*') { $ServerDefault = '' }
if ($TokenDefault -like '__SYNERGIA*') { $TokenDefault = '' }
if ($AgentSha256 -like '__SYNERGIA*') { $AgentSha256 = '' }
if ($AgentB64 -like '__SYNERGIA*') { $AgentB64 = '' }
if ($TrustB64 -like '__SYNERGIA*') { $TrustB64 = '' }
if ($Networks -like '__SYNERGIA*') { $Networks = '' }
if (-not $Server) { $Server = $env:SYNERGIA_SERVER }
if (-not $Server) { $Server = $ServerDefault }
if ($Server) { $Server = $Server.TrimEnd('/') }
if (-not $env:SYNERGIA_ENROLL_TOKEN -and $TokenDefault) { $env:SYNERGIA_ENROLL_TOKEN = $TokenDefault }

function Say($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok($m) { Write-Host "    OK  $m" }
function Die($m) {
    Write-Host "`nERROR: $m" -ForegroundColor Red
    Write-Host "`nSetup did not finish. Fix the problem above and run the same file again." -ForegroundColor Yellow
    exit 1
}

$principalNow = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if ($principalNow.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Die 'Run this in a normal (non-administrator) PowerShell window so the agent uses YOUR Claude Code login.'
}

$Base = if ($env:SYNERGIA_AGENT_HOME) { $env:SYNERGIA_AGENT_HOME } else { Join-Path $env:LOCALAPPDATA 'Synergia' }
$env:SYNERGIA_AGENT_HOME = $Base
$AgentPath = Join-Path $Base 'bin\synergia-quota-agent.py'
$TaskName = 'Synergia Agent'
$SavedInstaller = Join-Path $Base 'bin\synergia-install.ps1'
$MenuDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'Synergia'
$Scheduler = if ($env:SYNERGIA_SCHEDULER) { $env:SYNERGIA_SCHEDULER } else { 'auto' }

function Find-Claude {
    $c = Get-Command claude -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in @("$env:USERPROFILE\.local\bin\claude.exe", "$env:APPDATA\npm\claude.cmd",
            "$env:LOCALAPPDATA\Programs\claude\claude.exe")) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Find-Python {
    # Returns the full path of a real Python 3.9+ interpreter (not the Store alias).
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += , @('py', '-3') }
    if (Get-Command python -ErrorAction SilentlyContinue) { $candidates += , @('python') }
    foreach ($d in @(Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Programs\Python') -Filter 'Python3*' -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
        $exe = Join-Path $d.FullName 'python.exe'
        if (Test-Path $exe) { $candidates += , @($exe) }
    }
    foreach ($c in $candidates) {
        try {
            $exe = $c[0]; $pre = @($c | Select-Object -Skip 1)
            $out = & $exe @pre -c "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')" 2>$null
            if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path $out.Trim())) { return $out.Trim() }
        } catch { }
    }
    return $null
}

function Check-Prereqs {
    Say 'Checking prerequisites'
    $script:Claude = Find-Claude
    if (-not $script:Claude) { Die 'Claude Code is not installed for this user. Install it, sign in with your work account, then rerun.' }
    Ok "Claude Code: $script:Claude"
    $script:Py = Find-Python
    if (-not $script:Py) { Install-Python; $script:Py = Find-Python }
    if (-not $script:Py) { Die 'Python 3.9+ is required. Install it from python.org (tick "Add to PATH"), then run this setup again.' }
    $pyw = Join-Path (Split-Path $script:Py) 'pythonw.exe'
    $script:PyW = if (Test-Path $pyw) { $pyw } else { $script:Py }
    Ok "Python: $script:Py"
}

function Install-Python {
    # Only with the user's agreement, only for this user (no administrator rights).
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if (-not $winget) { return }
    Write-Host ''
    Write-Host '    Python 3 is needed to run the Synergia agent and is not installed.'
    $a = Read-Host '    Install Python 3.12 for your Windows account now from the Windows Package Manager? Type Y to install'
    if ($a.Trim().ToUpper() -ne 'Y') { return }
    Say 'Installing Python 3.12 for this user (takes a minute)'
    & $winget.Source install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
}

function Invoke-Agent([string[]]$AgentArgs) {
    & $script:Py $AgentPath @AgentArgs --claude $script:Claude
    if ($LASTEXITCODE -ne 0) { throw "agent '$($AgentArgs[0])' failed (exit $LASTEXITCODE)" }
}

function Protect-Folder($path) {
    # Current user only; drop inherited permissions.
    & icacls $path /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" | Out-Null
}

function Install-Agent {
    Say 'Installing the Synergia agent'
    New-Item -ItemType Directory -Force -Path (Split-Path $AgentPath) | Out-Null
    Protect-Folder $Base
    $src = $Agent
    $tmp = $null
    if (-not $src -and $AgentB64) {
        $tmp = [IO.Path]::GetTempFileName()
        [IO.File]::WriteAllBytes($tmp, [Convert]::FromBase64String($AgentB64))
        $src = $tmp
    }
    if (-not $src -and $PSCommandPath) {
        $local = Join-Path (Split-Path $PSCommandPath) 'synergia-quota-agent.py'
        if (Test-Path $local) { $src = $local }
    }
    if (-not $src) {
        if (-not $Server) { Die 'No -Server given and no local agent file found.' }
        $tmp = [IO.Path]::GetTempFileName()
        try { Invoke-WebRequest -UseBasicParsing -Uri "$Server/ingest/v1/agent.py" -OutFile $tmp }
        catch { Die "Could not download the agent from $Server (tunnel or network down?)." }
        $src = $tmp
    }
    if ($AgentSha256) {
        $h = (Get-FileHash -Algorithm SHA256 -Path $src).Hash.ToLower()
        if ($h -ne $AgentSha256) { Die 'Agent checksum mismatch; refusing to install.' }
        Ok 'Agent checksum verified'
    }
    Copy-Item -Force $src $AgentPath
    if ($tmp) { Remove-Item -Force $tmp }
    Ok "Agent: $AgentPath"
}

function Use-EmbeddedTrust {
    # Pinned certificate of the Synergia gateway (HTTPS). Verification stays on.
    if ($CaFile -or -not $TrustB64) { return }
    New-Item -ItemType Directory -Force -Path $Base | Out-Null
    $script:CaFile = Join-Path $Base 'server-trust-install.pem'
    [IO.File]::WriteAllBytes($script:CaFile, [Convert]::FromBase64String($TrustB64))
}

function Save-Installer {
    # Keep a copy without the one-time token for status / repair / uninstall.
    if (-not $PSCommandPath) { return }
    $text = [IO.File]::ReadAllText($PSCommandPath)
    $text = [regex]::Replace($text, "(?m)^\`$TokenDefault = '[^']*'", "`$`$TokenDefault = ''")
    New-Item -ItemType Directory -Force -Path (Split-Path $SavedInstaller) | Out-Null
    if ($PSCommandPath -ne $SavedInstaller) {
        [IO.File]::WriteAllText($SavedInstaller, $text, (New-Object Text.UTF8Encoding $true))
    }
    New-Item -ItemType Directory -Force -Path $MenuDir | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    $ps = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $q = $SavedInstaller.Replace("'", "''")
    foreach ($item in @(@('Synergia - Check status', 'status'), @('Synergia - Repair', 'repair'),
                        @('Synergia - Stop monitoring', 'uninstall'))) {
        $lnk = $shell.CreateShortcut((Join-Path $MenuDir ($item[0] + '.lnk')))
        $lnk.TargetPath = $ps
        $lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -Command `"& '$q' $($item[1]); Read-Host 'Press Enter to close'`""
        $lnk.Description = $item[0]
        $lnk.Save()
    }
    Ok "Start menu: Synergia - Check status / Repair / Stop monitoring"
}

function Remove-Installer {
    Remove-Item -Recurse -Force $MenuDir -ErrorAction SilentlyContinue
}

function Install-Scheduler {
    if ($Scheduler -eq 'none') { Ok 'Scheduler skipped (SYNERGIA_SCHEDULER=none)'; return }
    Say 'Scheduling a quota report every 15 minutes'
    $arg = "`"$AgentPath`" report --quiet --claude `"$script:Claude`""
    $action = New-ScheduledTaskAction -Execute $script:PyW -Argument $arg
    $t1 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Minutes 15)
    $t2 = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($t1, $t2) -Principal $principal `
        -Settings $set -Description 'Reports Claude subscription limits to Synergia (current user only).' -Force | Out-Null
    Ok "Scheduled Task: $TaskName"
}

function Remove-Scheduler {
    if ($Scheduler -eq 'none') { return }
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    Ok 'Scheduler removed'
}

function Get-ConfiguredServer {
    $cfg = Join-Path $Base 'config.json'
    if (Test-Path $cfg) { return (Get-Content -Raw $cfg | ConvertFrom-Json).server }
    return ''
}

try {
    switch ($Action) {
        'install' {
            Check-Prereqs
            Install-Agent
            Use-EmbeddedTrust
            if (-not $Server) { $Server = Get-ConfiguredServer }
            if (-not $Server) { Die 'Pass -Server URL (from your enrollment invitation).' }
            Say 'Checking your Claude account and the connection to Synergia'
            $pre = @('preflight', '--server', $Server)
            if ($Networks) { $pre += @('--networks', $Networks) }
            if ($CaFile) { $pre += @('--ca-file', $CaFile) }
            & $script:Py $AgentPath @pre --claude $script:Claude
            if ($LASTEXITCODE -ne 0) { Die 'The checks above failed; nothing was changed.' }
            Say 'Monitoring authorization'
            $enrollArgs = @('enroll', '--server', $Server)
            if ($CaFile) { $enrollArgs += @('--ca-file', $CaFile) }
            if ($AcceptDisclosure) { $enrollArgs += '--accept-disclosure' }
            Invoke-Agent $enrollArgs
            Say 'Configuring Claude Code telemetry (metrics only)'
            Invoke-Agent @('configure-otel')
            Say 'Sending the first quota report'
            Invoke-Agent @('report')
            $telemetry = 'skipped'
            if (-not $NoTelemetryCheck) {
                Say 'Checking that telemetry reaches the server (one zero-token Claude Code session)'
                & $script:Py $AgentPath verify-telemetry --wait 90 --claude $script:Claude
                $telemetry = if ($LASTEXITCODE -eq 0) { 'confirmed' } else { 'not confirmed yet (it starts after Claude Code restarts)' }
            }
            Install-Scheduler
            Save-Installer
            if ($CaFile -and $CaFile.EndsWith('server-trust-install.pem')) { Remove-Item -Force $CaFile -ErrorAction SilentlyContinue }
            Say 'Installation complete'
            Write-Host "    OK  Connected securely to $Server" -ForegroundColor Green
            Write-Host '    OK  Monitoring authorized and this computer enrolled' -ForegroundColor Green
            Write-Host '    OK  First subscription-limits report sent' -ForegroundColor Green
            Write-Host "    --  Usage telemetry: $telemetry"
            Write-Host '    OK  Reports every 15 minutes in the background' -ForegroundColor Green
            Write-Host '    Restart Claude Code (close all its windows and open it again).'
            Write-Host '    Start menu > Synergia has "Check status", "Repair" and "Stop monitoring".'
        }
        'status' {
            Check-Prereqs
            if (-not (Test-Path $AgentPath)) { Die 'Not installed.' }
            & $script:Py $AgentPath status --claude $script:Claude
            $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
            Write-Host ('scheduler                ' + $(if ($task) { $task.State } else { 'not registered' }))
        }
        { $_ -in 'repair', 'enable' } {
            Check-Prereqs
            if (-not (Test-Path (Join-Path $Base 'config.json'))) { Die 'Not enrolled yet. Run: install -Server URL' }
            Install-Agent
            Invoke-Agent @('configure-otel')
            Invoke-Agent @('report')
            Install-Scheduler
            Save-Installer
            Say 'Repair complete'
        }
        'disable' {
            Check-Prereqs
            Remove-Scheduler
            if (Test-Path $AgentPath) { Invoke-Agent @('unconfigure-otel') }
            Say "Monitoring disabled on this computer (enrollment kept; run 'enable' to resume)"
        }
        'uninstall' {
            Check-Prereqs
            Remove-Scheduler
            if (Test-Path $AgentPath) { Invoke-Agent @('uninstall') }
            Remove-Installer
            Remove-Item -Recurse -Force (Join-Path $Base 'bin') -ErrorAction SilentlyContinue
            Say 'Uninstalled'
        }
    }
} catch {
    Die $_.Exception.Message
}
exit 0
