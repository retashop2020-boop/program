$logDir=Join-Path $env:LOCALAPPDATA "Ilan\logs"; New-Item -ItemType Directory -Path $logDir -Force | Out-Null; $logFile=Join-Path $logDir "Orchestrator.log"; $stage="Initialization"; try {
$ErrorActionPreference = "Stop"
$modulePath = Join-Path $PSScriptRoot "IlanStartup.psm1"
Import-Module $modulePath -Force
$config = Get-IlanConfiguration
$stage = "Ollama startup"; Write-Host "[1/4] Checking Ollama..."
$ollama = Start-IlanOllama
if (-not $ollama.Available) { throw "Ollama is unavailable." }
$stage = "Model verification"; $tags = Invoke-RestMethod "http://$($config.RelayAddress):$($config.OllamaPort)/api/tags" -TimeoutSec 5
$targetModel = "gpt-oss-20b-local:latest"
if (-not ($tags.models | Where-Object { $_.name -eq $targetModel })) { throw "Target model is missing: $targetModel" }
Write-Host "[2/4] Ollama healthy; target model available."
$stage = "Relay startup"; Write-Host "[3/4] Starting authenticated Relay..."
$relay = Start-IlanRelay
if (-not $relay.Authenticated) { throw "Relay authentication failed: $($relay.Status)" }
$stage = "Relay verification"; Write-Host "[4/4] Relay authenticated."
Write-Host "INFRASTRUCTURE_READY | Ollama=$($ollama.Status) | Models=$($ollama.ModelCount) | Relay=$($relay.Status)"

} catch { Add-Content -LiteralPath $logFile -Value ("[{0}] FAILED | Stage={1} | Error={2}" -f (Get-Date -Format o),$stage,$_.Exception.Message); exit 1 }
