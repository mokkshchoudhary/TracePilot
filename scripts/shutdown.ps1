param([switch]$Remove)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
if ($Remove) { docker compose down } else { docker compose stop }
if ($LASTEXITCODE -ne 0) { throw "Compose shutdown failed with exit code $LASTEXITCODE" }
Write-Host 'Containers stopped. Named volumes and stored data were kept.'
