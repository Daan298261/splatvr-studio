# Build-time only. Pass a local release archive for offline setup.
param([string]$Archive, [string]$Destination = (Join-Path $PSScriptRoot '../.verify/tools'))
$ErrorActionPreference = 'Stop'
$name = 'ffmpeg-n8.1.3-9-g29e619e767-win64-lgpl-shared-8.1'
$hash = '3E47BDA1607740550141E37C0E49D1E5182B34699F15ADFD137EE266D346811A'
$Destination = [IO.Path]::GetFullPath($Destination)
New-Item -ItemType Directory -Force $Destination | Out-Null
if (-not $Archive) {
    $Archive = Join-Path $Destination "$name.zip"
    if (-not (Test-Path -LiteralPath $Archive)) {
        $uri = "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-09-30-13-08/$name.zip"
        $partial = "$Archive.partial"
        Invoke-WebRequest -Uri $uri -OutFile $partial -TimeoutSec 180
        if ((Get-FileHash -LiteralPath $partial).Hash -ne $hash) { throw 'FFmpeg archive hash mismatch' }
        Move-Item -LiteralPath $partial -Destination $Archive
    }
}
if ((Get-FileHash -LiteralPath $Archive).Hash -ne $hash) { throw 'FFmpeg archive hash mismatch' }
Expand-Archive -LiteralPath $Archive -DestinationPath $Destination -Force
$bin = Join-Path $Destination "$name/bin"
if (-not (Test-Path -LiteralPath (Join-Path $bin 'ffprobe.exe'))) { throw 'FFprobe missing from archive' }
Write-Output $bin
