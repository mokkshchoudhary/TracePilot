param([switch]$SkipE2E)
$ErrorActionPreference = 'Stop'
$results = New-Object System.Collections.Generic.List[object]
function Run-Step([string]$Name, [string]$Exe, [string[]]$Args, [string]$Directory = (Get-Location).Path, [switch]$NonBlocking) {
    Push-Location $Directory
    try { & $Exe @Args; $code = $LASTEXITCODE }
    catch { $code = 1; Write-Host $_ }
    finally { Pop-Location }
    $state = if ($code -eq 0) { 'PASS' } elseif ($NonBlocking) { 'WARN' } else { 'FAIL' }
    $script:results.Add([pscustomobject]@{ Step = $Name; Result = $state; ExitCode = $code })
    Write-Host "$state $Name"
}
Run-Step 'ruff check' 'uv' @('run','ruff','check','.')
Run-Step 'ruff format' 'uv' @('run','ruff','format','--check','.')
Run-Step 'mypy SDK and eval' 'uv' @('run','mypy','src/tracepilot','src/tracepilot_eval')
Run-Step 'mypy API (non-blocking)' 'uv' @('run','mypy','src/tracepilot_api') -NonBlocking
Run-Step 'pytest unit' 'uv' @('run','pytest','tests/unit','-q')
Run-Step 'pytest integration' 'uv' @('run','pytest','tests/integration','-q')
$web = Join-Path (Get-Location).Path 'apps/web'
foreach ($scriptName in @('format:check','lint','typecheck','test','check:api','build')) { Run-Step "web $scriptName" 'npm' @('run',$scriptName) $web }
if (-not $SkipE2E) { Run-Step 'web e2e' 'npm' @('run','e2e') $web }
Write-Host ''
$results | Format-Table -AutoSize
if (@($results | Where-Object { $_.Result -eq 'FAIL' }).Count -gt 0) { exit 1 }
