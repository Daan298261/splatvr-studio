# ADR 0014: Wave 6 Ultra Detail & Sharpness (6A Core)

## Status

Accepted (2026-12-03, `feat/wave6-detail-sharpness`).

## Context

Pillar 4 requires sharper 3D maps without paid APIs: sharpness-aware frame picking, higher-res ERP training faces, COLMAP DSP-SIFT / guided matching, and OOOBrush quality flags (`--render-mode mip`, `--split-at-screen-size`, `--lpips-loss-weight`). OOOOSplat already exposes Brush and COLMAP capabilities but they were not wired for SplatVR Studio.

## Decision

### Wave 6A (shipped)

1. **`upstream-patches/ooosplat/0009-wave6-detail-sharpness.patch`** on stack `0001…0008`:
   - `video/detail_sharpness.rs` — off-by-default Ultra detail via `SPLATSTUDIO_DETAIL_SHARPNESS=ultra` or `splatstudio --detail-sharpness ultra`.
   - ERP **100° FOV**, **1280–1536px** cube faces on High+ when Ultra is active.
   - Brush Ultra CLI flags when detail is enabled.
   - COLMAP **`--SiftExtraction.domain_size_pooling 1`** and **`--FeatureMatching.guided_matching 1`** when detail is enabled.
2. **`src/splatvr_studio/sharpness.py`** — Tenengrad/Laplacian burst scoring helpers for Python-side frame refinement.
3. **`scripts/reconstruct.py` / `scripts/desktop.py`** — quality preset **`ultra`** maps to native `--quality high` + `--detail-sharpness ultra` (default remains off/safe).
4. **`frame_budget.py`** — `ultra` total frame budget **900**.
5. Installer pins patch `0009` SHA and rebuilt `splatstudio.exe` SHA-256 in `scripts/stage-installer.py`.

### Wave 6B (see ADR 0015 / 0016)

- **`scripts/enhance_frames.py`** — spandrel NAFNet / RealESRGAN + `cameras.bin` scaling; offline weights via `wave6b_ai_install.py` / installer embed.
- **`scripts/aliked_colmap.py`** — kornia ALIKED + LightGlue COLMAP SQLite importer (opt-in).
- **`src/splatvr_studio/gsplat_backend.py`** — gsplat CUDA ops still blocked without **CUDA Toolkit `nvcc`** or a matching cu128 wheel on this host.

## Consequences

- Default runs unchanged (`off`); Ultra is opt-in via Desktop **Ultra detail** or `--quality ultra`.
- Full Catmull-Rom bicubic ERP LUT is partially deferred: Ultra still uses fixed-point bilinear LUT with higher face resolution and 100° FOV (bicubic flag reserved in `detail_sharpness.rs` for a follow-up).
- preview26 installer build and Drive upload remain coordinator-owned.