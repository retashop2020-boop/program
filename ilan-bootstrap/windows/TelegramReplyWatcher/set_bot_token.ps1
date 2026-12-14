$ErrorActionPreference = "Stop"
$SecretDir = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher"
New-Item -ItemType Directory -Force -Path $SecretDir | Out-Null
$Token = Read-Host "Telegram bot token" -AsSecureString
if ($Token.Length -lt 20) { throw "Token looks too short." }
$Token | ConvertFrom-SecureString | Set-Content -Encoding ascii (Join-Path $SecretDir "bot-token.dpapi")
Write-Output "Bot token saved with Windows DPAPI for this user."
