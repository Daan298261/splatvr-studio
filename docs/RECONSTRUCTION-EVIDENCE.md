# Windows native reconstruction evidence

Run date 2026-11-23. Windows 11 Pro x64, NVIDIA RTX 5070 Ti (driver 610.88, 16,303 MiB), Node 24.14.0, Rust 1.100.0 MSVC. OOOSplat d6ae37b46d507f67889a8da66070ae7f69556769, pinned FFmpeg n8.1.3-9-g29e619e767-20260930, COLMAP 4.2.1 bd1fcf6 with CUDA/Caspar, OOOBrush ooo-v1.0.0 Vulkan.

## Reproduction

1. Check out the pinned OOOSplat commit independently. Run scripts/audit-ooosplat.ps1 -Upstream <checkout> -PrepareEngines from SplatVR. The upstream engine setup and notices verified, native CLI compiled, and health reported all four tools able to start. The pinned COLMAP execution probe reported GPU ready. Rust debug symbols and incremental compilation were disabled to fit available disk.
2. Obtain [COLMAP South Building](https://colmap.github.io/datasets.html) from [the published archive](https://github.com/colmap/colmap/releases/download/3.11.1/south-building.zip). The archive SHA-256 was d210016bd2de20936a5f02b87fd38a76bf0440c42d045231218372cf9db9a7a1. Extract its photos and copy the first 48 sorted by basename into an empty fixture directory as frame0000.jpg through frame0047.jpg. The precomputed sparse reconstruction in the dataset was unused. The generated MP4 had SHA-256 e1da8b1670964f9483cbc249455352083a84f5ba92ae54ce15bce31f48e9ce29.
3. Run these commands with the pinned FFmpeg, engine directory and CLI paths. Use an empty writable output root. Discover the run directory from the CLI's projectPath field.

~~~powershell
& $ffmpeg -framerate 6 -i "$ordered/frame%04d.jpg" -vf 'scale=1280:-2' -c:v mpeg4 -q:v 2 $clip
& $nativeCli --engine-dir $engines generate --projects-root $projects --quality fast --video-projection perspective --frame-sampling-fps 6 $clip
$model = Join-Path $projectPath 'work/colmap/authoritative'
& $colmap model_analyzer --path $model
& $colmap model_converter --input_path $model --output_path $sparsePly --output_type PLY
~~~

## Observations

- COLMAP registered 48 of 48 views and reconstructed 9,603 points from 42,862 observations. The authoritative model reported mean track length 4.463397 and mean reprojection error 0.348559 px.
- OOOBrush trained 8,000 iterations. The CLI exited successfully, reported 115,430 ms for the run and produced final.ply. The upstream separate Brush GPU smoke also ran four iterations and produced 64 splats on the RTX 5070 Ti via Vulkan.
- An independent data read checked the binary little-endian PLY headers, declaration/row byte counts and finite numeric values on every row. Gaussian PLY includes position, opacity, scale, quaternion and spherical-harmonic fields. Sparse PLY has only float x/y/z and uchar red/green/blue. The sparse count matched COLMAP source. Cross-frame alignment and rendering remain unverified.

| Artifact | Count | Bytes | SHA-256 |
|---|---:|---:|---|
| Gaussian final.ply | 272,588 | 64,332,386 | 31b848601be7e7fe8cbf6c96b050ee97c2a1824edef129f5628af2f97192beca |
| COLMAP points_sparse.ply | 9,603 | 144,233 | d4b23f84a9cd0f32076da5e54e58ea6c1b0cf013446ab3bd3e3ddced06d2ce99 |

Artifacts remain local. The run log is %TEMP%\splatvr-fixtures\native-audit-01.log. The project directory is %TEMP%\splatvr-fixtures\native-audit-01\20261123-111843_south-building-48_98103af7. The separate sparse export is %TEMP%\splatvr-fixtures\points_sparse.ply.

This verifies the headless perspective pipeline on a multi-view photo sequence encoded as MP4. The original moving phone capture, moving equirectangular capture, desktop preview, shipped adapter, air-gap egress and physical Vive gates remain open. The installed SteamVR OpenXR runtime manifest exists but no attached Vive was detected.
