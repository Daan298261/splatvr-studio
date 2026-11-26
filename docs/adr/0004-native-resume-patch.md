# ADR 0004 — Minimal native `resume` patch for the OOOSplat CLI

**Status** Accepted for Preview19 (2026-11-26).

## Context
Preview17/18 lost a 30-minute ERP run at 62.32% because `run_native` used a fixed `subprocess.run(timeout=1800)`, killed only the direct child and let `TemporaryDirectory` delete the native project with all its checkpoints ([RCA](../RCA-2026-11-26-erp-timeout.md)).

The pinned CLI (d6ae37b) already writes generation checkpoints and its `TaskService` can continue an interrupted task (`continue_identified`). The headless `splatstudio` binary did not expose that. A measured probe showed that running `generate` again on the same projects root reuses nothing: it creates a new project and starts over (100 s both times).

## Decision
Carry one reviewed patch, `upstream-patches/ooosplat/0001-cli-resume.patch`, against `src-tauri/src/bin/splatstudio.rs` only:

- add `resume [--projects-root DIR] [--task-id UUID]`; it claims the CLI task registry, picks the requested task (or the only continuable one, otherwise `RESUMABLE_AMBIGUOUS`), re-registers the project and calls `continue_identified`;
- move the generate polling loop into a shared `await_task_completion`;
- print `SPLATVR_TASK task_id=… [run_id=…]` so the wrapper can record the native task.

No pipeline, engine, telemetry or project-format code changes. The binary is rebuilt with `cargo build --locked --bin splatstudio` (dev profile, `CARGO_PROFILE_DEV_DEBUG=0`, `CARGO_INCREMENTAL=0`) and its SHA-256 is pinned in `scripts/stage-installer.py` together with the patch hash. The payload receipt lists the applied patches.

SplatVR checks `--help` for `resume` and refuses `--resume` with a clear message if an older engine is used, so a Preview18 backend still works for new runs.

## Consequences
- Verified at small scale: a run killed after the Reconstructing checkpoint (50.40%) resumed in the same native project and reused extracted frames, features, matches and the sparse model.
- Settings changes are not partially invalidated; a changed source, setting or engine means a new run.
- Restart-from-a-stage is not available natively. The supported fallback is "move cache to delete this" and run again.
- Each future upstream bump must re-apply and re-review this patch, rebuild and re-pin the binary.
