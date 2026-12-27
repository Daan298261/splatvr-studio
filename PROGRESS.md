# Phase 0 progress and handoff

## LingBot-Map resume (2026-12-27)

LingBot-Map v1 and v2 runs are now recorded in checkpoints/manifest.json, and --resume or the desktop Continue run continues the newest unfinished LingBot run in its own job folder. Completed frame extraction and completed LingBot inference are reused. Brush exports every 20% of steps and keeps the newest complete intermediate export, so training continues from that checkpoint with --start-iter and the continued learning-rate schedule ([ADR 0018](docs/adr/0018-lingbot-resume.md)). Thirteen unit tests cover the interval rule, checkpoint binding, resume arguments (including keeping the Brush executable first), checkpoint resume, retraining without a checkpoint, partial-inference set-aside, changed sources, a missing work folder, watcher edge cases and reuse of completed training.

Live VRPC check on a copy of the kort project (LingBot-Map v1, Quick, 3 fps, RTX 5070 Ti): the run was stopped during Brush training after the step-3200 export. --resume reused 59 frames and the saved poses, logged start_iter=3200, and finished in 43 s with exit 0: 59/59 views, 518,261 Gaussian splats and 50,000 predicted points, both PLYs validated. An earlier resume attempt exposed that --start-iter was placed before the Brush executable; the regression test now checks the executable stays first.

LingBot inference stopped mid-way still restarts inference. Restart from a chosen stage remains open.

## macOS Windows-parity preview

Intel and Apple Silicon share this source on `feat/macos-windows-parity`. The Intel app was rebuilt as build 8 from the existing local x86_64 engines and installed over `/Applications/SplatVR Studio.app`; the previous build 7 remains at `/Applications/SplatVR Studio build7 backup.app`. The bundled launcher starts Tk and the COLMAP/Brush/FFmpeg health check. Live Mac counters reported CPU, RAM and free disk. Drag-and-drop loads the pinned tkinterdnd2 0.7.0 Intel tkdnd build. Keep-awake starts `/usr/bin/caffeinate`. Recent projects use `~/Library/Application Support/SplatVR`.

Local `scripts/verify.sh` on this Intel Mac passed format, lint, types, unit tests (377 passed, 4 skipped, 85% branch-aware coverage), integration, contract, build, startup, doctor, e2e and secret scan. The dependency scan still reports the existing Pillow 13.0.0 advisory CVE-2026-137940.

Apple Silicon uses the same builder and docs, but this Intel Mac cannot compile arm64 engines. Rebuild that preview on a native Silicon Mac. LingBot-Map v1/v2 still need CUDA and fail closed. Spirula needs a local binary. Vive viewing stays on Windows. COLMAP health still reports a commit mismatch while COLMAP 4.2.1 itself starts. No new reconstruction or headset pass was run.

## macOS recovery navigation

Intel macOS bundled Python/Tk verified that Browse projects selects the current project and Open selected returns to it without resetting project state. Four focused tests cover navigation, the existing-directory picker, preserving the active unfinished project, and the checkpoint check after an engine failure. No reconstruction was started.

## Baseline

Workspace attachment SplatVR Studio Requirements & Implementation Guide v1.2, 24 pages. SHA-256 c093a4c4c2325fe02d506b25ea6edc3b8e1c6c634bbce4b6010d246c4e1c2366. The attachment remains under the parent workspace's .codex-attachments directory. The cover identifies v1.2 and running headers show v1.1. Use the supplied document and its stable FR/NFR/AT references.

Topic branch windows-installer-mvp continues desktop-case-workspace. Follow [AGENTS.md](AGENTS.md), [README.md](README.md) and [BACKLOG.md](BACKLOG.md). The origin is the private GitHub repository Daan298261/splatvr-studio. Run quality gates locally per the owner's instruction to skip hosted CI and GitHub spending.

## Intel Mac run-control recovery

- Tested on Intel macOS with the app's local OOOSplat, FFmpeg and COLMAP. The no-budget masking path no longer passes a removal rate as a target rate or tries to save RGBA as JPEG. The mask path stages private PNGs, stages source snapshots with cooperative cancellation, and exposes the current preparation phase without a made-up percentage.
- Native subprocesses now honor Stop during preparation and use an isolated process group; on macOS, child groups in the private session are included. Before checkpoints exist, Pause resolves to Stopped. An active reconstruction waits up to two minutes for a checkpoint before stopping; the previous result is preserved.
- The Intel Mac's two-GPU configuration reproduced the native confirmation error. An offline inspect selects the engine's unambiguous recommended Radeon and logs the choice. Verified a 360° Balanced / 4 FPS fixture passed mask generation and registered 30 camera views and exported 28,309 verified sparse points; full reconstruction of the reported project remains unverified because its external drive was not mounted.
- Local focused verification: 39 passing control, linked-source, masking and desktop tests (one Windows-only skip), plus 8 passing native diagnostics/inspection tests. No hosted CI or dependency download.

