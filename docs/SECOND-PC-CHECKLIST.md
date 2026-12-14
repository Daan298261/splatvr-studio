# Clean-Host, Viewer-Only PC, and Physical Vive Acceptance Checklist

This checklist provides concise, reproducible steps to close the remaining Windows MVP acceptance gates (**AT-03**, **AT-04**, **AT-09**, **AT-12**, **AT-14**, **AT-17**, and **AT-19**). See [MVP-ACCEPTANCE.md](MVP-ACCEPTANCE.md) for current gate statuses and [VIVE-HEADSET.txt](VIVE-HEADSET.txt) for the operator Vive launch guide.

> **Current status:** None of the clean-host, observed-egress, second-PC viewer-only, or physical HTC Vive checks below have been executed yet. Record exact versions, commands, outputs, and pass/fail results when running this checklist.

## 1. Clean offline processing host (AT-04, AT-09, AT-14)

Use a separate Windows 11 x64 PC with a Vulkan-capable GPU, **no** repository checkout, **no** system Python/Node, and **no** optional AI weights installed.

1. **Copy installer and test clips offline** (USB drive) to a local folder outside `%LOCALAPPDATA%\Programs` (for example `C:\SplatVR-Eval\`). Verify the installer SHA-256:
   ```powershell
   Get-FileHash C:\SplatVR-Eval\SplatVR-Studio-0.1.0-win-x64-Setup.exe -Algorithm SHA256
   ```
2. **Isolate the host and start egress observation:**
   - Disconnect Ethernet/Wi-Fi (or block outbound traffic for the test profile via Windows Defender Firewall with logging enabled at `%SystemRoot%\System32\LogFiles\Firewall\pfirewall.log` and/or capture with `pktmon` / Process Monitor).
   - Record the isolation method and log path.
3. **Install per-user offline:**
   - Run `SplatVR-Studio-0.1.0-win-x64-Setup.exe` with no network attached.
   - Confirm installation succeeds into `%LOCALAPPDATA%\Programs\SplatVR Studio <BuildId>` without elevated privileges and without any download prompt.
   - Verify installed files against `payload.json` using the bundled Python runtime:
     ```powershell
     $app = "$env:LOCALAPPDATA\Programs\SplatVR Studio <BuildId>"
     & "$app\runtime\python.exe" -c "import hashlib, json, pathlib; root = pathlib.Path(r'$app'); files = json.loads((root / 'payload.json').read_text())['files']; bad = [p for p, h in files.items() if hashlib.sha256((root / p).read_bytes()).hexdigest() != h]; assert not bad, bad; print(f'OK: {len(files)} files matched')"
     ```
4. **Run baseline phone and 360° reconstructions without AI weights (AT-09, AT-14):**
   - Launch **SplatVR Studio** from the Start menu (no terminal).
   - Confirm no LingBot-Map or neural-masking weights exist under `%LOCALAPPDATA%\SplatVR Studio`.
   - Import and reconstruct a perspective phone clip and a stitched 2:1 ERP 360° clip into case folders outside `%LOCALAPPDATA%\Programs` (for example `C:\SplatVR-Cases\`).
   - Open each published `preview.html` offline in Chrome/Edge and exercise zoom, orbit, Shift-drag pan, WASD/Q/E, and `R` reset.
   - Verify disconnect-mid-job: keep networking off across the entire run and confirm no stall, retry loop, or network error dialog occurs.
5. **Export transfer artifacts (source-free):**
   - From a completed run, export:
     - **Package scene…** (`scene.zip`)
     - **Package for Vive…** (`vive.zip`, with recorded camera height in `150–180` cm)
     - **Save Vive folder…** (`SplatVR-Room`)
   - If `SplatVR-Room\viewer\Godot.exe` is absent, copy `$app\viewer\godot\Godot.exe` into `SplatVR-Room\viewer\Godot.exe` (or note `SPLATVR_GODOT` on the Vive PC).
6. **Verify uninstall and project retention (AT-09):**
   - Record SHA-256 hashes of the case manifests and exported PLYs in `C:\SplatVR-Cases\`.
   - Uninstall SplatVR Studio via Windows Settings -> Installed apps.
   - Confirm `%LOCALAPPDATA%\Programs\SplatVR Studio <BuildId>` is removed (including `__pycache__`) and all case files in `C:\SplatVR-Cases\` retain identical SHA-256 hashes.
7. **Inspect egress log (AT-04, AT-14):**
   - Confirm **zero** app-owned outbound DNS queries or HTTP/TCP connections from `python.exe`, `pythonw.exe`, `splatstudio.exe`, `colmap.exe`, `brush`, `ffmpeg.exe`, `ffprobe.exe`, or `Godot.exe`.

## 2. Portable-scene transfer and admission on a viewer-only PC (AT-12, AT-17, AT-19)

Use a **second** offline Windows 11 x64 PC with an attached HTC Vive, Steam, and SteamVR, and **no** SplatVR reconstruction source videos, photos, or native caches.

1. **Transfer only exported artifacts** (`scene.zip`, `vive.zip`, `SplatVR-Room`) via USB drive to `C:\SplatVR-Viewer-Eval\`.
2. **Confirm source-free transfer:**
   - Verify `scene.zip` contains only `scene-package.json`, `scene.ply`, and `points_sparse.ply`.
   - Verify `vive.zip` contains only `vive-scene.json` and `scene.ply`.
   - Verify `SplatVR-Room` contains no `.mp4`, `.mov`, `.jpg`, `.png`, or reconstruction cache directories.
3. **Verify package admission (AT-17) if the SplatVR CLI/runtime is present on a check station:**
   ```powershell
   python -m splatvr_studio unpack-scene C:\SplatVR-Viewer-Eval\scene.zip C:\SplatVR-Viewer-Eval\unpacked-scene
   ```
   - Confirm exit code `0`, matching `scene.ply` and `points_sparse.ply` SHA-256 hashes, and rejection (non-zero exit, no partial folder published) when unpacking into an occupied destination or when a byte in `scene.ply` is altered in a copied test ZIP.

## 3. Physical HTC Vive / OpenXR session (AT-03, AT-04, AT-12, AT-19)

> **Code prerequisites (audited in `viewer/godot/`):** Before running a formal AT-03 pass, confirm that the code lane has resolved the audited viewer gaps: `godot_viewer.prepare_project()` copying `openxr_action_map.tres`, `vive_room.gd` enabling `get_viewport().use_xr = true` when OpenXR initializes, HTC Vive wand recenter/controller bindings (original Vive wands lack `ax_button`), and left-hand/teleport controls if required by the acceptance run.

1. **Record station configuration:**
   - Windows 11 version & build (`winver` / `Get-ComputerInfo OsName, OsVersion, OsBuildNumber`)
   - GPU model & Vulkan driver version (`nvidia-smi` or Device Manager)
   - SteamVR version & confirmation that **SteamVR** is the active OpenXR runtime (SteamVR Settings -> OpenXR)
   - Godot executable version & SHA-512 (pinned `Godot_v4.3-stable_win64.exe.zip`) and GDGS plugin version (`3.3.0`, Raster backend, Forward Plus)
   - Headset model (original HTC Vive) & two Lighthouse base stations powered and tracking
2. **Isolate network and start egress logging** (same method as Section 1, step 2).
3. **Launch the transferred room:**
   - Double-click `C:\SplatVR-Viewer-Eval\SplatVR-Room\Open-in-SteamVR.bat` (with `viewer\Godot.exe` present or `SPLATVR_GODOT` set).
   - Confirm "SplatVR Room" registers in SteamVR and opens without network access.
4. **Verify and record each physical Vive criterion:**
   - [ ] **Stereo rendering:** Left and right eyes render cleanly in the headset with no eye swap, black screen, or severe culling artifacts.
   - [ ] **6-DOF Lighthouse tracking:** Translation and rotation match physical head movement smoothly with both base stations active.
   - [ ] **Orientation and metric scale:** Floor aligns with `Y = 0`, scene is upright (`viewerRotationZ: 180` / Y-up metres), and eye height matches `captureHeightM` in `scene\vive-scene.json`.
   - [ ] **Both controllers:** Left and right Vive controllers track in-scene and respond to configured bindings (record exact buttons tested, e.g. snap turn, teleport, recenter).
   - [ ] **Recenter:** Triggering recenter (controller binding and/or keyboard `R`) resets origin and yaw cleanly without drifting or flipping the room.
   - [ ] **Sustained frame timings:** Enable SteamVR **Display Performance Graph** / **Frame Timing** (SteamVR -> Developer -> Advanced Frame Timing) and record sustained CPU ms, GPU ms, reprojection ratio, and effective FPS at **90 Hz** (11.1 ms frame budget) over at least 60 seconds of movement.
   - [ ] **Zero observed egress:** Inspect the firewall/capture log and confirm zero outbound DNS/HTTP requests from `Godot.exe` or `Open-in-SteamVR.bat`.

## 4. Evidence record template

| Field | Value / Evidence path |
| --- | --- |
| Date & operator | |
| Installer BuildId & SHA-256 | |
| Clean processing PC (OS / GPU / driver) | |
| Viewer-only Vive PC (OS / GPU / driver / SteamVR / OpenXR) | |
| Godot & GDGS versions | |
| Network isolation method & egress log path | |
| Processing PC results (phone + 360° + uninstall) | |
| Transfer & admission results (`scene.zip` / `vive.zip` / `SplatVR-Room`) | |
| Physical Vive results (stereo / tracking / controllers / recenter / scale / 90 Hz CPU & GPU ms) | |
| Known blockers or deviations | |
| Stakeholder AT-20 decision | Pending |
