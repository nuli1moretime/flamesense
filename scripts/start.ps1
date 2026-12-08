#Requires -Version 5.1
# 文件职责：选择运行环境、启动本地服务和应用窗口，管理本次会话拥有的进程。
<#
  FlameSense launcher.

  1. resolves Node/Python runtimes (offline-friendly)
  2. builds the React bundle when missing
  3. starts the local FastAPI backend on 127.0.0.1
  4. opens the workspace in the Electron shell when installed, otherwise in an
     Edge "app mode" window with a dedicated profile

  Usage:
    scripts\start.ps1                 # build if needed, launch desktop window
    scripts\start.ps1 -WebOnly        # backend only, print URL
    scripts\start.ps1 -Rebuild        # force frontend rebuild
    scripts\start.ps1 -Port 9000
#>
[CmdletBinding()]
param(
    [int]$Port = 8731,
    [switch]$WebOnly,
    [switch]$Rebuild,
    [switch]$NoBuild
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $Root '.runtime'
$Dist = Join-Path $Root 'frontend\dist'
New-Item -ItemType Directory -Force -Path $Runtime | Out-Null

function Write-Step([string]$Message) {
    Write-Host "[FlameSense] $Message" -ForegroundColor Cyan
}

function Fail([string]$Message) {
    Write-Host "[FlameSense] ERROR: $Message" -ForegroundColor Red
    exit 1
}

# --------------------------------------------------------------- runtimes
function Find-Node {
    if ($env:FLAMESENSE_NODE -and (Test-Path $env:FLAMESENSE_NODE)) { return $env:FLAMESENSE_NODE }
    $onPath = Get-Command node -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    $candidates = @(
        'C:\Program Files\nodejs\node.exe',
        (Join-Path $env:LOCALAPPDATA 'Programs\nodejs\node.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) { return $candidate }
    }
    return $null
}

function Find-Python {
    if ($env:FLAMESENSE_PYTHON -and (Test-Path $env:FLAMESENSE_PYTHON)) { return $env:FLAMESENSE_PYTHON }
    $projectPython = Join-Path $Root '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $projectPython) { return $projectPython }
    $pinFile = Join-Path $Runtime 'python-path.txt'
    if (Test-Path $pinFile) {
        $pinned = (Get-Content $pinFile -Raw).Trim()
        if ($pinned -and (Test-Path $pinned)) { return $pinned }
    }
    $onPath = Get-Command python -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }
    return $null
}

$Node = Find-Node
$Python = Find-Python
if (-not $Python) { Fail 'Python 3.11+ not found. Set FLAMESENSE_PYTHON to a python.exe path.' }

$legacyVendor = if ($Python -ne (Join-Path $Root '.venv\Scripts\python.exe')) { Join-Path $Root 'vendor\python' }
$env:PYTHONPATH = (@(
    $legacyVendor,
    (Join-Path $Root 'backend'),
    $env:PYTHONPATH
) | Where-Object { $_ }) -join ';'
$env:PYTHONIOENCODING = 'utf-8'

$probe = & $Python -c "import sys, fastapi, uvicorn, cv2; print(sys.version.split()[0], fastapi.__version__, cv2.__version__)" 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host $probe -ForegroundColor DarkYellow
    Fail 'Python runtime is missing fastapi/uvicorn/opencv. Run scripts\bootstrap.ps1.'
}
Write-Step "Python $probe"

# ------------------------------------------------------------------ build
$appJs = Join-Path $Dist 'app.js'
if ($Rebuild -or (-not $NoBuild -and -not (Test-Path $appJs))) {
    if (-not $Node) { Fail 'Node.js not found; cannot build the frontend. Set FLAMESENSE_NODE.' }
    Write-Step 'Building frontend bundle...'
    Push-Location $Root
    try {
        & $Node (Join-Path $Root 'scripts\build.mjs')
        if ($LASTEXITCODE -ne 0) { Fail 'Frontend build failed.' }
    }
    finally { Pop-Location }
}

# --------------------------------------------------------------- backend
# Windows PowerShell 5.1's Start-Process throws when the environment contains
# case-variant duplicates (NO_PROXY / no_proxy is common on managed machines).
# Keep the first spelling and drop the rest before launching child processes.
function Remove-DuplicateEnvironmentVariables {
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([StringComparer]::OrdinalIgnoreCase)
    foreach ($name in @([Environment]::GetEnvironmentVariables().Keys)) {
        if (-not $seen.Add([string]$name)) {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        }
    }
}
Remove-DuplicateEnvironmentVariables

$runtimeFile = Join-Path $Runtime 'backend.json'
Remove-Item -LiteralPath $runtimeFile -ErrorAction SilentlyContinue

