# ADR 0016 — Wave 6B offline AI embeds (enhance, ALIKED/LightGlue, gsplat)

**Status:** Accepted (2026-12-13, `cursor/wave6b-ai-embeds-99ea`).

## Decision

1. **Enhance weights** — Pin and stage offline `NAFNet-REDS-width64.pth` (MIT) and `RealESRGAN_x2plus.pth` (BSD-3) under `.verify/vendor/enhance-models` and `%LOCALAPPDATA%\SplatVR Studio\enhance-models`. Installer embeds them when the build cache is provisioned (`scripts/wave6b_ai_install.py`). Runtime never downloads.
2. **`enhance_frames.py`** — Real spandrel pass via LingBot venv worker (`_enhance_worker.py`): deblur / conservative 2× SR blend / both, plus analytical `cameras.bin` scaling.
3. **`aliked_colmap.py`** — Full COLMAP SQLite importer using `kornia.feature.ALIKED` + `kornia.feature.LightGlue` (no separate `lightglue` PyPI package). Feature checkpoints are provisioned into torch hub / `feature-models` at install time; importer sets `HF_HUB_OFFLINE=1`.
4. **`gsplat_backend.py`** — Detect real CUDA ops (not just the pure-Python wheel). On VRPC, `gsplat==1.5.3` installs but CUDA ops stay disabled without `nvcc` / matching cu128 wheel → fail closed; Brush Ultra remains default. Follow-up: [ADR 0017](0017-gsplat-cuda-toolkit.md) closes the toolkit path when CUDA 12.8 + MSVC are present.

## Consequences

- preview28 installer grows by ~337 MiB when enhance weights are embedded.
- Operators run `python scripts/wave6b_ai_install.py` once after LingBot install to refresh venv packages + caches.
- No new OOOSplat patch (0010 remains tip).
- gsplat CUDA ops require a host CUDA Toolkit; see ADR 0017.
