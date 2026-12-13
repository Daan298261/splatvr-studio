# ADR 0015 — Wave 6B bicubic ERP LUT and optional enhance stack

**Status:** Accepted (2026-12-03, `feat/wave6b-optional-ai`).

## Decision

1. Stack **`0010-wave6b-bicubic-erp-lut.patch`** on `0001…0009`: Catmull-Rom bicubic ERP sampling when `SPLATSTUDIO_DETAIL_SHARPNESS=ultra` (16-tap fixed-point LUT, cache `reshoot-v4` tag).
2. Add offline **`colmap_cameras.bin` intrinsic scaling** and CLI **`--enhance-frames`** (default off). Full spandrel deblur/SR remains opt-in with **local weight files** only (no runtime downloads).
3. Ship **`aliked_colmap.py`** / **`gsplat_backend.py`** as import preflight stubs in the first Wave 6B land; full offline embeds follow in [ADR 0016](0016-wave6b-ai-embeds.md).

## Consequences

- Installer pins: patch `0010` + rebuilt `splatstudio.exe`.
- Ultra ERP cache keys change (`reshoot-v4`); stale `reshoot-v3` faces are reconverted automatically.
- Follow-up ADR 0016 embeds NAFNet/RealESRGAN weights, implements the LightGlue SQLite importer, and documents the gsplat/`nvcc` blocker.