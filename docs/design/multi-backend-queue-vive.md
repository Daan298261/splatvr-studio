# Design: side-by-side learned backends, live results, Vive package

- Status: draft
- Task/issue: LING-04, feeds POC-03 / VR-01 / EXP-02. Does not close them.
- Author / reviewer: draft for review, 2026-12-03
- Baseline: `feat/wave6-detail-sharpness` at `cd03a3b` (2026-12-03 07:16 CET). LingBot-Map v2 inspected at `6d38be3`.

Internal educational use only. LingBot-Map v2 stays an optional local install beside v1. A reconstruction can run every available method on one GPU, in order, and publish each finished scene while the others are still running. Each Gaussian `scene.ply` gets a headset package for the two-base-station HTC Vive. Highest detail uses the Ultra training preset. The pose networks keep their native input size.

## Requirements and acceptance criteria

1. A project run can include any subset of: OOOSplat (COLMAP + Brush), LingBot-Map v1 + Brush, LingBot-Map v2 + Brush. Selecting only OOOSplat or only v1 matches today's single-backend run, including output paths, hashes and the desktop progress text.
2. v1 and v2 install into separate roots (`lingbot-map` and `lingbot-map-v2`). A v2 install does not change the v1 `installed.json` marker. A missing or failed v2 leaves v1 and OOOSplat selectable.
3. The v2 install prompt states that the code and weights are CC BY-NC 4.0 and that the DINOv3 encoder files are under the FAIR Noncommercial Research License, for this internal educational use. The download is explicit, hash-checked, and then runs with network refused.
4. On one GPU the methods run one at a time. OOOSplat starts first. LingBot frame extraction (FFmpeg, no CUDA) may overlap that run. v1 inference and its Brush start only after OOOSplat has released the GPU, then v2 inference and its Brush. Each method's wall time, measured alone on the same preset and frames, stays within 10% of a single-backend run. Two learned models are never resident together.
5. Each method publishes its own result as soon as that result validates. The desktop lists it then, with Preview enabled for a valid Gaussian PLY, while later methods are still running. A later failure leaves earlier results in place.
6. Stop cancels the active owned process tree and does not start the next method. Pause keeps the existing OOOSplat pause. LingBot inference still cannot pause mid-forward; the queue treats that as stop of the active LingBot step and keeps finished results.
7. Equirectangular projects run OOOSplat only. The learned methods stay disabled with the existing perspective-only reason. Their failure does not fail the OOOSplat result.
8. Point-cloud-only output publishes when the cloud validates and is marked not headset-ready. A Gaussian `scene.ply` is required before a Vive package can be written.
9. For every validated Gaussian result the app can write a Vive package: `scene.ply` plus `vive-scene.json`, ZIP-stored, atomic, hash-checked. The existing COLMAP scene ZIP stays unchanged and stays unavailable for learned results.
10. The Vive manifest records backend id, vertex count, SHA-256, coordinate frame, arbitrary scale, and the desktop preview's 180° Z rotation. It names SteamVR OpenXR and two Lighthouse base stations. It does not claim a physical headset pass.
11. "Ultra detail" remains the highest reconstruction preset: Brush training images up to 2560 px on the long side, up to 4,000,000 splats subject to the existing VRAM cap, and the Wave 6 ERP faces at 1280–1536 px. LingBot v1 still infers at 518. LingBot v2 still infers at the pinned 512×288. No super-resolution model runs in this work.
12. A second GPU, when present and selected by an explicit device id, may run one learned inference beside a job on the other GPU. The default remains one shared queue.

## Affected components and contracts

- `scripts/desktop.py` — method checkboxes beside the current preset. The single-backend combobox behavior remains for a one-method selection. A result list binds to the run group.
- `src/splatvr_studio/lingbot.py` — v1 install, marker and Brush handoff stay. Shared pose conversion (`opengl_c2w`, full-res crop, `transforms_document`) stays the Brush contract.
- New `src/splatvr_studio/backends.py` — backend id, availability, and the small port every method implements: `prepare`, `infer`, `train`, `publish`.
- New `src/splatvr_studio/run_queue.py` — ordered jobs, one CUDA owner, atomic publish, stop.
- `scripts/lingbot_infer.py` — remains the v1 process. Unchanged flags and cache (2 scale frames, window 12, keyframe every 4).
- New `scripts/lingbot_v2_install.py` and `scripts/lingbot_v2_infer.py` — separate venv, source pin, checkpoint pin.
- `src/splatvr_studio/scene_package.py` — untouched COLMAP package (`scene.ply` + `points_sparse.ply`).
- New `src/splatvr_studio/vive_package.py` — Gaussian-only headset ZIP.
- `src/splatvr_studio/preview_camera.py` and `preview_minimap.py` — keep reading `transforms.json` and `scene.ply`. They do not import v1 or v2.
- Installer — does not bundle either checkpoint. v2 scripts ship as inert source, same as v1.
- Env: `SPLATVR_LINGBOT_HOME` (v1, existing), `SPLATVR_LINGBOT_V2_HOME` (v2), `SPLATVR_CUDA_DEVICES` (optional pair of device ids; default is one device).

