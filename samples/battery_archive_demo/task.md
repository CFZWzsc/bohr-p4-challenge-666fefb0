# Workorder: Solid-State Battery Electrolyte Archive Repair (Synthetic Verification Case)

> Note: This is an offline synthetic verification fixture (`BATTERY-ARCHIVE-CURATION-DEMO-2026`), not an official evaluation benchmark case.

## Requirements
1. Inspect every actual file in `/input` (excluding `case.json` and `task.md`) without mutating `/input`.
2. Materialize `/app/output/organized_library/`, `/app/output/canonical-catalog.csv`, `/app/output/rename-dedup-plan.json`, `/app/output/version-lineage.json`, `/app/output/library-repair-report.md`, and `/app/output/result.json` (`<= 22 KB`).
3. Verify byte-level SHA-256 parity on all copied files, detect exact and near-duplicates, prove acyclic v1 -> v2 version lineage via Kahn topological sort, isolate empty/corrupt files in `quarantine/`, and answer Q1-Q3 strictly from verbatim corpus evidence.
