# Root Cause Analysis: 2026-11-26 360° ERP High-Quality Run Timeout & `INPUT_CHANGED` Failure

**Date:** 2026-11-26  
**Affected Project:** `C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam` (read-only original)  
**Affected Runs:** `584cfb2f0577` (1800 s timeout) and `e3b4c1627657` (4 s `INPUT_CHANGED`)  
**Installed/Repo Versions:** Preview 17 / Preview 18 (`be8f220`), pinned OOOSplat `d6ae37b46d507f67889a8da66070ae7f69556769`

---

## 1. Executive Summary

1. **Primary Failure (`584cfb2f0577`) — Hard 1800 s Wrapper Timeout + Temp Scratch Deletion:**  
   `scripts/reconstruct.py::run_native` invoked `splatstudio.exe` via `subprocess.run(..., timeout=1800)`. The 89.5 s 3840×1920 equirectangular (ERP) clip at 5 FPS / `high` quality was healthy and actively slicing cubemap training faces when the 1800 s wall-clock timer expired (`CreationTime` 10:53:11 → `LastWriteTime` 11:23:11). `TimeoutExpired` terminated only the direct child process (not the process tree), and exiting `TemporaryDirectory(prefix="svr-", dir=scratch_root)` deleted `%LOCALAPPDATA%\Temp\svr-8itbasbu`, destroying all completed frames, features, matches, and sparse COLMAP checkpoints.
2. **Secondary Failure (`e3b4c1627657`) — Projection Selection Mismatch Reported as `INPUT_CHANGED`:**  
   Four seconds after starting with default UI settings (`--video-projection perspective`), `splatstudio.exe` rejected `R0010001.MP4` with `外部进程执行失败：INPUT_CHANGED`. The clip embeds spherical ERP metadata (`confirmedErp: true`), and OOOSplat's `pipeline/inputs.rs::projection()` explicitly returns `SplatError::Process("INPUT_CHANGED")` when `d.confirmed_erp && item.projection == Perspective`.
3. **Other Fixed Timeouts Identified:**  
   `scripts/reconstruct.py` capped `collect-poc-exports.py` at `timeout=360`, and `scripts/collect-poc-exports.py` capped `colmap.exe model_converter` at `timeout=120` and `build-poc-preview.py` at `timeout=90`. On large/high-resolution scenes (millions of splats, large PLY SHA-256 + base64 HTML bundling), these fixed caps can fail legitimately active exports.

---

## 2. Evidence for Run `584cfb2f0577`

### 2.1 Source & Project Metadata

Inspected `project.json` in `C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\project.json`:
- `schemaVersion`: `1`
- `source.relativePath`: `source/R0010001.MP4`
- `source.sha256`: `5bcf47facfc3e41614fcec85bc8687f11a668058c4eb378fd06572c334f5ab19`
- `capture`: `3840 × 1920`, `h264`, `89.519144 s`, `frameRate: 241740000/8056723` (~30.00 FPS), `rotationDegrees: 0`
- `history[0]`: `source-imported` at `2026-11-26T09:51:16.867208+00:00` (10:51:16 CET)

### 2.2 Native Log & Timing Evidence

- File: `C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\runs\584cfb2f0577\native.log`
- `CreationTime`: `2026-11-26 10:53:11` (local CET)
- `LastWriteTime`: `2026-11-26 11:23:11` (local CET) — **exact delta = 1800.0 s**
- `Length`: `111,062` bytes
- Head lines confirm GPU & settings:
  - `0.00% Created: 已启用 NVIDIA GeForce RTX 5070 Ti（驱动 610.88，Compute Capability 12.0）`
  - `7.00% ProbingVideo: 视频 89.5 秒 · 30.00 FPS · 3840×1920`
  - `7.00% PlanningFrames: 预计提取 448 帧（目标 5.00 FPS，候选池 2686 帧 / 最高约 30.00 FPS）`
  - `20.00% ExtractingFrames: 已提取 448 帧`
- Tail lines show active, healthy progress right up to termination:
  - `62.32% TrainingSplats: 正在准备训练图片：全景帧 182/448，六面图片 1095/2688`
  - Zero error messages from `splatstudio.exe`, `colmap.exe`, `ffmpeg.exe`, or `brush_app.exe`.
- `%LOCALAPPDATA%\SplatStudio\project-index.json` tail entry records the ephemeral native project created for this run:
  - `id`: `2314e141-42c2-419f-a645-bcd2b1176b92`
  - `path`: `C:\Users\daanv\AppData\Local\Temp\svr-8itbasbu\native\20261126-105314_R0010001_2314e141`
  - Directory `svr-8itbasbu` no longer exists because `scripts/reconstruct.py` wrapped the entire run in `with TemporaryDirectory(prefix="svr-", dir=scratch_root)`.

### 2.3 Code Path Responsible

In `scripts/reconstruct.py` (pre-fix):
- `run_native()` line 42: `subprocess.run(..., timeout=1800, ...)`
  1. Raises `subprocess.TimeoutExpired` at 1800 s wall-clock regardless of active progress.
  2. Python's `subprocess.run` on `TimeoutExpired` terminates only the direct `splatstudio.exe` process, leaving any child subprocesses unmanaged.
  3. The exception exits `with TemporaryDirectory(prefix="svr-", dir=scratch_root)`, deleting `native` and all intermediate checkpoints (`frames`, `colmap/database.db`, `colmap/authoritative`, `panorama-training`).
  4. The failed run itself (`584cfb2f0577`) cannot be resumed because its native artifacts were purged.

