param(
    [string]$PythonPath = ""
)

$ErrorActionPreference = "Stop"
$BridgeDir = Join-Path $PSScriptRoot "bridge"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).ProviderPath
$BridgeScript = Join-Path $PSScriptRoot "run_bridge.ps1"
$AppDir = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher\native-host"
$ConfigPath = Join-Path $AppDir "config.json"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null

if (-not $PythonPath -and (Test-Path $ConfigPath)) {
    try {
        $ExistingConfig = Get-Content -Raw -Path $ConfigPath | ConvertFrom-Json
        if ($ExistingConfig.python_path -and (Test-Path $ExistingConfig.python_path)) {
            $PythonPath = $ExistingConfig.python_path
        }
    }
    catch {
        Write-Warning "Existing Native Host configuration could not be reused; resolving Python from PATH."
    }
}
if (-not $PythonPath) {
    $PythonCommand = Get-Command python.exe -ErrorAction Stop
    $PythonPath = $PythonCommand.Source
}
if (-not (Test-Path $PythonPath)) {
    throw "Python executable not found: $PythonPath"
}

Copy-Item (Join-Path $BridgeDir "native_host.py") $AppDir -Force
Copy-Item (Join-Path $BridgeDir "event_queue.py") $AppDir -Force
$HostScript = Join-Path $AppDir "native_host.py"
$HostLauncher = Join-Path $AppDir "native_host.bat"
$ManifestPath = Join-Path $AppDir "com.ilan.telegram_reply_watcher.json"
$BatchContent = "@echo off`r`n`"$PythonPath`" -u `"$HostScript`"`r`nexit /b %errorlevel%`r`n"
[System.IO.File]::WriteAllText($HostLauncher, $BatchContent, (New-Object System.Text.UTF8Encoding($false)))

$Config = @{
    bridge_script = $BridgeScript
    python_path = $PythonPath
    project_root = $ProjectRoot
}
[System.IO.File]::WriteAllText($ConfigPath, ($Config | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))

$Manifest = @{
    name = "com.ilan.telegram_reply_watcher"
    description = "Ilan Telegram Reply Watcher queue bridge"
    path = $HostLauncher
    type = "stdio"
    allowed_extensions = @("ilan-telegram-reply-watcher@example.local")
}
[System.IO.File]::WriteAllText($ManifestPath, ($Manifest | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))

$RegistryPath = "HKCU:\Software\Mozilla\NativeMessagingHosts\com.ilan.telegram_reply_watcher"
New-Item -Path $RegistryPath -Force | Out-Null
Set-Item -Path $RegistryPath -Value $ManifestPath

Write-Output "Native Messaging host installed with Bridge controls."
Write-Output "Bridge script: $BridgeScript"
Write-Output "Manifest: $ManifestPath"
Write-Output "Launcher: $HostLauncher"
Write-Output "Python: $PythonPath"
