# ADR 0001: Adopt the engineering standards framework

- Status: accepted
- Date: 2026-11-23

## Context
The owner requires every project to prevent, detect and learn from defects automatically.

## Decision
This repository was bootstrapped from `engineering-standards` v1.0.2. All 15
mandatory gates are declared in quality-gates.toml. Run scripts/verify.ps1 on Windows or make verify from a supported POSIX development environment.

## Consequences
Changes merge only with green gates, independent review and QA evidence. Gates may be
extended but not disabled; waivers expire.
