# ADR 0011 — Wave 3 All-Stage Conversion Speed, Compressed Previews, and LingBot Full-Res Decoupling

**Status** Accepted on `perf/wave3-conversion-speed` (2026-12-03). Rust library tests (1,159 passed), Clippy (0 crate warnings), Python suite (170 passed, 1 skipped; Ruff & Mypy strict clean), headless Chromium offline-viewer verification (`.sog` & `.compressed.ply`), and `%TEMP%` before/after A/B benchmarks pass.

## Context
After Wave 1 (ADR 0009) and Wave 2 (ADR 0010), four systemic bottlenecks remained across the SplatVR Studio + OOOSplat pipeline:

1. **Uncompressed offline HTML previews & slow JS base64 decode (`scripts/build-poc-preview.py`, `scripts/build-offline-viewer.mjs`):**
   - Embedding raw uncompressed `.ply` + base64 inflated `preview.html` to `222 MB` (`stab-full`) and `1,002 MB` (`erp-long`), decoded via a byte-by-byte JS `atob` + `charCodeAt` loop.
2. **Incremental COLMAP SfM scaling & unused `global_mapper` / conservative Caspar thresholds (`engines/colmap.rs`, `engines/colmap_ba.rs`, `config/pipeline-optimization.json`):**
   - Bundled COLMAP 4.2.1 ships `global_mapper` and `view_graph_calibrator`, yet OOOSplat always ran sequential incremental `mapper` (`215 s` on `stab-full`, `296 s` on `erp-long`).
   - Caspar GPU BA thresholds (`2,000,000` keypoints and `2,000,000` verified matches) never triggered on typical 100–600 frame captures, while incremental fallback lacked relaxed global BA ratios on large scenes.
3. **ERP decode/probe/staging overhead (`video/panorama.rs`, `engines/ffmpeg.rs`, `pipeline/input_dataset.rs`, `pipeline/inputs_runner.rs`):**
   - `actual_frame_plan` ran `ffprobe -show_frames` (full video decode: `11.86 s` on 30s 4K `e2e-30s.mp4`, ~35s on `erp-long`) just to collect frame PTS timestamps.
   - `FaceLut` still evaluated float bilinear weights and source wrap branches per pixel, opened each source image twice (hash then decode), and allocated a fresh RGB face buffer per face.
   - Immutable batch frames, ERP source aliases, and derived cube faces were copied instead of hardlinked, and `registered_pixel_identity_observed` hashed frames serially.
4. **LingBot-Map `518×518` PNG training bottleneck & hardcoded SH3 (`scripts/lingbot_infer.py`, `src/splatvr_studio/lingbot.py`):**
   - `lingbot_infer.py` wrote `518×518` PNGs to `dataset/images/` even when the source clip was full HD/4K, throwing away 4×–16× native image detail, and `lingbot.py:brush_command` omitted `--sh-degree` (defaulting to SH3 for all presets).

## Decision

### 1. Compressed Offline Previews (`.sog` / `.compressed.ply`) + Fast Decode (`src/splatvr_studio/splat_compress.py`, `scripts/build-poc-preview.py`, `scripts/build-offline-viewer.mjs`, `scripts/collect-poc-exports.py`, `src/splatvr_studio/scene_package.py`)
- Add `splatvr_studio.splat_compress` wrapping bundled `@playcanvas/splat-transform`:
  - Auto mode converts a temporary copy of `scene.ply` to **`.sog`** via default D3D12 GPU (`-w -q --no-tty -g 0 --max-workers 8`, never `--gpu-backend vulkan` which fails on Dawn here) when free VRAM `>= 2560 MiB`, automatically falling back to CPU **`.compressed.ply`** and finally raw `.ply` if `splat-transform` is unavailable or fails. Original `scene.ply` is never mutated.
  - Add `export_compact_scene(...)` in `scene_package.py` for optional atomic `.sog` / `.compressed.ply` / `.spz` share exports while leaving the existing ZIP `scene_package` contract untouched.
