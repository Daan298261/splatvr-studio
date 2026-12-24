# macOS preview candidate

Target: native arm64 on Apple Silicon with macOS 15 or later. This is a local development
preview, not a signed or self-contained download. This page documents Apple Silicon. See [the separate Intel build](MACOS-INTEL.md) for x86_64. Do not copy Windows binaries into the macOS runtime.

The first reconstruction backend is OOOSplat: CPU COLMAP for camera poses and Brush on Metal
for Gaussian training. The same project format, source admission, outputs, checkpoint
validation and offline HTML viewer are used. LingBot v1/v2 and Spirula are deliberately
unavailable in the Mac selector until their native runtimes are verified. No claim is made
about speed or quality parity. Export for a separate Windows Vive PC is distinct from running
a headset on macOS, which is not supported by this preview.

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
PYTHONPATH=src .venv-mac/bin/python scripts/build-macos-app.py "$HOME/ooosplat-splatvr-mac" "$HOME/SplatVR-mac-preview"
open "$HOME/SplatVR-mac-preview/SplatVR Studio.app"
```

The app points to the exact local Python and engine used to build it. Keep those in place.
It does not download components when launched. Use the Browse buttons; drag and drop is
not required. Advanced masking is off by default and has not been validated on Mac.
Preferences are in `~/Library/Application Support/SplatVR`; project data stays in your project.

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

No macOS render, native package or hardware acceptance has been recorded yet.
