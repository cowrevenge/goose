# Launch our goose on Windows - one entry point, our env, no surprises.
#
#   .\goose-launch.ps1                          # start the installed desktop app
#   .\goose-launch.ps1 -Serve                   # headless ACP backend for the web client (hidden, no window)
#   .\goose-launch.ps1 -Serve -Port 3284 -Home D:\goose-homes\shane
#   .\goose-launch.ps1 -Cli -Arguments 'run','-t','hi'
#
# Sets GOOSE_DISABLE_AUTO_UPDATE=1 so our build never replaces itself with an upstream release, and
# honours GOOSE_PATH_ROOT for a per-user home (crates/goose/src/config/paths.rs). It deliberately
# does not touch Strata or the StrataTray - those belong to the model server, not to us.
[CmdletBinding()]
param(
    [switch]$Serve,
    [switch]$Cli,
    [int]$Port = 3284,
    [string]$GooseHome = $env:GOOSE_PATH_ROOT,
    [string]$Secret = $env:GOOSE_SERVER__SECRET_KEY,
    [string]$GooseExe = 'C:\Goose\resources\bin\goose.exe',
    [string]$AppExe = 'C:\Goose\Goose.exe',
    [string[]]$Arguments = @()
)

$ErrorActionPreference = 'Stop'
if (-not $GooseHome) { $GooseHome = Join-Path $env:LOCALAPPDATA 'goose-cow' }
New-Item -ItemType Directory -Force -Path $GooseHome | Out-Null
$env:GOOSE_PATH_ROOT = $GooseHome
$env:GOOSE_DISABLE_AUTO_UPDATE = '1'
# This machine runs Strata + StrataTray, so opt into the integration here; everywhere else the
# setting stays off and the settings point at the plain provider. Override with GOOSE_STRATA_MODE=0.
if (-not $env:GOOSE_STRATA_MODE) { $env:GOOSE_STRATA_MODE = '1' }
if ($Secret) { $env:GOOSE_SERVER__SECRET_KEY = $Secret }

Write-Host "goose-launch: GOOSE_PATH_ROOT=$GooseHome GOOSE_DISABLE_AUTO_UPDATE=$($env:GOOSE_DISABLE_AUTO_UPDATE)"

if ($Serve) {
    if (-not (Test-Path $GooseExe)) { throw "no backend at $GooseExe - run .\cow\cow-goose.ps1 build -Backend" }
    if (-not $Secret) { Write-Warning 'GOOSE_SERVER__SECRET_KEY is unset, so the endpoint is unauthenticated' }
    $logDir = Join-Path $GooseHome 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $log = Join-Path $logDir ("serve-{0}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $pidFile = Join-Path $GooseHome 'serve.pid'
    # CREATE_NO_WINDOW (0x08000000) | DETACHED_PROCESS (0x00000008): no console on the desktop.
    $psi = [Diagnostics.ProcessStartInfo]::new($GooseExe, "serve --host 127.0.0.1 --port $Port")
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = 'Hidden'
    $psi.WorkingDirectory = $GooseHome
    foreach ($k in 'GOOSE_PATH_ROOT','GOOSE_DISABLE_AUTO_UPDATE','GOOSE_SERVER__SECRET_KEY','GOOSE_STRATA_MODE','GOOSE_IMAGE_ENDPOINT','GOOSE_IMAGE_SWITCH_URL','GOOSE_IMAGE_API_KEY') {
        $v = (Get-Item -Path "Env:$k" -ErrorAction SilentlyContinue).Value
        if ($v) { $psi.Environment[$k] = $v }
    }
    $p = [Diagnostics.Process]::Start($psi)
    [pscustomobject]@{ pid = $p.Id; port = $Port; home = $GooseHome; log = $log; started = (Get-Date).ToString('s') } |
        ConvertTo-Json | Set-Content -Encoding utf8 $pidFile
    Write-Host "  serve pid $($p.Id) on 127.0.0.1:$Port (state in $pidFile)"
    Write-Host "  web client: point ACP UI at ws://127.0.0.1:$Port/acp with headers X-Secret-Key / X-No-Subprotocol: 1"
    Start-Sleep -Seconds 2
    try {
        $h = (Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 10).Content
        Write-Host "  /health -> $h"
    } catch {
        Write-Warning "/health not answering yet - check $log"
    }
    return
}

if ($Cli) {
    if (-not (Test-Path $GooseExe)) { throw "no backend at $GooseExe" }
    & $GooseExe @Arguments
    return
}

if (Test-Path $AppExe) {
    Write-Host "  $AppExe"
    Start-Process -FilePath $AppExe -WindowStyle Hidden
    return
}
if (Test-Path $GooseExe) {
    Write-Warning "desktop app not found at $AppExe - starting the CLI backend instead"
    & $GooseExe @Arguments
    return
}
throw "nothing installed: neither $AppExe nor $GooseExe exists. Run .\cow\cow-goose.ps1 build then install."
