#Requires -Version 5.1
# 文件职责：运行后端测试及前端构建，并返回失败的退出码。
<#
  Runs the automated test suite and the frontend type check.
#>
[CmdletBinding()]
param([switch]$SkipBuild)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Node = if ($env:FLAMESENSE_NODE) { $env:FLAMESENSE_NODE } else { (Get-Command node -ErrorAction SilentlyContinue).Source }
if (-not $Node -and -not $SkipBuild) { throw 'Node.js is missing. Run scripts/bootstrap.ps1.' }

$projectPython = Join-Path $Root '.venv\Scripts\python.exe'
$Python = if ($env:FLAMESENSE_PYTHON) { $env:FLAMESENSE_PYTHON } elseif (Test-Path -LiteralPath $projectPython) { $projectPython } else { (Get-Command python.exe -ErrorAction Stop).Source }
$legacyVendor = if ($Python -ne $projectPython) { Join-Path $Root 'vendor\python' }
$env:PYTHONPATH = (@($legacyVendor, (Join-Path $Root 'backend'), $env:PYTHONPATH) | Where-Object { $_ }) -join ';'
$env:PYTHONIOENCODING = 'utf-8'

Write-Host '[test] backend pytest' -ForegroundColor Cyan
Push-Location $Root
try {
    & $Python -m pytest backend/tests -q
    $backendStatus = $LASTEXITCODE

    if (-not $SkipBuild) {
        Write-Host '[test] frontend typecheck + bundle' -ForegroundColor Cyan
        & $Node (Join-Path $Root 'scripts\build.mjs')
        $buildStatus = $LASTEXITCODE
    }
    else { $buildStatus = 0 }
}
finally { Pop-Location }

if ($backendStatus -ne 0) {
    Write-Host "[test] backend tests FAILED ($backendStatus)" -ForegroundColor Red
    exit $backendStatus
}
if ($buildStatus -ne 0) {
    Write-Host "[test] frontend build FAILED ($buildStatus)" -ForegroundColor Red
    exit $buildStatus
}
Write-Host '[test] all checks passed' -ForegroundColor Green