## Browser preview detail

The offline viewer has an optional, bounded supersampling mode. Normal render output is unchanged; two matched raw-PLY/WebGPU browser runs are documented in [OFFLINE-PREVIEW-QUALITY.md](docs/OFFLINE-PREVIEW-QUALITY.md).

## Verified locally

- LingBot-Map v2: the existing shared registry now has an executable optional installer, pinned source and separate Safetensors integrity checks, a Windows Torch SDPA path, and the summary required to hand predictions to Brush. Kept experimental and internal research only; no v2 model or upstream code bundled. See [v2 Windows evidence](docs/LINGBOT-V2-EVIDENCE.md).

- Windows 11 x64 CPython 3.11.9 toolchain, locked development tooling and pinned FFmpeg. scripts/verify.ps1 passed every applicable mandatory gate; there is no database. Coverage gate reported 89.02% with branch measurement. Detailed logs and machine-readable report are in .verify/.
- MP4 and MOV import via the CLI, including source copy, SHA-256, metadata, relative manifest, rotation, rejection of bad or missing media, no partial project publication and preservation on duplicate/collision. There is a local doctor command.
- ES-REVIEW: APPROVE — independent review session /root/review. Verified fixes for alternate data streams, UNC/reparse traversal, local executable discovery and locked wheel development workflows.
- ES-QA: PASS — independent session /root/qa, installed wheel with real pinned FFmpeg. Verified Unicode and spaced names, rotation, missing dependency, corrupt or disguised media, concurrent import, real NTFS ADS and junction rejection, and trusted FFprobe path discovery. Independent QA evidence and runner are at %TEMP%\splatvr-qa-recheck-f6623182.
- The verifier passed again in a fresh local checkout using the archived FFmpeg ZIP. Its wheel matched the main workspace build byte for byte (tracked LF line endings). SHA-256 f876ff64f59d1c553b192ccd06000fcdc5d1dc3cbd8b77006ba272fa506cc314. Fresh-checkout report at %TEMP%\splatvr-clean-checkout-f935c2a3\.verify\report.json. Wheel at .verify/dist/splatvr_studio-0.1.0-py3-none-any.whl. The build stages a clean source tree to avoid stale setuptools artifacts. The final wheel was installed with pip --no-index --no-deps in a separate venv and passed the independent QA runner again. Rerun log at %TEMP%\splatvr-final-wheel-bac028d2\qa-output.txt.
- Unmodified OOOSplat headless Windows pipeline completed on a known multi-view dataset encoded to MP4. COLMAP registered 48/48 frames; OOOBrush generated 272,588 splats; independent COLMAP conversion yielded 9,603 genuine sparse RGB points. Both PLYs passed structural and finite-coordinate checks. Reproduction, hashes and local evidence paths are in [the reconstruction report](docs/RECONSTRUCTION-EVIDENCE.md).

## Separate investigation — LingBot-Map

LING-01 is complete. The pinned headless model ran on Windows SDPA with the same 48 fixture frames. Two bounded-cache runs took 4.98–5.98 s of inference at up to 8,071 MiB sampled device-wide. Each produced 86,369 predicted RGB points. The pinned Brush trainer consumed the converted cameras and point seed and exported a structurally valid Gaussian PLY. The same fixture's COLMAP rerun was more consistent with the original COLMAP pose and geometry results. Keep OOOSplat primary. LING-02 records the optional follow-up and its separate 360°, quality, air-gap and checkpoint redistribution gates. [ADR](docs/adr/0003-evaluate-lingbot-map.md) · [Evidence](docs/LINGBOT-MAP-EVIDENCE.md)

## Phone proof of concept

The supplied original phone recording ran through the pinned native Windows chain, distinct PLY exports, and a local desktop browser preview. The full input registered 61 of 430 candidate views, all within two short passages. It produced 129,577 Gaussian splats and 3,388 genuine COLMAP sparse points. The narrower diagnostic segment registered 44 of 153 views and produced its own paired outputs. New development scripts collect validated artifacts and bundle local preview HTML. [Metrics, limits and reproduction](docs/PHONE-POC.md)

