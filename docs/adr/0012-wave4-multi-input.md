# ADR 0012 — Wave 4 Multi-Input Folder Reconstruction, Proportional Cross-Clip Budgeting, and Color-Coded Minimap

**Status** Accepted on `feat/wave4-multi-input-folder` (2026-12-03). Rust library tests (1,161 passed), Clippy (0 crate warnings), pristine `0001 → 0007` patch apply onto `d6ae37b`, Python suite (182 passed, 1 skipped; Ruff & Mypy strict clean), and `%TEMP%` multi-input E2E + Playwright offline-viewer checks (`erp-clips` 3×360° ERP videos and `dnd p22` mixed video + photo subfolder) all pass.

## Context
After Wave 3 (ADR 0011), SplatVR Studio could only ingest single files, flat image folders, or manually selected sets up to `MAX_SETS = 32`, leaving four multi-input bottlenecks:

1. **Folder ingestion & schema 3 360° ERP gap (`sources.py`, `projects.py`, `reconstruction.py`, `scripts/desktop.py`):**
   - Dropping or selecting a folder containing multiple videos (or mixed videos + photo subfolders alongside non-media files such as `notes.txt`, `.DS_Store`, `Thumbs.db`) failed instead of discovering all media in natural sort order.
   - `MAX_SETS = 32` blocked large multi-clip site walks.
   - `scripts/desktop.py` checked only schema 1/2 single-source metadata for 360° ERP support, disabling the equirectangular option on schema 3 multi-video 360° folders.
2. **Unbounded multi-clip frame explosion (`scripts/reconstruct.py`, `src/splatvr_studio/lingbot.py`):**
   - Passing a fixed global `--frame-sampling-fps` across 10–40+ clips exploded total frame count to thousands of redundant frames, slowing SfM and Brush and overflowing VRAM.
   - LingBot-Map rejected any project with more than one source.
3. **Quadratic cross-clip COLMAP matching & multi-clip mapper (`engines/colmap.rs`, `pipeline/inputs_runner.rs`, `video/frame_plan.rs`, `pipeline/generation_policy.rs`):**
   - Cross-clip matching enumerated every all-pairs combination across clips (`O(N^2)` blowup on 15–40+ clips).
   - `map_reshoot` bypassed Wave 3's `global_mapper` even on fresh multi-clip collections (`input.is_none() && fixed_cameras.is_none()`).
   - `generation_policy.rs` rejected per-clip sampling rates below `1.0 FPS`, preventing proportional low-FPS budgeting on large multi-clip folders.
4. **Opaque multi-clip preview navigation (`preview_camera.py`, `preview_minimap.py`, `scripts/build-offline-viewer.mjs`):**
   - Offline `preview.html` drew a single monochrome camera path without distinguishing which clip covered which area, and `_square_bounds` allowed a single outlier camera pose to blow up minimap framing.

## Decision

### 1. Mixed Video + Photo Folder Scanner & Multi-Input Ingestion (`src/splatvr_studio/sources.py`, `projects.py`, `reconstruction.py`, `dnd.py`)
- Raise `MAX_SETS` from `32` to `128` across `sources.py`, `projects.py`, and `reconstruction.py` while keeping full schema 1 / 2 / 3 manifest backwards compatibility.
- Add `natural_sort_key`, `is_video`, `IGNORED_FILENAMES` (`.DS_Store`, `Thumbs.db`, `desktop.ini`), `FolderScan`, `folder_videos`, and `scan_folder(folder, *, recursive=True)`.
- Update `plan_sets` / `import_collection` to accept folders of videos, photo folders, or mixed video + photo subfolder trees, naturally sorted, deduplicated by resolved path and content SHA-256, safely ignoring non-media files (and ignoring a lone stray photo inside a video folder).
- Add `sources_support_erp(sources, captures)` in `reconstruction.py` and wire it into `scripts/desktop.py` so schema 3 multi-source 360° ERP folders enable equirectangular reconstruction automatically.

