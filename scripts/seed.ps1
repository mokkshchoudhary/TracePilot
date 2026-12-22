$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
uv run python -m tracepilot_api.seed
if ($LASTEXITCODE -ne 0) { throw "Seed failed with exit code $LASTEXITCODE" }
Write-Host 'Seeded 150 synthetic demo traces, an empty demo project, evaluation cases, and demo prompts (idempotent). No keys were created or printed.'