## Local reconstruction command

The development command runs the verified OOOSplat pipeline using an imported perspective or stitched ERP project and publishes validated scene and sparse PLYs with a versioned per-run report. Reports distinguish registration coverage from completed artifact generation. The import manifest stays immutable. The previous results survive interrupted, failed and retried runs. [Usage and output contract](docs/LOCAL-WORKFLOW.md)

## Automatic offline preview

A standalone offline preview now derives its opening camera from the trained COLMAP model, with no manual view JSON. The real phone output rendered in Chrome offline and retained orbit and reset. The optional --preview reconstruction flag publishes preview.html with the paired exports. Standalone preview passed review and artifact QA. Fresh end-to-end run 67b478b71d6f on Windows restored the pinned engines and published both PLYs and the HTML preview. Chrome rendered and exercised the preview offline. The run retained the limited-coverage warning at 61 of 430 registered views. [Usage and evidence](docs/LOCAL-WORKFLOW.md#automatic-preview-verification)

## Synthetic 360° proof of concept

The pinned native pipeline reconstructed a synthetic moving equirectangular clip. All 36 frames registered in one connected track graph. The validator matched 216 derived pinhole faces to their source timestamps and verified shared optical centers. The recovered trajectory fit the known path to 0.0194% normalized RMS error, and the separate outputs contained 400,601 Gaussian splats and 14,665 genuine sparse RGB points. Local verification passed all applicable gates. The supplied phone recording is still the only capture in the sample folder. [Reproduction and local artifacts](docs/ERP-POC.md)

The rotation-only control failed at SfM initialization and published no PLY. Independent artifact QA repeated the moving checks, matched every sparse XYZ/RGB record against the authoritative model and confirmed rejection of a deliberately shifted timestamp.

- ES-REVIEW: APPROVE — independent session /root/workflow_review verified full rotations, fixture intrinsics, timestamps and exact sparse XYZ/RGB records on the native artifacts.
- ES-QA: PASS — independent session /root/workflow_qa verified the native artifacts and the timestamp rejection case.

## Physical 360° proof and aligned paired exports

POC-02 and EXP-01 passed locally. The physical Temple2 capture registered 52/52 views in one connected track graph, with 312 synchronized cube-face poses and 0.745 px mean reprojection error. The diagnostic run produced 564,745 splats and 12,538 authoritative sparse RGB points. The updated collector reproduced the original full phone run's 129,577 splats and 3,388 sparse points. The export manifest describes the raw PLY coordinate frame and checks the training seed. [Evidence and reproduction](docs/ERP-POC.md)

ES-REVIEW APPROVE by /root/workflow_review and ES-QA PASS by /root/workflow_qa. The latter checked physical source PTS against actual video packets, verified the camera rotations and translation, and matched every sparse XYZ/RGB record to the tracked COLMAP model. Chrome offline rendered the 360° preview, orbit changed the rendered frame, and reset was exercised without external requests or page errors.

The normal import-to-preview command completed on the physical ERP clip in run 0022ea5c78dc. It published 562,393 Gaussian splats, 12,525 XYZ/RGB points and one offline preview with the original project unchanged. A modified copy of the real Brush seed was rejected without publishing exports. A wrongly selected ERP projection on the phone clip was rejected before native startup. All 38 local automated tests passed, with 92.90% branch-aware Python coverage and 14 applicable local gates passing.

## Native Windows desktop workspace

The repo launcher opens the offline, Forensic Collector-inspired desktop interface with source import and reopen, explicit perspective/ERP settings, native stage progress, a log shortcut and export and preview actions. The live phone segment run 20040ab7d28c completed through the UI and the HTML rendered offline. APP-01 is in development because full guide acceptance also covers image-folder input, drag and drop and dual-fisheye selection. [Desktop workflow and verification](docs/DESKTOP.md)

## Offline installer and scene transfer

The Windows x64 per-user preview installs the independently verified Python/Tk runtime, pinned FFmpeg/COLMAP/Brush backend and offline preview. From a fresh installed copy, the phone and physical ERP workflows ran on Windows 11 Pro build 26300 with an RTX 5070 Ti. Both previews rendered in an offline browser context. Uninstall preserved both test projects and their PLYs byte for byte. The scene ZIP round-tripped the real artifacts and rejects dangerous or malformed members before publication. [Installer](docs/INSTALLER.md) · [Package format](docs/SCENE-PACKAGE.md) · [MVP acceptance](docs/MVP-ACCEPTANCE.md)

The installed desktop app loads the bundled engine automatically. Project controls cannot change the engine path. Verified preview15 installed and opened from Start. The real Mijkenbroek project enabled reconstruction using the bundled engine even when the development environment variable pointed to the case. Source checkouts still accept `SPLATVR_UPSTREAM`. [Desktop workflow](docs/DESKTOP.md)

## Phone projection and portable preview controls

The installed desktop UI defaults newly opened videos to Perspective and gates the 360° picker with the native dimensional requirements. A copied Mijkenbroek preview rendered in an offline Chrome profile using only the HTML file and its embedded resources. Zoom buttons and keyboard zoom, rotation, Shift-drag pan and reset passed with no other resource requests or page errors. The original result was preserved. ES-REVIEW APPROVE by /root/workflow_review. [Desktop guide](docs/DESKTOP.md)

## Static multi-clip projects and selective export

FUSION-01 adds local perspective projects with 2–32 clips. The project snapshots each source with its SHA-256 and preserves selection order, including clips with matching basenames. OOOSplat prepares the combined collection and COLMAP registers the shared scene. The exporter reconciles clip counts with the native summary and verifies that registered clips share one connected track graph. The desktop shows named exclusions and distinct RGB point cloud and Gaussian splat checkboxes. The existing native CLI trains internally even for a cloud-only export. Moving subjects and multi-clip ERP are deferred. [Desktop workflow](docs/DESKTOP.md)

ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa for Tk multi-file import and each export choice on real COLMAP and Brush data. Preview18 was installed locally and all 2,273 payload entries matched the installed inventory. All 49 Windows tests and 14 applicable local gates passed.

Installed run `60c49e6b9b96` used two overlapping cuts of the Mijkenbroek recording and an unrelated clip. Both cuts registered all 79 prepared views and shared 12,575 tracks. The unrelated clip registered zero of 30 views and the UI named it as unaligned. The two selected PLYs passed validation and contained 24,581 sparse XYZ/RGB points and 350,582 Gaussian splats. Evidence is in `.verify/static-multiclip-final/ui-cfr-acceptance.log` and the local test harness is `.verify/static-ui-acceptance.py`. The first attempt used a stream-copied unrelated clip with 153 container-reported frames and 123 decoded frames. OOOSplat rejected it during frame preparation. The passing retry used a constant-frame-rate fixture copy, with the two Mijkenbroek cuts unchanged.

## Preview19 stability and recovery (P0)

Root cause of the 62.32 % ERP failure: a fixed 1800 s timeout in the wrapper killed a healthy run and the temporary work folder was deleted with it ([RCA](docs/RCA-2026-11-26-erp-timeout.md)). Preview19 supervises the native engine by activity inside a Job Object, keeps the PC awake during runs, stores work durably and can resume after a crash, pause or stop without redoing finished stages (ADR 0004). It adds English progress with ETAs, photo, photo-folder and mixed input, and point-cloud-only runs that skip training.

Verified on VRPC with copies under SplatVR-testdata: 114 tests and es_verify PASS; ERP High copy ran past 30 minutes and survived two forced crashes; pause, stop and resume; point-cloud-only in 198.8 s versus 397 s; a 39-photo folder; a mixed video and 29-photo project with 88/88 views registered. The Preview19 installer (SHA-256 `0636d5ca633ec5da…`) installs side by side and the Start menu opens Preview19. Full matrix, blockers and limitations: [VERIFICATION-PREVIEW19.md](docs/VERIFICATION-PREVIEW19.md).

## Preview20 (P1, part 1)
Start view, recent projects and Continue run (Taco t360u), visible build id, Sources window with add/remove, resource monitor, INST-02 uninstaller fix, UX-02 hints and CLI pause/stop. PERF-01 is benchmarked and committed as patch 0002 (112× on 40 real ERP frames, byte-identical) but not shipped until the ERP long run frees the engine binary. Evidence: [VERIFICATION-PREVIEW20](docs/VERIFICATION-PREVIEW20.md).

## Preview22 (P1, part 2)
Ships PERF-01 (CLI `F83884B9`, patches 0001–0003), STAB-02 (Brush mid-training resume), UX-03 (drag-and-drop) and LING-03 (optional LingBot-Map backend). Measured on VRPC:
- ERP High long run: 448/448 views, 3.33 M splats, about 4 h 20 min.
- STAB-02 on `kort`: a stop plus resume took 367.8 s, against 355.7 s uninterrupted.
- 30 s 360° clip (balanced): 7692 s end to end, of which Brush took 7573 s.
- Multi-clip 360°: both clips aligned.
- First LingBot GPU run: 59/59 cameras, no access violation.

The installed build passed the payload check, the launch, the drop harness, a timed 360° run, stop plus resume (start_iter=3000) and LingBot from the installed app code. CI is off, so QA is local. Evidence: [VERIFICATION-PREVIEW22](docs/VERIFICATION-PREVIEW22.md).

## Room scale, Vive package, and one-GPU queue

Local unit tests, not a headset pass. The camera-height field accepts 150–180 cm and starts at 165. A known camera and floor produce scale `1.65 / camera height`, and a one-vertex Gaussian PLY bakes to Y-up metres with `ln(scale)` added to `scale_*`; the original `scene.ply` is unchanged. The Vive ZIP round-trips that hash and rejects a sparse-only directory. `pack-scene` is unchanged. A fake queue keeps the first result when the second fails and does not start the next job after stop. A v1 install marker stays valid when the v2 root is missing or has another hash, and an OpenCV camera-to-world identity matches `opengl_c2w`. With Tk available, the desktop field starts at 165 and two selected fake methods show the first result before the second returns. This older preview originally used a FlashInfer gate; the Windows SDPA path and current v2 pins are recorded above. The Godot project is prepared locally; `SPLATVR_GODOT` was not present, so nothing was launched. POC-03 and VR-01 stay open. [Design](docs/design/multi-backend-queue-vive.md).

## SteamVR folder, method card, and the next open items

Still no headset pass. `pack-vive-folder` writes a directory with the baked scene, the Godot project, `Open-in-SteamVR.bat` and a SteamVR manifest. Copy that folder to the Vive PC, where SteamVR connects the headset and the two base stations. Stock Godot 4.3 is pinned by the official SHA-512 and can be fetched at install time. GDGS Raster is not pinned, so splat rendering in that build is still to do. The desktop defaults to Ultra and shows good/fair, resolution, AI enhancement off, and a time estimate for each selected method. A folder of videos and photos is planned as both. LING-02's seven gates, the stakeholder signature, and `headsetPass` stay open. [Design](docs/design/multi-backend-queue-vive.md).

## Sharp frames, Vive guide, and installer Godot

Sharp-frame selection keeps a spread of the sharper frames when a LingBot photo set or an over-long extract has to be trimmed. Unreadable frames still fall back to an even sample. The offline preview already moves with W A S D and raises or lowers the camera with Q and E. `docs/VIVE-HEADSET.txt` is the headset guide, and `scripts/package_headset.py` writes `dist/SplatVR-Vive-headset.zip`. The Windows installer copies a hash-checked Godot 4.3 exe into the viewer when `viewer-bin` holds the pinned zip. GDGS 3.3.0 is in `viewer/godot/addons/gdgs` and the project selects the Raster backend. `scripts/install_prerequisites.py --fetch-public` also checks the pinned Windows FFmpeg zip and the NumPy, Pillow, and tkinterdnd2 wheels. The full Setup.exe is still built on Windows from the pinned OOOSplat, COLMAP, and Brush engines. On this Mac, with FFmpeg 6.1.1 on PATH, the unit, integration, contract, and end-to-end tests were 199 passed and 14 skipped. The coverage gate on unit and integration reported 78.84%, short of 85%, because the Windows-only paths do not run here. COLMAP database reads now close the connection; Python 3.12 and later leave it open after a `with` block.

## Resume here

1. Raise coverage on representative perspective recordings and measure other 360° cameras before adopting a default sampling policy. Use the [local reconstruction command](docs/LOCAL-WORKFLOW.md) for both supported projections.
2. Stage recovery shipped in Preview19; INST-02/UX-02 in Preview20. PERF-01, STAB-02, multi-clip 360°, LingBot-Map and drag-and-drop shipped in Preview22. Next: Brush training time on 360° (it dominates ERP runs), LingBot checkpoints for resume, a real OLE drag test, then the open lock-screen, reboot, disk-full and OOM tests. Native dual-fisheye input remains future work. Existing stitched ERP results can exercise the viewer packaging path.
3. Pin a compatible Godot/GDGS pair and exercise an attached HTC Vive. SteamVR OpenXR runtime is installed. No attached Vive was detected. Use a real viewer-only station for air-gap and portability tests. See [risks](docs/RISKS.md). `pack-vive` and `viewer/godot` now prepare that file from a Gaussian result; the unit tests above do not close POC-03 or VR-01.
4. Validate the installer on a separate clean offline Windows machine. Complete redistribution review, full network-isolation checks, stage recovery and image-folder intake. Deferred AI and Unity work remain outside this phase.

## Spirulae preferred on compatible Windows jobs (2026-12-18)

- The Windows Desktop and CLI select Spirulae automatically for perspective splats with a local trainer installed. Auto selects OOOSplat before launch for ERP, masking, cloud-only and resume. Explicit engine selection still works; a failed Spirula run does not silently switch engines.
- The installed VRPC executable matches the previously validated fork SHA-256. The upstream project supports broader input and meshing, but this adapter does not yet expose those capabilities. See [ADR 0016](docs/adr/0016-reconstruction-backend-registry.md).

## Backend registry and Spirula (2026-12-05)

- The Desktop selector and reconstruction CLI use one registry. The existing
  OOOSplat/Brush and LingBot/Brush paths are adapters; the experimental hybrid
  remains unavailable. Spirula reuses source staging and authoritative COLMAP,
  runs headless, validates aligned PLYs and publishes atomically.
- VRPC end-to-end CLI run `886e571e3269`: 59/59 registered perspective views,
  80,603 Gaussian splats and 14,227 RGB points with the official Vulkan release
  `v2026.11.27` (RTX 5070 Ti, Quick, 3 FPS, both outputs). The offline WebGPU
  preview passed navigation, minimap and reset with zero external requests or
  page errors. The test binary hash is
  `48e3446c1b239bb7e7b7337e43e0a88a7332470d83a072af1dc1b95c2695638c`.
- See [ADR 0016](docs/adr/0016-reconstruction-backend-registry.md) for setup,
  input limitations and the distinction between the release and requested fork.

- Exact requested fork `8e3ab77d154f9a96cea1547f10988aca9f60c165`, locally
  built with MSVC/Vulkan and tested in perspective run `f97c22e23100`:
  59/59 views, 40,666 Gaussian splats, 12,617 RGB points, matching
  authoritative COLMAP model, and a passing offline Chrome WebGPU preview
  including navigation/minimap/reset. Executable SHA-256:
  `6eea363c79c0c5881cfaaef36d5e8823329e2548732a687acf7d502d8fd44a8c`.
  This build is configured locally; the verified release remains a separate fallback.

## Baseline quality maintenance (v2 follow-up)

Restored dependency provisioning and exact vendor checks, including Pillow 13.0.0 and filelock 4.3.3. Fixed strict typing, justified trusted subprocess arguments individually, and applied the repository's existing formatter. The repository-wide coverage threshold remains unchanged; see the linked v2 verification evidence before merge.

The follow-up kept the 85% repository-wide branch-coverage threshold and added tests for model cache transactions, prepared input, offline export and masking, project provenance, and compression. See the [exact-head review and checks](https://github.com/Daan298261/splatvr-studio/pull/10).

- Optional LingBot-Map v2 device cache evaluated on identical input and unchanged inference/Brush quality settings: see [paired runtime evidence](docs/LINGBOT-V2-EVIDENCE.md#optional-device-resident-kv-on-windows). CPU storage and OOOSplat defaults preserved.

- Vive/SteamVR portable camera provenance: see [portable pose exports](docs/PORTABLE-VIVE-POSES.md) for publication, fail-closed validation and run-scoped historical recovery. Original Gaussian PLYs are not modified.

## Desktop help and 8K mask preview

The desktop now offers a local Help window (F1), hover/focus hints and activity
feedback that does not fabricate a percentage. Copying is still the default;
reference mode stores checksummed same-volume links and validates originals on use.
AppleDouble resource forks are ignored as media. Tested the mask sample from real
7680×3840 ERP input: one 1280×640 overlay, originals unchanged. Missing neural
runtime/weights give a clear message without downloads. This is sample-preview
proof, not an 8K end-to-end reconstruction or a native macOS headset acceptance.

## Intel build identity and workspace layout

The header reads the build number from the macOS bundle metadata and continues
to recognise the Windows preview folder identifier. Run and Continue are fixed
above the right activity pane, independent of scrolling. The global activity
strip remains visible during import, source checks and reconstruction.
Native Tk layout checks cover 958×530 and 1180×830; a local MP4 import exercises
the activity strip with bundled FFprobe. These UI checks are not a full release
acceptance for 8K reconstruction, Apple Silicon or a physical headset.
