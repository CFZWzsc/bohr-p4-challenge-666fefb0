# Synthetic Verification Case: Garnet Electrolyte Research Archive

> Offline verification fixture (`GARNET-ARCHIVE-DEMO-2026`) for testing Paradigm-1 split-turn curation; not an official evaluation benchmark.

## Objectives
1. Harvest all real files in `/input` read-only (`input_immutable=true`).
2. Emit `/app/output/organized_library/`, `canonical-catalog.csv`, `rename-dedup-plan.json`, `version-lineage.json`, `library-repair-report.md`, and compact `result.json` (`<= 16.5 KB`).
3. Verify byte-level SHA-256 parity, exact/near dedup, Kahn DAG acyclicity, ORCID MOD 11-2 checksum, quarantine recovery, and verbatim-quoted Q1-Q3 answers.
