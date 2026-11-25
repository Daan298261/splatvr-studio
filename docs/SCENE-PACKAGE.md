# Checksummed scene ZIP

In the desktop app, select **Package scene** after a successful reconstruction. The ZIP contains two PLY files and a versioned JSON manifest. The manifest records counts, SHA-256, compatibility with COLMAP-aligned Gaussian PLY readers, and the coordinate frame. The Gaussian and sparse files use identical arbitrary-scale COLMAP world coordinates.

The archive carries scene data only. The source video, cache, native logs, application executables and preview code remain in the original project or installed app. A validated Godot/OpenXR launcher remains a separate deliverable.

```powershell
python -m splatvr_studio pack-scene 'D:\Case\runs\run-id\result' 'D:\Transfer\scene.zip'
python -m splatvr_studio unpack-scene 'D:\Transfer\scene.zip' 'D:\Review\Validated scene'
```

`unpack-scene` publishes the new folder only after validating the exact entry names, regular stored file members, manifest version, both schemas, vertex counts, and all asset hashes. Existing output is preserved. Hashes verify consistency and do not authenticate origin.

The installed runtime round-tripped the Temple2 package from a separate folder. The real package SHA-256 was `edbf908a5f6430c8e31bdcdb71b22ff5840c7b84b45ab457e432f83222958ffd`. Independent QA matched the restored PLY counts and hashes and checked a corrupted copy and an occupied destination. The phone package also passed locally. See the [acceptance matrix](MVP-ACCEPTANCE.md) for headset-specific checks.
