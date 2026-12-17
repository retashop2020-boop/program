param(
    [string]$PythonPath = "",
    [string]$ProjectRoot = "",
    [string]$ChatId = "-1004416890064",
    [string]$TargetBotId = "9226165876"
)

$ErrorActionPreference = "Stop"
$SecretFile = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher\bot-token.dpapi"
if (-not (Test-Path $SecretFile)) {
    throw "Bot token is not configured. Run set_bot_token.ps1 first."
}
if (-not $PythonPath) {
    $PythonPath = (Get-Command python.exe -ErrorAction Stop).Source
}
$Encrypted = Get-Content -Raw $SecretFile
$SecureToken = ConvertTo-SecureString $Encrypted
$Bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($SecureToken)
try {
    $env:TELEGRAM_REPLY_WATCHER_BOT_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Bstr)
    $env:TELEGRAM_REPLY_WATCHER_CHAT_ID = $ChatId
    $env:TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID = $TargetBotId
    if (-not $ProjectRoot) {
        $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
    }
    if (-not (Test-Path $ProjectRoot)) {
        throw "Project root not found: $ProjectRoot"
    }
    Push-Location $ProjectRoot
    try {
        & $PythonPath -m windows.TelegramReplyWatcher.bridge.telegram_poller
        if ($LASTEXITCODE -ne 0) { throw "Telegram bridge exited with code $LASTEXITCODE." }
    }
    finally {
        Pop-Location
    }
}
finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Bstr)
    Remove-Item Env:TELEGRAM_REPLY_WATCHER_BOT_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:TELEGRAM_REPLY_WATCHER_CHAT_ID -ErrorAction SilentlyContinue
    Remove-Item Env:TELEGRAM_REPLY_WATCHER_TARGET_BOT_ID -ErrorAction SilentlyContinue
}
