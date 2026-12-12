$ErrorActionPreference = "Stop"
$modulePath = Join-Path $PSScriptRoot "..\..\windows\IlanStartup.psm1"
Import-Module $modulePath -Force
$module = Get-Module IlanStartup

function Assert-Equal {
    param($Actual, $Expected, [string]$Name)
    if ($Actual -ne $Expected) {
        throw "$Name failed: expected '$Expected', got '$Actual'."
    }
}

$module.Invoke({
    foreach ($case in @(
        @{ Name = "STARTED"; Reachable = $true; Authenticated = $true; Expected = "STARTED" },
        @{ Name = "AUTH_FAILED"; Reachable = $true; Authenticated = $false; Expected = "AUTH_FAILED" },
        @{ Name = "CONNECTION_FAILED"; Reachable = $false; Authenticated = $false; Expected = "CONNECTION_FAILED" }
    )) {
        $script:relayLookupCount = 0
        $script:authResult = $case
        Set-Item Function:\Initialize-IlanTokenEnvironment { return $true }
        Set-Item Function:\Get-IlanRelayProcess {
            $script:relayLookupCount++
            if ($script:relayLookupCount -eq 1) { return $null }
            return [pscustomobject]@{ ProcessId = 24680 }
        }
        Set-Item Function:\Get-NetTCPConnection { return @() }
        Set-Item Function:\Test-Path { return $true }
        Set-Item Function:\Start-Process { return [pscustomobject]@{ Id = 24680 } }
        Set-Item Function:\Test-IlanRelayAuthentication {
            return [pscustomobject]@{
                Reachable = $script:authResult.Reachable
                Authenticated = $script:authResult.Authenticated
                Status = "MOCK"
            }
        }
        $result = Start-IlanRelay
        if ($result.Status -ne $case.Expected) {
            throw "$($case.Name) failed: expected '$($case.Expected)', got '$($result.Status)'."
        }
    }

    Set-Item Function:\Get-IlanRelayProcess {
        return [pscustomobject]@{
            ProcessId = 24681
            CommandLine = "python -m core.windows_relay_runner"
        }
    }
    Set-Item Function:\Get-Process {
        return [pscustomobject]@{ Id = 24681 }
    }
    $stop = Stop-IlanRelay
    if ($stop.Status -ne "STOP_EVENT_NOT_FOUND") {
        throw "STOP_EVENT_NOT_FOUND failed: got '$($stop.Status)'."
    }
    if ($stop.RemainingListenerProcessId -ne 24681) {
        throw "STOP_EVENT_NOT_FOUND did not preserve PID 24681."
    }
})

"PASS: STARTED"
"PASS: AUTH_FAILED"
"PASS: CONNECTION_FAILED"
"PASS: STOP_EVENT_NOT_FOUND preserves PID"
"All Windows Relay recovery tests passed."
