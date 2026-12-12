$script:IlanConfig = @{
    PythonExe       = "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe"
    OllamaExe       = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"
    ProjectPath     = "\\wsl.localhost\Ubuntu\home\zardakh\ilan-lab\ilan-bootstrap"
    WorkspacePath   = "/home/zardakh/ilan-lab/ilan-workbench/workspace"
    SecretPath      = "$env:LOCALAPPDATA\Ilan\secrets\relay-token.dpapi"
    RelayAddress    = "172.24.32.1"
    RelayPort       = 18765
    OllamaPort      = 11434
    WslDistribution = "Ubuntu"
}

function Get-IlanConfiguration {
    return $script:IlanConfig.Clone()
}
function Initialize-IlanTokenEnvironment {
    $secretPath = $script:IlanConfig.SecretPath

    if (-not (Test-Path -LiteralPath $secretPath -PathType Leaf)) {
        throw "Ilan token store not found."
    }

    $encrypted = [System.IO.File]::ReadAllText($secretPath).Trim()
    $secureToken = ConvertTo-SecureString -String $encrypted -ErrorAction Stop
    $bstr = [IntPtr]::Zero

    try {
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
        $plainToken = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)

        if ($plainToken.Length -ne 44) {
            throw "Invalid Ilan token length."
        }

        $env:ILAN_RELAY_TOKEN = $plainToken

        $entries = @()
        if ($env:WSLENV) {
            $entries = @($env:WSLENV -split ';')
        }

        if ($entries -notcontains 'ILAN_RELAY_TOKEN/u') {
            $env:WSLENV = (@($entries | Where-Object { $_ }) + 'ILAN_RELAY_TOKEN/u') -join ';'
        }

        return $true
    }
    finally {
        if ($bstr -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
        }
        $plainToken = $null
        $secureToken = $null
        $encrypted = $null
    }
}
function Get-IlanRelayProcess {
    $connections = @(Get-NetTCPConnection -State Listen -LocalPort $script:IlanConfig.RelayPort -ErrorAction SilentlyContinue)

    foreach ($connection in $connections) {
        if ($connection.LocalAddress -ne $script:IlanConfig.RelayAddress) {
            continue
        }

        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" -ErrorAction SilentlyContinue

        if (
            $process.ExecutablePath -ieq $script:IlanConfig.PythonExe -and
            (($process.CommandLine -match 'core\.relay_server' -and $process.CommandLine -match '172\.24\.32\.1.*18765') -or $process.CommandLine -match '-m\s+core\.windows_relay_runner')
        ) {
            return $process
        }
    }

    return $null
}
function Test-IlanRelayAuthentication {
    Initialize-IlanTokenEnvironment | Out-Null

    $uri = "http://$($script:IlanConfig.RelayAddress):$($script:IlanConfig.RelayPort)/api/chat"
    [System.Net.ServicePointManager]::FindServicePoint([uri]$uri).Expect100Continue = $false

    $headers = @{
        "X-Relay-Token" = $env:ILAN_RELAY_TOKEN
    }

    try {
        Invoke-WebRequest `
            -Uri $uri `
            -Method POST `
            -Headers $headers `
            -ContentType "text/plain" `
            -Body "{}" `
            -TimeoutSec 5 `
            -UseBasicParsing `
            -ErrorAction Stop | Out-Null

        return [PSCustomObject]@{
            Reachable      = $true
            Authenticated  = $false
            Status         = "UNEXPECTED_RESPONSE"
        }
    }
    catch {
        $response = $_.Exception.Response

        if ($null -eq $response) {
            return [PSCustomObject]@{
                Reachable      = $false
                Authenticated  = $false
                Status         = "CONNECTION_FAILED"
            }
        }

        $statusCode = [int]$response.StatusCode

        switch ($statusCode) {
            415 {
                return [PSCustomObject]@{
                    Reachable      = $true
                    Authenticated  = $true
                    Status         = "TOKEN_VALID"
                }
            }
            401 {
                return [PSCustomObject]@{
                    Reachable      = $true
                    Authenticated  = $false
                    Status         = "TOKEN_INVALID"
                }
            }
            503 {
                return [PSCustomObject]@{
                    Reachable      = $true
                    Authenticated  = $false
                    Status         = "TOKEN_NOT_CONFIGURED"
                }
            }
            default {
                return [PSCustomObject]@{
                    Reachable      = $true
                    Authenticated  = $false
                    Status         = "HTTP_$statusCode"
                }
            }
        }
    }
}
function Get-IlanOllamaProcess {
    $connections = @(Get-NetTCPConnection -State Listen -LocalPort $script:IlanConfig.OllamaPort -ErrorAction SilentlyContinue)

    foreach ($connection in $connections) {
        if ($connection.LocalAddress -ne $script:IlanConfig.RelayAddress) {
            continue
        }

        $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($connection.OwningProcess)" -ErrorAction SilentlyContinue

        if (
            $process.ExecutablePath -ieq $script:IlanConfig.OllamaExe -and
            $process.CommandLine -match 'serve'
        ) {
            return $process
        }
    }

    return $null
}
function Test-IlanOllama {
    $uri = "http://$($script:IlanConfig.RelayAddress):$($script:IlanConfig.OllamaPort)/api/tags"

    try {
        $response = Invoke-RestMethod -Uri $uri -TimeoutSec 5 -ErrorAction Stop
        return [PSCustomObject]@{
            Available  = $true
            ModelCount = @($response.models).Count
        }
    }
    catch {
        return [PSCustomObject]@{
            Available  = $false
            ModelCount = 0
        }
    }
}
function Start-IlanOllama {
    $health = Test-IlanOllama

    if ($health.Available) {
        return [PSCustomObject]@{
            Started    = $false
            Available  = $true
            ModelCount = $health.ModelCount
            ProcessId  = (Get-IlanOllamaProcess).ProcessId
            Status     = "ALREADY_RUNNING"
        }
    }

    $existing = Get-IlanOllamaProcess

    if ($existing) {
        throw "Ollama process exists but API is not responding. PID=$($existing.ProcessId)"
    }

    if (-not (Test-Path -LiteralPath $script:IlanConfig.OllamaExe -PathType Leaf)) {
        throw "Ollama executable not found."
    }

    $previousHost = $env:OLLAMA_HOST

    try {
        $env:OLLAMA_HOST = "$($script:IlanConfig.RelayAddress):$($script:IlanConfig.OllamaPort)"

        $process = Start-Process `
            -FilePath $script:IlanConfig.OllamaExe `
            -ArgumentList "serve" `
            -WindowStyle Hidden `
            -PassThru
    }
    finally {
        $env:OLLAMA_HOST = $previousHost
    }

    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Seconds 1

        $health = Test-IlanOllama

        if ($health.Available) {
            return [PSCustomObject]@{
                Started    = $true
                Available  = $true
                ModelCount = $health.ModelCount
                ProcessId  = $process.Id
                Status     = "STARTED"
            }
        }
    }

    throw "Ollama did not become available within 20 seconds. PID=$($process.Id)"
}
function Start-IlanRelay {
    Initialize-IlanTokenEnvironment | Out-Null

    $existing = Get-IlanRelayProcess

    if ($null -ne $existing) {
        $auth = Test-IlanRelayAuthentication

        if ($auth.Reachable -and $auth.Authenticated) {
            return [PSCustomObject]@{
                Started = $false
                Available = $true
                Authenticated = $true
                ProcessId = $existing.ProcessId
                Status = "ALREADY_RUNNING"
            }
        }

        $stop = Stop-IlanRelay

        if (-not $stop.Stopped -or $null -ne $stop.RemainingListenerProcessId) {
            return [PSCustomObject]@{
                Started = $false
                Available = $false
                Authenticated = $false
                ProcessId = $stop.RemainingListenerProcessId
                Status = "RECOVERY_STOP_FAILED_$($stop.Status)"
            }
        }
    }

    $listeners = @(Get-NetTCPConnection -State Listen -LocalPort $script:IlanConfig.RelayPort -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -in @($script:IlanConfig.RelayAddress, "0.0.0.0", "::") })

    if ($listeners.Count -gt 0) {
        return [PSCustomObject]@{
            Started = $false
            Available = $false
            Authenticated = $false
            ProcessId = $listeners[0].OwningProcess
            Status = "PORT_OCCUPIED_UNKNOWN"
        }
    }

    $runner = Join-Path $script:IlanConfig.ProjectPath "core\windows_relay_runner.py"

    if (-not (Test-Path -LiteralPath $script:IlanConfig.ProjectPath -PathType Container)) {
        throw "Ilan project path not found."
    }

    if (-not (Test-Path -LiteralPath $runner -PathType Leaf)) {
        throw "Windows Relay runner not found."
    }

    $proc = Start-Process -FilePath $script:IlanConfig.PythonExe -ArgumentList "-m core.windows_relay_runner" -WorkingDirectory $script:IlanConfig.ProjectPath -WindowStyle Hidden -PassThru -ErrorAction Stop

    $relay = $null
    $deadline = (Get-Date).AddSeconds(15)

    do {
        $relay = Get-IlanRelayProcess

        if ($null -ne $relay) {
            break
        }

        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)

    if ($null -eq $relay) {
        return [PSCustomObject]@{
            Started = $true
            Available = $false
            Authenticated = $false
            ProcessId = $proc.Id
            Status = "START_TIMEOUT"
        }
    }

    $auth = $null
    $authDeadline = (Get-Date).AddSeconds(5)

    do {
        $auth = Test-IlanRelayAuthentication

        if ($auth.Authenticated) {
            break
        }

        if ($auth.Status -in @("TOKEN_INVALID", "TOKEN_NOT_CONFIGURED")) {
            break
        }

        if ((Get-Date) -lt $authDeadline) {
            Start-Sleep -Milliseconds 250
        }
    } while ((Get-Date) -lt $authDeadline)

    $authStatus = if ($auth.Authenticated) {
        "STARTED"
    }
    elseif ($auth.Status -in @("TOKEN_INVALID", "TOKEN_NOT_CONFIGURED")) {
        "AUTH_FAILED"
    }
    else {
        "CONNECTION_FAILED"
    }

    return [PSCustomObject]@{
        Started = $true
        Available = ($auth.Reachable -and $auth.Authenticated)
        Authenticated = $auth.Authenticated
        ProcessId = $relay.ProcessId
        Status = $authStatus
    }
}
function Stop-IlanRelay {
    $relay = Get-IlanRelayProcess

    if ($null -eq $relay) {
        return [PSCustomObject]@{
            Stopped = $false
            ProcessId = $null
            Status = "NOT_RUNNING"
            RemainingListenerProcessId = $null
        }
    }

    if ($relay.CommandLine -notmatch '-m\s+core\.windows_relay_runner') {
        return [PSCustomObject]@{
            Stopped = $false
            ProcessId = $relay.ProcessId
            Status = "LEGACY_RELAY_PROTECTED"
            RemainingListenerProcessId = $relay.ProcessId
        }
    }

    $processId = [int]$relay.ProcessId
    $eventName = "Local\IlanWindowsRelayStop-$processId"
    $process = Get-Process -Id $processId -ErrorAction SilentlyContinue

    if ($null -eq $process) {
        return [PSCustomObject]@{
            Stopped = $true
            ProcessId = $processId
            Status = "ALREADY_EXITED"
            RemainingListenerProcessId = $null
        }
    }

    try {
        $stopEvent = [System.Threading.EventWaitHandle]::OpenExisting($eventName)
    }
    catch {
        return [PSCustomObject]@{
            Stopped = $false
            ProcessId = $processId
            Status = "STOP_EVENT_NOT_FOUND"
            RemainingListenerProcessId = $processId
        }
    }

    try {
        $null = $stopEvent.Set()
    }
    catch {
        $stopEvent.Dispose()
        return [PSCustomObject]@{
            Stopped = $false
            ProcessId = $processId
            Status = "STOP_SIGNAL_FAILED"
            RemainingListenerProcessId = $null
        }
    }

    $stopEvent.Dispose()

    if (-not $process.WaitForExit(15000)) {
        return [PSCustomObject]@{
            Stopped = $false
            ProcessId = $processId
            Status = "STOP_TIMEOUT"
            RemainingListenerProcessId = $processId
        }
    }

    $deadline = (Get-Date).AddSeconds(5)
    $listeners = @()

    do {
        $listeners = @(
            Get-NetTCPConnection -State Listen -LocalPort $script:IlanConfig.RelayPort -ErrorAction SilentlyContinue |
            Where-Object {
                $_.LocalAddress -in @(
                    $script:IlanConfig.RelayAddress,
                    "0.0.0.0",
                    "::"
                )
            }
        )

        if ($listeners.Count -eq 0) {
            break
        }

        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)

    if ($listeners.Count -gt 0) {
        return [PSCustomObject]@{
            Stopped = $true
            ProcessId = $processId
            Status = "STOPPED_PORT_STILL_OCCUPIED"
            RemainingListenerProcessId = $listeners[0].OwningProcess
        }
    }

    return [PSCustomObject]@{
        Stopped = $true
        ProcessId = $processId
        Status = "STOPPED"
        RemainingListenerProcessId = $null
    }
}
Export-ModuleMember -Function Get-IlanConfiguration, Start-IlanRelay, Initialize-IlanTokenEnvironment, Get-IlanRelayProcess, Get-IlanOllamaProcess, Test-IlanOllama, Start-IlanOllama, Test-IlanRelayAuthentication, Stop-IlanRelay
