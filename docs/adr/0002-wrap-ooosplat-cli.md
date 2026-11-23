# ADR 0002 — Wrap the OOOSplat CLI

**Status** Provisional Phase 0 decision.

OOOSplat exposes health, probe, plan, extract and generate through its splatstudio CLI. Its native CLI calls the same pipeline modules as the desktop app. An out-of-process adapter allows SplatVR to reuse those modules and isolate version-specific arguments and outputs. Pin the observed source revision and test the adapter against actual artifacts.

A fork could reuse the desktop workflow and PlayCanvas preview. It would also inherit default-on analytics, update code, a release-time telemetry check, private project storage and the UI maintenance surface. The headless command does not start the desktop lifecycle. Prove egress behavior on the shipped binary before release. Reconsider a minimal fork only if the headless integration cannot meet a required contract and upstream changes are impractical.

Phase 0 import invokes FFprobe directly to restrict admission to the local MOV/MP4 demuxer and keep Rust/Tauri out of the development utility's runtime. The final desktop stack stays subject to the reconstruction and hardware gates.
