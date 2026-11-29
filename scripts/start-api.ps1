$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$environmentPath = Join-Path $repositoryRoot ".env"
$python = Join-Path $repositoryRoot "services\api\.venv\Scripts\python.exe"

if (-not (Test-Path $environmentPath)) {
    Write-Error "Missing $environmentPath. Run 'npm run setup:dev' once before starting the API."
    exit 1
}
if (-not (Test-Path $python)) {
    Write-Error "Backend virtual environment is missing. Install backend dependencies first."
    exit 1
}

Push-Location $repositoryRoot
try {
    # --reload-dir is required: without it uvicorn watches the whole repository,
    # so Next.js build output under apps/web/.next restarts the API constantly
    # and kills in-flight requests such as a MEGA login.
    & $python -m uvicorn app.main:app --app-dir services/api --reload --reload-dir services/api --port 8000
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
