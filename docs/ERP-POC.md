# 360° reconstruction on Windows

## Physical 360° capture

The Temple2 recording is a stitched export from an Insta360 One X. It is 3840×1920 at 50 FPS for 8.68 seconds. The verified clip is `Unprocessed/Temple2/VID_20190329_160528_00_005-flowstate.mp4` in the University of Bath OmniPhotos v2 archive. SHA-256 is `493ad2ec3c58cb9f81c86c1786dfcf0d0a8209a50d7f73ccd64700a5c6d168ad`. The fixture is kept in local scratch storage. Credit Tobias Bertel, Mingze Yuan, Reuben Lindroos and Christian Richardt. [Dataset and CC BY 4.0 terms](https://researchdata.bath.ac.uk/948/)

| Check | Local result |
| --- | --- |
| Spherical SfM | 52 of 52 views registered at a 6 FPS target. All cameras belong to one connected graph with 166,952 track observations and a mean reprojection error of 0.745 px. |
| Time and pose | 312 co-centered pinhole faces across all registered ERP views. Independent QA matched each source index, timestamp and PTS to the original FFprobe video packets and compared each face's full rotation to the spherical pose. |
| Translation | Maximum camera separation was 22.7% of the median distance from the camera path's mean position to the sparse geometry. This ratio uses the reconstruction's arbitrary scale. No survey or ground-truth geometry was supplied. |
| Gaussian scene | 564,745 splats with finite payload and verified schema in the native diagnostic run. |
| Sparse cloud | 12,538 XYZ/RGB points. Every record matched the authoritative COLMAP model. The derived Brush seed preserved coordinates and colors while clearing spherical tracks. |
| Native runtime | 241 seconds on the RTX 5070 Ti in the diagnostic run with the Fast preset. |

The native diagnostic command and model-conversion procedure below also apply to Temple2. Use the original clip directly and append `--physical` to the checker command. The local diagnostic report is `%TEMP%\svr-real-erp\temple2-evidence.json`. The product workflow uses the same pinned backend and stores the paired exports, coordinate transform and optional standalone HTML. [Product command](LOCAL-WORKFLOW.md)

With the normal project import and reconstruction command, run `0022ea5c78dc` registered 52 of 52 views in 238 seconds. It published 562,393 splats and 12,525 sparse XYZ/RGB points. Independent QA checked all payload rows, the identity frame transform, the imported source hash and the embedded preview. Chrome in an offline context rendered the WebGPU scene, responded to orbit, and supported reset with zero external HTTP requests and no page errors. Artifacts are under `%TEMP%\svr-real-erp\temple2-project\runs\0022ea5c78dc\result`. The separately replayed phone collector published 129,577 splats and 3,388 XYZ/RGB points in `%TEMP%\svr-real-erp\phone-reexport`.

The pinned pipeline accepts stitched mono ERP. For dual-fisheye or proprietary .insv source, local camera-vendor stitching to full ERP is the compatible preprocessing route. Native calibrated dual-fisheye ingest and its per-camera lens models remain open. The dataset provided the stitched file, so this run did not execute the vendor stitching step. [OOOSplat input constraints](https://github.com/ooolabdev/ooosplat/blob/d6ae37b46d507f67889a8da66070ae7f69556769/docs/PANORAMA_VIDEO_V1.md) · [Insta360 MP4 export](https://onlinemanual.insta360.com/oner/en-us/studio/export)

## Synthetic 360° reconstruction

The pinned OOOSplat headless pipeline reconstructed a 6-second, monoscopic equirectangular clip rendered from a textured room with known camera motion. The run used the RTX 5070 Ti at the Fast preset, with all 36 frames sampled and no change to the native engines. [Pinned panoramic pipeline](https://github.com/ooolabdev/ooosplat/blob/d6ae37b46d507f67889a8da66070ae7f69556769/docs/PANORAMA_VIDEO_V1.md)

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

The same generator's `--stationary` mode held the optical center fixed while rotating. The native CLI exited 1 after spherical COLMAP failed to find an initial pair. It published no final PLY. Local log at `%TEMP%\svr-erp\stationary.log`.

To reproduce, add `--stationary` to the generator command below and run the encode and native generation commands in a fresh directory. Expect a nonzero exit from native generation and no final PLY.

The project command also exited 1 on this clip. It retained the native log, published no result directory, and advised moving the camera through the scene to capture overlapping views with parallax. The follow-up log is `%TEMP%\svr-real-erp\stationary-verified.log`.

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

The synthetic fixture provides known camera motion without lens-stitching seams, moving subjects, motion blur or stabilization artifacts. The physical fixture provides a separate capture check. Device portability and HTC Vive acceptance remain separately tracked.
