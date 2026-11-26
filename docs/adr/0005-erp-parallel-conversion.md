# ADR 0005 — Optimised, parallel ERP-to-face conversion (PERF-01)

**Status** Accepted for Preview20 (2026-11-26).

## Context
Long 360° (ERP) runs spent hours in "Converting 360° frames" while the machine showed about 5% CPU. The cause is in the shipped engine, not in SplatVR:

- SplatVR ships the OOOSplat CLI from `src-tauri/target/debug` (ADR 0004), and the dev profile was unoptimised (`opt-level = 0`);
- `prepare_reshoot_training_cache_for_policy` converted frames one at a time: fingerprint, decode, render six faces with per-pixel f64 bilinear sampling, save PNGs. One thread out of 28 on the i7-14700KF is about 4–5%.

## Decision
Carry a second reviewed patch, `upstream-patches/ooosplat/0002-erp-parallel-conversion.patch` (applies after 0001 to d6ae37b), touching only `src-tauri/Cargo.toml` and `src-tauri/src/video/panorama.rs`:

- `[profile.dev] opt-level = 3`. Debug assertions and overflow checks stay on; Rust does not use fast-math, so floating-point results do not change.
- Planning (camera checks, face sizes, manifest rows) stays sequential. Only the per-frame conversion runs on a scoped worker pool: `available_parallelism − 1`, at most 16, at most the number of frames; `SPLATSTUDIO_ERP_WORKERS=1..64` overrides it. The e2e lifecycle build stays single-threaded.
- Each batch keeps the existing reuse key (`reshoot-v2:{fingerprint}:{size}:{FOV}`), staging folder and atomic rename. The first error stops the other workers; incomplete batches are cleaned up as before. Progress is reported from the calling thread and only goes up (+1 per rendered face, +6 per reused frame).

## Evidence
Benchmark harness `video::panorama::tests::bench_reshoot_conversion` (ignored test) on 40 real ERP frames from the long-run project, copied to `SplatVR-testdata\bench-erp`, measured while the ERP long run was training on the GPU:

| Build | Workers | 10 frames (60 faces) | 40 frames (240 faces) |
|---|---|---|---|
| unoptimised (shipped profile) | 1 | 51.5 s (70 faces/min) | 206.0 s (70 faces/min) |
| optimised | 1 | 4.6 s (779 faces/min) | — |
| optimised | 8 | — | 2.6 s (5,484 faces/min) |
| optimised | auto (16) | 0.57 s (6,264 faces/min) | 1.84 s (7,819 faces/min) |

That is about 11× from optimisation alone and about 90–112× combined. Every face PNG is byte-identical across all variants (compared by batch key and SHA-256), so caches written by older builds are still reused. Unit tests: `parallel_erp_conversion_is_byte_identical_and_reports_every_face`, `parallel_erp_conversion_failure_leaves_no_partial_batches`, plus all 42 existing panorama tests; clippy clean.

## Consequences
- The CLI binary hash changes, and is re-pinned in `scripts/stage-installer.py`. A run started with an older engine can't be continued with the new one; SplatVR says so and offers *Start new run*.
- Peak memory during conversion grows with the number of workers (one decoded RGBA ERP frame plus one face per worker: about 30 MB + 4 MB for the 3840×1920 frames and 960×960 faces measured here, so roughly 0.5 GB at 16 workers, and proportionally more for larger frames). This is small next to the 64 GB machine, but `SPLATSTUDIO_ERP_WORKERS` can lower it.
- An optimised dev profile makes the whole CLI faster, not only conversion. Each future upstream bump must re-apply and re-review 0001 and 0002, rebuild and re-pin.
