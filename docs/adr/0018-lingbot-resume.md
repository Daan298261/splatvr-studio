# ADR 0018 - LingBot-Map resume with Brush training checkpoints

**Status** Implemented on branch cursor/lingbot-resume-stage (2026-12-27). Unit tests and a live VRPC GPU stop/resume are recorded in PROGRESS.md.

## Context
LingBot-Map runs (v1 and v2) refused --resume with "LingBot-Map cannot resume. Start a new run." They were not recorded in checkpoints/manifest.json, so Continue run never offered them. Brush was launched directly with --export-every equal to the total steps, so a stop late in training discarded the whole training stage, and a stop after inference repeated frame extraction and LingBot inference.

## Decision
- Record every LingBot-Map attempt in checkpoints/manifest.json with its backend, settings, sources, engine hashes and job folder. Interrupted, stopped, failed and hung attempts are resumable like native attempts.
- After frame staging, write work/frames.complete.json (frame names and clip ranges). Inference writes lingbot.json last, so a readable lingbot.json plus a valid dataset marks inference complete.
- src/splatvr_studio/brush_checkpoints.py mirrors engine patch 0003 (ADR 0007) for direct Brush launches: export every total/5 steps when allowed, copy each completed intermediate scene.ply into result.partial/checkpoints with a fingerprint of the Brush arguments and dataset, and resume only from an exactly matching checkpoint through init.ply, --start-iter and the continued mean learning-rate schedule. The final export is recorded as training-complete.json so a failure after training reuses the finished scene.
- --resume (CLI, including Auto) and the desktop Continue run route to the LingBot resume when the newest unfinished attempt is a LingBot-Map run. Saved settings are restored. Changed sources or engines are refused with the existing messages.
- Incomplete frames or datasets are moved aside with an .incomplete-<timestamp> suffix, never deleted.

## Consequences
- A stopped LingBot run keeps finished frames, poses and points, and loses at most one fifth of training.
- LingBot inference itself still restarts from its first frame when stopped mid-inference; only completed inference is reused.
- LingBot pause still stops the run, as before.
- Restart from a chosen stage remains open.
