# Changelog

## Unreleased
- Bootstrapped from engineering-standards v1.0.2 (2026-11-23).
- Added offline MP4/MOV import, reproducible Windows wheel builds and a real-media verification workflow.
- Audited and exercised the pinned OOOSplat CLI and documented open 360, export, offline and Vive gates.
- Preview19 (P0 stability): replaced the fixed 30-minute native timeout that killed long ERP runs at 62.32% with activity-based supervision (Job Object, CPU/IO/log activity, hang detection), keep-awake power requests, durable project-local checkpoints, Resume, Pause after a safe checkpoint, Stop, run history and cache set-aside. Adds a minimal native `resume` CLI patch (ADR 0004). RCA: docs/RCA-2026-11-26-erp-timeout.md.
