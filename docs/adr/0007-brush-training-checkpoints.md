# ADR 0007 — Brush training checkpoints and warm resume (STAB-02)

**Status** Accepted for Preview21 (2026-11-26). Unit and suite tests pass; the check on real GPU training ('kort': uninterrupted vs stopped and resumed) is recorded in docs/VERIFICATION-PREVIEW21.md.

## Context
Preview19 made runs resumable per stage (ADR 0004), but the Brush training stage itself always restarted at step 0. On the long ERP run that stage takes hours (45,000 steps at about 110–150 steps/min), so a stop, crash, reboot or power cut late in training threw away most of the run.

The pinned OOOBrush (866a7d65) already has what is needed:
- `--start-iter <N>` ("Iteration to resume from");
- an `init.ply` in the dataset folder overrides the COLMAP init and is loaded as a full splat (positions, scales, rotations, opacity, SH);
- `--export-every <K>` with exact log lines `Export succeeded in …: iteration N, final.ply.tmp`.

The engine's publication, failure classification and the e2e fake engine all depend on the single candidate name `final.ply.tmp` (40+ references), and failure classification already ignores export failures at earlier iterations.

## Decision
Carry a third reviewed patch, `upstream-patches/ooosplat/0003-brush-training-checkpoints.patch` (applies after 0001 and 0002 to d6ae37b), touching only `src-tauri/src/engines/brush.rs`, `engines/mod.rs` and a new `engines/brush_checkpoint.rs`:

- **Checkpoints.** When `total_steps` is divisible by 5 and each interval is at least 1,000 steps, Brush exports every `total/5` steps to the same `final.ply.tmp` (the final interval coincides with the final export). Otherwise nothing changes. On each `Export succeeded … iteration N` line with N below the total, a background thread copies the candidate to `checkpoints/step-N.ply`. It verifies the copy is complete (length exactly as its binary PLY header declares) and atomically rewrites `checkpoints/checkpoint.json`, then removes the older step file. So at most one checkpoint, plus one in flight, is kept per training folder. Copy failures are logged and only cost resumability.
- **Identity.** The manifest stores a SHA-256 fingerprint of every Brush argument except the dataset path, plus the dataset tree: names and sizes, with content for metadata files ≤ 16 MiB outside `images/` and `masks/`. An OOM retry with a lower splat cap, a changed preset, warm/reshoot parameters or a changed dataset therefore never resumes from a foreign checkpoint.
- **Resume.** When `brush::train` starts and the manifest matches the plan exactly, with a complete checkpoint at 0 < N < total, it builds `resume-dataset/`. That folder mirrors the dataset with hard links (copy as fallback) and uses the checkpoint as `init.ply`; the original dataset is not touched. Brush then runs with `--start-iter N`. Any mismatch trains from step 0 exactly as before.
- **Learning-rate schedule.** OOOBrush restarts its internal step counter at 0 on every launch and decays the mean learning rate as `lr·d^(k−1)` with `d = (end/lr)^(1/total)` (`brush-train/src/train.rs`). A plain `--start-iter` would jump back to the initial rate. The resume therefore passes `--lr-mean lr·d^N` and `--lr-mean-end lr·d^(N+total)`, which keeps the same `d`, so step k after resuming gets exactly the original rate of iteration N+k−1. Values from a warm-start recipe are replaced in place (never duplicated); otherwise Brush's defaults (2e-5 → 2e-7) are used. The other learning rates are constant in Brush. After the final export is accepted, `checkpoints/` and `resume-dataset/` are removed.
- The stage-level resume (ADR 0004) already re-enters training in the same `paths.brush/collection-training-{training_fallbacks}` folder, so no runner or state-schema change is needed.

## Consequences
- An interrupted training stage loses at most one interval (20% of the steps) instead of all of it.
- Adam optimizer moments are not stored in a PLY and restart from zero, so a resumed run is close to, not bit-identical with, an uninterrupted one. The quality comparison on 'kort' is the acceptance check.
- Extra disk use while training: one checkpoint copy, about the size of the final PLY (up to about 2.5 GB at 10 M splats), plus briefly a second during a copy.
- Brush logs `Training config: … start_iter=N`, which the existing runtime tracker already uses for progress.
- New engine hash, so runs started with an older engine can't continue (as with PERF-01); the app explains this and offers Start new run.

## Evidence
- 9 new unit tests in `engines::brush_checkpoint` (interval rule, log parsing, PLY completeness, fingerprint binding, record/latest/prune, incomplete export rejected, shadow dataset, resume args, and the continued learning-rate schedule checked against Brush's formula for default and warm-start rates).
- Full library suite `cargo test --locked --lib`: 1,151 passed, 0 failed, 49 ignored (pre-existing operator-only tests). `cargo clippy --locked --all-targets`: no warnings in the crate.
- 0001 → 0002 → 0003 apply cleanly to a pristine `git archive d6ae37b`.