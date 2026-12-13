$ErrorActionPreference = "Stop"
$orchestratorPath = Join-Path $PSScriptRoot "..\..\windows\IlanOrchestrator.ps1"
$global:IlanOrchestratorTestCalls = [System.Collections.Generic.List[string]]::new()
$oldLocalAppData = $env:LOCALAPPDATA
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("IlanOrchestratorTest-" + [guid]::NewGuid().ToString("N"))

function Import-Module {
    param([string]$Name, [switch]$Force)
    $global:IlanOrchestratorTestCalls.Add("Import-Module")
}
function Get-IlanConfiguration {
    $global:IlanOrchestratorTestCalls.Add("Get-IlanConfiguration")
    return @{ RelayAddress = "127.0.0.1"; OllamaPort = 11434 }
}
function Start-IlanOllama {
    $global:IlanOrchestratorTestCalls.Add("Start-IlanOllama")
    return @{ Available = $true; Status = "MOCK_OLLAMA"; ModelCount = 1 }
}
function Invoke-RestMethod {
    param([string]$Uri, [int]$TimeoutSec)
    $global:IlanOrchestratorTestCalls.Add("Verify-Model")
    return @{ models = @(@{ name = "gpt-oss-20b-local:latest" }) }
}
function Start-IlanRelay {
    $global:IlanOrchestratorTestCalls.Add("Start-IlanRelay")
    return @{ Authenticated = $true; Status = "MOCK_RELAY" }
}

try {
    $env:LOCALAPPDATA = $testRoot
    New-Item -ItemType Directory -Path $testRoot -Force | Out-Null
    & $orchestratorPath

    $expected = @("Import-Module", "Get-IlanConfiguration", "Start-IlanOllama", "Verify-Model", "Start-IlanRelay")
    if (($global:IlanOrchestratorTestCalls -join "|") -ne ($expected -join "|")) {
        throw "Unexpected Orchestrator order: $($global:IlanOrchestratorTestCalls -join ' -> ')"
    }

    "PASS: Orchestrator starts Ollama, verifies the target model, then starts authenticated Relay."
}
finally {
    $env:LOCALAPPDATA = $oldLocalAppData
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
