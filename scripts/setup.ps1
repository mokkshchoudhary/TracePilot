param()
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
function Invoke-Native([string]$Exe, [string[]]$Arguments, [string]$WorkingDirectory = (Get-Location).Path) {
    Push-Location $WorkingDirectory
    try { & $Exe @Arguments; if ($LASTEXITCODE -ne 0) { throw "$Exe failed with exit code $LASTEXITCODE" } }
    finally { Pop-Location }
}
foreach ($tool in @('uv', 'docker', 'npm')) { if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "Required executable not found: $tool" } }
Invoke-Native 'docker' @('info')
if (-not (Test-Path '.env')) {
    $template = Get-Content '.env.example' -Raw
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $password = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','A').Replace('/','B')
    $template = [regex]::Replace($template, '(?m)^POSTGRES_PASSWORD=.*$', "POSTGRES_PASSWORD=$password")
    # Windows PowerShell's UTF8 encoding adds a byte-order mark; .env must not have one.
    [IO.File]::WriteAllText((Join-Path (Get-Location).Path '.env'), $template)
}
Invoke-Native 'uv' @('sync', '--locked')
Invoke-Native 'npm' @('ci') (Join-Path (Get-Location).Path 'apps/web')
Invoke-Native 'docker' @('compose', 'up', '-d', '--wait', 'db', 'redis')
Invoke-Native 'uv' @('run', 'alembic', 'upgrade', 'head')
Write-Host 'Setup complete. Existing .env was preserved; database volumes were not removed.'
