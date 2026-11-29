$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$environmentPath = Join-Path $repositoryRoot ".env"

if (-not (Test-Path $environmentPath)) {
    Write-Error "Missing $environmentPath. Run 'npm run setup:dev' once before starting."
    exit 1
}

$environmentLines = @(Get-Content -LiteralPath $environmentPath)
$missing = [ordered]@{
    MEGA_SERVICE_URL             = "http://127.0.0.1:8100"
    MEGA_SERVICE_TIMEOUT_SECONDS = "120"
}
$appended = @()
foreach ($key in $missing.Keys) {
    if (-not ($environmentLines | Where-Object { $_ -match "^\s*$key\s*=" })) {
        $appended += "$key=$($missing[$key])"
    }
}
if ($appended.Count -gt 0) {
    # Add-Content does not insert a separator, so a file without a trailing
    # newline would otherwise have the new key concatenated onto the last value.
    $existing = [IO.File]::ReadAllText($environmentPath)
    if ($existing.Length -gt 0 -and -not $existing.EndsWith("`n")) {
        $existing += "`r`n"
    }
    $existing += ($appended -join "`r`n") + "`r`n"
    [IO.File]::WriteAllText($environmentPath, $existing, (New-Object Text.UTF8Encoding($false)))
    Write-Host "Added to .env: $($appended -join ', ')"
}

function Stop-ProcessTree([int]$ProcessId, [string]$Reason) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $process) {
        # A listening socket stays attributed to the parent that opened it even
        # after that parent exits, while its spawned uvicorn worker keeps
        # serving. Those surviving children are the real port holders.
        $orphans = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
            $_.ParentProcessId -eq $ProcessId -and $_.Name -in @('node.exe', 'python.exe')
        })
        foreach ($orphan in $orphans) {
            Write-Host "Stopping orphaned worker (PID $($orphan.ProcessId)) - $Reason"
            & taskkill /PID $orphan.ProcessId /T /F 2>&1 | Out-Null
        }
        return
    }
    if ($process.Name -notin @('node.exe', 'python.exe')) {
        Write-Warning "Port owner PID $ProcessId is $($process.Name); leaving it alone."
        return
    }
    Write-Host "Stopping stale dev server (PID $ProcessId, $($process.Name)) - $Reason"
    # /T is required: uvicorn --reload runs the app in a spawned child whose
    # command line is `multiprocessing.spawn`, so killing only the parent leaves
    # the child holding the port and serving stale code.
    & taskkill /PID $ProcessId /T /F 2>&1 | Out-Null
}

function Stop-StaleDevServers {
    # A run closed without Ctrl+C can leave the Next.js or uvicorn dev server
    # holding port 3000/8000. Matching is limited to this repository's servers
    # and to Node/Python owners of those ports, so unrelated work is untouched.
    $patterns = @(
        'next[\\/]dist[\\/]server[\\/]lib[\\/]start-server',
        'uvicorn app\.main:app'
    )
    $repositoryPattern = [regex]::Escape($repositoryRoot)
    $matched = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $commandLine = $_.CommandLine
        $_.ProcessId -ne $PID -and
        $_.Name -in @('node.exe', 'python.exe') -and
        $commandLine -and
        $commandLine -match $repositoryPattern -and
        @($patterns | Where-Object { $commandLine -match $_ }).Count -gt 0
    })
    foreach ($process in $matched) {
        Stop-ProcessTree -ProcessId $process.ProcessId -Reason 'repository dev server'
    }
    foreach ($port in @(3000, 8000)) {
        # Killing one holder can expose another listener attributed to a
        # different exited parent, so re-query until the port is actually free.
        foreach ($attempt in 1..6) {
            $owners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
                Select-Object -ExpandProperty OwningProcess -Unique)
            if ($owners.Count -eq 0) { break }
            foreach ($owner in $owners) {
                Stop-ProcessTree -ProcessId $owner -Reason "orphan holding port $port"
            }
            Start-Sleep -Seconds 1
        }
        $remaining = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
        if ($remaining.Count -gt 0) {
            Write-Warning "Port $port is still in use. Check the owning process before starting."
        }
    }
    if ($matched.Count -gt 0) { Start-Sleep -Seconds 2 }
}

Stop-StaleDevServers

$dockerAvailable = $null -ne (Get-Command docker -ErrorAction SilentlyContinue)
if ($dockerAvailable) {
    docker compose up -d --build redis mega
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Supporting containers failed to start. Redis jobs and MEGA connections may be unavailable."
    } else {
        Write-Host "Waiting for the MEGA service to report healthy..."
        $healthy = $false
        foreach ($attempt in 1..30) {
            try {
                $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8100/health" -TimeoutSec 3
                if ($response.StatusCode -eq 200) { $healthy = $true; break }
            } catch {
                Start-Sleep -Seconds 2
            }
        }
        if ($healthy) {
            Write-Host "Redis is ready on 127.0.0.1:6379 and the MEGA service on http://127.0.0.1:8100"
        } else {
            Write-Warning "The MEGA service did not become healthy. Check 'npm run mega:logs'."
        }
    }
} else {
    Write-Warning "Docker was not found. Redis jobs and MEGA connections will be unavailable."
}

Push-Location $repositoryRoot
try {
    npm run dev:all
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
