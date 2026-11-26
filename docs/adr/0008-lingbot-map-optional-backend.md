# ADR 0008 — LingBot-Map as an optional, user-installed backend

**Status** Accepted 2026-11-26 (Taco: "I'd rather have the PRs merged and LingBot-Map available"). Experimental. ADR 0003 stays in force for anything beyond this scope.

## Licence findings (checked 2026-11-26)

- **Code:** `LICENSE.txt` at the pinned commit `b9dd1b1de535e6d36e777fb42b8433c781bfd783` is the Apache License 2.0. The GitHub repository also declares Apache-2.0. [LICENSE.txt](https://github.com/Robbyant/lingbot-map/blob/b9dd1b1de535e6d36e777fb42b8433c781bfd783/LICENSE.txt)
- **Weights:** the publisher's own model card in the weights repository, at the pinned revision `e8984048a940fbdfa19909f8cc0c0ad834c1ee5a`, says: *"This project is released under the Apache License 2.0. See LICENSE file for details."* The Hugging Face API at that revision still has no `license:` metadata field (cardData is only `library_name: lingbot-map`). A Hugging Face staff pull request adds `license: apache-2.0`, but it was not merged into the pinned revision. [Model card](https://huggingface.co/robbyant/lingbot-map/blob/e8984048a940fbdfa19909f8cc0c0ad834c1ee5a/README.md)
- **Conclusion:** the publisher states Apache-2.0 for the project, with nothing more restrictive anywhere. Local use is therefore allowed. ADR 0003's open point was the *redistribution* of the exact checkpoint binary, and that point is avoided here. SplatVR never bundles or re-hosts the code or the checkpoint. The user downloads both, on request, from the publisher's pinned URLs. The redistribution gate stays open, so bundling the weights in an installer still needs an explicit grant.

## Decision

- The backend selector offers **LingBot-Map (experimental) · learned poses + Brush**.
  - If it is not installed, choosing it asks once whether to download it (about 9 GB).
  - Declining keeps OOOSplat selected and shows the reason.
- **Install** (`scripts/lingbot_install.py`, the only networked step):
  - Creates an isolated venv from a CPython 3.10–3.12 with pip, under `%LOCALAPPDATA%\SplatVR Studio\lingbot-map`.
  - Installs the exact LING-01 package versions (torch 2.11.0+cu128 and others).
  - Downloads the source archive (SHA-256 `2192df50…`) and extracts only `lingbot_map/` and `LICENSE.txt`.
  - Downloads `lingbot-map.pt`, resumable, 4,632,303,465 bytes, SHA-256 `ee665103…`.
  - Skips the viewer, sky segmentation (`skyseg_batch.onnx`) and FlashInfer.
  - Writes `installed.json` last, with `pip freeze`, so a half-finished install is never reported as ready.
- **Run** (`splatvr_studio.lingbot.run` with `scripts/lingbot_infer.py`), fully offline:
  - `HF_HUB_OFFLINE=1`, `python -I`, and socket connections refused before the model is built.
  - The checkpoint loads with `torch.load(weights_only=True)` and `strict=True`.
  - The bounded streaming cache uses 2 scale frames, a 12-frame window and a keyframe every 4 frames. That was the LING-01 configuration that fit the 16 GB card.
- **Pipeline:**
  - Frames come from the bundled FFmpeg (videos) or are copied (photo sets), up to 400 frames.
  - LingBot-Map produces W2C poses and K. These are converted to Nerfstudio OpenGL C2W, using the camera contract in ADR 0003.
  - Depth with confidence ≥ 1.5 (10 px stride) is unprojected into a *predicted* XYZ/RGB seed.
  - The pinned OOOBrush trains splats with the same steps and resolution as the native presets.
- **Outputs:**
  - Written under `runs/lingbot-<id>/result`: `scene.ply`, `points_predicted.ply`, `result.json` and `exports.json`, with `backend: lingbot-map` and coordinate frame `lingbot-map-prediction`.
  - The result is always marked for review. Scene packaging (COLMAP-aligned only) is disabled for it.
  - Native runs, Continue and resume are untouched.
- **Limits:**
  - Perspective sources only, and one source per run.
  - No 360°: the upstream input pipeline has no equirectangular model.
  - Stop works, Pause stops, and there is no resume.

## Still open (ADR 0003)

Reference-geometry accuracy, long-sequence reliability on Windows, same-stage performance, 360° rigs, a hash-locked wheelhouse (`--require-hashes`), air-gapped install and OS-level egress capture, and an explicit checkpoint redistribution grant. Hybrid (LingBot poses aligned to COLMAP) stays unavailable until pose alignment is validated.
