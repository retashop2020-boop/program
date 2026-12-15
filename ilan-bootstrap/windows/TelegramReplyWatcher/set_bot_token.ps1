param()

$ErrorActionPreference = "Stop"
$SecretDir = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher"
$SecretPath = Join-Path $SecretDir "bot-token.dpapi"
New-Item -ItemType Directory -Force -Path $SecretDir | Out-Null

$SecureToken = Read-Host "Enter TowerForIgorBot token" -AsSecureString
if ($SecureToken.Length -lt 1) {
    throw "Token cannot be empty."
}

$Encrypted = ConvertFrom-SecureString -SecureString $SecureToken
[System.IO.File]::WriteAllText($SecretPath, $Encrypted, (New-Object System.Text.UTF8Encoding($false)))
Write-Output "Encrypted bot token saved outside the repository:"
Write-Output $SecretPath
