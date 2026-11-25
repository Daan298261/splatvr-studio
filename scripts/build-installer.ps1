param(
    [Parameter(Mandatory)] [string] $Upstream,
    [string] $OutDir = '.verify/installer',
    [ValidatePattern('^[a-zA-Z0-9-]{1,32}$')] [string] $BuildId = 'preview',
    [string] $Iscc
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv/Scripts/python.exe'
if (!$Iscc) {
    $Iscc = @(
        "$env:LOCALAPPDATA/Programs/Inno Setup 6/ISCC.exe",
        "${env:ProgramFiles(x86)}/Inno Setup 6/ISCC.exe",
        "$env:ProgramFiles/Inno Setup 6/ISCC.exe"
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (!$Iscc) { throw 'Supply the local Inno Setup 6 compiler using -Iscc.' }
$out = (New-Item -ItemType Directory -Force -Path $OutDir).FullName
$exe = Join-Path $out 'SplatVR-Studio-0.1.0-win-x64-Setup.exe'
foreach ($artifact in @($exe, "$exe.sha256", (Join-Path $out 'payload.json'))) {
    if (Test-Path -LiteralPath $artifact) {
        throw "Build output already exists. Choose a new -OutDir. Existing file: $artifact"
    }
}
$scratch = (New-Item -ItemType Directory -Path (Join-Path $env:LOCALAPPDATA "Temp/svr-inst-$([Guid]::NewGuid().ToString('N'))")).FullName
$stage = Join-Path $scratch 'payload'
& $python (Join-Path $PSScriptRoot stage-installer.py) $Upstream $stage
if ($LASTEXITCODE -ne 0) { throw "Installer staging failed in $scratch" }
$runtime = Join-Path $stage 'runtime/python.exe'
& $runtime -B -c 'import tkinter, splatvr_studio; print(tkinter.Tcl().eval("info patchlevel"))'
if ($LASTEXITCODE -ne 0) { throw "Staged Python runtime failed to start in $stage" }
& $Iscc "/DStage=$stage" "/DBuildId=$BuildId" "/O$out" (Join-Path $repo 'installer/windows/SplatVR.iss')
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup compiler failed.' }
if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Installer executable was not produced.' }
$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash.ToLowerInvariant()
Set-Content -LiteralPath "$exe.sha256" -Encoding ascii -Value "$hash  $(Split-Path -Leaf $exe)"
Copy-Item -LiteralPath (Join-Path $stage payload.json) -Destination (Join-Path $out payload.json)
Write-Host "Installer $exe"
Write-Host "Staged input $stage"