- Update `scripts/build-offline-viewer.mjs` and rebuild `.cache/html-viewer/runtime.js` (SHA-256 `3954a7e81cc618497c0fe5edb648186a6602173aaab868eaa3eb6ae3e64be411`):
  - Pass `config.assetFilename` (`model.sog` / `model.compressed.ply` / `model.ply`) into PlayCanvas 2.21.4 `Asset("Gaussian model", "gsplat", ...)` so PlayCanvas natively selects `GSplatSogResource` or `GSplatCompressedResource` with WASD+Q/E and top-left minimap intact.
  - Replace the byte-by-byte `atob`+`charCodeAt` loop with `Uint8Array.fromBase64` (with `fetch("data:application/octet-stream;base64,...")` and `atob` fallbacks) and extend preview CSP `connect-src` to `blob: data:`.

### 2. OOOSplat Patch `0006-wave3-conversion-speed.patch` (applied cleanly `0001 → 0006` onto `d6ae37b`)
- **COLMAP `global_mapper` with VRAM gate & seamless incremental fallback (`engines/colmap.rs`, `pipeline/runner.rs`, `pipeline/inputs_runner.rs`):**
  - On fresh (non-reshoot, non-GPS) runs with `>= 40` candidate images and `automatic_optimization == true`, probe `colmap global_mapper -h` (cached per canonical executable) and run `global_mapper`.
  - For uncalibrated perspective databases (`< 50%` prior focal length), run `colmap view_graph_calibrator --cross_validate_prior_focal_lengths 1 --reestimate_relative_pose 1` first (non-fatal).
  - Gate `--GlobalMapper.gp_use_gpu 1` / `--GlobalMapper.ba_ceres_use_gpu 1` on `free_vram_mb >= 8192 MiB` AND `verified_matches < 500_000`; otherwise run CPU GP/BA (`0`) so competing VRAM pressure never crashes dense scenes.
  - If `global_mapper` exits non-zero or registers fewer than `ceil(candidates * goodRegistrationRatio)` images, reset the attempt directory and fall back seamlessly to incremental `mapper`.
- **Caspar VRAM gate & incremental BA tuning (`config/pipeline-optimization.json`, `engines/colmap_ba.rs`, `engines/colmap.rs`, `presets/pipeline_config.rs`):**
  - Lower Caspar dataset thresholds from `2,000,000` to `500,000` keypoints and `500,000` verified matches, and gate Caspar on `free_vram_mb >= 6144 MiB` (`select_for_mapper_with_vram`).
  - On incremental `mapper` fallback runs with `> 150` images (`automatic_optimization == true`), append `--Mapper.ba_global_frames_ratio 1.25 --Mapper.ba_global_points_ratio 1.25 --Mapper.ba_global_ignore_redundant_points3D 1`.
- **Fixed-point 16-bit integer ERP LUT, demux-only `ffprobe -show_packets`, FFmpeg early stop, parallel hashing & hardlinks (`video/panorama.rs`, `engines/ffmpeg.rs`, `pipeline/input_dataset.rs`, `pipeline/inputs_runner.rs`):**
  - Replace float `BilinearTap` with 16-bit fixed-point integer taps (`p00..p11: u32`, `fx_q/fy_q: u16` in `0..=256`, shift `>> 16`), pre-sliced `as_chunks_mut`, reused per-frame RGB face scratch buffer, `64 KiB` `BufWriter`, and single-read SHA-256 + decode in `convert_face_batch`.
  - Switch `actual_frame_plan` to demux-only `ffprobe -show_packets -show_entries packet=pts,pts_time,dts,dts_time` with stable PTS sorting (handling B-frame decode reordering) and automatic fallback to `-show_frames`.
  - Add `-an -sn -dn` (and bounded `-frames:v <N>` on selected-frame extraction) in `engines/ffmpeg.rs`, avoiding CUDA decode on 4K H.264 where CPU decode is faster.
  - Parallelize `registered_pixel_identity_observed` across up to 8 threads (deterministic sorted SHA-256) and hardlink (with copy fallback) immutable batch frames, ERP source aliases, and derived cube faces.

### 3. LingBot-Map Full-Res Training Decoupling & Tiered SH Degree (`src/splatvr_studio/lingbot.py`, `scripts/lingbot_infer.py`)
- Keep `GCTStream` inference on `518×518` as required by the model, then export full-resolution training frames as JPEG `q=95, subsampling=0` in parallel threads (hardlinking upright uncropped RGB JPEGs) and analytically scale `(fl_x, fl_y, cx, cy)` from `518×518` to the exact observed full-res crop (`observed_full_res_crop` + `scale_intrinsics_to_full_res`). For tall portrait video (e.g. `1080×2336`), cropping to the exact `1080×1080` band observed by `518×518` preserves 4.35× full-res pixels while preventing Brush from training on unseeded/uncalibrated portrait margins.
- Add `sh_degree` to `BrushPreset` (`fast=1`, `balanced=2`, `high=3`) and pass `--sh-degree` in `lingbot.py:brush_command`.

