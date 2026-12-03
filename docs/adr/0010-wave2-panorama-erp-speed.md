# ADR 0010 — Wave 2 panorama Brush schedule, SH degree, and ERP LUT/JPEG speedups

**Status** Accepted on `perf/processing-speed-wave2` (2026-12-02). Rust library tests (1,153 passed), Clippy (0 crate warnings), Python suite (165 passed, 1 skipped; Ruff & Mypy strict clean), and `%TEMP%` before/after A/B benchmarks pass.

## Context
After Wave 1 (ADR 0009) eliminated zero-quality-tradeoff COLMAP FAISS and Brush cache/VRAM cliffs, two major 360° equirectangular (ERP) bottlenecks remained in native OOOSplat:

1. **Panorama Brush training schedule & hardcoded SH degree (`config/pipeline-optimization.json`, `presets/panorama_training.rs`, `presets/quality.rs`, `engines/brush.rs`, `pipeline/runner.rs`):**
   - `brush::train_args_for_mode` hardcoded `--sh-degree 3` for every panorama quality tier. SH3 stores 48 SH floats/splat (+ Adam m/v state = 144 floats/splat), inflating VRAM and PLY size ~2.6× vs SH1 and ~1.5× vs SH2.
   - The `balanced` panorama tier ran `30,000` steps up to `5,000,000` splats (`3,000,000` manual) with aggressive `growthGradThreshold = 0.0012` and `growthSelectFraction = 0.25`, saturating GPU memory early and churning for ~20k steps.
2. **Per-pixel ERP trigonometry & lossless RGBA PNG cube faces (`video/panorama.rs`):**
   - `render_face` recomputed `atan2` and `hypot` in `f64` for every pixel of every cube face on every frame (`448 × 6 × 960² = 2.48B` trig evaluations on `erp-long`) even though every frame in a clip shares identical `(w, h, size)` geometry.
   - Every cube face was encoded as default-compressed RGBA PNG (`201.26 MiB` on `erp-e2e`, `2,557.82 MiB` / `2.50 GiB` on `erp-long`) even though 360° videos and RGB photos carry no alpha channel, slowing both cube-face export and Brush dataset loading.

## Decision
Carry a fifth reviewed patch, `upstream-patches/ooosplat/0005-wave2-panorama-erp-speed.patch` (applies cleanly in sequence `0001 → 0002 → 0003 → 0004 → 0005` onto `d6ae37b`), plus a matching SplatVR preview-camera extension check:

- **Tiered panorama `--sh-degree` and re-tuned Balanced schedule:**
  - Add `sh_degree: Option<u32>` (validated `<= 3`) to `PanoramaBrushRecipe` and `BrushTrainingPreset`, wired through `config/pipeline-optimization.json` and `brush::train_args_for_mode` (preserving `init_sh_degree`, warm-start overrides, and legacy snapshot default `3`).
  - **Fast:** `shDegree: 1`, `totalSteps: 12_000`, `maxSplats: 1_000_000` (`manual: 1_000_000`), `0.0018 / 0.20 / 10_000`.
  - **Balanced:** `shDegree: 2`, `totalSteps: 20_000`, `maxSplats: 2_000_000` (`manual: 1_500_000`), `growthGradThreshold: 0.0018`, `growthSelectFraction: 0.15`, `growthStopIter: 15_000`. A/B evaluation on `erp-e2e` (30 held-out views) showed SH2 monotonically improving to `20.98 dB PSNR / 0.8329 SSIM` (beating Wave 1 Fast SH3 SSIM `0.8323`), whereas SH1 plateaued/regressed between 15k and 20k steps (`20.78 → 20.73 dB`) on view-dependent specular lighting.
  - **High:** unchanged archival ceiling (`45_000` steps, `10_000_000` / `3_000_000` manual, `shDegree: 3`, `0.0010 / 0.30 / 38_000`), still dynamically budgeted from free VRAM via Wave 1.
