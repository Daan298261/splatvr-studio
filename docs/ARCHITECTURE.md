# Architecture

The Phase 0 tool uses Python 3.11 and local FFprobe. The CLI dispatches to projects.py, which copies a local MP4/MOV to staging, calls media.py to probe it, hashes the copied bytes, and publishes the whole project together. The staged project sits next to its destination on the same volume. A failed probe leaves no published project.

Manifest v1 stores the source hash, POSIX relative source path, dimensions, frame rate, duration, rotation, FFprobe version and UTC history. Pipeline stages and outputs start empty. Projection is unclassified. This is the SplatVR contract. Upstream artifacts must be translated at the adapter boundary.

The planned Windows Tauri/React desktop UI uses typed local IPC to a Rust orchestrator. The first reconstruction adapter invokes the pinned OOOSplat headless CLI, sharing its existing FFmpeg/COLMAP/OOOBrush engine chain. Own setup, stage plans, progress, cancellation, validation, logs and recovery at the integration boundary. Use Windows job objects for process-tree control. Keep dependency installation outside runtime.

The export boundary produces Gaussian PLY from Brush and a separate RGB XYZ PLY from the COLMAP sparse model. Store provenance and the transform between their coordinate frames. The desktop preview and standalone Godot/GDGS/OpenXR viewer consume validated outputs independently of training. SteamVR and drivers are local prerequisites. Benchmark native spherical reconstruction before adopting 360extractor. The desktop architecture remains provisional until the POC gates pass.
