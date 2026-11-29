$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repositoryRoot = Split-Path -Parent $PSScriptRoot
$environmentPath = Join-Path $repositoryRoot ".env"

if (Test-Path $environmentPath) {
    $replace = Read-Host ".env already exists. Replace it? [y/N]"
    if ($replace -notin @("y", "Y")) {
        Write-Host "Existing .env kept unchanged."
        exit 0
    }
}

function Read-WithDefault([string]$Prompt, [string]$Default) {
    $value = Read-Host "$Prompt [$Default]"
    if ([string]::IsNullOrWhiteSpace($value)) { return $Default }
    return $value.Trim()
}

$dbHost = Read-WithDefault "PostgreSQL host" "localhost"
$dbPort = Read-WithDefault "PostgreSQL port" "5432"
$dbUser = Read-WithDefault "PostgreSQL user" "postgres"
$dbName = Read-WithDefault "PostgreSQL database" "migration_tool"
$securePassword = Read-Host "PostgreSQL password" -AsSecureString
$passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
try {
    $plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
    if ([string]::IsNullOrEmpty($plainPassword)) { throw "PostgreSQL password is required." }
    $encodedPassword = [Uri]::EscapeDataString($plainPassword)
} finally {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    $plainPassword = $null
}

$secretBytes = New-Object byte[] 48
$random = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $random.GetBytes($secretBytes)
    $appSecret = [Convert]::ToBase64String($secretBytes)
} finally {
    $random.Dispose()
}

$megaDirectory = Join-Path $env:LOCALAPPDATA "MEGAcmd"
$megaEnabled = (Test-Path (Join-Path $megaDirectory "MEGAclient.exe")).ToString().ToLowerInvariant()
$megaPath = $megaDirectory.Replace("\", "/")
$content = @"
APP_ENV=development
APP_SECRET_KEY=$appSecret
DATABASE_URL=postgresql+asyncpg://${dbUser}:${encodedPassword}@${dbHost}:${dbPort}/${dbName}
ALEMBIC_DATABASE_URL=postgresql+psycopg://${dbUser}:${encodedPassword}@${dbHost}:${dbPort}/${dbName}
REDIS_URL=redis://localhost:6379/0
CORS_ORIGINS=["http://localhost:3000"]
COOKIE_SECURE=false
COOKIE_SAMESITE=lax
SESSION_TTL_SECONDS=604800
CSRF_COOKIE_NAME=multi_csrf
SESSION_COOKIE_NAME=multi_session
MEGACMD_EXECUTABLE_DIRECTORY=$megaPath
MEGACMD_POC_ENABLED=$megaEnabled
MEGACMD_COMMAND_TIMEOUT_SECONDS=60
MEGA_SERVICE_URL=http://127.0.0.1:8100
MEGA_SERVICE_TIMEOUT_SECONDS=120
NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
"@

if (-not $content.EndsWith("`n")) { $content += "`r`n" }
[IO.File]::WriteAllText($environmentPath, $content, (New-Object Text.UTF8Encoding($false)))
$python = Join-Path $repositoryRoot "services\api\.venv\Scripts\python.exe"
$alembic = Join-Path $repositoryRoot "services\api\.venv\Scripts\alembic.exe"
if (-not (Test-Path $python) -or -not (Test-Path $alembic)) {
    throw "Backend virtual environment is missing. Install dependencies before setup."
}

Push-Location (Join-Path $repositoryRoot "services\api")
try {
    & $python -c "from app.core.config import get_settings; settings = get_settings(); print(f'Configuration valid: {settings.app_env}, MEGAcmd POC={settings.megacmd_poc_enabled}')"
    if ($LASTEXITCODE -ne 0) { throw "Configuration validation failed." }
    & $alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Database migration failed." }
} finally {
    Pop-Location
}

Write-Host "Development environment configured successfully."
Write-Host "Start everything (Docker services, API and web) with: npm run dev"
