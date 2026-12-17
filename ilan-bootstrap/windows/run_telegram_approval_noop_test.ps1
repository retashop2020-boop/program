param(
    [ValidateRange(15, 300)]
    [int]$TimeoutSeconds = 180,
    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[0-9]+$")]
    [string]$OriginMessageId
)

$ErrorActionPreference = "Stop"
$ModulePath = Join-Path $PSScriptRoot "IlanStartup.psm1"
$ApprovalDatabase = Join-Path $env:LOCALAPPDATA "Ilan\TelegramReplyWatcher\events.sqlite3"
$PreviousToken = $env:ILAN_TELEGRAM_BOT_TOKEN
$PreviousApprovalDatabase = $env:ILAN_APPROVAL_DB
$PreviousTimeout = $env:ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS
$PreviousOriginMessageId = $env:ILAN_TELEGRAM_ORIGIN_MESSAGE_ID
$PreviousWslEnv = $env:WSLENV

try {
    Import-Module $ModulePath -Force
    Initialize-IlanTelegramTokenEnvironment | Out-Null

    $WslApprovalDatabase = & wsl.exe --distribution Ubuntu --exec wslpath -u $ApprovalDatabase
    if ($LASTEXITCODE -ne 0 -or -not $WslApprovalDatabase) {
        throw "Could not resolve the shared approval database path in WSL."
    }

    $env:ILAN_APPROVAL_DB = (@($WslApprovalDatabase) -join "").Trim()
    $env:ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS = [string]$TimeoutSeconds
    $env:ILAN_TELEGRAM_ORIGIN_MESSAGE_ID = $OriginMessageId

    $entries = @()
    if ($env:WSLENV) {
        $entries = @($env:WSLENV -split ':' | Where-Object {
            $_ -and $_ -notmatch '^ILAN_APPROVAL_DB(/.*)?$' -and
            $_ -notmatch '^ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS(/.*)?        })
    }
    $env:WSLENV = (@($entries) + @(
        'ILAN_TELEGRAM_BOT_TOKEN/u',
        'ILAN_APPROVAL_DB/u',
        'ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS/u',
        'ILAN_TELEGRAM_ORIGIN_MESSAGE_ID/u'
    ) | Select-Object -Unique) -join ':'

    & wsl.exe --distribution Ubuntu --exec env PYTHONPATH=/home/zardakh/ilan-lab/ilan-bootstrap /home/zardakh/ilan-lab/ilan-bootstrap/.venv/bin/python -m tools.telegram_approval_noop_test
    $ExitCode = $LASTEXITCODE
    if ($ExitCode -ne 0) {
        throw "NO-OP Telegram approval transport test exited with code $ExitCode."
    }
}
finally {
    $env:ILAN_TELEGRAM_BOT_TOKEN = $PreviousToken
    $env:ILAN_APPROVAL_DB = $PreviousApprovalDatabase
    $env:ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS = $PreviousTimeout
    $env:ILAN_TELEGRAM_ORIGIN_MESSAGE_ID = $PreviousOriginMessageId
    $env:WSLENV = $PreviousWslEnv
    Remove-Module IlanStartup -ErrorAction SilentlyContinue
}
 -and
            $_ -notmatch '^ILAN_TELEGRAM_ORIGIN_MESSAGE_ID(/.*)?        })
    }
    $env:WSLENV = (@($entries) + @(
        'ILAN_TELEGRAM_BOT_TOKEN/u',
        'ILAN_APPROVAL_DB/u',
        'ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS/u'
    ) | Select-Object -Unique) -join ':'

    & wsl.exe --distribution Ubuntu --exec env PYTHONPATH=/home/zardakh/ilan-lab/ilan-bootstrap /home/zardakh/ilan-lab/ilan-bootstrap/.venv/bin/python -m tools.telegram_approval_noop_test
    $ExitCode = $LASTEXITCODE
    if ($ExitCode -ne 0) {
        throw "NO-OP Telegram approval transport test exited with code $ExitCode."
    }
}
finally {
    $env:ILAN_TELEGRAM_BOT_TOKEN = $PreviousToken
    $env:ILAN_APPROVAL_DB = $PreviousApprovalDatabase
    $env:ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS = $PreviousTimeout
    $env:WSLENV = $PreviousWslEnv
    Remove-Module IlanStartup -ErrorAction SilentlyContinue
}

        })
    }
    $env:WSLENV = (@($entries) + @(
        'ILAN_TELEGRAM_BOT_TOKEN/u',
        'ILAN_APPROVAL_DB/u',
        'ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS/u'
    ) | Select-Object -Unique) -join ':'

    & wsl.exe --distribution Ubuntu --exec env PYTHONPATH=/home/zardakh/ilan-lab/ilan-bootstrap /home/zardakh/ilan-lab/ilan-bootstrap/.venv/bin/python -m tools.telegram_approval_noop_test
    $ExitCode = $LASTEXITCODE
    if ($ExitCode -ne 0) {
        throw "NO-OP Telegram approval transport test exited with code $ExitCode."
    }
}
finally {
    $env:ILAN_TELEGRAM_BOT_TOKEN = $PreviousToken
    $env:ILAN_APPROVAL_DB = $PreviousApprovalDatabase
    $env:ILAN_TELEGRAM_NOOP_TIMEOUT_SECONDS = $PreviousTimeout
    $env:WSLENV = $PreviousWslEnv
    Remove-Module IlanStartup -ErrorAction SilentlyContinue
}
