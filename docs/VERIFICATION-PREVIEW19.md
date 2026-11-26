# Preview19 verification (P0 stability and recovery)

Date: 2026-11-26 (Europe/Amsterdam). Host: VRPC, Windows 11 x64, RTX 5070 Ti, 64 GiB RAM.
Branch `codex/p0-stability-recovery` from Preview18 `be8f220`. Engine: OOOSplat `d6ae37b` with the
`resume` patch (ADR 0004), splatstudio.exe SHA-256 `be9fd5b9…`.
All runs used copies under `C:\Users\daanv\Documents\Projects\SplatVR-testdata`. Original media and the
Mijkenbroek project were only read, never changed.

## Automated gates

| Check | Result | Evidence |
|---|---|---|
| pytest (unit, integration, contract, e2e) | PASS, 114 tests | `.venv\Scripts\python.exe -m pytest tests -q` |
| es_verify (format, lint, types, tests, build, startup, dependency and secret scans) | PASS | `.verify\report.json` |
| Regression test per fix | PASS | see the "Regression tests" column below |

## Real-engine matrix

| # | Scenario | Result | Evidence |
|---|---|---|---|
| 1 | ERP 360°, High, 5 fps (copy of R0010001.MP4) passes the old 30-minute kill point | PASS | run `ecdd71aea9ab` started 12:26:39, was healthy at 13:00:41 (62.57 %, 1213/2688 faces). Preview18 died at 62.32 % / 1800 s |
| 2 | Owner process killed mid-run (crash): native tree stops, run can be resumed | PASS | Job Object kill-on-close stopped splatstudio, COLMAP and Brush. Run marked interrupted |
| 3 | Resume after crash skips finished stages | PASS | `d6fc3ebde36a` (13:02:13) went straight to 60 %, reused converted faces, finished conversion about 13:23 |
| 4 | Second crash during Brush training, then resume | PASS (resume) / RUNNING (completion) | killed 13:27:49 at 2580/45000 steps. Resume `4f9d959ae469` (13:59:02) went straight to training in seconds. Brush restarts training at step 0 (no mid-training checkpoint) |
| 5 | Keep-awake power request during a run | PASS | CallNtPowerInformation(SystemExecutionState) 0x1 (ES_SYSTEM_REQUIRED) during the run, 0x0 after |
| 6 | Pause after safe checkpoint, then Resume (kort.mp4, balanced, both outputs) | PASS | pause requested at 51.74 %, took effect 31 s later. Resume completed in 341 s, 42/70 registered (same as Preview18), 16,497 points, 732,384 splats |
| 7 | Stop, then Resume (kort.mp4, fast) | PASS | stop at 53.13 % took effect within 1 s. Resume `fee5bfc89f99` (from `78340ed0183d`) completed in 138.8 s, 42/70 registered |
| 8 | Point-cloud-only skips Gaussian training | PASS | `5bc0a348d195`: 198.8 s versus 397 s for both outputs in Preview18 (`85db09fb1c3c`), 42/70 registered, 16,836 points, `gaussianTraining: skipped` |
| 9 | Photo folder input (39 JPGs, fast) | PASS | `482c30c6b772`: 138.5 s, 20/39 registered, 3,041 points, 122,212 splats |
| 10 | Mixed video and photo folder (kort.mp4 + 29 PNGs, recursive, one duplicate, one odd-size photo) | PASS after fix | first attempt failed with the engine's resolution-mismatch error. After the split fix, `d0a9fa9204c1`: 303 s, 88/88 registered (59 video, 29 photos), 33,572 points, 563,393 splats, both sources aligned |
| 11 | Corrupt photo rejected without creating a project | PASS | import refused, no project folder left behind |
| 12 | Engine messages in English | PASS | 2458/2458 real log lines translated. Unknown lines fall back to an English notice |
| 13 | Installer builds, installs side by side, Start menu opens Preview19 | PASS | see "Installer" below |

## Installer

- File: `.verify\installer-preview19-final\SplatVR-Studio-0.1.0-win-x64-Setup.exe`, 232,783,688 bytes, SHA-256 `0636d5ca633ec5dae8e9aa4122468d81d911e8b25e9e6fc9a770951a41e1de9b`, built from `59ce7c4`.
- Silent per-user install to `%LOCALAPPDATA%\Programs\SplatVR Studio preview19`. Preview12, 13, 15, 17 and 18 stay installed.
- Start menu group "SplatVR Studio preview19". Its shortcut runs `preview19\runtime\pythonw.exe … preview19\app\scripts\desktop.py --installed`.
- All 2,279 payload files listed in `payload.json` match their SHA-256 after install.
- Opening projects with the installed runtime works for a mixed project (shows the photo left out by the size split) and a video project.
- Uninstalling the trial Preview19 build removed its files and Start menu entry and left Preview18 intact. Python bytecode left by a manual smoke import (run without `-B`) stayed behind, and the installer's "folder occupied" guard then refused to reinstall until the folder was moved aside. Normal launches use `-B` and leave no bytecode. Follow-up: INST-02.
- Launch smoke test from the Start menu shortcut: the window opened and responded, and showed the Preview19 controls (Add image folder, Pause, Stop, Resume, Run history, RGB point cloud and Gaussian splats choices).

## Not run, and why

| Scenario | Reason |
|---|---|
| Locking Windows during a run | Would lock Taco's screen while he works. The power request it relies on is verified (row 5). Taco can test by pressing Win+L during a run |
| Reboot during a run and resume after | Needs Taco's consent to reboot VRPC |
| `powercfg /requests` listing | Needs an elevated prompt |
| Disk full, out of memory | Not safely reproducible on Taco's working machine |
| HTC Vive viewing | No Vive attached |
| Clean offline machine install | No second machine available |
| ERP High run to completion | Running at the time of writing (row 4). About 80 minutes of training expected |

## Known limitations

- Resume continues the interrupted run. There is no restart from a chosen stage, and changing settings starts a new run.
- Brush training has no mid-training checkpoint, so an interruption during training restarts training (earlier stages are kept).
- One project is either perspective or 360°. Mixing both kinds in one project is not supported.
- `--image-order` (needed above 100 photos) applies to every image set in the run.
- Photos are grouped into sets by exact resolution. A photo with no other photo at the same size is left out and listed in the project summary.
- 360° panorama conversion uses about 5 % CPU (single-threaded in the engine). Parallelising it is P1 work.
- The command-line tool has no external pause. Pause is available in the desktop app.