### 2.4 System & Windows Event Log Ruled Out

Checked `System` and `Application` logs between `2026-11-26 10:50:00` and `11:30:00` and host power/memory/disk state:
- No application crash (`Application Error` / `Windows Error Reporting`), no `nvlddmkm`/GPU TDR, no `Kernel-Power` sleep/hibernate transition, and no disk errors.
- Only unrelated `System` `Netwtw14` event `5010` Wi-Fi adapter driver warnings occurred during that interval.
- `powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE`: `Current AC Power Setting Index: 0x00000000` (never sleeps on AC).
- Host memory & disk at inspection time: `~20.0 GiB` free physical RAM (`63.78 GiB` total) and `136.59 GiB` free on `C:`.

---

## 3. Evidence for Run `e3b4c1627657` (4-Second `INPUT_CHANGED`)

- File: `C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\runs\e3b4c1627657\native.log`
- `CreationTime`: `2026-11-26 10:51:24`, `LastWriteTime`: `2026-11-26 10:51:28` (4 s duration, 8 s after `source-imported` in `project.json`).
- Exact contents (41 bytes): `外部进程执行失败：INPUT_CHANGED`
- Root cause:
  1. `scripts/desktop.py` defaults the **Projection** combobox to `"Perspective (standard video)"` (`perspective`) on project open/import, even when `erp_available` is `True`.
  2. `R0010001.MP4` embeds spherical ERP metadata (`confirmedErp: true`, `supportedErp: true` as reported by `splatstudio.exe generate --inspect`).
  3. In OOOSplat `src-tauri/src/pipeline/inputs.rs::projection()` (lines 920–922):
     ```rust
     if d.confirmed_erp && item.projection == Perspective {
         return Err(SplatError::Process("INPUT_CHANGED".into()));
     }
     ```
     formatted via `SplatError::Process` (`src-tauri/src/error.rs:35`) as `外部进程执行失败：INPUT_CHANGED`.
  4. Approximately 1 minute 43 seconds later (10:53:11), the operator re-ran with `360° (stitched ERP)` selected (`584cfb2f0577`), passing admission and progressing to 62.32% before hitting the 1800 s wrapper timeout.

---

## 4. Windows Path-Length Empirical Check

`TemporaryDirectory` in `%LOCALAPPDATA%\Temp` had originally been chosen to avoid long Windows paths. Testing on this Windows 11 host (`HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 0`):
- `ffmpeg.exe` succeeded with a 315-character image path.
- `colmap.exe` (`feature_extractor`) succeeded at 249–254 characters, but **failed (exit code 1)** at 310 characters (`Check failed: database_parent_path.empty() || ExistsDir(database_parent_path)`).
- OOOSplat appends up to ~150 characters beneath `--projects-root` (e.g., `<YYYYMMDD-HHMMSS_name_id8>\work\panorama-training\images\...`). Therefore, storing native work project-locally at `<project>\cache\native\` is safe when `len(str(native_root)) <= 105`, and deeper projects require a short durable work root (e.g. `%LOCALAPPDATA%\SplatVR\work\<project-id>`) recorded in the manifest and never auto-deleted on failure.

---

## 5. Reproduction Commands

```powershell
# 1. Inspect timestamps and tails of the two failed runs (read-only)
Get-Item "C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\runs\584cfb2f0577\native.log" |
  Select-Object FullName,Length,CreationTime,LastWriteTime
Get-Content "C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\runs\584cfb2f0577\native.log" -Tail 10
Get-Content "C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\runs\e3b4c1627657\native.log"

# 2. Check Windows System/Application events around 10:50-11:30
Get-WinEvent -FilterHashtable @{LogName='System','Application'; StartTime='2026-11-26 10:50:00'; EndTime='2026-11-26 11:30:00'} |
  Where-Object { $_.LevelDisplayName -in @('Error','Critical','Warning') }

# 3. Inspect R0010001.MP4 ERP detection and reproduce the 4s INPUT_CHANGED rejection (temp root only)
$backend = "$env:LOCALAPPDATA\Programs\SplatVR Studio preview18\backend"
& "$backend\src-tauri\target\debug\splatstudio.exe" --engine-dir "$backend\engines" generate --inspect `
  --video-projection perspective "C:\Users\daanv\Downloads\SPLATVR videos\Projects\mijkenbroek 3e 360\360cam\source\R0010001.MP4"
```

---

## 6. Follow-up (Preview19)

- The fixed timeouts are gone. Native runs are supervised by activity (CPU, I/O, log output) inside a Job Object, so an owner crash stops the whole native tree.
- Native work lives in durable project-local storage (or a short work root for long paths) and is never deleted on failure. Interrupted runs can be resumed (ADR 0004).
- The desktop selects 360° by default for 2:1 sources, which removes the `INPUT_CHANGED` mistake from run `e3b4c1627657`.
- A copy of the same clip and settings ran past the 1800 s point, survived two forced crashes and resumed each time without redoing finished stages. See [VERIFICATION-PREVIEW19.md](VERIFICATION-PREVIEW19.md).

