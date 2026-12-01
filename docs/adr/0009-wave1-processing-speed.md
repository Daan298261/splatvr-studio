# ADR 0009 — Wave 1 zero-quality-tradeoff processing speed optimizations

**Status** Accepted on `perf/processing-speed-wave1` (2026-12-01). Rust library tests (1,152 passed), Clippy (0 crate warnings), Python suite (157 passed, Ruff & Mypy clean), and `%TEMP%` before/after microbenchmarks pass.

## Context
Profiling completed Preview22 runs (`erp-e2e`, `erp-long`, `stab-full`, `inst-erp`, `erp-multi`, `lingbot-kort`) surfaced two native OOOSplat bottlenecks that severely hurt wall-clock time with zero visual quality benefit:

1. **Brush VRAM spill cliff & dead batch-cache guard (`engines/brush.rs`, `engines/health.rs`, `pipeline/inputs_runner.rs`):**
   - `brush::train_args` gated `--max-scene-batch-cache-size 2GiB` on `dataset.join("manifest.json").is_file() && dataset.join("signature.json").is_file()`, which was superseded by `inputs-dataset.json`. As a result, Brush always fell back to its `6GiB` default cache, inflating VRAM by ~0.8–4 GiB and doubling dataset load time on large 360° runs (`21.1 s` vs `10.4 s` on `erp-long`'s 2,688 cube faces).
   - `panorama_memory_max_splats` sized splat ceilings from *total* GPU memory (`memory.total`) rather than *free* GPU memory (`memory.free`). On Windows WDDM, when another GPU application occupies VRAM (e.g., ~12 GiB during Preview22), exceeding free VRAM silently pages over PCIe and collapses Brush throughput 12–16× (`34 it/s → 2.1–3.9 it/s`).
2. **COLMAP CPU FAISS vocabulary-tree indexing (`engines/colmap.rs`, `pipeline/runner.rs`, `pipeline/inputs_runner.rs`):**
   - `sequential_matching_args` enabled `--SequentialMatching.loop_detection 1` without `--SequentialMatching.loop_detection_max_num_features`, causing COLMAP to index all 8,192–16,384 SIFT descriptors per image into the 256K-word CPU FAISS tree (82–83% of matching time: `41.6 s / 50.6 s` on `erp-e2e`, `480.3 s / 581.4 s` on `erp-long`). Similarly, `vocab_tree_retriever` omitted `--max_num_features`.
   - Datasets with `<= 100` frames still ran `sequential_matcher` + CPU FAISS even when GPU matching was active, whereas GPU `exhaustive_matcher` finishes in `6.0 s` (8.5× faster) and produces 3.2× denser verified geometries (`1,551` vs `482` on `erp-e2e`).

## Decision
Carry a fourth reviewed patch, `upstream-patches/ooosplat/0004-wave1-processing-speed.patch` (applies cleanly after `0001`, `0002`, and `0003` onto `d6ae37b`), with zero quality reduction:

- **Fix Brush batch-cache guard (`engines/brush.rs`):** Pass `--max-scene-batch-cache-size 2GiB` when `dataset/inputs-dataset.json` is present (while preserving the legacy `manifest.json && signature.json` check).
- **Free-VRAM budgeting (`engines/health.rs`, `engines/brush.rs`, `engines/gpu_selection.rs`, `pipeline/inputs_runner.rs`):** Query `memory.free` alongside `memory.total` in `nvidia-smi` (keeping legacy 5-column CSV parsing intact), add `ColmapAccelerationStatus::usable_gpu_training_memory_mb()` (`free_memory_mb.saturating_sub(2048)` with fallback to `total_memory_mb`), and use it for Brush panorama splat budgeting.
- **Bounded FAISS indexing & small-dataset GPU exhaustive matching (`engines/colmap.rs`, `pipeline/runner.rs`, `pipeline/inputs_runner.rs`, `testing/engine.rs`):** Pass `--SequentialMatching.loop_detection_max_num_features 1024` in `sequential_matching_args`, pass `--max_num_features 1024` in `vocab_tree_retriever`, and route `<= 100`-frame GPU runs directly to `colmap::match_exhaustive`.

## Consequences
- No visual quality loss: SH degree, training step counts, and panorama target caps when VRAM is free remain unchanged (deferred to Wave 2).
- `splatstudio.exe` binary hash changes, so runs created by an earlier engine cannot resume and prompt Start new run (as in ADRs 0004, 0005, and 0007).
- `0001 → 0002 → 0003 → 0004` apply cleanly to a pristine `git archive d6ae37b`.

## Evidence
- `cargo test --locked --lib`: **1,152 passed, 0 failed, 49 ignored** (including new tests for 6-column `nvidia-smi` free-VRAM parsing, `TRAINING_VRAM_HEADROOM_MB` budgeting, `inputs-dataset.json` batch-cache flag, and `loop_detection_max_num_features`).
- `cargo clippy --locked --all-targets`: 0 warnings in the crate; `cargo build --locked --bin splatstudio` succeeds cleanly (`splatstudio.exe` SHA-256 `e2195a67048beffe55a9a59438ac14c1d6ffcac321ce0f67e4dd38c69fe896d8`).
- Measured `%TEMP%` COLMAP matching on `erp-e2e` (60 frames): `50.82 s → 12.26 s` (4.1× faster, identical `482/482` verified pairs with `loop_detection_max_num_features=1024`) and `50.82 s → 6.00 s` (8.5× faster, `1,551` verified pairs with GPU `exhaustive_matcher`).
- Measured `%TEMP%` COLMAP `vocab_tree_retriever` on `erp-multi`: `18.84 s → 5.04 s` (3.7× faster with `--max_num_features 1024`).
- Measured `%TEMP%` Brush on `erp-long` (`2,688` images, `inputs-dataset.json`, 50 steps): `14.17 s` (6 GiB default cache) → `3.52 s` (2 GiB patched cache, **4.0× faster**).
