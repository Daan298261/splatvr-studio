# Offline preview: maximum-quality sampling

The SplatVR offline viewer already renders real Gaussian splats with view-dependent spherical harmonics, and its normal mode tracks native browser device pixels subject to GPU limits. The pinned CPU sort prevents incorrect overlap/blending in the GPU-sort path; splat rasterization stays GPU-accelerated. A higher-quality renderer cannot recover geometry, materials or texture missing from the trained model.

**Maximum quality** is an opt-in button in the browser preview header. It supersamples the same Gaussian model at up to 2× native resolution on each axis (up to 4× the pixels). The extra sampling is bounded by an 8.29 MP pixel budget and the GPU's texture/renderbuffer limits. The budget never reduces existing native resolution. The status shows actual render dimensions, whether the extra sampling was capped or unavailable, and the embedded asset filename. Reset View preserves the setting within the same page; reopening uses normal resolution. High-quality sampling can reduce aliasing on fine features, but isn't sharpening or detail restoration and can be slower while moving around. Browser quality mode does not change model data, SH calculation, render ordering, or fallback behavior.

## Optional: use original Gaussian attributes

The standard preview package chooses a compact SOG or compressed PLY where available; the canonical export `scene.ply` remains untouched. Ultra reconstruction now asks for an original PLY preview when the scene is at most 128 MiB. Larger scenes use the existing automatic compression policy and identify the embedded asset in the preview. Brownfield exports keep their original PLY and can still be repackaged explicitly. Sampling and compression are separate. To inspect the uncompressed input, generate a separate, byte-preserving PLY preview (often much larger). There is no automatic conversion from a compressed payload back to original attributes and no requirement to overwrite an existing preview.

```powershell
node scripts/build-offline-viewer.mjs $upstream .verify/preview-quality
& $python scripts/build-poc-preview.py $upstream $scene $colmapText $rawPreview --colmap-text --preview-format ply --runtime .verify/preview-quality/runtime.js
```

The embedded file is raw; PlayCanvas's own GPU work buffer still uses its pinned internal representation. This is not a claim of lossless GPU arithmetic or exact parity with Brush's training renderer.

## Controlled offline browser check

Both versions were built against the same pinned upstream `97060fb1e8028d96fdebbee26c9da1b62ad78249`. Used original raw PLY bytes, identical camera, 1,100×780 CSS viewport, and offline Chromium (WebGPU, NVIDIA Blackwell non-fallback adapter; VRPC RTX 5070 Ti, driver 610.88). The reference uses the old renderer with a native 2× DPR, not an upscaled screenshot. The 1,084×590 interior crop excludes the UI. Candidate normal and returned-to-normal frames match old 1× pixel for pixel. Candidate Maximum frame matches the old native 2× reference pixel for pixel on both scenes.

| OOOSplat scene | Source SHA-256 | Old 1× vs native 2× reference, MAE / p95 (0–255 per channel) | Candidate Maximum vs reference |
| --- | --- | --- | --- |
| Phone POC, 129,577 splats | `0cd5ec0304543d3ad87428f5c4e7cd92d0465caa390c448885ca79ffdb171d22` | 2.478 / 12 | 0 / 0 |
| Dec 5 perspective benchmark, 404,244 splats | `2ce0381b70737e9161eb7f5b3d772477becb3625159b46f313d05005fe1b2bcc` | 1.664 / 6 | 0 / 0 |

Buffer increased from 1,100×780 to 2,200×1,560 without changing CSS size or view; resize changed it to 2,000×1,480. Zero external page requests and browser exceptions. The 404k benchmark loaded in 1.32 s baseline vs 1.37 s candidate at normal resolution in single runs; first opt-in crop took 0.24 s including ten deliberate animation frames and screenshot encoding. These are smoke timings, not throughput, cross-device latency or a claim that every scene gains sharpness. Evidence crops are local in `.verify/detail-comparison` and `.verify/detail-bench`.

To reproduce, build the original and new runtime into separate paths, package the same PLY twice with the same view/config, and run:

```powershell
node scripts/check-preview-quality.mjs $upstream $oldPreview $newPreview $chrome .verify/compare-preview
```
