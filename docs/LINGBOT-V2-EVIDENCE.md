# LingBot-Map v2 optional Windows research runtime

The existing shared registry selects the same v2 backend for desktop and CLI. This change wires its installer and v2 result handoff to real inference. The installer uses a dedicated Python environment and verifies the upstream source archive and Safetensors separately. Upstream code and weights stay outside the app; the installed upstream notices are preserved. No pickle checkpoint is loaded.

- Official source: [Robbyant/lingbot-map-v2](https://github.com/Robbyant/lingbot-map-v2/tree/6d38be3d17a5ed926d6e1f9edc2eb23e9e7d94cf). The [model revision](https://huggingface.co/robbyant/lingbot-map-v2-base-streaming/tree/b089a8a9a0899aadfcff2a632effd4abe78913aa) is pinned separately.
- Source/weights are CC BY-NC 4.0; the DINOv3 adaptation additionally carries FAIR Noncommercial Research License restrictions. This is an opt-in internal research path, not a commercial backend. The currently released weights are for causal inference, not the unreleased GCR variant.
- Native Windows runtime: NVIDIA CUDA GPU with BF16 and a fused PyTorch SDPA kernel; no FlashInfer rebuild, WSL, cloud inference, or credentials. The process refuses Python-level network connections. K/V state is held on the host between calls, trading speed and system RAM for lower GPU pressure. Use the existing verified local Brush and viewer setup for 'both' with preview.
- Perspective only, fixed 512 x 288 model input, center-cropped (which discards much of the top and bottom of portrait images), 8-1024 frames enforced. That maximum is a supported input limit, not a tested memory guarantee. Learned poses are marked for visual review. Not a 360-degree, accuracy, long-sequence, or physical headset validation.

## VRPC evaluation

Same archived 59 portrait perspective frames used for the previous Quick-preset benchmark, with both exports and offline preview requested through the shared registry. No user-installed app settings were changed.

| Run | Model load (includes checkpoint read/hash) | Pose/depth | Dataset writes | Brush | Total with preview | CUDA allocated peak | Gaussian vertices |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | 14.30 s | 39.23 s | 1.80 s | 62.82 s | 131.94 s | 3.25 GiB | 556,763 |
| 2 | 12.56 s | 30.27 s | 1.39 s | 53.45 s | 109.34 s | 3.25 GiB | 552,877 |

Both results published atomically with 59/59 predicted cameras, 50,000 validated RGB points, valid Gaussian PLY, and an offline HTML package. Brush completed all 8,000 Quick steps in each run. Both started a new model subprocess; this is not a controlled cold Windows filesystem cache test. Torch allocator peak is not total device usage. Compared with prior Quick trials on the same input, v2 averages 120.64 s, versus 119.13 s for OOOSplat/Brush, 85.34 s for v1/Brush and 74.05 s for Spirulae. This is a practical preset comparison, not equal training budgets; remaining background and cache differences are not controlled. It establishes no general ranking for speed, pose accuracy or output appearance.

The original 1080 x 2336 portrait is cropped to 1080 x 608 before the saved camera/image handoff. A ridge or other feature outside that central strip may be absent, regardless of model quality. Inspect the result and retain OOOSplat as the default. Do not extrapolate based on '59/59' alone.

## Verification notes

- Setup also needs full local CPython with ensurepip and about 16 GB free; the embedded app Python is not sufficient. The install marker is written only after a real fused CUDA BF16 call.
- Same Windows offline model weights yielded seven independent small CPU attention/cache parity checks covering eviction and rollback. Full provisioned Python suite: 218 passed, 2 optional installer-wheel tests skipped. Targeted v2 lint/type checks pass.
- Upgraded development and runtime dependency pins to audited filelock 4.3.3 and Pillow 13.0.0. A fresh v2 setup and 9-frame native inference smoke then yielded 9 cameras and 12,840 RGB points with these updated pins. The 59-frame timing runs happened before this dependency refresh.
- The Chrome offline renderer loaded and drew the run 2 HTML on a canvas with all network unavailable. This is a preview smoke test, not a physical headset test.
- The initial v2 branch missed 85% repository-wide coverage (78.78%). Added verified tests for Map v2 attention and the install/output contract, offline masking, frame budgeting, project source provenance, local packaging, and compression. The threshold and coverage scope are unchanged. The exact-head verification record is in [PR #10](https://github.com/Daan298261/splatvr-studio/pull/10).

## Optional device-resident K/V on Windows

The default remains CPU-offloaded K/V. For an eligible short, local perspective sequence, set `SPLATVR_LINGBOT_V2_DEVICE_KV=1` in the session that launches Studio or the reconstruction command. The direct headless runner also accepts `--device-kv`. The process checks for Windows, at most 64 frames and at least 10 GiB of free CUDA VRAM after loading the model. If the check fails (including an unavailable VRAM reading), it logs the fallback and uses the existing CPU path. Do not opt in while another GPU job is active. The registry, weights, camera field of view, SDPA/cache admission, frames, training and output presets are unchanged.

Gemini 4 Neon Medium, invoked via Google's authenticated Antigravity CLI with only the runner source and aggregate timings, proposed the placement selector, environment option, safe startup fallback and result metadata. Reviewed and executed on VRPC; no captures or project data were sent to the model.

| Case | CPU K/V new matched trials | Device K/V new matched trials |
|---|---:|---:|
| Pose/depth inference on RTX 5070 Ti, 59 frames | 25.52 s, 23.75 s | 11.36 s, 11.19 s |
| Torch allocated peak | 3.25 GiB | 6.25 GiB |

Mean inference time was 24.64 s versus 11.28 s (54% less), at about 3 GiB higher allocator peak. This is inference-only acceleration, not a 54% reduction in total processing time. It does not improve the existing portrait crop or change the default reference engine. Across CPU and device tests, all 59 staged images, the transform/intrinsics JSON and the RGB seed PLY hashes matched byte for byte; Brush training itself is not guaranteed deterministic.

The complete device test took 89.31 s from the shared registry through PLY validation and HTML packaging (including 56.27 s at Brush's unchanged 8,000 steps). It produced 558,533 Gaussian splats and 50,000 validated RGB points; Chrome rendered the final packaged file offline. Previous fully completed CPU reference runs used the identical captured geometry and stage inputs; current matched CPU repeats isolate pose/depth, so do not generalize the total speedup from one device run.
