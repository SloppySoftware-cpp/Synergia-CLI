<#
Synergia CLI - enable Claude Code usage telemetry for ONE user (Windows).

Safely merges an `env` block into %USERPROFILE%\.claude\settings.json
(metrics only, no prompts/responses/logs). Backs up the existing file and
preserves every other setting. Does NOT touch system-wide managed settings.

Usage:
  .\enable-telemetry.ps1 [-Endpoint <url>] [-Team <name>] [-Disable]

  -Endpoint  OTLP HTTP endpoint. Default http://127.0.0.1:4318.
             For a remote collector use an authenticated https:// URL.
  -Team      Optional team label, added as an OTEL resource attribute.
  -Disable   Remove the Synergia telemetry keys again.
#>
param(
  [string]$Endpoint = "http://127.0.0.1:4318",
  [string]$Team = "",
  [switch]$Disable
)
$ErrorActionPreference = "Stop"

if ($Endpoint -notmatch '^(https://|http://127\.0\.0\.1:|http://localhost:)') {
  Write-Warning "$Endpoint is plaintext and not loopback. Employee usage data would cross the network unencrypted. Use an authenticated https:// endpoint instead."
}

$dir = Join-Path $env:USERPROFILE ".claude"
$settings = Join-Path $dir "settings.json"
New-Item -ItemType Directory -Force -Path $dir | Out-Null
if (-not (Test-Path $settings)) { "{}" | Set-Content -Path $settings -Encoding utf8 }

$backup = "$settings.synergia-bak-" + (Get-Date -Format "yyyyMMddHHmmss")
Copy-Item $settings $backup

$cfg = Get-Content $settings -Raw | ConvertFrom-Json
if ($null -eq $cfg) { $cfg = [pscustomobject]@{} }

# Work with the env block as a hashtable so keys merge cleanly.
$env = @{}
if ($cfg.PSObject.Properties.Name -contains "env" -and $cfg.env) {
  $cfg.env.PSObject.Properties | ForEach-Object { $env[$_.Name] = $_.Value }
}

$managed = [ordered]@{
  "CLAUDE_CODE_ENABLE_TELEMETRY"                        = "1"
  "OTEL_METRICS_EXPORTER"                               = "otlp"
  "OTEL_LOGS_EXPORTER"                                  = "none"
  "OTEL_EXPORTER_OTLP_PROTOCOL"                         = "http/protobuf"
  "OTEL_EXPORTER_OTLP_ENDPOINT"                         = $Endpoint
  "OTEL_METRIC_EXPORT_INTERVAL"                         = "60000"
  "OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE"  = "cumulative"
  "OTEL_METRICS_INCLUDE_ACCOUNT_UUID"                  = "true"
  "OTEL_METRICS_INCLUDE_SESSION_ID"                    = "true"
}
if ($Team.Trim()) { $managed["OTEL_RESOURCE_ATTRIBUTES"] = "team.name=" + $Team.Trim() }

$allKeys = @($managed.Keys) + "OTEL_RESOURCE_ATTRIBUTES"
if ($Disable) {
  foreach ($k in $allKeys) { $env.Remove($k) }
  $action = "disabled"
} else {
  foreach ($k in $managed.Keys) { $env[$k] = $managed[$k] }
  $action = "enabled"
}

if ($env.Count -gt 0) {
  $cfg | Add-Member -NotePropertyName env -NotePropertyValue ([pscustomobject]$env) -Force
} elseif ($cfg.PSObject.Properties.Name -contains "env") {
  $cfg.PSObject.Properties.Remove("env")
}

$cfg | ConvertTo-Json -Depth 20 | Set-Content -Path $settings -Encoding utf8

Write-Host "Telemetry $action in $settings"
Write-Host "Backup written to: $backup"
if (-not $Disable) {
  Write-Host ""
  Write-Host "Metrics endpoint: $Endpoint  (metrics only; no prompts, responses, or logs)"
  Write-Host "Verify: start Claude Code, send one prompt, then check Grafana or Prometheus (claude_code_session_count)."
  Write-Host "Revert any time: .\enable-telemetry.ps1 -Disable"
}