$token = [guid]::NewGuid().ToString('N')
$env:FLAMESENSE_TOKEN = $token
$env:FLAMESENSE_PORT = "$Port"

$outLog = Join-Path $Runtime 'backend.out.log'
$errLog = Join-Path $Runtime 'backend.err.log'
Write-Step "Starting local backend on port $Port..."
$backend = Start-Process -FilePath $Python `
    -ArgumentList @('-m', 'app.main', '--port', "$Port") `
    -WorkingDirectory (Join-Path $Root 'backend') `
    -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $outLog `
    -RedirectStandardError $errLog

$deadline = (Get-Date).AddSeconds(40)
$ready = $false
while ((Get-Date) -lt $deadline) {
    if (Test-Path $runtimeFile) {
        try {
            $payload = Get-Content $runtimeFile -Raw | ConvertFrom-Json
            $health = Invoke-RestMethod -Uri "$($payload.url)/api/health" -TimeoutSec 2
            if ($health.status -eq 'ok') { $ready = $true; break }
        }
        catch { }
    }
    if ($backend.HasExited) { break }
    Start-Sleep -Milliseconds 300
}

if (-not $ready) {
    if (Test-Path $errLog) {
        Write-Host '--- backend stderr (tail) ---' -ForegroundColor DarkYellow
        Get-Content $errLog -Tail 30 | Write-Host
    }
    try { if (-not $backend.HasExited) { Stop-Process -Id $backend.Id -Force } } catch { }
    Fail 'Backend did not become healthy. See .runtime\backend.err.log.'
}

$payload = Get-Content $runtimeFile -Raw | ConvertFrom-Json
$url = $payload.url
Write-Step "Backend ready: $url (pid $($payload.pid))"

# 只清理当前脚本保存的后端进程。窗口退出和启动失败都可调用。
function Stop-Backend {
    try {
        if ($backend -and -not $backend.HasExited) {
            Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
        }
    }
    catch { }
}

# Some locked-down environments deny process handle access (Wait-Process fails).
# Fall back to watching the backend health endpoint so the window stays served.
# 等待桌面会话结束，让本次启动的后端跟随应用窗口生命周期。
function Wait-ShellSession($Process, [string]$Url) {
    try {
        Wait-Process -Id $Process.Id -ErrorAction Stop
    }
    catch {
        Write-Host '[FlameSense] Process handle unavailable; keeping the session alive until the backend stops.' -ForegroundColor DarkYellow
        while ($true) {
            Start-Sleep -Seconds 3
            try { $null = Invoke-RestMethod -Uri "$Url/api/health" -TimeoutSec 2 }
            catch { break }
        }
    }
}

# ---------------------------------------------------------------- desktop
if ($WebOnly) {
    Write-Host ''
    Write-Host "FlameSense web workspace: $url" -ForegroundColor Green
    Write-Host 'Press Ctrl+C to stop the backend.'
    try {
        Wait-ShellSession -Process $backend -Url $url
    }
    finally { Stop-Backend }
    exit 0
}

$electron = Join-Path $Root 'node_modules\electron\dist\electron.exe'
# 把筛选结果也放在数组内。只有一个安装路径时，[0] 仍应取到完整路径。
$edgeCandidates = @(
    @(${env:ProgramFiles(x86)}, $env:ProgramFiles) |
        Where-Object { $_ } |
        ForEach-Object { Join-Path $_ 'Microsoft\Edge\Application\msedge.exe' } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
)

try {
    if (Test-Path $electron) {
        Write-Step 'Launching Electron shell...'
        $shellProcess = Start-Process -FilePath $electron -ArgumentList @('.') -WorkingDirectory $Root -PassThru
        Wait-ShellSession -Process $shellProcess -Url $url
    }
    elseif ($edgeCandidates.Count -gt 0) {
        $edge = $edgeCandidates[0]
        Write-Step 'Electron is not installed; opening the Edge app window.'
        $profile = Join-Path $Runtime 'edge-profile'
        New-Item -ItemType Directory -Force -Path $profile | Out-Null
        $edgeArgs = @(
            "--app=$url",
            "--user-data-dir=`"$profile`"",
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-features=msEdgeSidebarV2',
            '--window-size=1680,1000'
        )
        $shellProcess = Start-Process -FilePath $edge -ArgumentList $edgeArgs -PassThru
        Wait-ShellSession -Process $shellProcess -Url $url
    }
    else {
        Write-Step "No desktop shell found. Opening the default browser at $url"
        Start-Process $url
        Write-Host 'Press Ctrl+C to stop the backend.'
        Wait-ShellSession -Process $backend -Url $url
    }
}
finally {
    Stop-Backend
    Write-Step 'Desktop session closed.'
}
