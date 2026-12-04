<#
Synergia CLI employee installer for Windows (Windows PowerShell 5.1 or PowerShell 7).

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
if ($ServerDefault -like '__SYNERGIA*') { $ServerDefault = '' }
if ($TokenDefault -like '__SYNERGIA*') { $TokenDefault = '' }
if ($AgentSha256 -like '__SYNERGIA*') { $AgentSha256 = '' }
if (-not $Server) { $Server = $env:SYNERGIA_SERVER }
if (-not $Server) { $Server = $ServerDefault }
if ($Server) { $Server = $Server.TrimEnd('/') }
if (-not $env:SYNERGIA_ENROLL_TOKEN -and $TokenDefault) { $env:SYNERGIA_ENROLL_TOKEN = $TokenDefault }

function Say($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok($m) { Write-Host "    OK  $m" }
function Die($m) { Write-Host "`nERROR: $m" -ForegroundColor Red; exit 1 }

$principalNow = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if ($principalNow.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Die 'Run this in a normal (non-administrator) PowerShell window so the agent uses YOUR Claude Code login.'
}

$Base = if ($env:SYNERGIA_AGENT_HOME) { $env:SYNERGIA_AGENT_HOME } else { Join-Path $env:LOCALAPPDATA 'Synergia' }
$env:SYNERGIA_AGENT_HOME = $Base
$AgentPath = Join-Path $Base 'bin\synergia-quota-agent.py'
$TaskName = 'Synergia Agent'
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
    if (-not $script:Py) { Die 'Python 3.9+ is required. Install it from python.org (tick "Add to PATH"), then rerun.' }
    $pyw = Join-Path (Split-Path $script:Py) 'pythonw.exe'
    $script:PyW = if (Test-Path $pyw) { $pyw } else { $script:Py }
    Ok "Python: $script:Py"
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
            Say 'Verifying your Claude account and enrolling'
            if (-not $Server) { $Server = Get-ConfiguredServer }
            if (-not $Server) { Die 'Pass -Server URL (from your enrollment invitation).' }
            $enrollArgs = @('enroll', '--server', $Server)
            if ($CaFile) { $enrollArgs += @('--ca-file', $CaFile) }
            if ($AcceptDisclosure) { $enrollArgs += '--accept-disclosure' }
            Invoke-Agent $enrollArgs
            Say 'Configuring Claude Code telemetry (metrics only)'
            Invoke-Agent @('configure-otel')
            Say 'Sending the first quota report'
            Invoke-Agent @('report')
            if (-not $NoTelemetryCheck) {
                Say 'Checking that telemetry reaches the server (one zero-token Claude Code session)'
                Invoke-Agent @('verify-telemetry', '--wait', '90')
            }
            Install-Scheduler
            Say 'Installation complete'
            Write-Host '    Restart any open Claude Code sessions to start sending telemetry.'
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
            Remove-Item -Recurse -Force (Join-Path $Base 'bin') -ErrorAction SilentlyContinue
            Say 'Uninstalled'
        }
    }
} catch {
    Die $_.Exception.Message
}
