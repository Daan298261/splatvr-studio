# Intel macOS reconstruction preview

An experimental native x86_64 route for macOS 15 or later. This does not install
or translate the Apple Silicon release. Camera poses use CPU COLMAP, and Brush
must prove Gaussian training on a Metal GPU; a Metal device listing alone does
not prove Brush compatibility. LingBot and Spirula are intentionally disabled.

## Build locally

You need Python 3.11+ with Tk 8.6+, Xcode command-line tools, Cargo, Node 24 and
Pixi 0.86.0. Download the standalone x86_64-apple-darwin Pixi executable from
[its release](https://github.com/prefix-dev/pixi/releases/tag/v0.86.0), verify its
published SHA-256, and make it executable. The preparation script verifies the
digest again. Only build-time package downloads are needed. Do not initialize
Pixi in your shell or alter system ownership or permissions.

```bash
git clone https://github.com/ooolabdev/ooosplat.git "$HOME/ooosplat-splatvr-intel"
git -C "$HOME/ooosplat-splatvr-intel" switch --detach d6ae37b46d507f67889a8da66070ae7f69556769
git clone --branch ooo-v1.0.0 https://github.com/ooolabdev/OOOBrush.git "$HOME/brush-splatvr-intel"
bash scripts/prepare-macos-intel-engine.sh \
  "$HOME/ooosplat-splatvr-intel" "$HOME/brush-splatvr-intel" "$HOME/Downloads/pixi-x86_64-apple-darwin"
python3 -m venv .venv-mac-intel
.venv-mac-intel/bin/python -m pip install numpy==2.4.6 pillow==13.0.0
PYTHONPATH=src .venv-mac-intel/bin/python scripts/build-macos-app.py \
  "$HOME/ooosplat-splatvr-intel" "$HOME/SplatVR-Intel-preview"
open "$HOME/SplatVR-Intel-preview/SplatVR Studio.app"
```

The preview references its installed local Python and native runtime. Keep those
paths in place. The engine is not signed/notarized or bundled for redistribution.
Build verification requires a genuine perspective reconstruction, followed
separately by real 360° footage, offline preview and VR export tests. No native
Vive or SteamVR operation is promised on macOS. This preview does not replace
any Windows or Apple Silicon setup.
