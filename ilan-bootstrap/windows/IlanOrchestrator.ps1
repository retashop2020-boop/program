$ErrorActionPreference = "Stop"
$logDir = Join-Path $env:LOCALAPPDATA "Ilan\logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$logFile = Join-Path $logDir "Orchestrator.log"
$stage = "Initialization"
$exitCode = 0
$relayProcessId = 0
$stopRelayOnExit = $false
$originalWslEnv = $env:WSLENV
$originalRelayToken = $env:ILAN_RELAY_TOKEN
$originalTelegramToken = $env:ILAN_TELEGRAM_BOT_TOKEN
$originalApprovalDb = $env:ILAN_APPROVAL_DB

try {
    $modulePath = Join-Path $PSScriptRoot "IlanStartup.psm1"
    Import-Module $modulePath -Force
    $config = Get-IlanConfiguration

    $stage = "Ollama startup"
    Write-Host "[1/4] Checking Ollama..."
    $ollama = Start-IlanOllama
    if (-not $ollama.Available) {
        throw "Ollama is unavailable."
    }

    $stage = "Model verification"
    $tags = Invoke-RestMethod "http://$($config.RelayAddress):$($config.OllamaPort)/api/tags" -TimeoutSec 5
    $targetModel = "gpt-oss-20b-local:latest"
    if (-not ($tags.models | Where-Object { $_.name -eq $targetModel })) {
        throw "Target model is missing: $targetModel"
    }
    Write-Host "[2/4] Ollama healthy; target model available."

    $stage = "Relay startup"
    Write-Host "[3/4] Starting authenticated Relay..."
    $relay = Start-IlanRelay
    if ($relay.Started -and $relay.ProcessId) {
        $relayProcessId = [int]$relay.ProcessId
        $stopRelayOnExit = $true
    }
    if (-not $relay.Authenticated) {
        throw "Relay authentication failed: $($relay.Status)"
    }
    Write-Host "[4/4] Relay authenticated: $($relay.Status)"

    $stage = "Telegram credential setup"
    Initialize-IlanTelegramTokenEnvironment | Out-Null

    # Approval SQLite is Windows-owned; WSL receives only the authenticated Relay token.
    Remove-Item Env:ILAN_APPROVAL_DB -ErrorAction SilentlyContinue
    $wslEnvEntries = @()
    if ($env:WSLENV) {
        $wslEnvEntries = @($env:WSLENV -split ':' | Where-Object {
            $_ -and $_ -notmatch '^ILAN_APPROVAL_DB(/.*)?    $stage = "Ilan runtime"
    $mainPath = "$($config.WslBootstrapPath.TrimEnd('/'))/main.py"
    Write-Host "Starting Ilan in WSL..."
    & wsl.exe -d $config.WslDistribution --exec $config.WslPythonExe $mainPath
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "Ilan exited with code $exitCode."
    }
}
catch {
    $exitCode = 1
    Add-Content -LiteralPath $logFile -Value ("[{0}] FAILED | Stage={1} | Error={2}" -f (Get-Date -Format o), $stage, $_.Exception.Message)
    Write-Error $_
}
finally {
    if ($stopRelayOnExit -and $relayProcessId -gt 0) {
        try {
            $stop = Stop-IlanRelay -ExpectedProcessId $relayProcessId
            if ($stop.Status -notin @("STOPPED", "ALREADY_EXITED", "EXPECTED_PROCESS_NOT_RUNNING")) {
                $exitCode = 1
                Add-Content -LiteralPath $logFile -Value ("[{0}] RELAY_STOP_WARNING | PID={1} | Status={2}" -f (Get-Date -Format o), $relayProcessId, $stop.Status)
                Write-Warning "Relay shutdown needs attention: $($stop.Status)"
            }
        }
        catch {
            $exitCode = 1
            Add-Content -LiteralPath $logFile -Value ("[{0}] RELAY_STOP_FAILED | PID={1} | Error={2}" -f (Get-Date -Format o), $relayProcessId, $_.Exception.Message)
        }
    }

    $env:WSLENV = $originalWslEnv
    if ($null -eq $originalRelayToken) { Remove-Item Env:ILAN_RELAY_TOKEN -ErrorAction SilentlyContinue } else { $env:ILAN_RELAY_TOKEN = $originalRelayToken }
    if ($null -eq $originalTelegramToken) { Remove-Item Env:ILAN_TELEGRAM_BOT_TOKEN -ErrorAction SilentlyContinue } else { $env:ILAN_TELEGRAM_BOT_TOKEN = $originalTelegramToken }
    if ($null -eq $originalApprovalDb) { Remove-Item Env:ILAN_APPROVAL_DB -ErrorAction SilentlyContinue } else { $env:ILAN_APPROVAL_DB = $originalApprovalDb }
}

exit $exitCode

        })
    }
    $env:WSLENV = (@($wslEnvEntries | Select-Object -Unique) -join ':')

    $stage = "Ilan runtime"
    $mainPath = "$($config.WslBootstrapPath.TrimEnd('/'))/main.py"
    Write-Host "Starting Ilan in WSL..."
    & wsl.exe -d $config.WslDistribution --exec $config.WslPythonExe $mainPath
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "Ilan exited with code $exitCode."
    }
}
catch {
    $exitCode = 1
    Add-Content -LiteralPath $logFile -Value ("[{0}] FAILED | Stage={1} | Error={2}" -f (Get-Date -Format o), $stage, $_.Exception.Message)
    Write-Error $_
}
finally {
    if ($stopRelayOnExit -and $relayProcessId -gt 0) {
        try {
            $stop = Stop-IlanRelay -ExpectedProcessId $relayProcessId
            if ($stop.Status -notin @("STOPPED", "ALREADY_EXITED", "EXPECTED_PROCESS_NOT_RUNNING")) {
                $exitCode = 1
                Add-Content -LiteralPath $logFile -Value ("[{0}] RELAY_STOP_WARNING | PID={1} | Status={2}" -f (Get-Date -Format o), $relayProcessId, $stop.Status)
                Write-Warning "Relay shutdown needs attention: $($stop.Status)"
            }
        }
        catch {
            $exitCode = 1
            Add-Content -LiteralPath $logFile -Value ("[{0}] RELAY_STOP_FAILED | PID={1} | Error={2}" -f (Get-Date -Format o), $relayProcessId, $_.Exception.Message)
        }
    }

    $env:WSLENV = $originalWslEnv
    if ($null -eq $originalRelayToken) { Remove-Item Env:ILAN_RELAY_TOKEN -ErrorAction SilentlyContinue } else { $env:ILAN_RELAY_TOKEN = $originalRelayToken }
    if ($null -eq $originalTelegramToken) { Remove-Item Env:ILAN_TELEGRAM_BOT_TOKEN -ErrorAction SilentlyContinue } else { $env:ILAN_TELEGRAM_BOT_TOKEN = $originalTelegramToken }
    if ($null -eq $originalApprovalDb) { Remove-Item Env:ILAN_APPROVAL_DB -ErrorAction SilentlyContinue } else { $env:ILAN_APPROVAL_DB = $originalApprovalDb }
}

exit $exitCode
