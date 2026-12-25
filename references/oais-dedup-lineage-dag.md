# OAIS Quarantine, 3-Tier Deduplication & Acyclic Version DAG Rules

This reference documents the archival isolation, duplicate clustering, and directed acyclic version-lineage model implemented in `archive_curate_engine/dedup_lineage_dag.py`.

## 1. OAIS Reference Model (ISO 14721) Mapping

- **SIP (Submission Information Package)**: Read-only `/input/` tree excluding harness control files (`case.json`, `task.md`). Never modified in place.
- **AIP (Archival Information Package)**: Materialized under `/app/output/organized_library/` with byte-for-byte SHA-256 verification after every copy (`shutil.copy2` followed by independent re-hashing of the destination file).
- **DIP (Dissemination Information Package)**: Human- and machine-auditable summaries (`canonical-catalog.csv`, `rename-dedup-plan.json`, `version-lineage.json`, `library-repair-report.md`, and `result.json`).

## 2. Quarantine Isolation Protocol (`organized_library/quarantine/`)

An asset is routed to `quarantine/` whenever payload health inspection detects:
- `empty_zero_byte` — 0-byte file or whitespace-only CSV/TSV without header or rows.
- `corrupt_pdf` — Missing `%PDF-` signature, truncated stream lacking `%%EOF`, or parser error from PyMuPDF / `pypdf`.
- `encrypted_pdf` — Password-protected PDF (`/Encrypt` dictionary or `is_encrypted=True`).
- `corrupt_structured` — Unparseable JSON or YAML payload.
- `corrupt_archive` — Invalid ZIP/Office container header or failing CRC member check (`testzip()`).
- `permission_denied` / `unreadable` — OS permission denial or unrecognized binary stream containing NUL bytes.
- `scan_no_text_layer` — Valid PDF or raster scan image containing zero extractable characters (`role=scan_needs_ocr`).

Readable quarantined files are still copied unmodified into `organized_library/quarantine/` with verified SHA-256 parity so remediation engineers can inspect the exact faulty bytes without mutating `/input`. Unreadable permission-denied items are logged as `skipped_unreadable_quarantine`.

## 3. Three-Tier Deduplication & Union-Find Family Clustering

1. **Tier 1 — Byte-Level Exact SHA-256**: Healthy non-empty files sharing an identical 64-hex SHA-256 digest form an exact duplicate cluster (`EXACT-01`, `EXACT-02`, ...). Exactly one keeper is elected deterministically by minimizing `(backup_or_copy_cue, missing_sidecar, directory_depth, missing_dc_count, rel_path)`. All other cluster members receive `role=duplicate`, bucket `duplicates/`, and edge `exact_sha256_duplicate -> keeper`.
2. **Tier 2 — Near-Duplicate Clustering**: Pairwise comparison across non-duplicate primary documents evaluates normalized word+CJK 4-gram shingle Jaccard (`>= 0.16`), identical normalized DOI, and title token overlap (`>= 0.45` with shared creator surname, or `>= 0.65` standalone). Linked documents are merged into revision families using a path-compressed Union-Find (`DisjointSetForest`).
3. **Tier 3 — Directed Version Lineage & Kahn Acyclicity Proof**:
   - Explicit administrative directives (`X supersedes Y`, `Y is superseded by X`, `replaces`, `取代`) emit directed edges `Y -> X` (`relation="superseded_by"`).
   - Unresolved family pairs fall back to deterministic version precedence (`formal/published/v2+ > revised/accepted > preprint/v1 > draft`, then verified publication year).
   - **Kahn's topological sort** computes `topological_order` over all `superseded_by` edges. If every DAG node is drained (`cycle_nodes == []`), `dag_acyclic = true`, predecessor nodes become `superseded`, and terminal sinks become `authoritative`. If a contradiction creates a cycle, `dag_acyclic = false`, `cycle_nodes` are recorded in `anomalies`, and no node is silently demoted.
   - Sidecar metadata (`metadata_for`) and companion datasets (`companion_data_for`) are linked as typed non-superseding edges so companion data is never mistakenly archived as obsolete.
