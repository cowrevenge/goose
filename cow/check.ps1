# Fast preflight before a build: catches the lint/format/i18n/fmt drift that otherwise only shows up
# after a long electron-forge / cargo build.
#   .\cow\check.ps1          -> UI typecheck + ESLint (0 warnings) + i18n, Prettier check, and cargo fmt
#   .\cow\check.ps1 -Full    -> also runs the UI test suite and clippy with CI's feature set
# Node 24 is pinned by .nvmrc; when PATH has another major, a portable Node 24 under -NodeDir
# (C:\tools by default) is put first on PATH for this process only, the same way cow-goose.ps1 does.
param(
  [switch]$Full,
  [string]$Src = '',
  [string]$NodeDir = 'C:\tools'
)
$ErrorActionPreference = 'Stop'

if (-not $Src) {
  $self = if ($PSCommandPath) { $PSCommandPath } elseif ($MyInvocation.MyCommand.Path) { $MyInvocation.MyCommand.Path } else { '' }
  if ($self) { $Src = Split-Path (Split-Path $self -Parent) -Parent } else { $Src = 'C:\goose-src' }
}
$desktop = Join-Path $Src 'ui\desktop'
$features = 'rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http'
$script:Failed = @()

function Get-NodeVersion { try { (node -v) } catch { '' } }
function Get-NodeMajor { $v = Get-NodeVersion; if ($v) { [int]($v.TrimStart('v').Split('.')[0]) } else { 0 } }

if ((Get-NodeMajor) -ne 24) {
  $portable = Get-ChildItem $NodeDir -Directory -Filter 'node-v24*-win-x64' -ErrorAction SilentlyContinue |
              Sort-Object Name | Select-Object -Last 1
  if ($portable) {
    $env:Path = "$($portable.FullName);$env:Path"
    "Using the portable Node at $($portable.FullName) ($(Get-NodeVersion))"
  }
}
if ((Get-NodeMajor) -ne 24) {
  "ERROR: Node 24 is needed (found '$(Get-NodeVersion)'); .nvmrc pins 24.22.3. Unpack node-v24*-win-x64 under $NodeDir."
  exit 1
}
foreach ($tool in 'pnpm', 'cargo') {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { "ERROR: $tool not found on PATH"; exit 1 }
}

function Invoke-Check {
  param([string]$Name, [scriptblock]$Body)
  "=== $Name ==="
  $sw = [System.Diagnostics.Stopwatch]::StartNew()
  $ok = $true
  try { & $Body } catch { "ERROR: $($_.Exception.Message)"; $ok = $false }
  $sw.Stop()
  if ($ok) {
    "PASS  $Name  ($([math]::Round($sw.Elapsed.TotalSeconds, 1))s)"
  } else {
    "FAIL  $Name  ($([math]::Round($sw.Elapsed.TotalSeconds, 1))s)"
    $script:Failed += $Name
  }
}

if (-not (Test-Path (Join-Path $desktop 'node_modules'))) {
  Push-Location (Join-Path $Src 'ui')
  try {
    & pnpm install --frozen-lockfile
    if ($LASTEXITCODE -ne 0) { throw 'pnpm install --frozen-lockfile failed' }
  } finally { Pop-Location }
}

Invoke-Check 'UI lint:check (typecheck + ESLint + i18n)' {
  Push-Location $desktop
  try {
    & pnpm run lint:check
    if ($LASTEXITCODE -ne 0) { throw "pnpm run lint:check failed (exit $LASTEXITCODE)" }
  } finally { Pop-Location }
}

Invoke-Check 'UI format:check (Prettier)' {
  Push-Location $desktop
  try {
    & pnpm run format:check
    if ($LASTEXITCODE -ne 0) { throw "pnpm run format:check failed (exit $LASTEXITCODE)" }
  } finally { Pop-Location }
}

Invoke-Check 'Rust cargo fmt --check' {
  Push-Location $Src
  try {
    & cargo fmt --all -- --check
    if ($LASTEXITCODE -ne 0) { throw "cargo fmt --check failed (exit $LASTEXITCODE)" }
  } finally { Pop-Location }
}

if ($Full) {
  Invoke-Check 'UI tests (vitest)' {
    Push-Location $desktop
    try {
      & pnpm run test:run
      if ($LASTEXITCODE -ne 0) { throw "pnpm run test:run failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
  }

  Invoke-Check 'Rust clippy (CI feature set, warnings denied)' {
    Push-Location $Src
    try {
      & cargo clippy -p goose -p oi-kit-provider-types -p oi-kit-providers --all-targets `
          --no-default-features --features $features --target 'x86_64-pc-windows-msvc' -- -D warnings
      if ($LASTEXITCODE -ne 0) { throw "cargo clippy failed (exit $LASTEXITCODE)" }
    } finally { Pop-Location }
  }
}

""
if ($script:Failed.Count -gt 0) {
  "PREFLIGHT FAILED: $($script:Failed -join ', ')"
  exit 1
}
"PREFLIGHT OK"
