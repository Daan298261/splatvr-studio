# SplatVR Studio agent instructions

Follow the global Daan298261/engineering-standards instructions and the SplatVR Studio Requirements & Implementation Guide v1.2. Work on a topic branch and read PROGRESS.md and BACKLOG.md before changes.

- Keep engine invocations in adapters, project IO in project modules and CLI/UI logic in entry points. Keep manifests versioned and paths relative. Preserve upstream source until a reviewed ADR establishes a need to change it.
- Invoke trusted local tools with separate arguments and bounded timeouts. Retain original media, preserve previous output, publish complete artifacts atomically, and cancel only owned process trees.
- Runtime is offline-only. No external HTTP/DNS, telemetry, updates, cloud processing, login, CDN, or runtime dependency/model downloads. Prefer local IPC and restrict any local service to loopback. Keep source and diagnostics local.
- Pin upstream binaries and audit the complete redistribution chain before packaging. Use the supplied local verifier and genuine media and subprocesses. Require actual artifacts and physical Vive evidence where applicable. Test failure recovery and record exact commands and versions.
- Update BACKLOG.md and PROGRESS.md with evidence at each milestone. Keep AI restoration, depth and Unity deferred.
