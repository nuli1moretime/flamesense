# 文件职责：使用 Windows 系统对话框选择路径，将结果或取消状态写给本地服务。
# Native Windows pickers used when the UI runs outside an Electron shell.
# Results are written to a file so the caller never needs a stdio pipe.
param(
    [Parameter(Mandatory = $true)][ValidateSet('folder', 'files', 'single', 'save')][string]$Mode,
    [string]$Title = '选择',
    [string]$Initial = '',
    [string]$Filter = '视频文件|*.mp4;*.mov;*.m4v;*.avi;*.mkv;*.wmv;*.flv;*.webm|所有文件|*.*',
    [Parameter(Mandatory = $true)][string]$OutFile
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms | Out-Null

$selected = @()
$cancelled = $true

try {
    $owner = New-Object System.Windows.Forms.Form
    $owner.TopMost = $true
    $owner.ShowInTaskbar = $false
    $owner.WindowState = 'Minimized'
    $owner.Show()
    $owner.Hide()

    if ($Mode -eq 'folder') {
        $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
        $dlg.Description = $Title
        $dlg.ShowNewFolderButton = $true
        if ($Initial -and (Test-Path -LiteralPath $Initial)) {
            $dlg.SelectedPath = $Initial
        }
        if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
            $selected = @($dlg.SelectedPath)
            $cancelled = $false
        }
    }
    else {
        $dlg = New-Object System.Windows.Forms.OpenFileDialog
        $dlg.Title = $Title
        $dlg.Filter = $Filter
        $dlg.Multiselect = ($Mode -eq 'files')
        $dlg.CheckFileExists = $true
        if ($Initial -and (Test-Path -LiteralPath $Initial)) {
            if (Test-Path -LiteralPath $Initial -PathType Container) {
                $dlg.InitialDirectory = $Initial
            }
            else {
                $dlg.InitialDirectory = Split-Path -LiteralPath $Initial -Parent
            }
        }
        if ($dlg.ShowDialog($owner) -eq [System.Windows.Forms.DialogResult]::OK) {
            $selected = @($dlg.FileNames)
            $cancelled = $false
        }
    }
}
catch {
    $payload = @{ paths = @(); cancelled = $true; error = $_.Exception.Message } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($OutFile, $payload, (New-Object System.Text.UTF8Encoding($false)))
    exit 1
}
finally {
    if ($dlg) { $dlg.Dispose() }
    if ($owner) { $owner.Dispose() }
}

$payload = @{ paths = @($selected); cancelled = $cancelled } | ConvertTo-Json -Compress
[System.IO.File]::WriteAllText($OutFile, $payload, (New-Object System.Text.UTF8Encoding($false)))
