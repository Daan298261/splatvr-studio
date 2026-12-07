# Portable camera poses for Vive export

Copy the complete published `result` directory to another local directory or machine before using **Export Vive Scene ZIP** or **Export SteamVR Folder**. A move of the folder is sufficient; do not copy hidden reconstruction caches or point an export at another project's camera model. The recorded camera height is still required to convert scene units to meters.

New OOOSplat and Spirula results retain a byte-exact, independently copied authoritative `images.bin`; new LingBot-Map v1/v2 results retain their validated `transforms.json`. Both are included before atomic publication. `exports.json.cameraPoses` records the fixed filename and format, count of real cameras, source-world identity and SHA-256 digest. The exporter checks those against the pose file and the COLMAP native model digest where applicable. A missing, corrupt or incompatible declared pose file is an error, not a reason to search another run or invent a metric scale.

Historical COLMAP exports can still be exported on the original project only if the matching, completed SplatVR attempt, native task, project-specific work root and authoritative pose checksum all verify. A resumed attempt must have reciprocal resume links back to the original work root. This is read-only and does not change the original result, cache or PLY. A detached older result without an independently verified pose file needs regeneration or verified recovery on its original machine.

Authenticated Gemini 4 Neon Medium wrote the unified diff for portable COLMAP publication/verification and the compact insertion for shared LingBot publication via Google's official Antigravity CLI. The local review added fixed provenance and resume lineage, negative tests and verification. Only relevant source/trace were shared; no footage or project data were sent. No camera/model/license settings, preview defaults, or reconstruction quality presets were changed.

## Verification

The 59-frame perspective fixture was submitted to each normal shared backend. Both exports consume *only* a separate copy of the published result folder; the test does not point at the native cache. Validation checks matching camera count and SHA-256, preserves the original and copied source PLY, and exercises the real Vive ZIP/unpack and SteamVR folder paths. This is not a physical headset test.
