# Windows MVP acceptance

The Windows build is a local evaluation preview. The Windows desktop import, reconstruction and offline preview are usable. A full MVP release requires the remaining install, hardware, operator and failure-recovery checks in the guide.

| Test | Status | Evidence or condition |
| --- | --- | --- |
| AT-01 Phone video | Local pass | Real 32-second phone segment imported and reconstructed using the installed runtime. Coverage warning retained. |
| AT-02 Moving 360° | Local pass | Physical OmniPhotos capture verified against original frame PTS, spherical and cube poses, connected tracks and distinct PLYs. [Capture evidence](ERP-POC.md) |
| AT-03 Vive/OpenXR | Blocked | No physical Vive detected on the build host. Godot/GDGS headset integration and stereo, track, controller and recenter checks remain open. |
| AT-04 Isolated operation | Open | Browser preview exercised offline. Complete OS-level blocked-network reconstruction and Vive operation with per-process egress evidence remain open. |
| AT-05 Error and retry | Partial | Invalid source, missing engine, rotation-only footage and source checksum failure exercised. Owned process-tree cancellation, GPU OOM and stage resume remain open. |
| AT-06 Reproducibility | Partial | Existing projects can be opened and verified. Completed runs record the source hash, engine hashes and parameters. Stage reuse and settings restoration remain open. |
| AT-07 PLY format | Local pass | Distinct Gaussian and sparse PLY schemas validated. Sparse point PLY is rejected as Gaussian input. |
| AT-08 No-terminal operation | Local pass | Real phone import, reconstruction, progress and preview exercised through the Windows desktop; independent keyboard QA passed. Educator/operator sign-off remains open. [Desktop verification](DESKTOP.md) |
| AT-09 Windows packaging | Partial | Fresh per-user installation tested on the developer host. The project still needs a clean offline Windows system, complete redistribution review and packaged Vive validation. [Installer](INSTALLER.md) |
| AT-10 Local regression checks | Local pass | The local verifier exercises pinned FFprobe, genuine project import and package validation, with separate real native reconstruction evidence. |
| AT-11 Paired scene and sparse exports | Local pass | Phone and physical 360° outputs validated separately against COLMAP/Brush provenance. [Output contract](LOCAL-WORKFLOW.md) |
| AT-12 Viewer portability | Blocked | A paired scene archive can be checked and transferred locally. Headset viewer and a second physical viewer-only PC are still needed. |
| AT-13 Portable reconstruction project | Deferred stretch | Scene transfer is available. Source and native cache reuse between processing PCs remain separate work. |
| AT-14 No AI weights | Partial | Phone and ERP pipelines run with the baseline engines and without optional AI model checkpoints. Clean-host egress observation remains open. |
| AT-15 and AT-16 Optional AI | Deferred | AI restoration and depth remain outside the MVP build. |
| AT-17 Package admission | Local pass for scene ZIP | Hash, version, missing, unknown, traversal and symlink checks exercised. No executable or source entries are accepted. [Scene ZIP](SCENE-PACKAGE.md) |
| AT-18 Unity decision | Deferred | No verified need to depart from the planned Godot/OpenXR viewer. |
| AT-19 Viewer-only headset transfer | Blocked | Physical Vive and separate offline viewer machine required. |
| AT-20 Stakeholder decision | Open | This matrix records the evidence. Release sign-off belongs to the stakeholder. |

Before headset acceptance, pin the viewer and OpenXR runtime versions and install them on the viewer-only PC. Transfer a test scene, open it source-free, check orientation and scale, exercise both controllers and recenter, and record actual CPU/GPU frame timings at the selected refresh.
