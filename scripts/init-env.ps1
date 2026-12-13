# Creates infra\.env from infra\.env.example and fills every empty secret (Windows PowerShell 5.1 or PowerShell 7).
# Safe to run again: values that are already set are never changed.
#   powershell -ExecutionPolicy Bypass -File scripts\init-env.ps1 -Domain localhost
param([string]$Domain = "")
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$envPath = Join-Path (Get-Location) "infra\.env"

if (-not (Test-Path $envPath)) {
  Copy-Item "infra\.env.example" $envPath
  Write-Host "created infra\.env"
}

function Read-EnvLines { return @(Get-Content $envPath | ForEach-Object { $_.TrimEnd("`r") }) }
function Write-EnvLines($lines) {
  # Unix line endings and no byte-order mark: the file is read by Docker Compose and by bash scripts.
  [IO.File]::WriteAllText($envPath, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))
}
function Set-EnvValue([string]$key, [string]$value, [bool]$onlyIfEmpty) {
  $lines = Read-EnvLines
  $found = $false
  $out = foreach ($line in $lines) {
    if ($line.StartsWith("$key=")) {
      $found = $true
      $current = $line.Substring($key.Length + 1)
      if ($onlyIfEmpty -and $current -ne "") { $line } else { "$key=$value" }
    } else { $line }
  }
  if (-not $found) { $out = @($out) + "$key=$value" }
  Write-EnvLines $out
}

Write-Host "generating secrets (the first run builds the api image, which takes a few minutes)..."
$secrets = docker compose -f infra/docker-compose.yml --env-file infra/.env run --rm --no-deps -T api onechat generate-secrets
if ($LASTEXITCODE -ne 0) { throw "docker compose failed. Is Docker Desktop running?" }
foreach ($line in $secrets) {
  if ($line -match '^([A-Z_]+)=(.*)$') { Set-EnvValue $Matches[1] $Matches[2] $true }
}

if ($Domain -ne "") {
  Set-EnvValue "ONECHAT_DOMAIN" $Domain $false
  Set-EnvValue "ONECHAT_PUBLIC_BASE_URL" "https://$Domain" $false
  Set-EnvValue "ONECHAT_CONSOLE_ORIGINS" "https://$Domain" $false
}
Write-Host "done: infra\.env is ready. Keep a copy of it somewhere safe (a password manager)."
