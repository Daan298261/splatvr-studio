# Windows offline installer preview

The Windows x64 installer is for local evaluation. It installs per user, includes its own isolated Python and Tcl/Tk runtime, and carries the pinned headless OOOSplat engines, local preview and upstream notices. It does not need the repository, a system Python, Node or a setup download at runtime. Windows 11, a compatible GPU with a local Vulkan driver, and a local WebGPU browser for preview are host prerequisites. HTC Vive viewing requires separate OpenXR viewer acceptance.

Open SplatVR Studio from Start. Store case projects outside the application directory. If you uninstall the app, setup removes installed application files while case directories remain in the locations you selected.

## Build

Prepare the Windows environment in the README, the pinned upstream engines and its locked local npm dependencies. The packager uses the official x64 CPython 3.11.9 installation underlying the repository virtual environment, Node v24.14.0 and a local Inno Setup 6 compiler. It builds the SplatVR viewer from the local OOOSplat checkout and verifies the exact validated executable, viewer and engine hashes. A native rebuild with different bytes requires a reviewed update to the pins before it can enter the payload.

```powershell
.\scripts\build-installer.ps1 -Upstream 'D:\Engines\ooosplat'
```

Drag-and-drop needs the hash-pinned tkinterdnd2 wheel in `.verify/vendor` (one download at build time, never at runtime): `python -m pip download tkinterdnd2==0.7.0 --no-deps --only-binary=:all: -d .verify/vendor`. Staging extracts only its Windows x64 tkdnd build and adds the tkdnd and tkinterdnd2 licence texts under `app/vendor/licenses` (ADR 0006).

Wave 5 filmer-cone masking needs hash-pinned Windows x64 wheels for NumPy 2.4.6 and Pillow 12.3.0 in the same folder: `python -m pip download numpy==2.4.6 pillow==12.3.0 --only-binary=:all: --platform win_amd64 --python-version 311 --no-deps -d .verify/vendor`. Staging unpacks them into `runtime/Lib/site-packages` and records their licence texts under `app/vendor/licenses` (ADR 0013).

The output contains an installer, its SHA-256 file, and the installed-file inventory. Choose a new `-OutDir` when retaining an earlier build. A fresh staging directory is used for every build. Running the command uses local inputs only. The unsigned installer uses its fixed local application directory and rejects an occupied directory or an existing installation identity. Use a distinct `-BuildId` for side-by-side testing.

## Included notices and distribution scope

The installation includes the upstream Apache 2.0 notices, PlayCanvas MIT notice, Python license, COLMAP dependency license inventory, NVIDIA CUDA terms, Brush notices and FFmpeg LGPL/GPL texts. The NVIDIA license is displayed by the interactive installer. Driver and SteamVR files are not shipped. See the installed `backend/licenses/THIRD_PARTY_NOTICES.txt` and `backend/engines/colmap/BUNDLED-COMPONENTS.json`.

The installer is evaluated locally. External distribution still requires confirming complete corresponding sources and build instructions for the exact FFmpeg/COLMAP dependencies, applicable NVIDIA and Microsoft redistribution obligations and OS trust policy. The pinned NVIDIA terms are included under the installed COLMAP licenses. [FFmpeg licensing checklist](https://www.ffmpeg.org/legal.html)

## Local acceptance evidence

The final local Setup is `.verify/release/SplatVR-Studio-0.1.0-win-x64-Setup.exe` with SHA-256 `5e9af3098d703ee29ee4a008d26b5050ce28f9d90cc270976b4c6f2edf03eb16` and size 232,737,671 bytes. All 2,272 installed payload hashes matched. ES-REVIEW APPROVE by /root/workflow_review. ES-QA PASS by /root/workflow_qa for installer integrity, bundled Python/Tk isolation, shortcut configuration and real archive admission. Controlled installs rejected an alternate occupied destination and a repeat of the same build ID.

On Windows 11 Pro build 26300 with RTX 5070 Ti and driver 610.88, an earlier local build from the same pinned native engines reconstructed the phone segment in run `c33fbe6d9b1a` and the physical Temple2 ERP clip in run `c5ea2dad6534`. The phone registered 19/115 views and exported 58,677 splats and 1,085 sparse points. Temple2 registered 52/52 and exported 569,227 splats and 12,411 sparse points. Both browser previews rendered offline. The isolated test install was uninstalled and the six external case manifests and PLYs retained their SHA-256 hashes. Logs and test receipts are under `%TEMP%\svr-installed-acceptance`.
