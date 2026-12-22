param([int]$ApiPort = 8000, [int]$WebPort = 3000)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$Failure) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Failure (exit $LASTEXITCODE)" }
}
foreach ($entry in @(@("API liveness", "http://127.0.0.1:$ApiPort/health/live"), @("API readiness", "http://127.0.0.1:$ApiPort/health/ready"), @("Web login", "http://127.0.0.1:$WebPort/login"))) {
    try { $response = Invoke-WebRequest -Uri $entry[1] -UseBasicParsing -TimeoutSec 5; if ($response.StatusCode -ne 200) { throw "HTTP $($response.StatusCode)" }; Write-Host "PASS $($entry[0])" }
    catch { throw "FAIL $($entry[0]): $($_.Exception.GetType().Name)" }
}
$running = docker compose ps --status running --services
if ($LASTEXITCODE -ne 0) { throw "Could not inspect Compose services (exit $LASTEXITCODE)" }
if ($running -contains 'worker') { Invoke-Checked 'docker' @('compose','exec','-T','worker','python','-m','tracepilot_api.worker_health') 'Worker health failed' }
else { Invoke-Checked 'uv' @('run','python','-m','tracepilot_api.worker_health') 'Worker health failed' }
$name = 'smoke-' + [guid]::NewGuid().ToString('N').Substring(0, 12)
$admin = & uv run python -m tracepilot_api.admin create-project --name $name
if ($LASTEXITCODE -ne 0) { throw 'Could not create temporary smoke project' }
$key = (($admin | Where-Object { $_ -match '^project_key:' } | Select-Object -First 1) -replace '^project_key:\s*','')
$keyId = (($admin | Where-Object { $_ -match '^key_id:' } | Select-Object -First 1) -replace '^key_id:\s*','')
if (-not $key -or -not $keyId) { throw 'Admin CLI did not return temporary credentials' }
try {
    $env:TRACEPILOT_API_URL = "http://127.0.0.1:$ApiPort"
    $env:TRACEPILOT_API_KEY = $key
    Invoke-Checked 'uv' @('run','python','examples/support_demo.py') 'End-to-end support demo failed'
    Write-Host 'PASS end-to-end trace ingest and read'
}
finally {
    Remove-Item Env:TRACEPILOT_API_KEY -ErrorAction SilentlyContinue
    $null = & uv run python -m tracepilot_api.admin revoke-key --key-id $keyId
    if ($LASTEXITCODE -ne 0) { throw 'Could not revoke temporary smoke key' }
}
