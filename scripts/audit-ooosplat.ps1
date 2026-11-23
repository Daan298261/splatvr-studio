# Build-time only. Run the upstream CLI without starting its production GUI.
param([Parameter(Mandatory)][string]$Upstream, [switch]$PrepareEngines)
$ErrorActionPreference = 'Stop'
$commit = 'd6ae37b46d507f67889a8da66070ae7f69556769'
Push-Location $Upstream
try {
    if ((& git rev-parse HEAD) -ne $commit -or (& git status --porcelain --untracked-files=no)) {
        throw "Use a clean OOOSplat checkout at $commit"
    }
    & npm ci
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & npm run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if ($PrepareEngines) {
        & npm run setup:engines
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & npm run verify:engines
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & npm run verify:licenses
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $env:CARGO_PROFILE_DEV_DEBUG = '0'
    $env:CARGO_INCREMENTAL = '0'
    & cargo build --locked --manifest-path src-tauri/Cargo.toml --bin splatstudio
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & ./src-tauri/target/debug/splatstudio.exe --engine-dir (Join-Path $PWD engines) health
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    Pop-Location
}
