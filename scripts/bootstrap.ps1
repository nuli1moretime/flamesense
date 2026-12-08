#Requires -Version 5.1
# 文件职责：用锁定的依赖准备 Windows 开发环境，并可选构建前端。
[CmdletBinding()]
param([switch]$Force, [switch]$SkipBuild)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Node = if ($env:FLAMESENSE_NODE) { $env:FLAMESENSE_NODE } else { (Get-Command node -ErrorAction Stop).Source }
$Npm = Join-Path (Split-Path -Parent $Node) 'npm.cmd'
if (-not (Test-Path -LiteralPath $Npm)) {
    $Npm = (Get-Command npm.cmd -ErrorAction Stop).Source
}
$Venv = Join-Path $Root '.venv'
$Python = Join-Path $Venv 'Scripts\python.exe'

Push-Location $Root
try {
    if (-not (Test-Path -LiteralPath $Python) -or $Force) {
        if ($env:FLAMESENSE_PYTHON) {
            & $env:FLAMESENSE_PYTHON -m venv $Venv
        } elseif (Get-Command py.exe -ErrorAction SilentlyContinue) {
            & py.exe -3.13 -m venv $Venv
        } else {
            & python.exe -m venv $Venv
        }
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the project Python environment.' }
    }
    if (-not (Test-Path -LiteralPath $Python)) { throw 'Project Python is missing.' }
    & $Python -m pip --disable-pip-version-check install -r backend/requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }

    # npm ci 按锁文件重建 node_modules，避免开发机缓存决定版本。
    & $Npm ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw 'Node dependency installation failed.' }
    if (-not $SkipBuild) {
        & $Node scripts/build.mjs
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    }
}
finally { Pop-Location }
