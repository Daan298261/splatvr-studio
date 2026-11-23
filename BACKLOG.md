# Requirements backlog

Priority is execution order within Phase 0, followed by the guide's P0/P1/P2. Update status and evidence in the same commit as completed work. POC success is conditional on AT-01–04, AT-07, AT-11 and the stakeholder decision in AT-20.

| ID | Priority / status | Guide trace | Acceptance criteria |
|---|---|---|---|
| ZERO-01 | P0 / VERIFIED locally | §4, §5, §11, §17 | Record reviewed repositories, actual CLI and license constraints, pinned OOOSplat SHA, wrapper ADR, build instructions and a clean topic branch. |
| ZERO-02 | P0 / VERIFIED locally | FR-001–003, NFR-005/006, AT-10 | Real MP4/MOV import creates a relative-path manifest with source checksum and real probe metadata; corrupt or missing input creates no project; duplicate destination is preserved. Windows verifier passes. |
| POC-01 | P0 / IN DEVELOPMENT | FR-005–009, AT-01/07 | Run the pinned Windows chain on an original moving phone recording. Record image registration and training evidence, validate the Gaussian PLY and open its actual desktop preview. |
| POC-02 | P0 / PLANNED | FR-002/013, AT-02 | Reconstruct a moving ERP recording. Prove synchronized frame/tile IDs, same pose for camera directions at each instant, meaningful translated path, connected poses and valid Gaussian PLY. Compare 360extractor only if needed. Also exercise stationary-panorama warning and feasibility of dual-fisheye. |
| EXP-01 | P0 / IN DEVELOPMENT | FR-008, NFR-009, AT-07/11 | Export validated Gaussian PLY and a distinct finite RGB XYZ cloud sourced from the real COLMAP sparse points, with counts and frame transform. Run for phone and 360 projects; reject plain XYZ/RGB PLY as Gaussian input. |
| POC-03 | P0 / BLOCKED | FR-010, NFR-008, AT-03 | Pin Godot/GDGS Raster. Open validated splat on physical HTC Vive/SteamVR/OpenXR and prove stereo, headset tracking, both controllers, recenter and CPU/GPU frame times at selected refresh. |
| POC-04 | P0 / PLANNED | §10, AT-20 | Record tested hardware and all POC evidence. Stakeholder signs a go/no-go decision with limitations and scope. |
| APP-01 | P0 / PLANNED | FR-001–004, NFR-003/007/012, AT-06/08 | Windows 11 x64 user imports MP4/MOV or JPEG/PNG folder through picker/drop, sees metadata and capture warnings, confirms 2D/ERP/dual-fisheye and selects Quick/Balanced/Quality. Finish normal flow without terminal using keyboard navigation and readable progress. |
| APP-02 | P0 / PLANNED | FR-003/005–007/012, NFR-004–006, AT-05/06 | Provide local typed adapter commands, frozen plans, versioned manifests, stage cache, logs, doctor and retries. Test timeout, OOM, termination and resume; invalidate stale outputs and cancel only owned processes. |
| PIPE-01 | P0 / PLANNED | FR-005–007, AT-01/02/10 | Real fixtures demonstrate frame quality filtering/dedup, registered pose diagnostics, local GPU training, reliable progress and safe project outputs. Insufficient parallax, disconnected poses and invalid output are actionable. |
| VR-01 | P0 / PLANNED | FR-009/010/019, NFR-008/012, AT-03 | Local desktop preview and headset readiness/launch work. Physical Vive passes stereo, teleport, snap turn, recenter, scale/origin and navigation tests with frame-time report, quality downshift and desktop mirror. |
| EXP-02 | P0 / PLANNED | FR-019, AT-12/17/19 | Export versioned hashes, relative paths, viewer compatibility and explicit axes/handedness/scale/start pose. Transfer to a viewer-only offline PC. Validate assets before launching; reject corrupt, missing, escaping or unsupported contents. |
| QA-01 | P0 / PLANNED | FR-011, NFR-001/002/010/011, AT-04/09/14 | Build and air-gap install on clean Windows with pinned tools, licenses and local assets. Repeat phone and 360 runs and Vive viewing. Record zero external app-owned DNS/HTTP, verify disconnect during job, no model dependency, and retained project data after uninstall. |
| DOC-01 | P0 / PLANNED | §10 M6, AT-08/20 | Publish educator/operator help, capture advice, exact versions and notices, evidence matrix and known issues. Have an instructor/student complete the no-CLI journey and record blockers. |
| POST-01 | P1 / PLANNED | FR-014/015 | Local deterministic masks and non-destructive cropping/orientation/floor-scale reset preserve source and coordinate provenance. Verify mask/view alignment on fixtures. |
| POST-02 | P1 / PLANNED | FR-016/017 | Import compatible Gaussian PLY without training. Export SOG/SPZ only after selected local viewers verify format, scale, orientation and render compatibility. |
| PORT-01 | P1 / PLANNED | FR-020, AT-13/17 | Export/import checksum-verified portable ZIP with settings, poses, safe caches, explicit source inclusion and safe archive extraction. Transfer offline and resume or explain checkpoint incompatibility. |
| LAB-01 | P2 / DEFERRED | FR-018, §13.1 | Separate scope approval and representative benchmarks for each fusion, annotation, educational measurement or dynamic-scene feature. |
| AI-01 | P2 / DEFERRED | FR-021, AT-14/15 | Only after approval, benchmark optional local SR against immutable baseline, validate intrinsics and seams, and show safe fallback with missing weights. |
| AI-02 | P2 / DEFERRED | FR-022, AT-14/16 | Only after approval, validate local Small checkpoint terms, relative-depth calibration, confidence masks and diagnostic fallback with baseline unchanged. |
| AI-03 | P2 / DEFERRED | FR-022, §16 | Require verified depth-aware trainer and aligned fusion before enabling dense cloud; record quality, geometry and resource metrics. |
| UNITY-01 | P2 / DEFERRED | §15.4, AT-18 | Require signed educational need and real headset comparison; otherwise record skipped and keep Unity out of MVP. |

MVP release requires AT-01–12, AT-14, AT-17 and AT-19. AT-13 is a stretch goal. AT-15/16 apply if AI is enabled. AT-18 records the Unity decision. AT-20 records the stakeholder gate.
