# Verification — Preview20 (2026-11-26)

Branch `codex/p1-performance-features` (stacked on `codex/p0-stability-recovery`), Windows 11, i7-14700KF, RTX 5070 Ti 16 GB, 64 GB RAM. All times are CET.

## What is in Preview20
- **Start view and Continue run (APP-03, Taco t360u).** The start view offers *Open existing project…* separately from *New project from sources…*, plus a recent-projects list (last run state per project; double-click or Enter opens one). A project bar shows the loaded project and its last run. If the latest run is paused, stopped, failed or interrupted, the work view shows "Unfinished run", the last stage and percentage, and the original settings, and makes **Continue run** the primary button. That button resumes from the last valid checkpoint using the Preview19 resume validation. At start-up, a "Continue where you left off" card offers the most recent unfinished project. When a run can't continue (sources, settings or engine changed, or the engine can't resume), the app lists the reasons and offers *Start new run* instead. Replacing an unfinished run asks for confirmation first.
- **Visible build id.** The window title and header show `preview20`. This was missed in Preview19.
- **Sources window (SRC-01).** Lists every verified source and adds videos, photos or image folders, or removes selected sources, on an existing project. Sources are re-imported with checksums, and the previous ones are kept in `previous-sources/`.
- **Resource monitor (MON-01).** The header shows live CPU, RAM, GPU, VRAM and free disk, and warns below 20 GB free.
- **INST-02.** The uninstaller removes pure Python bytecode folders, so the same build can be reinstalled.
- **UX-02.** Hints mention photos. `reconstruct.py PROJECT --pause` and `--stop` work from another terminal.
- **Not in this build: PERF-01.** Patch 0002 and ADR 0005 are committed and benchmarked (40 real ERP frames: 206.0 s → 1.84 s, byte-identical faces), but the shipped CLI is still the Preview19 binary (`be9fd5b9…`). The rebuilt binary (`E3DE6C0A…`, built in a separate target folder) is installed and pinned only after the ERP long run that uses the current binary has finished.

## Tests
- `pytest tests`: 133 passed. `es_verify`: PASS (install, format, lint, static analysis, typecheck, unit, integration, contract, build, startup, health, e2e, dependency and secret scans).
- Desktop e2e: 10/10 consecutive green runs. Before, desktop tests failed intermittently (8/20) because each test created a fresh Tcl interpreter; they now share one, as the app does.
- Upstream: 42 panorama tests pass, including two new parallel-conversion tests; clippy clean; patches 0001+0002 apply cleanly on d6ae37b and reproduce the working tree.
- INST-02: with a test build of the real `.iss`, the old script left the folder behind and the same-build reinstall failed (exit 7, "folder occupied"). The new script removes it, and user files and mixed folders are kept.

## Installer
`.verify\installer-preview20\SplatVR-Studio-0.1.0-win-x64-Setup.exe`, SHA-256 `7843185D31C27A335FA454332D3921CA82E369E8E16B51CA4AD355A5700A85AC`.

- Silent install to `%LOCALAPPDATA%\Programs\SplatVR Studio preview20` (exit 0).
- A Python import without `-B` created 12 `__pycache__` folders. Uninstall (exit 0) left no folder behind, and the same-build reinstall succeeded (exit 0). This is INST-02 on the real installer.
- All 2,281 payload files match `payload.json`, with no extra files. The receipt lists patch 0001 only; the CLI is `be9fd5b9…`.
- The Start menu entry `SplatVR Studio preview20` runs `pythonw.exe -B …\desktop.py --installed`.
- The installed app starts with the title "SplatVR Studio preview20", the header "LOCAL PROCESSING · PREVIEW20", live resource values and the start view. Closing it works, and no bytecode is written. Screenshot: `SplatVR-agent\preview20-launch.png`.
- The start view and Continue run were also checked visually on a scratch copy of `kort-stop` (`SplatVR-testdata\ui-continue`) with the real continue check (can continue: yes).

## Limitations
- PERF-01 is not shipped yet (see above). STAB-02, multi-clip 360°, LingBot-Map, the output/backend selector and drag-and-drop are still open.
- Changing sources re-copies all kept sources, so a large video costs its size again. The previous copy stays in `previous-sources/` until the user deletes it. The swap is a few renames, not a single atomic step.
- An image set re-imported through the Sources window records the imported photo names as its originals.
