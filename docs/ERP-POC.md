# Synthetic 360° reconstruction on Windows

The pinned OOOSplat headless pipeline reconstructed a 6-second, monoscopic equirectangular clip rendered from a textured room with known camera motion. The run used the RTX 5070 Ti at the fast preset, with all 36 frames sampled and no change to the native engines. The Python product command still accepts perspective video only. [Pinned panoramic pipeline](https://github.com/ooolabdev/ooosplat/blob/d6ae37b46d507f67889a8da66070ae7f69556769/docs/PANORAMA_VIDEO_V1.md)

| Check | Local result |
| --- | --- |
| Spherical SfM | 36 of 36 frames registered in one connected track graph |
| Brush inputs | 216 pinhole faces linked to the original frame indices, PTS and timestamps. All intrinsics and full face rotations match the expected cube cameras. Each set of six shares the authoritative optical center. |
| Camera path | 0.0194% normalized RMS error after fitting the reconstructed camera centers to the known path with a similarity transform. Scene geometry accuracy is still unmeasured. |
| Gaussian scene | 400,601 splats. Binary schema and finite payload passed validation. |
| Genuine sparse point cloud | 14,665 XYZ/RGB points exported directly from the authoritative COLMAP model. Every coordinate and color matched after float32 conversion. |
| Runtime | 172 seconds end to end. Brush reported 71 seconds of training. |

The native binary, source footage, cached cube faces, logs and PLYs are local. The run is under `%TEMP%\svr-erp\runs\20261125-040852_moving_bcac1b56` and the validator output is `%TEMP%\svr-erp\moving-evidence.json`. Gaussian SHA-256 is `26d35bc4432698de2410dd9648fea85d9a8bceee6f8e1ccc79f3ff5f0c3de091`. Sparse SHA-256 is `6fb6ae84bdbc46a709f0cdf642351990c46a4c167a4653f604354bb1279f19fe`.

## Stationary negative control

The same generator's `--stationary` mode held the optical center fixed while rotating. The native CLI exited 1 after spherical COLMAP failed to find an initial pair. It published no final PLY. The native diagnostic says the sparse model could not be created. Product guidance to move the camera and capture parallax remains open. Local log at `%TEMP%\svr-erp\stationary.log`.

To reproduce, add `--stationary` to the generator command below and run the encode and native generation commands in a fresh directory. Expect a nonzero exit from native generation and no final PLY.

## Reproduce the moving fixture

Use the pinned native checkout and engines from the [reconstruction report](RECONSTRUCTION-EVIDENCE.md). From the SplatVR repository, use a local Python environment with NumPy 2.4.6 and Pillow 12.1.1. Those packages are used by the fixture tools only. Set `$upstream` to the prepared native checkout. Choose a fresh local `$out` directory for every reproduction.

```powershell
$out = Join-Path $env:TEMP "svr-erp-$([Guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory $out | Out-Null
python scripts/make-erp-fixture.py "$out/frames"
& "$upstream/engines/ffmpeg/ffmpeg.exe" -hide_banner -loglevel error -framerate 6 -i "$out/frames/%03d.jpg" -c:v h264_nvenc -cq 16 -b:v 0 -pix_fmt yuv420p "$out/moving.mp4"
& "$upstream/src-tauri/target/debug/splatstudio.exe" --engine-dir "$upstream/engines" generate --projects-root "$out/runs" --quality fast --video-projection equirectangular --frame-sampling-fps 6 "$out/moving.mp4"
$run = (Get-ChildItem "$out/runs" -Directory -Filter '*_moving_*').FullName
$colmap = "$upstream/engines/colmap/bin/colmap.exe"
$work = "$run/work"
New-Item -ItemType Directory "$out/authoritative","$out/sphere","$out/training" | Out-Null
& $colmap model_converter --input_path "$work/colmap/authoritative" --output_path "$out/authoritative" --output_type TXT
& $colmap model_converter --input_path "$work/sphere-training-model" --output_path "$out/sphere" --output_type TXT
& $colmap model_converter --input_path "$work/panorama-training/sparse/0" --output_path "$out/training" --output_type TXT
& $colmap model_converter --input_path "$work/colmap/authoritative" --output_path "$out/points_sparse.ply" --output_type PLY
$env:PYTHONPATH = (Resolve-Path src).Path
python scripts/check-erp-fixture.py "$work/panorama-training/manifest.json" "$work/inputs/0000/panorama-frame-times.json" "$out/authoritative" "$out/sphere" "$out/training" "$run/final.ply" "$out/points_sparse.ply"
```

The fixture has no lens-stitching seams, moving subjects, motion blur or stabilization artifacts. A moving recording from a physical 360° camera is still required for POC-02 and AT-02. Dual-fisheye ingest remains untested. Device portability and HTC Vive acceptance remain separately tracked.
