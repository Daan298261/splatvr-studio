# SplatVR Studio

Phase 0 Windows groundwork for offline video-to-splat reconstruction. See [progress](PROGRESS.md), [backlog](BACKLOG.md), [architecture](docs/ARCHITECTURE.md) and [upstream audit](docs/UPSTREAM.md).

The [phone proof of concept](docs/PHONE-POC.md) documents real capture reconstruction, paired export and a self-contained desktop preview.

The [360° proof of concept](docs/ERP-POC.md) verifies spherical camera poses, Brush inputs and both exports with physical and synthetic footage.

Use the [local reconstruction workflow](docs/LOCAL-WORKFLOW.md) to turn an imported phone or stitched 360° video into paired PLYs and a coverage report.

On Windows, double-click [Launch SplatVR Studio.cmd](Launch%20SplatVR%20Studio.cmd) after local setup to use the [desktop case workspace](docs/DESKTOP.md).

See the [offline installer](docs/INSTALLER.md), [scene package](docs/SCENE-PACKAGE.md), and [MVP acceptance matrix](docs/MVP-ACCEPTANCE.md) for deployment and transfer.

## Windows setup

Use Windows 11 x64, Git, PowerShell 7 and CPython 3.11.9. The setup script checks the same pinned FFmpeg ZIP used by CI. Pass -Archive to provision from an existing local ZIP. Build-time tooling installation and dependency auditing use the network.

~~~powershell
$bin = ./scripts/setup-ffmpeg.ps1
$env:Path = "$bin;$env:Path"
./scripts/verify.ps1
./scripts/build.ps1
./.venv/Scripts/python.exe -m splatvr_studio doctor
./.venv/Scripts/python.exe -m splatvr_studio import 'D:\Media\clip.mov' 'D:\Projects\Example'
~~~

The destination must be new and its parent must already exist. Import copies the source to source/ and writes its metadata and SHA-256 to project.json. The wheel lands in .verify/dist. It can be installed with pip --no-index --no-deps using an existing Python environment. Put pinned FFprobe on PATH or set SPLATVR_FFPROBE to its trusted local executable path.

For the independent upstream checkout use Node 24.14.0, the upstream Rust 1.100.0 x64 MSVC pin, Visual Studio 2022 C++ Build Tools/Windows SDK, and current local NVIDIA drivers. WebView2 is needed for desktop work. Run ./scripts/audit-ooosplat.ps1 -Upstream <checkout> -PrepareEngines. Provisioning may download engines.

### Optional reconstruction backends

See [the reconstruction backend guide](docs/adr/0016-reconstruction-backend-registry.md) for
OOOSplat, LingBot-Map and local Spirulae-Splat configuration and limits.

### macOS preview candidate

The Intel and Apple Silicon previews use the same application source and feature set.
Only their native engine provisioning differs; see [Apple Silicon setup](docs/MACOS.md)
and [Intel build instructions](docs/MACOS-INTEL.md). Both offer the OOOSplat route;
the optional LingBot and Spirula engines and native headset launch remain unverified
on macOS and are not offered in the macOS selector. Better performance on one CPU
architecture does not imply the same timing on the other.
