#!/bin/bash
# Build-time only; no GUI or remote services are needed during reconstruction.
set -euo pipefail
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "Use an Apple Silicon Mac with macOS 15 or newer." >&2; exit 1
fi
version="$(sw_vers -productVersion)"
[[ "${version%%.*}" -ge 15 ]] || { echo "macOS 15 or newer required." >&2; exit 1; }
[[ $# == 1 ]] || { echo "Usage: $0 <clean pinned OOOSplat checkout>" >&2; exit 2; }
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
backend="$(cd "$1" && pwd -P)"
cd "$backend"
commit=d6ae37b46d507f67889a8da66070ae7f69556769
if [[ "$(git rev-parse HEAD)" != "$commit" || -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "Use a clean detached OOOSplat checkout at $commit." >&2; exit 2
fi
for tool in brew cargo ccache clang node npm xcode-select; do
  command -v "$tool" >/dev/null || { echo "Install the build tool $tool first." >&2; exit 2; }
done
xcode-select -p >/dev/null
# Upstream's manifest does not lock a distributed macOS archive at this revision.
# Build and validate the native payload using upstream's build-time verification mode.
bash scripts/build-engines-macos.sh
archive="$(node -p "require('./engines/manifest.macos.json').distribution.archiveName")"
OOOSPLAT_ENGINE_BUILD_VERIFY=1 OOOSPLAT_MACOS_ENGINE_ARCHIVE="$backend/dist-engines/$archive" bash scripts/verify-engines-macos.sh
for patch in "$repo"/upstream-patches/ooosplat/*.patch; do
  git apply --check "$patch"
  git apply "$patch"
done
npm ci
npm run build
node "$repo/scripts/build-offline-viewer.mjs" "$backend" "$backend/.cache/html-viewer"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 MACOSX_DEPLOYMENT_TARGET=15.0
cargo build --locked --manifest-path src-tauri/Cargo.toml --bin splatstudio
src-tauri/target/debug/splatstudio --engine-dir "$backend/engines/macos/arm64" health