## Consequences
- `splatstudio.exe` SHA-256 updates to `676f5df55a589405e5fd33d49e87adae43c746609844fae13b5a3e9a52c6536b`, `.cache/html-viewer/runtime.js` updates to `3954a7e81cc618497c0fe5edb648186a6602173aaab868eaa3eb6ae3e64be411`, and `scripts/stage-installer.py` pins `0006-wave3-conversion-speed.patch` (`d8d3f550fbfd866dc0f677dc80254c463c9903b2d3ef5a77010d5b74111956e8`).
- `0001 → 0002 → 0003 → 0004 → 0005 → 0006` apply cleanly onto pristine `git archive d6ae37b` with bit-for-bit tree parity.
- Original uncompressed `scene.ply` remains untouched alongside every compressed `.sog` / `.compressed.ply` preview.

## Evidence
- **Rust:** `cargo test --locked --lib` **1,159 passed, 0 failed, 49 ignored**; `cargo clippy --locked --all-targets` **0 crate warnings**; `cargo build --locked --bin splatstudio` clean.
- **Python:** `pytest` **170 passed, 1 skipped**; `ruff check`, `ruff format --check`, and `mypy` strict (54 files) all clean.
- **Compressed Offline Preview & Playwright (`scripts/check-offline-viewer.mjs`, zero console errors, WASD+Q/E & minimap verified):**
  - `stab-full` (`164.56 MB` PLY): raw HTML `222.09 MB` → `.compressed.ply` **`59.62 MB`** (3.73× smaller) → `.sog` **`18.72 MB`** (**11.86× smaller**, `< 25 MB` target; Playwright PASS in `9.24 s`).
  - `erp-long` (`749.4 MB` PLY): raw HTML `1,002.07 MB` → `.compressed.ply` **`262.15 MB`** (3.82× smaller) → `.sog` **`65.79 MB`** (**15.23× smaller**, `< 90 MB` target; Playwright PASS in `11.60 s`).
- **COLMAP `global_mapper` vs incremental `mapper` (`%TEMP%` copies, CPU GP/BA):**
  - `erp-e2e` (60 ERP): `8.78 s → 4.53 s` (**1.94× faster** idle; `9.73 s → 5.26 s` / `1.85×` loaded), `60/60` registered, reproj `0.811 px → 0.739 px` (**−0.072 px**).
  - `stab-full` (70 perspective): `214.89 s → 65.16 s` (**3.30× faster**), `70/70` registered, `36,191 → 37,646` pts, reproj `0.908 px → 0.533 px` (**−0.375 px**).
  - `erp-long` (448 ERP): `295.68 s → 100.68 s` (**2.94× faster**), `448/448` registered, reproj `0.911 px → 0.941 px` (`+0.030 px <= +0.05 px` bar).
- **ERP conversion & `ffprobe -show_packets`:**
  - `ffprobe` on `e2e-30s.mp4` (900 frames): `-show_frames` `11.86 s` → `-show_packets` **`0.174 s` (68.1× faster**, 0 timestamp diffs); `R0010001.MP4` (2,686 frames): **`0.456 s`**.
  - `bench_reshoot_conversion` on `erp-long` (`448` frames / `2,688` faces @ `960px`): Wave 1 `16.92 s` → Wave 2 `8.49 s` → Wave 3 **`7.64 s`** (`21,109 faces/min`, **−10.0% vs Wave 2**, **2.21× vs Wave 1**, fixed-point LUT PSNR `>= 48 dB` verified).
- **LingBot-Map Full-Res + SH2 A/B (`lingbot-kort`, 20 portrait `1080×2336` frames, 8,000 Brush steps, `--eval-split-every 12`):**
  - Baseline `518×518` PNG + SH3: `66.01 s`, `154.75 MB` PLY, iter 8000 `14.21 dB PSNR / 0.2921 SSIM`.
  - Wave 3 Full-Res `1080×1080` exact-FOV JPEG + SH2: **`64.78 s`**, **`108.72 MB` PLY (1.42× smaller)**, iter 8000 **`14.28 dB (+0.07 dB) / 0.3459 SSIM (+0.0538 / +18.4%)`**.
