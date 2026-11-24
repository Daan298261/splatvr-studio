# Phone capture proof of concept

Verified on Windows 11 x64 and NVIDIA RTX 5070 Ti using the existing pinned OOOSplat, COLMAP and OOOBrush chain. The input was the user's 119.61-second portrait HEVC recording from the Sample videos folder. The drive-mirrored source and imported copy both weighed 183,381,298 bytes and matched SHA-256 5c23f26b1095310850f7c4baf10bce220bb1410422210c95c8464cc5548feecc. The import recorded the 2336×1080 encoded raster and −90° display rotation. Reconstruction used a local copy throughout. The capture, outputs and screenshots are excluded from Git.

| Run | Registered / candidate views | Gaussian splats | COLMAP sparse RGB points | Outcome |
|---|---:|---:|---:|---|
| Full recording, Fast, 1 fps | No usable model | — | — | COLMAP exhausted initial-pair candidates. |
| Seconds 30–62, Fast, 4 fps | 44 / 153 after bridge sampling | 89,370 | 2,194 | Valid paired outputs and local preview. |
| Full recording, Fast, 3 fps | 61 / 430 after bridge sampling | 129,577 | 3,388 | Valid paired outputs and local preview. |

Full-run processing took 183.064 s per the upstream CLI. COLMAP reported 15,995 observations, a mean track length of 4.721074 and mean reprojection error of 0.748595 px for the registered subset. The 14.19% registration rate limits capture coverage. Matching registered source frame indices to 3,587 FFprobe timestamps located 23 views at 37.30–44.59 seconds and 38 at 54.59–63.93 seconds. It is sufficient to prove that real phone footage can generate and display a reconstruction. Whole-recording reconstruction quality remains open. The segment and full runs use distinct workspaces so one attempt can be examined without overwriting another.

## Artifact checks

- scene.ply copies the native Gaussian output byte for byte. The full export has 129,577 vertices and SHA-256 0cd5ec0304543d3ad87428f5c4e7cd92d0465caa390c448885ca79ffdb171d22. The validator checks the pinned Gaussian property layout, finite row values and exact binary payload size.
- points_sparse.ply comes from COLMAP model_converter and has 3,388 RGB XYZ vertices. SHA-256 0ce5cd85369e5602d8498dc81544bb6a25bc34d332dadde5cd6cb64bf914c676. The authoritative cameras, images and points models match the three files used to train Brush byte for byte. The export preserves COLMAP's scene scale and axes. No metric measurement is inferred.
- preview.html embeds the exact Gaussian PLY and the pinned OOOSplat browser viewer. Chrome opened the local file with the browser context offline and a restrictive content security policy. WebGPU reached its ready state, dragging produced different rendered pixels, and Reset view was exercised. No external HTTP requests or page errors were observed. This was an offline browser context test on the development machine. A clean installer or system-wide air-gap test remains open.
- outputs, preview and screenshots are under .verify/phone-poc/full-artifacts and .verify/phone-poc/segment-artifacts. The native project is %TEMP%\svr-phone\20261123-134637_20261123_133620_d6b5e733. The .verify/phone-poc directory also contains run logs, the separate COLMAP analyzer and trusted preview camera JSON. Opening preview.html with a WebGPU or WebGL2 browser provides local orbit, pan, zoom and reset.

## Reproduction

Use the [pinned source and engine setup](UPSTREAM.md). Import a local copy of the recording. Use the resulting manifest's relative source path as input. Set up this repository's editable development environment and build the upstream HTML viewer with npm run build:html-viewer in the upstream checkout.

~~~powershell
& $splatstudio --engine-dir $engines generate --projects-root $runRoot --quality fast --video-projection perspective --frame-sampling-fps 3 $mp4
# Read projectPath from the successful CLI result and use a new output directory.
& $python scripts/collect-poc-exports.py $projectPath $colmap $output
& $python scripts/build-poc-preview.py $upstream "$output/scene.ply" $cameraView "$output/preview.html"
~~~

The optional diagnostic segment was cut with pinned FFmpeg using -ss 30 -t 32, normalized to display orientation, encoded with h264_nvenc CQ 17 and sampled at 4 fps. For a preview camera, export the authoritative COLMAP model as TXT and select a registered view with high 2D track support. Derive the camera center and direction from its W2C pose, rotate both by 180° about Z as the upstream HTML viewer does for the splat, and estimate view distance from the median positive sparse-point depth. The automatic preview builder now derives this view from a COLMAP text model using --colmap-text. The previous reference camera inputs are full-view.json and segment-view.json under .verify/phone-poc. See the [local workflow](LOCAL-WORKFLOW.md).

ES-REVIEW APPROVE by independent session /root/phone_review. ES-QA PASS by independent session /root/phone_qa. QA compared each full and segment sparse export row against the native binary and COLMAP-converted text model, including the float32 coordinates, RGB values and multiplicity. It also reassembled the embedded model bytes and matched the native hash.

The scripts are development proof-of-concept entry points. The project library, recording-specific coverage diagnostics, 360° capture and paired export, HTC Vive and offline installer remain separate backlog work.
