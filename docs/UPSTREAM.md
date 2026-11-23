# Upstream audit

Reviewed 2026-11-23. OOOSplat main d6ae37b46d507f67889a8da66070ae7f69556769 identifies as 0.8.1 and is newer than tag 0.8.1 at 64c98c2da5c87b1b54a6f345055066655b20af2d. The audit pins the exact main commit whose CLI and Windows lifecycle changes were inspected. npm ci and npm run build passed. npm reported five advisories, including two critical. Desktop dependency reuse requires triage.

| Repository | Audit and reuse decision |
|---|---|
| [OOOSplat](https://github.com/ooolabdev/ooosplat/tree/d6ae37b46d507f67889a8da66070ae7f69556769) | Apache-2.0. CLI and Tauri share the reconstruction pipeline. Panorama path calibrates spherical views and derives training faces. Wrap its CLI. Desktop default-on analytics, update code and the installer telemetry check require work before GUI reuse. |
| [360extractor](https://github.com/Ladypoly/360extractor/tree/8cf7f441bd254af24fef6cd07acad77032b05552) | Apache-2.0. Pre-1.0 CLI and app drive FFmpeg, rig tiles/masks, COLMAP, Brush and SuperSplat. Evaluate if OOOSplat fails the 360 gate. Verify v360, rig support and synchronized frame IDs. |
| [COLMAP](https://github.com/colmap/colmap) | BSD-style source and separate transitive notices. OOOSplat's runtime lock prescribes 4.2.1 bd1fcf654d2dd8fefa1466999c190a246f83f4b9 (CUDA/Caspar). Its model_converter supports PLY. Use real sparse SfM model for export. |
| [Brush](https://github.com/ArthurBrussee/brush) / [OOOBrush](https://github.com/ooolabdev/OOOBrush/releases/tag/ooo-v1.0.0) | Apache-2.0. COLMAP/Nerfstudio dataset support. Use upstream's headless OOOBrush ooo-v1.0.0 at 866a7d65b4d6a591ba0d52a88f8b20ea3465c1e5. Stock Brush is a separate compatibility test. |
| [Nerfstudio](https://github.com/nerfstudio-project/nerfstudio/tree/50e0e3c70c775e89333256213363badbf074f29d) | Apache-2.0, Splatfacto alternative with Python/CUDA and a larger setup. Defer pending offline assets/format review. |
| [Spirula Studio](https://github.com/StevenssW/AILAB_spirula-studio/tree/737161db453e81c1b626a57ec2483c55684edc24) | Audited source is marked GPL-3.0. Local SfM, GPU training and masking. Fallback only. Review exact distribution terms, mask checkpoint acquisition and CLI viewer/network behavior. |
| [GDGS](https://github.com/ReconWorldLab/godot-gaussian-splatting/tree/c22024b33a24e06d8629c654825fabd0485b2dba) and [Godot](https://github.com/godotengine/godot) | MIT. GDGS Raster supports Godot Mobile/Compatibility renderers per upstream. Pin a compatible pair at POC-03 and test actual OpenXR stereo and input. |
| [Splatviewer_VR](https://github.com/Enndee/Splatviewer_VR/tree/8926b2326e194fde22b4af794f7dcd7958bd1f14) | MIT repository. Unity/OpenXR viewer loads PLY. Comparative fallback; Unity is a separate proprietary toolchain. |
| [SuperSplat](https://github.com/playcanvas/supersplat/tree/7912e1d78b7a98cff26f7c8c2820a784b537819e) | MIT. Documented local editor build. Check external assets and compare the preview already in OOOSplat. |
| [FFmpeg](https://ffmpeg.org/legal.html) and [OpenXR SDK](https://github.com/KhronosGroup/OpenXR-SDK) | Use pinned shared LGPL FFmpeg build. License varies by build flags. OpenXR SDK Apache-2.0; local SteamVR has separate vendor terms. |
| [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN), [Depth Anything V2](https://github.com/DepthAnything/Depth-Anything-V2), [Open3D](https://github.com/isl-org/Open3D) | Deferred. Source terms and weights vary. Depth Anything V2 Small is the contemplated checkpoint; audit actual terms only if selected. |
| [Wan2.1](https://github.com/Wan-Video/Wan2.1) and RSR | WAN generates video. RSR is an optional external proprietary tool in the guide. Both excluded. |

Pinned OOOSplat downloads and license notices passed upstream verification. Binary redistribution still requires an inventory of actual payload, transitive tools, required notices, corresponding-source obligations, codecs and vendor runtimes. Binaries are kept outside Git.
