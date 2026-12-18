# ADR 0017 — gsplat CUDA Toolkit (nvcc) capability path

**Status:** Accepted (2026-12-18, `cursor/cuda-nvcc-gaps-0f51`).

## Context

ADR 0016 shipped offline enhance + ALIKED/LightGlue embeds. On VRPC, `gsplat==1.5.3` installs as a pure-Python wheel; CUDA ops stay disabled without `nvcc` or a matching prebuilt cu128 wheel. Torch in the LingBot venv is `2.11.0+cu128` on an RTX 5070 Ti (`sm_120`). Upstream gsplat wheels at docs.gsplat.studio do not publish `pt211cu128` / `cp311` / Windows builds for this stack. Pip `nvidia-cuda-nvcc-cu12` on Windows ships `ptxas` only (no `nvcc.exe`), so a real CUDA Toolkit remains required.

## Decision

1. **Operator toolkit** — Customer/dev machines that want gsplat CUDA ops install **NVIDIA CUDA Toolkit 12.8** (`nvcc` matching `torch.version.cuda`). MSVC Build Tools (VS 2022 x64, `vcvars64`) are required to compile the extension.
2. **Detection** — `gsplat_backend.resolve_nvcc()` / `cuda_home()` look beyond `PATH`: `CUDA_HOME` / `CUDA_PATH`, `C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA\v*`, and `%LOCALAPPDATA%\SplatVR Studio\cuda-toolkit`.
3. **Provisioner** — `scripts/wave6b_ai_install.py` still installs packages when nvcc is absent (fail-closed). When nvcc is present, it keeps `gsplat==1.5.3` (`--no-deps` so LingBot `torch==2.11.0+cu128` is not replaced), applies Windows build patches, and JIT-compiles CUDA ops under `CUDA_HOME`; clear warnings if `cl.exe` is missing.
4. **Windows build patches** (`scripts/patch_gsplat_windows.py`, applied by `wave6b_ai_install.py`) — (a) rename `bool small` → `bool small_` in torch’s `CUDACachingAllocator.h` (rpcndr.h `#define small char`); (b) drop GCC-only `-Wno-attributes` from gsplat’s `_backend.py` on MSVC; (c) load a warm `gsplat_cuda.pyd` via `_import_module_from_library` so runtime does not need `cl.exe`. Re-apply after torch/gsplat reinstalls.
5. **Product default** — Brush Ultra remains the default trainer. Even with CUDA ops loaded, the MCMC + Bilateral Grid trainer CLI stays unwired (exit 2 with an explicit message).
6. **VRPC evidence (2026-12-18)** — Assembled CUDA Toolkit 12.8.1 (`nvcc` V12.8.93) under `%LOCALAPPDATA%\SplatVR Studio\cuda-toolkit` from the official local installer (SHA-256 `19392bbf…`); MSVC 14.44 via vcvars; JIT built `gsplat_cuda.pyd`; `gsplat_backend.cuda_ops_available()` True; `rasterization` importable on RTX 5070 Ti / torch `2.11.0+cu128`. System-wide Program Files install still needs interactive UAC.

## Consequences

- Machines without CUDA Toolkit keep the preview28 fail-closed behaviour with clearer errors.
- Machines with Toolkit 12.8 + MSVC can enable real gsplat CUDA ops after `wave6b_ai_install.py`.
- No new OOOSplat patch; no redistribution of the CUDA Toolkit inside the SplatVR installer (license / size).

## Alternatives considered

| Option | Why rejected |
|--------|----------------|
| Embed CUDA Toolkit in installer | NVIDIA EULA + multi-GB payload; out of scope for offline Studio redistributable |
| Prebuilt gsplat cu128 wheel | Not published for torch 2.11 + cp311 + sm_120 Windows |
| pip `nvidia-cuda-nvcc-cu12` alone | Windows wheel lacks `nvcc.exe` |
