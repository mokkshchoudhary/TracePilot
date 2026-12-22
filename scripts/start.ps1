$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
docker compose up --build -d --wait
if ($LASTEXITCODE -ne 0) { throw "Compose start failed with exit code $LASTEXITCODE" }
# Ask Compose for the published addresses: ports may come from .env or the environment.
Write-Host "Web: http://$(docker compose port web 3000)/"
Write-Host "API docs: http://$(docker compose port api 8000)/docs"
