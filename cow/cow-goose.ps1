# Builds Goose Desktop with the cow patches and installs it over C:\Goose (Windows).
#   .\cow\cow-goose.ps1 build     -> builds ui\desktop\out\Goose-win32-x64 (C:\Goose untouched)
#   .\cow\cow-goose.ps1 build -ReuseBackend -> skips the backend build and copies C:\Goose\resources\bin
#   .\cow\cow-goose.ps1 install   -> backs up C:\Goose to C:\Goose.bak-<timestamp>, then installs the build
#   .\cow\cow-goose.ps1 test     -> runs the Rust suites with CI's feature set (goose's default features are empty)
# By default the backend (goose.exe) is compiled from this checkout, so the desktop and backend match.
# The build needs Node 24. When the Node on PATH is another major, a portable Node 24 unpacked under
# -NodeDir (C:\tools by default) is put first on PATH for this build only; nothing installed changes.
# Building the backend uses the x86_64-pc-windows-msvc target like upstream; needs rustup, the Visual Studio C++ build
# tools, LLVM (libclang) and CMake. The script checks all of them before building anything.
# Settings, providers and sessions live in %APPDATA%\Block\goose and are not touched.
param(
  [Parameter(Position = 0)][ValidateSet('build', 'install', 'test')][string]$Step = 'build',
  [string]$Src = '',
  [string]$Goose = 'C:\Goose',
  [string]$NodeDir = 'C:\tools',
  [switch]$Backend,
  [switch]$ReuseBackend,
  [switch]$KillRunning
)
$ErrorActionPreference = 'Stop'
# $PSScriptRoot is empty when this file is invoked through some hosts (it was, under
# `powershell -NoProfile -File .\cow\cow-goose.ps1 build`, and the param default died on
# Split-Path of '' before a single build step ran). Derive the repo root defensively instead.
if (-not $Src) {
  $self = if ($PSCommandPath) { $PSCommandPath } elseif ($MyInvocation.MyCommand.Path) { $MyInvocation.MyCommand.Path } else { '' }
  if ($self) { $Src = Split-Path (Split-Path $self -Parent) -Parent } else { $Src = 'C:\goose-src' }
}
"using repo: $Src"
$desktop = Join-Path $Src 'ui\desktop'
$out = Join-Path $desktop 'out\Goose-win32-x64'
if ($Backend -and $ReuseBackend) {
  throw '-Backend and -ReuseBackend cannot be combined: the backend is built by default; use -ReuseBackend to reuse the installed one'
}
$buildBackend = $Backend -or (-not $ReuseBackend)

if ($Step -eq 'test') {
  # Run the Rust suites the way CI does. goose's default features are EMPTY, and several
  # extensions and code paths are feature-gated - most visibly `analyze`, which is behind
  # `#[cfg(feature = "tree-sitter")]`. A bare `cargo test -p goose` therefore compiles parts
  # of the product out and reports failures that CI never sees. native-tls needs OpenSSL on
  # Windows, so the rustls arm of CI's matrix is the one that runs here.
  if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'cargo not found. Install: winget install -e --id Rustup.Rustup' }
  if (-not $env:LIBCLANG_PATH) {
    $llvm = Join-Path $env:ProgramFiles 'LLVM\bin'
    if (Test-Path (Join-Path $llvm 'libclang.dll')) { $env:LIBCLANG_PATH = $llvm } else { throw 'libclang not found. Install: winget install -e --id LLVM.LLVM' }
  }
  # aws-lc-rs is a dev-dependency of goose (crates/goose/Cargo.toml) and its build needs NASM
  # on Windows. Nothing in the repo installs it; a portable copy under $NodeDir works.
  if (-not (Get-Command nasm -ErrorAction SilentlyContinue)) {
    $nasm = Get-ChildItem $NodeDir -Directory -Filter 'nasm*' -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
    if ($nasm) { $env:Path = "$($nasm.FullName);$env:Path"; $env:AWS_LC_SYS_PREBUILT_NASM = '1' }
    else { throw ("NASM is needed to build goose's test dependencies. Unpack one under ${NodeDir}:`n" +
      "  curl.exe -L -o `"`$env:TEMP\nasm.zip`" https://www.nasm.us/pub/nasm/releasebuilds/3.02/win64/nasm-3.02-win64.zip`n" +
      "  Expand-Archive `"`$env:TEMP\nasm.zip`" $NodeDir -Force") }
  }
  # Never trust a suite run without the control: compare the failure NAMES against the
  # revision you started from, so a grader change cannot quietly move the line.
  $features = 'rustls-tls,code-mode,tree-sitter,live-voice,scheduler,platform-apps,chat-recall,acp-http'
  foreach ($pkg in @('goose', 'goose-cli')) {
    "=== cargo test -p $pkg (CI feature set) ==="
    & cargo test -p $pkg --no-default-features --features $features --target 'x86_64-pc-windows-msvc' --all-targets
    if ($LASTEXITCODE -ne 0) { throw "cargo test -p $pkg failed (exit $LASTEXITCODE)" }
  }
  'TESTS OK'
  exit 0
}

