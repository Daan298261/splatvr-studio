# ADR 0013: Wave 5 Optional Auto-Masking (360° Filmer + Moving People)

## Status

Accepted (2026-12-03, `feat/wave5-auto-masking`).

## Context

OOOSplat already propagates RGBA frames, per-image COLMAP grayscale masks, and ERP cube-face alpha into Brush training, but Wave 4 runs did not generate those masks automatically. Ghost trails from pedestrians and 360° operator/tripod regions still affected SfM and splat loss unless the user supplied hand-made masks.

Wave 5 adds an **off-by-default**, **local-only** masking stage before `generate`, using geometry for the nadir cone and optional **BSD-3 Clause** `torchvision` segmentation in the existing LingBot-Map PyTorch environment.

## Decision

1. **`src/splatvr_studio/masking.py`** — modes `off`, `filmer-cone`, `filmer`, `people`, `both`; ERP nadir cone; optional GPU segmentation with morphological dilation; coverage guardrail at 65%.
2. **`scripts/auto_mask.py`** — CLI for batch masking; can delegate to the LingBot venv when the host interpreter lacks CUDA PyTorch.
3. **`scripts/reconstruct.py` / `scripts/desktop.py`** — extract → mask → generate; pass `--brush-alpha-mode masked`; set `SPLATSTUDIO_BINARY_MASK_ALPHA=1` for ERP cube faces.
4. **`upstream-patches/ooosplat/0008-wave5-auto-masking.patch`** — `generate --brush-alpha-mode`, persist `brushExecutionOptions` on task create, conservative binary alpha threshold in `render_face_rgba_with_lut`.

## Consequences

- **Filmer-cone-only** runs need no LingBot install (NumPy/Pillow only).
- **AI modes** reuse `%LOCALAPPDATA%\SplatVR Studio\lingbot-map\env` (no new downloads when LingBot is present).
- Masking adds an extract pass for masked videos (extra wall time, bounded by frame budget).
- Installer pins `0008` and a rebuilt `splatstudio.exe` SHA-256 in `scripts/stage-installer.py` (preview25 build is coordinator-owned).