Brush dataset contract, identical for v1 and v2:

- `images/` — frames Brush trains on, at the preset resolution path already used for v1 full-res crops
- `transforms.json` — Nerfstudio OpenGL camera-to-world and K for those images
- `points.ply` — predicted XYZ/RGB seed, confidence ≥ 1.5, stride 10
- `lingbot.json` — cameras, point count, native model size, inference seconds, peak GiB, cache settings, `backend`

Published result contract, one directory per method:

- `runs/<group>/<backend>-<id>/result/scene.ply` when splats were requested
- `points_predicted.ply` or `points_sparse.ply` as today
- `exports.json` with `backend` of `ooosplat`, `lingbot-map`, or `lingbot-map-v2`
- `vive-scene.json` only after a successful Vive export

v2 pins, checked before the marker is written:

- Source commit `6d38be3d17a5ed926d6e1f9edc2eb23e9e7d94cf` of `Robbyant/lingbot-map-v2`
- Config SHA-256 `e42d91271d05bf28e87f224713f2848af6d6b23ce70f94e06117c216b6e8f491` (`configs/base-streaming.json`: `dinov3_vitl16_causal24`, 512×288, 8 scale frames, window 64)
- The installed `model.safetensors` is pinned to SHA-256 `9dcd47971f8915e731f19ff50cc42bbdbca97ffd50e3fa138d1e98f707732aeb`. The config contains the separate digest for `model_weights.pt`, which is not installed.

## Design

### Backend port

Each method is an object with the same four steps. The desktop and the queue call the port. They do not import `GCTStream` or `GCRStream`.

v1 is the current `lingbot.run` path moved behind the port, still spawning `lingbot_infer.py` in the v1 venv. Behavior, pins and the 16 GB cache stay.

v2 is a second object. Its install root, venv and marker are independent. Inference loads `lingbot_map2.GCRStream` from the local checkpoint with `compile=False` and sockets refused. Sockets are refused before the model is built, as in v1. The stream is fed one frame at a time. The first seven calls return nothing; the eighth returns the prefix; later calls return one frame. The adapter buffers those calls and emits one pose, K, depth and confidence per input frame. v2's `poses_c2w` are OpenCV camera-to-world (x right, y down, z forward). The adapter inverts them to world-to-camera and passes that through the existing `opengl_c2w`. Intrinsics are scaled from 512×288 to the Brush training image with the same full-res crop rules, using multiples of 16 instead of the v1 patch-14 grid. Brush then trains with the selected preset, including Ultra.

v2 uses fused PyTorch SDPA with a CPU-offloaded K/V cache on native Windows. Both versions operate without FlashInfer.

### One GPU, live results

A run group is one directory. Jobs are a list. A lock record names the single active CUDA child. OOOSplat is job 0 when selected, because it is the reference pipeline and it already holds the GPU for COLMAP and Brush. While it runs, FFmpeg extracts the shared LingBot frame folder on CPU. That overlap is the part that keeps LingBot from adding its own extract time onto the OOOSplat clock.

When OOOSplat publishes, the queue starts v1 inference, then v1 Brush, and publishes that result before v2 inference starts. v2 Brush publishes last. The desktop watches the group directory and adds a row when `exports.json` appears. Preview and the Vive export action enable per row.

Selecting one method builds a one-job queue. That is the regression case for criteria 1.

An optional second device id lets one inference occupy the other GPU. Brush and inference still do not share a device. Without that setting, the queue is strictly serial.

### Vive package

`vive_package.py` writes a new ZIP. Members are only `vive-scene.json` and `scene.ply`. Publication is atomic and rejects path traversal, the same rules as `scene_package.py`. Learned results use this ZIP because they have no COLMAP sparse cloud and no verified metric scale. The COLMAP scene ZIP is still the interchange for OOOSplat when both PLYs exist.

`vive-scene.json` schema version 1:

- `backend`, `vertices`, `sha256`
- `coordinateFrame.world`: `colmap-reconstruction`, `lingbot-map-prediction`, or `lingbot-map-v2-prediction`
- `coordinateFrame.scale`: `arbitrary`
- `coordinateFrame.viewerRotationZ`: `180` (the rotation the desktop preview already applies to `scene.ply`)
- `headset.runtime`: `steamvr-openxr`
- `headset.tracking`: `lighthouse-two-base-stations`
- `headset.panel`: operator note, original Vive `1080x1200` per eye at 90 Hz
- `display.supersampling`: `1.5`, applied in SteamVR on the headset PC when frame time stays at or under 11.1 ms

The package does not embed Godot or GDGS. Copying it to the headset PC and opening `scene.ply` in the pinned GDGS viewer remains POC-03. This design only makes every Gaussian result a file that viewer can open, with the scale and axis notes beside it.

### Resolution

The preset chosen in the desktop applies to every Brush in the queue. Ultra is the highest setting this program can produce: training images up to 2560 px, splat cap 4,000,000 reduced by the existing VRAM check, Wave 6 ERP faces at 1280–1536 px and 100° FOV. The Vive panel then samples that scene. SteamVR supersampling of 1.5 is the headset sharpness control. Raising the pose-network input above 518 or 512×288 is not available in the published models, so frames are not upscaled before inference. Super-resolution of Brush training images stays AI-01 and is out of this implementation. The Brush dataset records `trainingImageSize` so a later upscaler can scale K by the same factor.

