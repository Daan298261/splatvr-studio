# SplatVR Studio

Turn overlapping photos, phone videos, or a stitched 360° clip of a **static space** into a 3D scene on your own computer. Use it to revisit a room, document a site, or inspect a capture from angles you did not record directly. Reconstruction runs offline after setup: no account, cloud upload, or hosted renderer is required.

## Try your first scene

1. **Capture.** Walk slowly through a well-lit, textured space. Keep neighbouring views overlapping and move the camera through the space; a fixed tripod pan provides little depth information.
2. **Import.** In SplatVR Studio, select MP4/MOV clips or JPEG/PNG photos and choose a new project folder. Use **Perspective** for a normal camera or **360° (stitched ERP)** for a compatible, stitched 2:1 monoscopic MP4. Raw dual-fisheye footage must be stitched elsewhere first.
3. **Reconstruct.** Start with **Quick** and the default **OOOSplat** engine to check coverage before committing to a slower quality preset. Select the outputs you want and click **Run reconstruction**.
4. **Inspect.** Compare registered to sampled views and check the preview for gaps. A successful export does not mean every room or clip aligned. Recapture missing areas with overlapping views before increasing the quality preset.

| Output | Use it for |
| --- | --- |
| **Gaussian splat (PLY)** | View a trained, photorealistic scene in a compatible Gaussian viewer. It is not a mesh or a survey-grade model. |
| **Sparse RGB point cloud (PLY)** | Inspect reconstructed geometry and coverage. Selecting only this output skips splat training. |
| **Offline HTML preview** | Open the Gaussian scene on a compatible desktop browser without a server or CDN. |
| **Scene package (ZIP)** | Transfer a validated Gaussian/RGB pair with a manifest and checksums. The ZIP is not a headset app. |

## Platforms and guides

- **Windows x64:** [offline installer and requirements](docs/INSTALLER.md) · [desktop guide](docs/DESKTOP.md) · [CLI workflow](docs/LOCAL-WORKFLOW.md).
- **macOS preview:** [Intel](https://github.com/Daan298261/splatvr-studio/blob/codex/macos-port/docs/MACOS-INTEL.md) · [Apple Silicon](https://github.com/Daan298261/splatvr-studio/blob/codex/macos-port/docs/MACOS.md). These are separate native previews with OOOSplat only; they are not production releases or native headset clients.
- **Evidence:** [phone footage](docs/PHONE-POC.md) · [360° footage](docs/ERP-POC.md) · [scene package](docs/SCENE-PACKAGE.md) · [acceptance matrix and VR limits](docs/MVP-ACCEPTANCE.md).
- **Development:** [architecture](docs/ARCHITECTURE.md) · [upstream audit](docs/UPSTREAM.md) · [progress](PROGRESS.md) · [backlog](BACKLOG.md).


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
