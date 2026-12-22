$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& (Join-Path $PSScriptRoot 'sync-property-types.ps1')
$appPort = if ($env:APP_PORT) { $env:APP_PORT } else { '8081' }
$siteUrl = "http://localhost:$appPort/"

$dbHost = Read-Host 'PostgreSQL host [host.docker.internal]'
if (-not $dbHost) { $dbHost = 'host.docker.internal' }
$dbName = Read-Host 'Database [land_plots_db]'
if (-not $dbName) { $dbName = 'land_plots_db' }
$dbUser = Read-Host 'User [postgres]'
if (-not $dbUser) { $dbUser = 'postgres' }
$securePassword = Read-Host 'PostgreSQL password' -AsSecureString
$password = [System.Net.NetworkCredential]::new('', $securePassword).Password
$encodedPassword = [uri]::EscapeDataString($password)
$env:LANDSCOPE_DATABASE_URL = "postgresql://${dbUser}:${encodedPassword}@${dbHost}:5432/${dbName}"
$password = $null
if (-not $env:JWT_SECRET) {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    $env:JWT_SECRET = [Convert]::ToBase64String($bytes)
}

docker compose -f docker-compose.local.yml up -d --build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
docker compose -f docker-compose.local.yml ps
for ($attempt = 1; $attempt -le 30; $attempt++) {
    try {
        $response = Invoke-WebRequest "${siteUrl}api/health" -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200) {
            Start-Process $siteUrl
            Write-Host "Site is ready at $siteUrl"
            exit 0
        }
    } catch { }
    Start-Sleep -Seconds 2
}
Write-Host 'The site did not become ready. Check the Docker logs.'
exit 1
