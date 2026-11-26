# ADR 0006 — Drag-and-drop: licensing and offline bundling

**Status** Accepted (licence check, 2026-11-26). Integration is planned, not shipped.

## Context
The P0 brief allows drag-and-drop of sources into the desktop app only if it can be bundled offline under a compatible licence. Tk has no native file drop on Windows, so the usual route is the tkdnd Tcl extension, loaded through the `tkinterdnd2` Python wrapper.

## Findings
- **tkdnd** (Georgios Petasis; Mac portions by Kevin Walzer): Tcl/BSD-style terms. Use, copying, modification and redistribution for any purpose are allowed, provided the copyright notices are kept and the licence text is included verbatim in any distribution. No fee or written agreement is needed. Source: https://github.com/petasis/tkdnd/blob/master/license.terms
- **tkinterdnd2 0.7.0**: MIT (PyPI classifier), published as the pure wheel `tkinterdnd2-0.7.0-py3-none-any.whl` (SHA-256 `f93d4f5ad439648ba1673f15db3e271cdd08f075c87f43553ffcdde4e634a717`). The wheel includes the compiled tkdnd 2.9.x binaries for Windows x64, so no download is needed at runtime. Source: https://pypi.org/project/tkinterdnd2/
- Both licences are compatible with redistribution in the SplatVR installer.

## Decision
Drag-and-drop may be added by bundling the hash-pinned wheel into the installer runtime (no runtime download), with `license.terms` and the MIT notice added to the payload licences. The app keeps working without it: if the extension fails to load, drop targets are simply not registered and the Browse buttons stay.

## Before shipping
- Verify the bundled tkdnd binary loads in the shipped CPython 3.11.9 / Tk 8.6 runtime on Windows x64.
- Record the wheel and DLL hashes in `scripts/stage-installer.py` and the payload receipt.
- Test drops of files, folders and paths with spaces (use `tk.splitlist`), plus refusal of unsupported files, both in the installed app and in a network-denied install.