if ($Step -eq 'build') {
  # The desktop build pins Node 24 (ui/desktop/package.json engines). Newer majors can hang
  # electron-packager while it unpacks Electron, with no error.
  function Get-NodeVersion { try { (node -v) } catch { '' } }
  function Get-NodeMajor { $v = Get-NodeVersion; if ($v) { [int]($v.TrimStart('v').Split('.')[0]) } else { 0 } }
  if ((Get-NodeMajor) -ne 24) {
    # A portable Node 24 unpacked under $NodeDir, newest first. PATH is changed for this process only.
    $portable = Get-ChildItem $NodeDir -Directory -Filter 'node-v24*-win-x64' -ErrorAction SilentlyContinue |
                Sort-Object Name | Select-Object -Last 1
    if ($portable) {
      $env:Path = "$($portable.FullName);$env:Path"
      "Using the portable Node at $($portable.FullName) for this build ($(Get-NodeVersion))"
    }
  }
  if ((Get-NodeMajor) -ne 24) {
    throw ("Node 24 is needed for this build (found '$(Get-NodeVersion)'), and no node-v24*-win-x64 folder is in $NodeDir. " +
           "Unpack one there, then run this again:`n" +
           "  curl.exe -L -o `"`$env:TEMP\node24.zip`" https://nodejs.org/dist/v24.22.3/node-v24.22.3-win-x64.zip`n" +
           "  Expand-Archive `"`$env:TEMP\node24.zip`" $NodeDir -Force")
  }
  if (-not (Get-Command pnpm -ErrorAction SilentlyContinue)) { npm install -g pnpm@10 }
  if (-not $buildBackend -and -not (Test-Path "$Goose\resources\bin")) { throw "$Goose\resources\bin not found: -ReuseBackend copies the installed backend from there" }

  $target = 'x86_64-pc-windows-msvc'
  if ($buildBackend) {
    # Same toolchain as upstream's Windows bundle (.github/workflows/bundle-windows.yml). Checked before the
    # UI build so a missing piece fails in seconds. llama-cpp-sys-2 needs libclang (bindgen) and CMake.
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw 'cargo not found. Install: winget install -e --id Rustlang.Rustup' }
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $vc = if (Test-Path $vswhere) { & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath }
    if (-not $vc) { throw 'MSVC C++ build tools not found. Install: winget install -e --id Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"' }
    if (-not $env:LIBCLANG_PATH) {
      $llvm = Join-Path $env:ProgramFiles 'LLVM\bin'
      if (Test-Path (Join-Path $llvm 'libclang.dll')) { $env:LIBCLANG_PATH = $llvm } else { throw 'libclang not found. Install: winget install -e --id LLVM.LLVM' }
    }
    if (-not (Get-Command cmake -ErrorAction SilentlyContinue)) {
      $cmakeBin = Join-Path $env:ProgramFiles 'CMake\bin'
      if (Test-Path (Join-Path $cmakeBin 'cmake.exe')) { $env:Path = "$cmakeBin;$env:Path" } else { throw 'cmake not found. Install: winget install -e --id Kitware.CMake' }
    }
    # Inside the repo so it applies to the toolchain rust-toolchain.toml pins.
    Push-Location $Src
    try { rustup target add $target; if ($LASTEXITCODE) { throw "rustup target add $target failed" } } finally { Pop-Location }
    "Backend prerequisites OK (MSVC, libclang at $env:LIBCLANG_PATH, cmake)"
  }

  Push-Location (Join-Path $Src 'ui')
  try { pnpm install --frozen-lockfile; if ($LASTEXITCODE) { throw 'pnpm install failed' } } finally { Pop-Location }
  Push-Location $desktop
  try { pnpm run package; if ($LASTEXITCODE) { throw 'pnpm run package failed' } } finally { Pop-Location }
  if (-not (Test-Path "$out\Goose.exe")) { throw "build finished but $out\Goose.exe is missing" }

  # Backend: with -ReuseBackend, take the binaries already installed under -Goose.
  if (-not $buildBackend) {
    Copy-Item "$Goose\resources\bin\*" "$out\resources\bin\" -Recurse -Force
  }
  if ($buildBackend) {
    Push-Location $Src
    try { cargo build --release --target $target -p goose-cli --bin goose; if ($LASTEXITCODE) { throw 'cargo build failed' } } finally { Pop-Location }
    Copy-Item (Join-Path $Src "target\$target\release\goose.exe") "$out\resources\bin\goose.exe" -Force
    "Backend: goose.exe built from this checkout (matches this UI)"
  }

  # Stamp the bundled backend's Windows version resource (FileVersion = package.json version, Comments
  # carries this commit + build time) and read it back. Copying a fresh target\...\goose.exe over the
  # packaged one otherwise leaves an unversioned backend and Properties/Settings show no build info.
  $pkgVersion = (Get-Content (Join-Path $desktop 'package.json') -Raw | ConvertFrom-Json).version
  $stampScript = Join-Path $desktop 'scripts\stampBackendVersion.mjs'
  $commit = ''
  Push-Location $Src
  try { $commit = (& git rev-parse --short HEAD 2>$null | Select-Object -First 1) } finally { Pop-Location }
  if (-not $commit) { $commit = 'unknown' }
  $builtAt = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
  $stampOut = (& node $stampScript --exe "$out\resources\bin\goose.exe" --version $pkgVersion --commit $commit --built $builtAt 2>&1 | Out-String)
  if ($LASTEXITCODE -ne 0 -or $stampOut -notmatch 'VERDICT STAMP OK') { throw "backend version stamp failed: $stampOut" }
  $stampCheck = (& node $stampScript --exe "$out\resources\bin\goose.exe" --check 2>&1 | Out-String)
  if ($stampCheck -notmatch 'VERDICT CHECK: present') { throw "backend version stamp did not read back: $stampCheck" }
  "Backend version: v$pkgVersion commit $commit built $builtAt (stamped + verified)"

  "BUILD OK: $out"
  "Next: .\cow\cow-goose.ps1 install"
}

