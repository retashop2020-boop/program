$ErrorActionPreference = "Stop"
$orchestratorPath = Join-Path $PSScriptRoot "..\..\windows\IlanOrchestrator.ps1"
$script:calls = [System.Collections.Generic.List[string]]::new()
$oldLocalAppData = $env:LOCALAPPDATA
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("IlanOrchestratorTest-" + [guid]::NewGuid().ToString("N"))

function Import-Module {
    param([string]$Name, [switch]$Force)
    $script:calls.Add("Import-Module")
}
function Get-IlanConfiguration {
    $script:calls.Add("Get-IlanConfiguration")
    return @{ RelayAddress = "127.0.0.1"; OllamaPort = 11434 }
}
function Start-IlanOllama {
    $script:calls.Add("Start-IlanOllama")
    return @{ Available = $true; Status = "MOCK_OLLAMA"; ModelCount = 1 }
}
function Invoke-RestMethod {
    param([string]$Uri, [int]$TimeoutSec)
    $script:calls.Add("Verify-Model")
    return @{ models = @(@{ name = "gpt-oss-20b-local:latest" }) }
}
function Start-IlanRelay {
    $script:calls.Add("Start-IlanRelay")
    return @{ Authenticated = $true; Status = "MOCK_RELAY" }
}

try {
    $env:LOCALAPPDATA = $testRoot
    New-Item -ItemType Directory -Path $testRoot -Force | Out-Null
    & $orchestratorPath

    $expected = @("Import-Module", "Get-IlanConfiguration", "Start-IlanOllama", "Verify-Model", "Start-IlanRelay")
    if (($script:calls -join "|") -ne ($expected -join "|")) {
        throw "Unexpected Orchestrator order: $($script:calls -join ' -> ')"
    }

    "PASS: Orchestrator starts Ollama, verifies the target model, then starts authenticated Relay."
}
finally {
    $env:LOCALAPPDATA = $oldLocalAppData
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
