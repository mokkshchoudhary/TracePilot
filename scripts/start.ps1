$ErrorActionPreference = 'Stop'
docker compose up --build -d --wait
if ($LASTEXITCODE -ne 0) { throw "Compose start failed with exit code $LASTEXITCODE" }
$apiPort = if ($env:TRACEPILOT_API_PORT) { $env:TRACEPILOT_API_PORT } else { '8000' }
$webPort = if ($env:TRACEPILOT_WEB_PORT) { $env:TRACEPILOT_WEB_PORT } else { '3000' }
Write-Host "Web: http://127.0.0.1:$webPort/"
Write-Host "API docs: http://127.0.0.1:$apiPort/docs"