### 2. Proportional Cross-Clip Frame Budgeting (`src/splatvr_studio/frame_budget.py`, `scripts/reconstruct.py`, `src/splatvr_studio/lingbot.py`)
- Add `frame_budget.py` with quality-tier total frame ceilings (`QUALITY_TOTAL_FRAME_BUDGET`: `fast=180`, `balanced=320`, `high=480`) and a water-filling proportional allocator `allocate_frame_budget(...)`:
  - Subtracts photo-set frame counts from total budget `B` first, then distributes remaining video frames proportionally to clip duration with a per-clip floor (`min_frames_per_clip=6`, hard floor `4` on huge 40+ clip folders so every short clip still registers).
  - Emits per-clip `frameRemovalFps` strictly on video items (never on `imageFolder` items) into OOOSplat's `--input-manifest` via `build_ooosplat_input_manifest(...)`, omitting conflicting global `--frame-sampling-fps`.
- Extend `scripts/reconstruct.py` with `--input-folder`, `--recursive`/`--no-recursive`, `--max-total-frames`, and `--fixed-fps`, recording `frameBudget` in `result.json`.
- Extend `src/splatvr_studio/lingbot.py` (`check_request` + `stage_sources_frames`) so LingBot-Map reconstructs multi-video and mixed video+photo folders into one unified 3D map capped at `MAX_FRAMES = 400`, recording `clipRanges` in `transforms.json` and `result.json`.

### 3. OOOSplat Patch `0007-wave4-multi-input.patch` (stacked cleanly `0001 → 0007` onto `d6ae37b`)
- **Global cross-clip pair budget (`pipeline/inputs_runner.rs`, `engines/colmap.rs`):**
  - Add `GLOBAL_CROSS_CLIP_PAIR_BUDGET = 25_000` and `CrossClipMatchStrategy` (`ExhaustiveGpu` / `DirectPairs` / `VocabTree { top_k }`) via `select_cross_clip_match_strategy(...)`.
  - Add `retrieve_cross_source_pairs` in `engines/colmap.rs`, running a single `vocab_tree_retriever` pass across the collection and filtering to up to `top_k` deduplicated cross-source pairs per query image whenever raw quadratic cross-clip pairs would exceed the budget.
- **Unified multi-clip `global_mapper` (`engines/colmap.rs`):**
  - Enable Wave 3's `try_global_mapper` inside `map_reshoot` when `options.input.is_none() && options.fixed_cameras.is_none()` (with automatic fallback to incremental `mapper`), accelerating fresh multi-clip 360° ERP and mixed video+photo reconstructions.
- **Multi-clip sub-1 FPS floor (`video/frame_plan.rs`, `pipeline/generation_policy.rs`, `pipeline/inputs.rs`, `pipeline/runner.rs`, `bin/splatstudio.rs`):**
  - Add `MIN_COLLECTION_CLIP_FRAMES = 4` and `create_collection_budget_plan` / `frame_plan_for_collection_material` permitting per-clip sampling down to `0.1 FPS` with a 4-frame floor strictly when `collection_size > 1 && removal_fps.is_some()` (preserving all single-clip validation rules).

### 4. Desktop UI & Color-Coded Multi-Clip Minimap (`scripts/desktop.py`, `src/splatvr_studio/preview_camera.py`, `src/splatvr_studio/preview_minimap.py`, `scripts/build-poc-preview.py`, `scripts/collect-poc-exports.py`, `scripts/build-offline-viewer.mjs`)
- Update `scripts/desktop.py` with `"Add folder (videos & photos)…"`, live folder scan status, an `Auto cross-clip frame budget` toggle, and a live budget summary banner showing per-clip FPS/frame allocation before starting a run.
- Add `colmap_clip_camera_centers`, `lingbot_clip_camera_centers`, `CLIP_TRAJECTORY_PALETTE`, and `clipTrajectories` in `preview_minimap.py`, plus quantile-trimmed camera bounds in `_square_bounds` and outlier-pose path filtering so a single stray camera pose cannot collapse minimap framing.
- Pass `--minimap-colmap <authority_text>` and `--clip-name` from `collect-poc-exports.py` into `build-poc-preview.py` so multi-clip ERP runs preserve per-clip prefixes even though Brush trains on derived cube faces.
- Update `scripts/build-offline-viewer.mjs` and rebuild `.cache/html-viewer/runtime.js` to render color-coded per-clip polylines and `#minimap-legend` (`dataset.clipCount`), verified by `scripts/check-offline-viewer.mjs`.

