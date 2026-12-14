param(
    [string]$PythonPath = ""
)

$ErrorActionPreference = "Stop"
$BridgeDir = Join-Path $PSScriptRoot "bridge"
$AppDir = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher\native-host"
New-Item -ItemType Directory -Force -Path $AppDir | Out-Null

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

Write-Output "Native Messaging host installed."
Write-Output "Manifest: $ManifestPath"
Write-Output "Launcher: $HostLauncher"
Write-Output "Python: $PythonPath"
