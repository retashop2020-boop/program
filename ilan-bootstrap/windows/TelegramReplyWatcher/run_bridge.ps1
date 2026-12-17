param(
    [string]$PythonPath = "",
    [string]$ProjectRoot = "",
    [string]$ChatId = "-1004416890064",
    [string]$TargetBotId = "9226165876"
)

$ErrorActionPreference = "Stop"
Write-Output "Bridge launcher started."
Write-Output "Bridge script: $PSCommandPath"
Write-Output "Project root: $ProjectRoot"
Write-Output "Python executable: $PythonPath"
$SecretPath = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher\bot-token.dpapi"
if (-not (Test-Path $SecretPath)) {
    throw "Bot token not found. Run set_bot_token.ps1 first."
}
if (-not $PythonPath) {
    $PythonCommand = Get-Command python.exe -ErrorAction Stop
    $PythonPath = $PythonCommand.Source
}
if (-not (Test-Path $PythonPath)) {
    throw "Python executable not found: $PythonPath"
}
if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
}
if (-not (Test-Path $ProjectRoot)) {
    throw "Project root not found: $ProjectRoot"
}

$Encrypted = Get-Content -Raw -Path $SecretPath
$SecureToken = ConvertTo-SecureString -String $Encrypted
$Bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureToken)
try {
    $Token = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Bstr)
    $env:TELEGRAM_REPLY_WATCHER_BOT_TOKEN = $Token
    $env:TELEGRAM_REPLY_WATCHER_CHAT_ID = $ChatId
    $env:TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID = $TargetBotId
    Write-Output "Launching Telegram poller."
    Push-Location $ProjectRoot
    try {
        & $PythonPath -u -m windows.TelegramReplyWatcher.bridge.telegram_poller
        if ($LASTEXITCODE -ne 0) {
            throw "Telegram Reply Watcher bridge exited with code $LASTEXITCODE."
        }
    }
    finally {
        Pop-Location
    }
}
finally {
    Remove-Item Env:\TELEGRAM_REPLY_WATCHER_BOT_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:\TELEGRAM_REPLY_WATCHER_CHAT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:\TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID -ErrorAction SilentlyContinue
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Bstr)
    $Token = $null
    $SecureToken = $null
}
