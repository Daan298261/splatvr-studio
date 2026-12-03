# Verification — Preview22 (2026-11-26)

Built from `main` at `df2c44e` (PR #1 + PR #4 squashed). Windows 11, i7-14700KF, RTX 5070 Ti 16 GB, 64 GB RAM. All times are CET. CI is off (GitHub billing), so everything below was run locally.

## What is in Preview22
- **LingBot-Map backend (LING-03, ADR 0008).** An optional, offline, perspective-only pose and point backend. It is installed on request into `%LOCALAPPDATA%\SplatVR Studio\lingbot-map`, with a pinned source commit, model revision, checkpoint SHA-256 and requirements, and is trained with the bundled Brush. Its results are marked `coverageNeedsReview`, and scene packaging is disabled for them.
- **Drag-and-drop (UX-03).** Videos, photos and folders can be dropped onto the start and work views. tkdnd 2.10.3 is vendored with its licence.
- **PERF-01 shipped.** The live CLI is `F83884B9…`, with patches 0001–0003.

## Long runs on the dev tree (post-ERP driver)
| Run | Result |
|---|---|
| ERP `4f9d959ae469` (high, equirect, 5 fps) | 448/448 views, 3,329,840 splats, 83,246 sparse points, 15,591,752 ms (about 4 h 20 min), finished 18:19 |
| STAB-02 `kort`, uninterrupted (balanced) | 355.7 s wall; 70 candidate / 42 registered views; 731,169 splats; Brush 185 s for 15,000 steps |
| STAB-02 `kort`, stopped after the step-3000 checkpoint then `--resume` | stopped at 180.9 s; resume 186.9 s (COLMAP reused, Brush `start_iter=3000`, 171 s for 12,000 steps); 718,451 splats; total 367.8 s, against about 537 s for stop plus restart |
| 30 s 360° clip, balanced, 2 fps | 7692.3 s wall; 60/60 views; 3,000,000 splats; 10,426 sparse points; pre-training stages 90 s; panorama-to-cube at most 18 s for 360 faces; Brush 7573 s for 30,000 steps on 360 views |
| Multi-clip 360° (2 clips, fast) | 194.1 s; 60/60 views; 1,000,000 splats; both clips registered, with 375 cross-clip tracks (no revert of 78209a1 needed) |

No PSNR is reported for STAB-02 because the engine doesn't produce one, so the resumed and uninterrupted splat counts are compared instead.

## LingBot-Map first GPU run (`lingbot-kort`, 3 fps, balanced)
- Inference: 59/59 cameras, 129,987 predicted points, peak 6.08 GiB VRAM, 744.1 s, and **no access violation**. Timing is contaminated: another local CUDA app (`strata-poly.exe`, about 12 GB VRAM) was active the whole time, so the run took 3–19 s per frame.
- Brush (15,000 steps, balanced, from LingBot poses and points): the run finished with 59/59 cameras, `scene.ply` with 2,769,304 splats (653.6 MB), `points_predicted.ply` with 129,987 points and `coverageNeedsReview: true`. Wall time for the whole run was 2219.7 s, of which Brush took about 1470 s. That is much slower than the COLMAP path on the same clip (185 s for 731,169 splats), because LingBot seeds 3.8× as many splats and the other CUDA app was still running.
- Fix found: Brush was silent in LingBot runs (no `RUST_LOG`), so the log showed no training progress. It now sets `RUST_LOG=info`, with a test (`40c56e8`).

## Installer
`.verify\installer-preview22\SplatVR-Studio-0.1.0-win-x64-Setup.exe`, SHA-256 `4BCFA142E4631BBB9FBA92DE4F684D6FC6039AC839A15386B8F76F2B1C118C32` (233,403,132 bytes), built from `df2c44e`. All installed checks below ran on this build.
- Silent side-by-side install to `%LOCALAPPDATA%\Programs\SplatVR Studio preview22` (exit 0).
- All 2,298 payload files match `payload.json`, with no extra files. Patches 0001–0003 are in the receipt and the CLI is `F83884B9…`.
- tkdnd 2.10.3 loads in the installed runtime, and `lingbot.status()` reports ready.
- Drop harness (installed app code and runtime): the drop target registers and the hint shows. `my clip.mp4` (a path with a space) reaches the pending sources, and `notes.txt` is refused with a warning.
- The Start menu entry runs `pythonw.exe -B …\desktop.py --installed`. The window title is "SplatVR Studio preview22" and the header shows "LOCAL PROCESSING · PREVIEW22" with the live resource monitor and the drop hint. It closes cleanly and leaves no `__pycache__`. Screenshot (app window only): `SplatVR-agent\preview22-launch.png`.
- **Timed end-to-end 360° run with the installed build** (installed runtime, app code and backend; new project imported from a copy of the 15 s clip `clip-a.mp4`; equirectangular, fast, 2 fps): exit 0 in 149.2 s wall (native 137.2 s), 30/30 views, 1,000,000 splats and 1,911 sparse points. This is a fast-quality check of the installed path. The balanced 30 s timing above comes from the dev tree.
- **Stop and resume with the installed build** (`kort`, balanced, 3 fps): the run was stopped 20 s after the step-3000 checkpoint (exit 75, status stopped, 178.9 s). `--resume` finished with exit 0 in 169.0 s, and `brush.log` shows `start_iter=3000` (Brush restarted from 3000, not 0): 42/70 views and 712,428 splats. The total of 347.9 s is about the same as an uninterrupted run (355.7 s).
- **LingBot-Map through the installed app code** (`app\splatvr_studio\lingbot.py` from the install, `kort`, 1 fps, fast): status ready. Inference took 103.7 s (peak 4.64 GiB) and produced 20/20 cameras, 44,764 predicted points and 1,213,689 splats, with 222.1 s wall in total and no access violation. This build doesn't have the `RUST_LOG` fix yet, so its Brush training was silent in the log, as expected.

## Limitations
- A real Explorer OLE drag wasn't automated. The drop handler was driven through tkdnd's own event path.
- LingBot runs export only at the final step, so a stopped LingBot run restarts training instead of resuming.
- The access violation seen once in a CPU load test didn't reproduce: three CPU reruns and one GPU run were clean.