## Failure modes and edge cases

- v2 download interrupted: marker is written last, so status stays not installed. v1 is unchanged. Retry resumes the checkpoint file.
- Checkpoint hash mismatch: install fails, no marker, queue skips v2.
- Missing CUDA/BF16: v2 installation is not marked ready. Other selected methods still run.
- CUDA missing: learned methods unavailable. OOOSplat follows its existing GPU check.
- OOM during v2 inference: that job fails, its partial directory is not published, earlier results remain, the queue stops.
- No confident depth points: same as v1 today, that method fails without a PLY.
- Fewer than 8 frames for v2: the job fails with an explicit reason before Brush. v1's existing frame limits still apply to v1.
- ERP or multi-clip project: learned checkboxes disabled. OOOSplat runs. v2 is perspective and one source, same as v1.
- Stop during Brush: owned tree cancelled, unpublished staging deleted, published siblings kept.
- Restart mid-queue: a published result is kept. The unfinished job restarts from its own start. LingBot inference does not resume mid-cache.
- Duplicate Vive export: writes a new package path and leaves the previous ZIP in place.
- Disk full: no partial ZIP is renamed into place.
- Two queues in one project: the second refuses to start while the lock record is live.
- Point cloud selected without splats: row appears, Vive action stays disabled.
- Ultra splat cap reduced by VRAM: the result records the cap that was used. The manifest does not claim 4,000,000 splats unless that many were written.

## Security, privacy, data integrity

Runtime stays offline after the explicit install. v2 inference sets `HF_HUB_OFFLINE=1`, refuses socket connect and DNS, and loads weights with `weights_only=True`. Neither checkpoint is copied into the installer or the Vive ZIP. The Vive ZIP contains the scene PLY and the manifest only. Hashes cover `scene.ply` and the manifest. Educational use does not relax the hash pin or the offline switch. The install prompt is the record that the operator accepted the non-commercial terms for this internal use. Logs stay local and do not include frame pixels.

## Test plan

Unit:

- v1 marker still valid when the v2 root is absent, incomplete, or a different hash.
- Queue of three fake jobs publishes after each job, keeps the first result when the second raises, and does not start the third after stop.
- CPU frame-extract task is allowed while the OOOSplat fake job holds the CUDA lock. A second CUDA job is refused until release.
- v2 pose fixture: a known OpenCV camera-to-world inverts and matches `opengl_c2w`.
- 512×288 K scales onto a known full-res crop.
- Vive export rejects a sparse-only directory and a truncated Gaussian PLY. A valid Gaussian PLY round-trips vertex count and SHA-256.
- COLMAP `pack-scene` tests still require both PLYs.

Desktop, fake engines, no GPU:

- One checked method follows the current single-run progress path.
- Two checked methods show the first result row and enable Preview before the second fake engine returns.
- ERP project leaves the learned methods unchecked and disabled.
- Stop after the first result leaves that row and clears the busy state.

GPU, when a card and the installed weights are present, recorded separately from the unit gate:

- v1-only run matches a current LingBot result on the same frames (camera count and a finite Brush PLY).
- v2-only run writes the Brush dataset and a Gaussian PLY, or records the runtime error and leaves other results in place.
- Combined run: OOOSplat result appears first; its duration stays within 10% of an OOOSplat-only run on the same preset.

Physical Vive (POC-03, not this design's exit gate): open one OOOSplat package and one learned package in GDGS on the blue Vive with both base stations active. Record stereo, tracking, both controllers, recenter, scale, and frame time at 90 Hz with supersampling 1.5.

## Rollout and rollback

Ship behind the method checkboxes. Default selection remains OOOSplat alone, so an unchanged operator gets today's run. v2 starts unavailable until its marker exists with a CUDA/BF16 runtime. Rollback is deleting the v2 root and hiding the v2 checkbox. v1 markers, OOOSplat projects and existing scene ZIPs stay valid. Vive ZIPs are additive files. No manifest version already in the wild changes.

## Implementation order

1. Extract the port and put v1 behind it, with tests that the single-backend desktop path is unchanged.
2. Add the queue, the result list, and the fake-engine desktop tests.
3. Add the Vive ZIP for any validated Gaussian result, including today's OOOSplat and v1 outputs.
4. Add the v2 install and infer adapter, CUDA/BF16 check, and the license prompt.
5. Measure criterion 4 on VRPC. Hand the Vive packages to POC-03 when a headset is attached.

## Out of scope

- Replacing v1, or loading `lingbot-map.pt` into v2.
- Hybrid COLMAP alignment of learned poses.
- gsplat, RealESRGAN, NAFNet, and any other super-resolution (AI-01).
- Bundling Godot, GDGS, or either checkpoint.
- Claiming a Vive acceptance pass without the physical headset.
- Running v1 and v2 inference on the same GPU at once.
