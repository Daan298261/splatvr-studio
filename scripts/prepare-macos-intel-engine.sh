#!/bin/bash
# Native Intel build. All runtime components stay local to the checkout.
set -euo pipefail
[[ "$(uname -s):$(uname -m)" == "Darwin:x86_64" ]] || {
  echo "Run this on an Intel Mac." >&2; exit 1;
}
version="$(sw_vers -productVersion)"
[[ "${version%%.*}" -ge 15 ]] || { echo "macOS 15+ required." >&2; exit 1; }
[[ $# == 3 ]] || {
  echo "Usage: $0 <clean pinned OOOSplat> <clean pinned Brush> <verified Pixi executable>" >&2
  exit 2
}
repo="$(cd "$(dirname "$0")/.." && pwd -P)"
ooo="$(cd "$1" && pwd -P)"
brush="$(cd "$2" && pwd -P)"
pixi="$(cd "$(dirname "$3")" && pwd -P)/$(basename "$3")"
[[ "$(shasum -a 256 "$pixi" | cut -d ' ' -f 1)" ==   c502b51a5360e90601e841280d0fa2342bd61f507218424859517509c941d319 ]] || {
  echo "Expected the verified Pixi 0.86.0 Intel executable." >&2; exit 2;
}
[[ "$(git -C "$ooo" rev-parse HEAD)" == d6ae37b46d507f67889a8da66070ae7f69556769 ]]
[[ "$(git -C "$brush" rev-parse HEAD)" == 866a7d65b4d6a591ba0d52a88f8b20ea3465c1e5 ]]
[[ -z "$(git -C "$ooo" status --porcelain --untracked-files=no)" ]]
[[ -z "$(git -C "$brush" status --porcelain --untracked-files=no)" ]]
for tool in cargo clang git node npm shasum; do command -v "$tool" >/dev/null; done
runtime="$ooo/engines/macos/x86_64"
mkdir -p "$runtime"
cp "$repo/installer/macos-intel/pixi.toml" "$repo/installer/macos-intel/pixi.lock" "$runtime/"
"$pixi" install --locked --manifest-path "$runtime/pixi.toml"
export CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 MACOSX_DEPLOYMENT_TARGET=15.0
(
  cd "$brush"
  cargo build --locked -p brush-cli --bin brush-cli
)
prefix="$runtime/.pixi/envs/default"
install -m 755 "$brush/target/debug/brush-cli" "$prefix/bin/brush_app"
cd "$ooo"
for patch in "$repo"/upstream-patches/ooosplat/*.patch; do
  git -c apply.ignoreWhitespace=change apply --check "$patch"
  git -c apply.ignoreWhitespace=change apply "$patch"
done
npm ci --no-audit --no-fund
npm run build
node "$repo/scripts/build-offline-viewer.mjs" "$ooo" "$ooo/.cache/html-viewer"
# Tauri automatically loads its macOS packaging overlay, whose arm64 bundle
# resources do not belong in this CLI-only Intel build. Remove just those
# resource entries via JSON Merge Patch; retain the shared offline viewer.
TAURI_CONFIG="$(node - <<'NODE'
const config = require('./src-tauri/tauri.macos.conf.json');
const resources = Object.fromEntries(
  Object.keys(config.bundle.resources)
    .filter((path) => path.startsWith('../engines/macos/arm64/'))
    .map((path) => [path, null]),
);
process.stdout.write(JSON.stringify({ bundle: { resources } }));
NODE
)" cargo build --locked --manifest-path src-tauri/Cargo.toml --bin splatstudio
for binary in "$prefix/bin/"{colmap,ffmpeg,ffprobe,brush_app} src-tauri/target/debug/splatstudio; do
  /usr/bin/lipo "$binary" -verify_arch x86_64
done
src-tauri/target/debug/splatstudio --engine-dir "$prefix" health