- **Precomputed cube-face bilinear LUTs & opaque JPEG `q=95` RGB encoding (`video/panorama.rs`):**
  - Precompute `[FaceLut; 6]` (`BilinearTap { x0, y0, fx, fy }` per pixel) once per unique `(src_w, src_h, face_size)` (shared across worker threads via `OnceLock`) and sample directly from raw RGB/RGBA byte slices, eliminating per-frame `atan2`/`hypot` trig math.
  - Detect source alpha from image headers (`source_has_alpha`): write **JPEG `q=95` RGB** (`.jpg`) for opaque ERP inputs (all 360° videos and opaque RGB photos) and **Fast RGBA PNG** (`CompressionType::Fast`, `FilterType::Sub`, `.png`) for alpha-bearing ERP inputs so transparency masks remain lossless. Bump batch reuse signature to `reshoot-v3:...:{ext}`.
  - Update `src/splatvr_studio/preview_camera.py` to match both `/front.png` and `/front.jpg` when picking the panorama initial preview camera.

## Consequences
- `splatstudio.exe` binary hash changes (`0c6f0c7af69590bfed74b04f2d05b34e912d301709aefd9540284f6d6045bb3c`), so runs created by an earlier engine cannot resume and prompt Start new run (as in ADRs 0004, 0005, 0007, and 0009).
- Legacy saved run snapshots without `sh_degree` continue to default to `--sh-degree 3`, and alpha-bearing ERP image sequences preserve lossless RGBA PNG faces.
- `0001 → 0002 → 0003 → 0004 → 0005` apply cleanly to a pristine `git archive d6ae37b`.

## Evidence
- `cargo test --locked --lib`: **1,153 passed, 0 failed, 49 ignored** (including new tests for `sh_degree` validation/fallback, `FaceLut` parity against direct `erp_pixel`, and opaque `.jpg` vs alpha `.png` reshoot cache output and reuse).
- `cargo clippy --locked --all-targets`: 0 warnings in the crate; `cargo build --locked --bin splatstudio` succeeds cleanly.
- Measured `%TEMP%` Brush A/B on `erp-e2e` (`--eval-split-every 12`, 30 held-out views, `--max-scene-batch-cache-size 2GiB`, RTX 5070 Ti under ~1.6–2.2 GiB free VRAM):
  - Fast SH3 (`12k / 1.0M / SH3`): `437.32 s`, `225.1 MB` PLY, `21.31 dB / 0.8323 SSIM` → Fast SH1 (`12k / 1.0M / SH1`): **`125.97 s` (3.47× faster)**, **`87.7 MB` PLY (2.57× smaller)**, `20.78 dB / 0.8231 SSIM`.
  - Balanced SH2 (`20k / 1.5M / SH2`): **`1,236.00 s`**, **`217.4 MB` PLY** (3.26× smaller than historical `708 MB` SH3 PLY), **`20.98 dB PSNR / 0.8329 SSIM`** (+0.26 dB PSNR and +0.0052 SSIM over SH1 `20k / 1.5M`).
- Measured `%TEMP%` ERP cube-face conversion (`bench_reshoot_conversion`):
  - `erp-e2e` (60 frames / 360 faces @ 768px): **`1.48 s → 0.73 s` (2.03× faster)**; disk **`201.26 MiB → 43.04 MiB` (4.68× smaller)**.
  - `erp-long` (448 frames / 2,688 faces @ 960px): **`16.92 s → 8.49 s` (1.99× faster)**; disk **`2,557.82 MiB → 534.56 MiB` (4.78× smaller, −2.02 GiB SSD writes)**.
- Measured `%TEMP%` format compatibility & Brush load:
  - COLMAP `model_converter` (`images.bin` with `.jpg`): `rc=0`.
  - `erp-e2e` 2,000-step Brush eval (`--eval-split-every 12`): RGBA PNG `18.33 dB / 0.7697 SSIM` (`prep 0.233 s`) vs JPEG `q=95` RGB **`18.38 dB / 0.7709 SSIM`** (`prep 0.161 s`, **1.45× faster**).
  - `erp-long` 50-step Brush load (`2,688` faces, `2GiB` cache): RGBA PNG `4.75 s` (warm; `6.80 s` cold) → JPEG `q=95` RGB **`3.46 s`** (**1.37× faster** warm, **1.97× faster** cold).
