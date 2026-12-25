# Output Schema, Dynamic Contract Binding & 22 KB Budget Discipline

This reference specifies how `/app/output/result.json` and companion deliverables must be structured and audited by `archive_curate_engine/contract_auditor.py`.

## 1. Dynamic Runtime `output_contract` Extraction

Never hardcode top-level answer keys across cases. `extract_contract_keys()` dynamically extracts required keys from `/input/case.json` under any supported format:
- **Dictionary mapping** (`{"key_a": "description", ...}`) — all non-meta keys become required top-level keys of `result.json`.
- **List form** (`["key_a", ...]` or `[{"name": "key_a"}, ...]`) — extracts strings or `name` / `key` / `field` / `id`.
- **JSON Schema** (`{"properties": {...}, "required": [...]}`) — extracts declared `properties` and `required` entries.
- **Path-typed outputs** (`{"type": "path", "value": "relative/file.ext"}`) — additionally audited for physical presence under `/app/output/`.

## 2. `result.json` Root Structure & Size Guard (`<= 22 KB`)

Required root invariants verified by `bin/curate_cli.py audit --compact`:
- `case_id` equals `/input/case.json -> case_id` verbatim.
- `status` is one of `complete`, `answered`, `partial`, `failed`, `blocked`, `insufficient_input`, or `insufficient_evidence`.
- Every `output_contract` key exists directly at the top level of `result.json` (not nested under a wrapper object).
- **Honest empty arrays**: When a corpus genuinely has 0 quarantined files, 0 exact duplicates, 0 lineage cycles, or 0 missing items, represent those lists as `[]`. Do not fabricate dummy anomalies just to avoid empty arrays.
- **Size ceiling**: Total UTF-8 byte length of `/app/output/result.json` MUST remain `<= 22,528` bytes (`22 KB`). If detailed inventories exceed budget, `audit --compact` first removes indentation losslessly and only then trims verbose prose fields while keeping 100% of root contract keys, file paths, SHA-12 hashes, DAG edges, and answers intact. Detailed row-by-row metadata belongs in `canonical-catalog.csv`, `rename-dedup-plan.json`, and `library-repair-report.md`.

## 3. Sibling Deliverables Under `/app/output/`

1. **`organized_library/`** — Physical non-destructive copy of every readable SIP asset organized into `authoritative/`, `superseded/`, `duplicates/`, `metadata_bib/`, `quarantine/`, and `unclassified/`.
2. **`canonical-catalog.csv`** — 18-column UTF-8 CSV covering `asset_id`, `source_rel_path`, `canonical_rel_path`, `bucket`, `role`, `health_status`, `byte_size`, `sha256`, Dublin Core attributes, `version_stage`, `duplicate_group`, `superseded_by`, and `provenance_summary`.
3. **`rename-dedup-plan.json`** — Complete action log, `idempotency_plan_sha256`, exact duplicate clusters, near-duplicate pairs, naming degradation log, and reversible `rollback_manifest`.
4. **`version-lineage.json`** — Full lineage graph: `dag_acyclic`, Kahn `topological_order`, `cycle_nodes`, Union-Find `version_families`, typed `nodes`, directed `edges`, and `lineage_anomalies`.
5. **`library-repair-report.md`** — Structured archival repair report summarizing all six review dimensions (file types, Dublin Core metadata, directory hierarchy, duplicates, version lineage, permissions/sources), quarantine recovery plan, and verbatim-grounded answers to workorder queries.

## 4. Verbatim Quoting & Hygiene Checks

- Any `quote`, `verbatim_quote`, or `evidence_quote` field must be an unbroken verbatim substring from the real inspected file (audited against `/app/work/verbatim_corpus.txt`).
- Zero secret tokens, zero host filesystem paths, zero fabricated scores or self-evaluation commentary.
