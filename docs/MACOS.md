# macOS preview candidate

Target: native arm64 on Apple Silicon with macOS 15 or later, from the same
SplatVR source as the Intel preview. This is a local development preview, not a
signed or self-contained download. See [the Intel build](MACOS-INTEL.md) for
x86_64. Do not copy Windows binaries into the macOS runtime.

The reconstruction default is OOOSplat: CPU COLMAP for camera poses and Brush on
Metal for Gaussian training. The desktop selector lists the same backends as
Windows. LingBot-Map v1/v2 need an NVIDIA CUDA GPU and fail closed on Mac.
Spirula runs only when a local `spirula` binary is present. Vive headset viewing
stays on a Windows PC; Mac can still export the Vive package.

## Prepare the Mac (build-time internet only)

Use a native Python 3.11+ with Tk 8.6+, Xcode command-line tools, Rust/Cargo, Node 24, and
Homebrew with ccache installed. Keep all checkouts on a normal local path, not an iCloud
placeholder or symlinked directory. The script does not reset or modify Homebrew itself.

```bash
git clone https://github.com/ooolabdev/ooosplat.git "$HOME/ooosplat-splatvr-mac"
git -C "$HOME/ooosplat-splatvr-mac" switch --detach d6ae37b46d507f67889a8da66070ae7f69556769
bash scripts/prepare-macos-engine.sh "$HOME/ooosplat-splatvr-mac"
python3 -m venv .venv-mac
.venv-mac/bin/python -m pip install numpy==2.4.6 pillow==13.0.0
PYTHONPATH=src .venv-mac/bin/python scripts/build-macos-app.py "$HOME/ooosplat-splatvr-mac" "$HOME/SplatVR-mac-preview" --build-number 8
open "$HOME/SplatVR-mac-preview/SplatVR Studio.app"
```

The default build copies the prepared backend into the app. `--reference-local`
keeps the older layout that points at the exact local Python and engine used to
build it. The app does not download components when launched. Preferences are in
`~/Library/Application Support/SplatVR`; project data stays in your project.

Apple Silicon engines cannot be produced on an Intel Mac. Rebuild this preview
on a native arm64 machine from the same source revision.

## Native acceptance before calling it a release

1. Run the engine health command printed by preparation, verify arm64 with `file`,
   record checksums and verify a normal Finder launch.
2. With the Mac offline, import a local moving perspective clip and turn on both outputs
   and offline preview. Verify nonempty, valid Gaussian and sparse XYZ/RGB PLYs, matching
   export hashes and the browser preview actually rendering.
3. Repeat with moving, stitched 2:1 360-degree footage. Record timing and coverage, then
   validate both VR exports on their intended Windows viewer. Do not reuse the Windows
   Ultra estimate as a Mac estimate.
4. Stop and resume a job, ensuring no owned subprocess continues and earlier results
   survive. Check double-click launch after copying the app folder on the same Mac.
5. For distribution, review all bundled licenses, pin actual macOS binaries, sign and
   notarize a self-contained DMG. This local build script does not distribute engine binaries.
