# Local video reconstruction workflow

The development command runs reconstruction and paired export from a project created by the normal import command. It uses the previously verified OOOSplat checkout and engine bundle in place. No additional runtime dependency is installed.

~~~powershell
.\.venv\Scripts\python.exe scripts\reconstruct.py 'D:\Projects\Example' --upstream 'D:\Engines\ooosplat' --fps 3 --quality fast
~~~

Use the pinned checkout prepared by scripts/audit-ooosplat.ps1. Supply a trusted checkout on a local volume. For perspective phone footage the command starts at 3 FPS and the Fast upstream preset, as used in the [phone proof of concept](PHONE-POC.md). The sampling rate and native preset can be selected explicitly. Add --preview to include a self-contained preview.html in the result. Build the viewer first with npm run build:html-viewer in the verified OOOSplat checkout. The starting view is derived from a registered Brush training camera with strong sparse-track support. The command stores the preview path and checksum with the exports.

For stitched 360° video, explicitly select `--projection equirectangular`. Use a full monoscopic 2:1 equirectangular MP4. Export any dual-fisheye recording from the camera vendor's local stitching tool first. A 2:1 frame size alone does not identify projection. For the 360° preview, the starting view uses the first derived frame's front face when geometry is in front of that camera. Other derived faces provide a fallback. [Physical 360° verification](ERP-POC.md#physical-360-capture)

~~~powershell
.\.venv\Scripts\python.exe scripts\reconstruct.py 'D:\Projects\Panorama' --upstream 'D:\Engines\ooosplat' --projection equirectangular --fps 6 --quality fast --preview
~~~

## Output and recovery

The default is `--outputs both`. Use `--outputs cloud` for `points_sparse.ply` only, or `--outputs splat` for `scene.ply` only. Only Gaussian exports support `--preview`, and packaging requires both PLYs. With `--outputs cloud` SplatVR stops the engine once the authoritative COLMAP model is written and stable and the engine has moved on to training-image preparation, so Gaussian training never starts. result.json then records `executionPlan.gaussianTraining = skipped`. The native task stays resumable. Multi-clip projects created in the desktop app use a v2 import manifest and share one perspective reconstruction. Each result records the source hashes and a per-clip alignment report. A clip omitted from the authoritative COLMAP model is reported as unaligned. When several clips register, the collector verifies that they are connected by shared tracks before publishing.

Each run gets a new directory under runs/ in the project. The command gives you the path to native.log as soon as it starts. To follow native progress in a second PowerShell window, run Get-Content -Wait against that path.

Once native processing and export validation finish, the command prints the path to result/result.json. That file records the source checksum, native executable hashes, settings, elapsed reconstruction time, attempted views and registered views. exports.json links the Gaussian and sparse RGB PLYs and records their checksums and source model checks. The CLI reports a coverage warning below 80% registered. This review threshold highlights incomplete captures and does not measure scene accuracy.

The paired PLYs use the same arbitrary-scale COLMAP world coordinates. The export manifest records the identity transform from XYZ/RGB points to Gaussian scene coordinates, the training seed hash and both model hashes. The authoritative model retains the sparse tracks. Panorama training intentionally clears them and uses derived cameras. The collector verifies the same exported seed coordinates and colors with the pinned COLMAP converter before publishing. The offline HTML viewer applies its own display orientation.

The source must match the imported manifest. The command passes a checksum-verified snapshot through restricted local FFprobe admission before starting the native process. Native work and process temporary files use a durable work root, never Windows Temp: `<project>\cache\work\<run>` when that path is 80 characters or shorter, otherwise `%LOCALAPPDATA%\SplatVR\work\<hash>\<run>` (COLMAP fails near 310 characters without long-path support). `checkpoints/work-root.json` records the choice and `checkpoints/manifest.json` records every attempt (settings, source and engine hashes, work root, native task, status). A complete paired result becomes visible through a single rename. A failed or interrupted attempt leaves earlier results and the imported project intact. The original source and project.json remain unchanged.

There is no wall-clock timeout. The engine runs in a Windows Job Object; SplatVR watches CPU time, disk IO and log growth of the whole tree and only treats a run as hung after 60 minutes with none of these (`--idle-limit`). While a run is active SplatVR holds a Windows power request so the PC does not sleep. Locking Windows does not stop processing.

To continue the newest stopped, paused, failed, hung or interrupted run, add `--resume` (other settings are taken from the saved attempt). SplatVR first validates the attempt: the sources and all five engine binaries must hash to the recorded values, and the native task record and project folder must exist. The engine then re-verifies its own stage artifacts and skips finished stages. A changed source, setting or engine means a new run. An interrupted run exits with code 75.

To pause or stop a run from another terminal, run `python scripts/reconstruct.py PROJECT --pause` (or `--stop`). This writes a request file in `PROJECT/control/`; the running command picks it up within a second and pauses after the next safe checkpoint (or stops), keeping all checkpoints. Requests left over from an earlier session are cleared when a run starts.

For a failed initial camera pair, walk the camera through a static scene and preserve overlap across views. A sweep from a fixed tripod may supply too little parallax. Native execution is serialized. A busy engine returns a retry message with a log path. The workflow supports perspective MP4/MOV and stitched ERP MP4. Native dual-fisheye rig support, headset playback and system-wide air-gap certification remain open.

## Photos, image folders and mixed sources

~~~powershell
.\.venv\Scripts\splatvr-studio.exe import-sources 'D:\Projects\Hall' 'D:\Shoot\clip.mp4' 'D:\Shoot\photos' 'D:\Shoot\IMG_0001.jpg' --recursive
~~~

Select MP4/MOV videos, JPEG/PNG photos and folders of photos (sub-folders with `--recursive`). Video-only selections still create the Preview18 project format. Anything with photos creates a version 3 project: each video and each folder is one source set, and loose photos form one set. Every photo is copied, hashed with SHA-256 and deduplicated by content; skipped duplicates are listed in project.json. Each set needs at least 2 distinct photos. Photo sets pass `--image-order exhaustive` up to 300 photos (sequential above) and `--accept-small-image-warning` below 30 photos to the engine. Mixed perspective and 360° sets in one project are not supported yet; a single set of stitched 2:1 photos can use `--projection equirectangular`.

## Windows verification

The command completed on the original 119.61-second phone sample in 175.636 seconds of native processing. Run 3f4773dbe9c7 registered 61 of 430 views, raised the coverage warning, and published 121,614 Gaussian splats and 3,433 sparse RGB points. The outputs passed independent finite-value, schema, count, bounds and checksum checks. The result recorded all five executable hashes and matched the imported source checksum. The source model matched Brush's input model. Its project-local report is at .verify/phone-poc/imported/runs/3f4773dbe9c7/result/result.json.

An interrupted run and a forged manifest pointing at a disguised playlist both left earlier successful results intact. The playlist was rejected by real bundled FFprobe before native reconstruction. A persistent E2E test rejects a changed imported source without creating a run. Local Windows quality gates passed. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa.

## Automatic preview verification

The preview builder also accepts an existing COLMAP text model. This reproduces the automatic camera without rerunning the source recording.

~~~powershell
& $python scripts/build-poc-preview.py $upstream $scene $colmapText $preview --colmap-text
~~~

To regenerate an existing scene with the installed app's navigation controls, build the modified viewer from the pinned OOOSplat checkout and pass its runtime explicitly.

~~~powershell
node scripts/build-offline-viewer.mjs $upstream .verify/navigation-runtime
& $python scripts/build-poc-preview.py $upstream $scene $colmapText $preview --colmap-text --runtime .verify/navigation-runtime/runtime.js
~~~

The real phone sample produced .verify/phone-poc/full-artifacts/preview-auto.html. A Chrome run with the browser context offline loaded the WebGPU scene, moved the camera and exercised reset with zero external requests or page errors. Independent QA confirmed the embedded PLY and renderer bytes match their sources and the camera matches the previous manually derived camera within floating-point tolerance. SHA-256 2184b1b918ca8f3b9478c40efbc24053680359dc9b88ba31764710149ae4bab6. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS for the standalone preview by /root/workflow_qa.

## End-to-end preview run

On 2026-11-25 the pinned OOOSplat engines were restored from the verified Windows archives. The native engine and license checks passed. A fresh run on the original phone recording used --fps 3 --quality fast --preview and finished native processing in 190.761 seconds. Run 67b478b71d6f published 115,877 Gaussian splats, 3,277 sparse COLMAP RGB points and one self-contained HTML preview together. It registered 61 of 430 views and warned about limited coverage.

The preview SHA-256 was a09420a2f71d5bab0f83503c9c5e1d0a2719eaf36469512db2b367fbf26bc962. Independent QA parsed both PLYs, checked their manifests and confirmed that all embedded PLY bytes and the viewer runtime matched their originals. In a Chrome context with networking disabled, WebGPU rendered the published preview, orbit changed the rendered frame, and reset was exercised. The run observed zero external HTTP requests and zero page errors. Local Windows quality gates passed again. The source recording, logs and result artifacts remain local under .verify/phone-poc/imported/runs/67b478b71d6f.
