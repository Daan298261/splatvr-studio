# Local perspective workflow

The development command runs reconstruction and paired export from a project created by the normal import command. It uses the previously verified OOOSplat checkout and engine bundle in place. No additional runtime dependency is installed.

~~~powershell
.\.venv\Scripts\python.exe scripts\reconstruct.py 'D:\Projects\Example' --upstream 'D:\Engines\ooosplat' --fps 3 --quality fast
~~~

Use the pinned checkout prepared by scripts/audit-ooosplat.ps1. Supply a trusted checkout on a local volume. For perspective phone footage the command starts at 3 FPS and the Fast upstream preset, as used in the [phone proof of concept](PHONE-POC.md). The sampling rate and native preset can be selected explicitly. Add --preview to include a self-contained preview.html in the result. Build the viewer first with npm run build:html-viewer in the verified OOOSplat checkout. The starting view is derived from a registered Brush training camera with strong sparse-track support. The command stores the preview path and checksum with the exports.

## Output and recovery

Each run gets a new directory under runs/ in the project. The command gives you the path to native.log as soon as it starts. To follow native progress in a second PowerShell window, run Get-Content -Wait against that path.

Once native processing and export validation finish, the command prints the path to result/result.json. That file records the source checksum, native executable hashes, settings, elapsed reconstruction time, attempted views and registered views. exports.json links the Gaussian and sparse RGB PLYs and records their checksums and source model checks. The CLI reports a coverage warning below 80% registered. This review threshold highlights incomplete captures and does not measure scene accuracy.

The source must match the imported manifest. The command passes a checksum-verified snapshot through restricted local FFprobe admission before starting the native process. Native work and process temporary files use a per-run directory under the validated Windows user Temp directory. A complete paired result becomes visible through a single rename after native scratch cleanup. A failed or interrupted attempt leaves earlier results and the imported project intact. Retry by running the command again. Automatic stage resume is separate work. The original source and project.json remain unchanged.

The workflow supports perspective MP4/MOV projects. Rig support, end-user desktop integration, headset playback and system-wide air-gap certification remain open.

## Windows verification

The command completed on the original 119.61-second phone sample in 175.636 seconds of native processing. Run 3f4773dbe9c7 registered 61 of 430 views, raised the coverage warning, and published 121,614 Gaussian splats and 3,433 sparse RGB points. The outputs passed independent finite-value, schema, count, bounds and checksum checks. The result recorded all five executable hashes and matched the imported source checksum. The source model matched Brush's input model. Its project-local report is at .verify/phone-poc/imported/runs/3f4773dbe9c7/result/result.json.

An interrupted run and a forged manifest pointing at a disguised playlist both left earlier successful results intact. The playlist was rejected by real bundled FFprobe before native reconstruction. A persistent E2E test rejects a changed imported source without creating a run. Local Windows quality gates passed. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa.

## Automatic preview verification

The preview builder also accepts an existing COLMAP text model. This reproduces the automatic camera without rerunning the source recording.

~~~powershell
& $python scripts/build-poc-preview.py $upstream $scene $colmapText $preview --colmap-text
~~~

The real phone sample produced .verify/phone-poc/full-artifacts/preview-auto.html. A Chrome run with the browser context offline loaded the WebGPU scene, moved the camera and exercised reset with zero external requests or page errors. Independent QA confirmed the embedded PLY and renderer bytes match their sources and the camera matches the previous manually derived camera within floating-point tolerance. SHA-256 2184b1b918ca8f3b9478c40efbc24053680359dc9b88ba31764710149ae4bab6. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS for the standalone preview by /root/workflow_qa.

## End-to-end preview run

On 2026-11-25 the pinned OOOSplat engines were restored from the verified Windows archives. The native engine and license checks passed. A fresh run on the original phone recording used --fps 3 --quality fast --preview and finished native processing in 190.761 seconds. Run 67b478b71d6f published 115,877 Gaussian splats, 3,277 sparse COLMAP RGB points and one self-contained HTML preview together. It registered 61 of 430 views and warned about limited coverage.

The preview SHA-256 was a09420a2f71d5bab0f83503c9c5e1d0a2719eaf36469512db2b367fbf26bc962. Independent QA parsed both PLYs, checked their manifests and confirmed that all embedded PLY bytes and the viewer runtime matched their originals. In a Chrome context with networking disabled, WebGPU rendered the published preview, orbit changed the rendered frame, and reset was exercised. The run observed zero external HTTP requests and zero page errors. Local Windows quality gates passed again. The source recording, logs and result artifacts remain local under .verify/phone-poc/imported/runs/67b478b71d6f.