## Consequences
- `scripts/stage-installer.py` pins `0007-wave4-multi-input.patch` (`7c1376ab208eaa6b7344b795b13550cf232707e0a025e7a9cab1ea2845c8d70c`), `splatstudio.exe` (`7b919cee571005c8fec30337e88f50f18a02b36a7ed5b98afd4877c39da945c7`), and `.cache/html-viewer/runtime.js` (`dafdf25da97299dc6135c3000c15f64b3f64b250d5f40ebeb989d2af28460b05`).
- All 7 patches (`0001 → 0007`) apply cleanly onto pristine `git archive d6ae37b`.
- Existing schema 1 / 2 / 3 single-clip and photo-folder projects remain backwards compatible.

## Evidence
- **Rust (`ooosplat/src-tauri`):** `cargo test --locked --lib` **1,161 passed, 0 failed, 49 ignored**; `cargo clippy --locked --all-targets` **0 crate warnings**; `cargo build --locked --bin splatstudio` clean; pristine `0001 → 0007` `git apply` onto `d6ae37b` clean.
- **Python (`SplatVR-wave4`):** `pytest` **182 passed, 1 skipped** (including `test_frame_budget.py` 40-clip allocator tests, folder scan/natural sort/non-media ignore, schema 3 ERP multi-source, LingBot multi-clip, and multi-clip minimap + outlier camera bounds); `ruff check`, `ruff format --check`, and `mypy` strict all clean.
- **Real `%TEMP%` Multi-Input E2E Benchmarks (zero mutation to `SplatVR-testdata`):**
  - **`erp-clips` (folder of 3×360° ERP videos: `clip-a.mp4` 15s, `clip-b.mp4` 15s, `e2e-30s.mp4` 30s; `--projection equirectangular --quality fast --outputs both --preview`):**
    - Schema 3 manifest with `sources_support_erp == True`, natural order `clip-a.mp4 → clip-b.mp4 → e2e-30s.mp4`.
    - Proportional budget: **`47 + 46 + 87 = 180`** frames (`2.90–3.13 FPS`) in `input-manifest.json`.
    - Unified COLMAP `global_mapper` (`13.4 s`, `Kept 1 reconstruction(s)`): **`180 / 180` registered (`100%`)** — `clip-a.mp4` `47/47` (`528` cross-clip tracks), `clip-b.mp4` `46/46` (`430` tracks), `e2e-30s.mp4` `87/87` (`321` tracks).
    - End-to-end wall time **`224.05 s`** (`87.74 MB` PLY → **`21.53 MB`** `.sog` `preview.html`, **4.08× smaller**); Playwright `check-offline-viewer.mjs` **PASS** (`minimap=colmap(3 clips)`, WASD+Q/E, zero page/network errors).
  - **`dnd p22` direct read-only + `%TEMP%` mixed video + photo subfolder + ignored non-media (`my clip.mp4` + `photo set/` 8 JPEGs + `notes.txt`, `.DS_Store`, `Thumbs.db`; `--quality fast --outputs both --preview`):**
    - Direct scan of `SplatVR-testdata\dnd p22` discovered `['my clip.mp4']` and ignored `['notes.txt']`.
    - Mixed folder proportional budget: **`172` video frames (`8.81 FPS`) + `8` photos = `180` total** (`frameRemovalFps` emitted on video only, omitted on `imageFolder`).
    - Unified COLMAP `global_mapper` (`Kept 1 reconstruction(s)`): **`180 / 180` registered (`100%`)** — `my clip.mp4` `172/172` and `photo set` `8/8` linked by **`16,302` cross-clip tracks**.
    - End-to-end wall time **`196.93 s`** (`107.17 MB` PLY → **`13.84 MB`** `.sog` `preview.html`, **7.74× smaller**); Playwright `check-offline-viewer.mjs` **PASS** (`minimap=colmap(2 clips)`, WASD+Q/E, zero page/network errors).
