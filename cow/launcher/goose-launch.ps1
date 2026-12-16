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
# GOOSE_PATH_ROOT moves config/ AND data/ (sessions.db) - crates/goose/src/config/paths.rs. The
# launcher used to invent %LOCALAPPDATA%\goose-cow when you gave it none, so launching the desktop app
# opened an EMPTY home and Shane's 39 chats "disappeared" (they were safe in
# %APPDATA%\Roaming\Block\goose, 481 MB, 174,102 messages). Rule: never invent a home for the app -
# pass -Home (or set GOOSE_PATH_ROOT) when you really want an isolated one, otherwise let goose use
# its own default, exactly like double-clicking Goose.exe does.
if (-not $GooseHome) { $GooseHome = $env:GOOSE_PATH_ROOT }
$isolate = [bool]$GooseHome
if ($isolate) {
    New-Item -ItemType Directory -Force -Path $GooseHome | Out-Null
    $env:GOOSE_PATH_ROOT = $GooseHome
} else {
    Remove-Item Env:GOOSE_PATH_ROOT -ErrorAction SilentlyContinue
}
$env:GOOSE_DISABLE_AUTO_UPDATE = '1'
# This machine runs Strata + StrataTray, so opt into the integration here; everywhere else the
# setting stays off and the settings point at the plain provider. Override with GOOSE_STRATA_MODE=0.
if (-not $env:GOOSE_STRATA_MODE) { $env:GOOSE_STRATA_MODE = '1' }
if ($Secret) { $env:GOOSE_SERVER__SECRET_KEY = $Secret }

Write-Host "goose-launch: GOOSE_PATH_ROOT=$(. { if ($isolate) { $GooseHome } else { '(goose default)' } }) GOOSE_DISABLE_AUTO_UPDATE=$($env:GOOSE_DISABLE_AUTO_UPDATE)"

# Guard against the same silent-empty-home trap: if the home we are about to use has no sessions and
# goose's own default does, say so BEFORE launching an app that looks like it lost everything.
if ($isolate) {
    $defaultHome = Join-Path $env:APPDATA 'Block\goose'
    $mine = Join-Path $GooseHome 'data\sessions\sessions.db'
    $theirs = Join-Path $defaultHome 'data\sessions\sessions.db'
    if ((Test-Path $theirs) -and (-not (Test-Path $mine))) {
        Write-Warning "GOOSE_PATH_ROOT=$GooseHome has no sessions.db, but the default home ($defaultHome) does."
        Write-Warning 'Your chats are safe - drop -Home / GOOSE_PATH_ROOT to use the real home, or copy sessions.db over first.'
    }
}

if ($Serve) {
    if (-not (Test-Path $GooseExe)) { throw "no backend at $GooseExe - run .\cow\cow-goose.ps1 build -Backend" }
    if (-not $Secret) { Write-Warning 'GOOSE_SERVER__SECRET_KEY is unset, so the endpoint is unauthenticated' }
    # Where our own bookkeeping (serve.pid, serve logs) goes. With no -Home we must NOT create a
    # GOOSE_PATH_ROOT just to have somewhere to put them - that is what hijacked the desktop app's
    # home. Use goose's own default home for these files.
    $stateHome = if ($isolate) { $GooseHome } else { Join-Path $env:APPDATA 'Block\goose' }
    $logDir = Join-Path $stateHome 'logs'
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $log = Join-Path $logDir ("serve-{0}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    $pidFile = Join-Path $stateHome 'serve.pid'
    # CREATE_NO_WINDOW (0x08000000) | DETACHED_PROCESS (0x00000008): no console on the desktop.
    $psi = [Diagnostics.ProcessStartInfo]::new($GooseExe, "serve --host 127.0.0.1 --port $Port")
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = 'Hidden'
    $psi.WorkingDirectory = $stateHome
    foreach ($k in 'GOOSE_PATH_ROOT','GOOSE_DISABLE_AUTO_UPDATE','GOOSE_SERVER__SECRET_KEY','GOOSE_STRATA_MODE','GOOSE_IMAGE_ENDPOINT','GOOSE_IMAGE_SWITCH_URL','GOOSE_IMAGE_API_KEY') {
        $v = (Get-Item -Path "Env:$k" -ErrorAction SilentlyContinue).Value
        if ($v) { $psi.Environment[$k] = $v }
    }
    $p = [Diagnostics.Process]::Start($psi)
    [pscustomobject]@{ pid = $p.Id; port = $Port; home = $stateHome; log = $log; started = (Get-Date).ToString('s') } |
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