if ($Step -eq 'install') {
  # Check the build is whole BEFORE touching a working install: an app with no backend starts and
  # dies, which is indistinguishable from a crashing build.
  foreach ($need in 'Goose.exe', 'resources\app.asar', 'resources\bin\goose.exe') {
    if (-not (Test-Path (Join-Path $out $need))) {
      throw "the build at $out has no $need - run .\cow\cow-goose.ps1 build again (do not use -ReuseBackend when the installed backend is stale)"
    }
  }

  # An instance running from somewhere else (a C:\Goose.bak-* you relaunched) holds Electron's
  # single-instance lock: the build you just installed hands off to it and exits, so it looks dead.
  $elsewhere = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -in 'Goose.exe', 'goose.exe' -and $_.ExecutablePath -and $_.ExecutablePath -notlike "$Goose\*" }
  if ($elsewhere) {
    "Stopping Goose that is running from elsewhere (its single-instance lock would hide the new build):"
    $elsewhere | Select-Object -ExpandProperty ExecutablePath -Unique | ForEach-Object { "  $_" }
  }
  # Never kill his running Goose by default (standing rule: he quits/restarts his own apps, and a
  # surprise Stop-Process loses an in-flight chat). Report what is running and stop here; pass
  # -KillRunning if you actually want the script to take it down.
  $running = @(Get-Process goose*, Goose* -ErrorAction SilentlyContinue)
  if ($running) {
    "Goose is running - the install would replace files under it and the single-instance lock would"
    "make the new build hand off to the old one (so it looks dead). Running processes:"
    $running | ForEach-Object { "  pid=$($_.Id) $($_.ProcessName)  $($_.Path)" }
    if (-not $KillRunning) {
      "Quit Goose yourself, then re-run:  .\\cow\\cow-goose.ps1 install"
      "(or add -KillRunning to let this script close them)"
      throw 'install stopped: Goose still running (nothing was touched)'
    }
    'Stopping them because -KillRunning was passed:'
    $running | ForEach-Object { "  pid=$($_.Id) $($_.ProcessName)" }
    $running | Stop-Process -Force
  }
  Start-Sleep 2

  $bak = "$Goose.bak-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
  if (Test-Path $Goose) { Move-Item $Goose $bak; "Backup: $bak" }

  # robocopy, not Copy-Item -Recurse: that silently skipped files once and left an install with no
  # backend while still printing INSTALLED.
  robocopy $out $Goose /MIR /NFL /NDL /NJH /NP /R:3 /W:2 | Out-Null
  $rc = $LASTEXITCODE
  if ($rc -ge 8) { throw "robocopy failed (code $rc) - restore with: Move-Item $bak $Goose -Force" }

  # verify what actually landed, then say what is there
  foreach ($need in 'Goose.exe', 'resources\app.asar', 'resources\bin\goose.exe') {
    if (-not (Test-Path (Join-Path $Goose $need))) {
      throw "$need did not land in $Goose - restore with: Move-Item $bak $Goose -Force"
    }
  }
  $gv = (Get-Item (Join-Path $Goose 'Goose.exe')).VersionInfo.ProductVersion
  $gb = [math]::Round((Get-Item (Join-Path $Goose 'Goose.exe')).Length / 1MB, 1)
  $bb = [math]::Round((Get-Item (Join-Path $Goose 'resources\bin\goose.exe')).Length / 1MB, 1)
  $be = ((& (Join-Path $Goose 'resources\bin\goose.exe') --version 2>$null) | Select-Object -First 1)
  "INSTALLED: $Goose"
  "  Goose.exe  v$gv  ($gb MB)"
  "  goose.exe  $be  ($bb MB)"
  "  verified: Goose.exe, resources\app.asar, resources\bin\goose.exe"
  "Undo: Remove-Item $Goose -Recurse -Force; Move-Item $bak $Goose"
}