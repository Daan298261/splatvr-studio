# ADR: a registry for local reconstruction backends

## Decision

Use an adapter registry, rather than a data-storage repository, for processing
engines. The Desktop Backend control and the reconstruction CLI share the
registry and typed request in `scripts/reconstruct.py`. Each adapter owns its
availability, options and execution. Auto is the default in Desktop and CLI.
On Windows, Auto prefers Spirula for perspective splat runs when its separately
installed executable is available. It picks OOOSplat for stitched 360-degree
input, masking, point-cloud-only output, resume or unavailable Spirula. LingBot
stays opt-in and the unvalidated hybrid stays disabled. OOOSplat
continues to own its existing checkpoint and offline workflow. For LingBot,
RGB-only skips Brush and still identifies the points as predicted.

Spirulae-Splat uses the same verified source staging, frame extraction and COLMAP
camera registration as OOOSplat. It hands COLMAP's authoritative reconstruction
and the matching images to a headless local Spirula subprocess. The legacy native
engine may briefly start Brush before the existing sparse-stage stopping hook
terminates the owned process tree; Brush output is never used for an external
trainer run. The same collector validates and publishes Gaussian PLY, aligned
COLMAP XYZ/RGB PLY and, optionally, the offline HTML viewer. Failed runs never
replace previous results. The external executable hash is recorded in result
and checkpoint provenance.

## Setup and usage

- Build the specified [gukai330/spirulae-splat fork](https://github.com/gukai330/spirulae-splat)
  at `8e3ab77d154f9a96cea1547f10988aca9f60c165` with the Vulkan CLI enabled (follow
  its build prerequisites; the patented codec option is not needed). The
  adapter understands this fork's numbered checkpoint output and newer
  Spirula Studio's flat output. For the latter it requires a completed final
  step and verifies an identity world-to-train transform before export.
- Put the trusted Windows executable in
  `%LOCALAPPDATA%\SplatVR Studio\spirula\spirula.exe`,
  or set `SPLATVR_SPIRULA_EXE` to an absolute, regular local path.
  No executable is downloaded by SplatVR and no GPL-3.0 binary is bundled.
  The process runs with its web viewer disabled.
- In the desktop app select **Spirulae-Splat (experimental)**. On the CLI, run
  `python scripts/reconstruct.py PROJECT --upstream OOOSPLAT --backend spirula --outputs both --preview`.
- First release: perspective video and photos, not stitched ERP/360,
  masking or pause/resume. Choose OOOSplat for those. RGB-only requests do
  not need the Spirula executable. The selected trainer is shown before the run. No automatic fallback after training starts.

## Verification

On Windows with an RTX 5070 Ti, the official Spirula Studio Vulkan
`v2026.11.27` release (commit `59da73c039f73fa58474fbc633d0f11d8786b05c`)
completed a one-clip perspective run (`--quality fast --fps 3 --outputs both --preview`):
59/59 views, 80,603 Gaussian splats and 14,227 COLMAP RGB points. The repo's
offline preview test rendered the scene with WebGPU and exercised navigation
and reset, with no external requests or page errors. This is not a 360 or
Vive test. The requested fork was also built and GPU-verified: 59/59 views, 40,666 Gaussian splats,
12,617 RGB points and a passing offline WebGPU preview. See PROGRESS for hashes and runs.
