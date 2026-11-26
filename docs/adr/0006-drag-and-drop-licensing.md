# ADR 0006 — Drag-and-drop: licensing and offline bundling

**Status** Accepted (licence check, 2026-11-26). Integrated for Preview22 (UX-03, approved by Taco 2026-11-26).

## Context
The P0 brief allows drag-and-drop of sources into the desktop app only if it can be bundled offline under a compatible licence. Tk has no native file drop on Windows, so the usual route is the tkdnd Tcl extension, loaded through the `tkinterdnd2` Python wrapper.

## Findings
- **tkdnd** (Georgios Petasis; Mac portions by Kevin Walzer): Tcl/BSD-style terms. Use, copying, modification and redistribution for any purpose are allowed, provided the copyright notices are kept and the licence text is included verbatim in any distribution. No fee or written agreement is needed. Source: https://github.com/petasis/tkdnd/blob/master/license.terms
- **tkinterdnd2 0.7.0**: MIT (PyPI classifier), published as the pure wheel `tkinterdnd2-0.7.0-py3-none-any.whl` (SHA-256 `f93d4f5ad439648ba1673f15db3e271cdd08f075c87f43553ffcdde4e634a717`). The wheel includes the compiled tkdnd **2.10.3** binaries (`tkdnd/win-x64/libtkdnd2.10.3.dll`; earlier text said 2.9.x, which was wrong), so no download is needed at runtime. Source: https://pypi.org/project/tkinterdnd2/
- Both licences are compatible with redistribution in the SplatVR installer.

## Decision
Drag-and-drop may be added by bundling the hash-pinned wheel into the installer runtime (no runtime download), with `license.terms` and the MIT notice added to the payload licences. The app keeps working without it: if the extension fails to load, drop targets are simply not registered and the Browse buttons stay.

## Implementation (Preview22)
- `src/splatvr_studio/dnd.py` loads tkdnd straight through Tcl (`package require tkdnd`); the tkinterdnd2 Python wrapper is not used or shipped. It looks in the installed `app/vendor/tkdnd` first, then in a development install of the wheel. If loading fails, no drop target is registered.
- `scripts/stage-installer.py` checks the wheel's SHA-256, extracts only `tkinterdnd2/tkdnd/win-x64/*` (DLL and Tcl scripts, no `.lib`) into `app/vendor/tkdnd`, and adds `app/vendor/licenses/tkinterdnd2-LICENSE.txt` (MIT, from the wheel) and `app/vendor/licenses/tkdnd-license.terms` (verbatim from petasis/tkdnd, hash-pinned in the repo under `licenses/`). The receipt records the wheel version and hash; `payload.json` hashes every extracted file.
- Main window: dropped sources start a new project, or (after a confirmation) are added to the open project. Sources window: dropped sources are added. Unsupported files are named and skipped. Paths come from `tk.splitlist`, so spaces are safe.
- Verified: tkdnd 2.10.3 loads in CPython 3.11.9 / Tk 8.6 on Windows x64; desktop tests replay tkdnd's `<<Drop>>` command with a folder name containing a space.

## Before shipping
- Verify the bundled tkdnd binary loads in the shipped CPython 3.11.9 / Tk 8.6 runtime on Windows x64.
- Record the wheel and DLL hashes in `scripts/stage-installer.py` and the payload receipt.
- Test drops of files, folders and paths with spaces (use `tk.splitlist`), plus refusal of unsupported files, both in the installed app and in a network-denied install.
