---
name: oais-research-archive-curator
description: Curate heterogeneous scientific document collections under OAIS (ISO 14721) and Dublin Core (ISO 15836) rigor—harvesting verifiable metadata, assigning controlled tags, normalizing filenames, clustering exact SHA-256 and near-duplicates, verifying acyclic version lineage via Union-Find and Kahn topological sort, isolating corrupt/empty files into quarantine/, and emitting organized_library/, canonical-catalog.csv, rename-dedup-plan.json, version-lineage.json, library-repair-report.md, and result.json (<= 22 KB).
---

# OAIS Research Archive Curator

## Scope, Triggers & Non-Triggers

Use this Skill whenever an incoming `/input` workspace asks to organize, classify, tag, rename, deduplicate, repair, or audit a scientific literature and research-data repository—including mixed PDFs, preprints, formal journal articles, supplementary datasets, BibTeX/sidecar metadata, administrative version notes, and corrupted or zero-byte files—and requires verifiable, reversible archival deliverables under `/app/output`.

**Trigger signals**:
- Batch directory curation (`文献分类`, `标签生成`, `自动命名`, `去重与版本区分`, `批量整理`) over real files in `/input`.
- Requests to establish canonical hierarchy, preserve preprint-vs-formal version lineage, isolate damaged artifacts, answer grounded workorder queries, and deliver an auditable rollback manifest.

**Non-triggers (do NOT invoke or improvise beyond scope)**:
- Full-text translation, manuscript ghostwriting, stylistic polishing, or online literature search/discovery (zero network access).
- Generating OCR text when no OCR engine is mounted; image-only scans without a text layer are honestly classified as `scan_needs_ocr` rather than fabricated.
- Destructive in-place deletion or silent overwriting of original `/input` files; every operation is strictly non-destructive copy-and-verify.

## Standards & Core Engineering Guarantees

1. **OAIS Non-Destructive Ingest (ISO 14721)**: Treat `/input` as an immutable Submission Information Package (SIP). Materialize all outputs as an Archival Information Package (AIP) inside `/app/output/organized_library/` across deterministic buckets (`authoritative/`, `superseded/`, `duplicates/`, `metadata_bib/`, `quarantine/`, `unclassified/`). Every copied file is re-hashed on disk (`sha_parity_ok=true`); zero silent overwrites or collisions.
2. **Dublin Core Provenance Discipline (ISO 15836)**: Populate `dc_title`, `dc_creators`, `dc_date`, `dc_identifier_doi`/`arxiv`, `dc_source_venue`, `dc_type`, and controlled `dc_subjects` strictly by evidence priority (`sidecar > case_manifest > content_header > bibtex > filename_cue`). Unknown fields remain `null` and appear in `missing_fields`—never invented from filenames or external memory.
3. **3-Tier Deduplication & Acyclic Version DAG**:
   - **Exact tier**: Byte-level SHA-256 hashing groups identical downloads; a deterministic keeper stays in its primary bucket while exact mirrors go to `organized_library/duplicates/`.
   - **Near-duplicate tier**: Normalized 4-gram shingle Jaccard, DOI matching, and title/creator overlap link revision families via a path-compressed Union-Find (`DisjointSetForest`).
   - **Lineage DAG tier**: Explicit administrative directives (`supersedes` / `replaces`) and version precedence (`formal > revised > preprint > draft`) emit directed edges verified acyclic via **Kahn's topological sort** (`dag_acyclic`). Any cycle is flagged in `anomalies` without silently demoting nodes.
4. **Quarantine Isolation & Honest Empty Arrays**: Zero-byte files, truncated/corrupt PDFs, encrypted PDFs, malformed JSON/YAML/archives, and unreadable permissions are isolated into `organized_library/quarantine/` with recovery guidance. When a batch genuinely contains **zero** anomalies, duplicates, or quarantined items, emit honest empty arrays `[]`—never invent placeholder issues.
5. **Strict Result Size Guard (`<= 22 KB`)**: Keep `/app/output/result.json` strictly `<= 22,528` bytes (`22 KB`) with every runtime `output_contract` key directly at the JSON root.

## Canonical AIP Buckets & Naming Degradation

| Resolved Role | Materialized Bucket | Canonical Filename Pattern | Missing-Field Degradation |
|---|---|---|---|
| `authoritative` | `organized_library/authoritative/` | `{year}_{first_author}_{short_title}_authoritative{ext}` | Missing year -> `nd`, creator -> `anon`, title -> sanitized stem |
| `superseded` | `organized_library/superseded/` | `{year}_{first_author}_{short_title}_superseded{ext}` | Same deterministic fallbacks; always tagged `_superseded` |
| `admin_note`, `supplement_data` | `organized_library/authoritative/` | `{year}_{sanitized_stem}{ext}` | Missing year -> `nd_` prefix; companion data never archived as obsolete |
| `duplicate` | `organized_library/duplicates/` | `{sanitized_stem}{ext}` | Preserves original stem for audit traceability (`exact_sha256_duplicate`) |
| `metadata_bib` | `organized_library/metadata_bib/` | `{sanitized_stem}{ext}` | Preserves sidecar/BibTeX stem linked via `metadata_for` edges |
| `quarantine`, `scan_needs_ocr` | `organized_library/quarantine/` | `{sanitized_stem}{ext}` | Unmodified bytes preserved for remediation; collisions receive `__c2`, `__c3` |

## Input Layout & Deliverable Artifacts

- **Inputs (`/input/`, read-only)**:
  - `/input/case.json` — Runtime `case_id`, `task_instruction`, optional `questions`, `metadata`, and `output_contract`.
  - `/input/task.md` — Supplemental workorder narrative (excluded from SIP asset catalog).
  - `/input/<subdirs>/*` — Heterogeneous scientific files (PDF, DOCX, XLSX, PPTX, Markdown, TXT, CSV/TSV, BibTeX/RIS, JSON/YAML, sidecar `*.meta.json`, scans, archives).
- **Outputs (`/app/output/`, deterministic AIP + DIP)**:
  - `organized_library/` — Byte-verified copies sorted into deterministic OAIS buckets.
  - `canonical-catalog.csv` — Flat 18-column Dublin Core + SHA-256 + role/health inventory.
  - `rename-dedup-plan.json` — Naming degradation log, exact/near duplicate tables, `idempotency_plan_sha256`, and reversible `rollback_manifest`.
  - `version-lineage.json` — Union-Find families, directed edges, Kahn `topological_order`, `dag_acyclic`, and `cycle_nodes`.
  - `library-repair-report.md` — Human-auditable repair report across all six rubric elements + grounded workorder Q&A.
  - `result.json` — Machine-verifiable JSON (`<= 22,528 B`) placing every runtime `output_contract` key directly at root.

## Four-Step Harbor Execution Workflow (4-Turn Fast Path)

**TURN-1 & TOOL DISCIPLINE**: Execute Step 1 **immediately on Turn 1**. Use `run_python_or_shell` **ONLY** for Step 1 (`ingest`) and Step 4 (`audit --compact`)—never run shell `ls`/`cat`/`find` or write custom `.py` inspector/builder scripts under `/app/work`. Use `read_file` and `write_file` directly for all file reads and deliverable writes.

### Step 1 (Turn 1) — Ingest, Materialize & Diagnose
```bash
python3 -B /skills/weekly-skill/bin/curate_cli.py ingest --input /input --work /app/work --output /app/output
```
This deterministic pass scans `/input`, checks file health, extracts Dublin Core fields and controlled tags, runs SHA-256 + Union-Find + Kahn DAG resolution, verifies on-disk copy parity, and pre-materializes:
- `/app/output/organized_library/` (all readable SIP assets copied and SHA-256 verified)
- `/app/output/canonical-catalog.csv` (18-column tabular inventory with provenance summary)
- `/app/output/rename-dedup-plan.json` (reversible rollback manifest + `idempotency_plan_sha256`)
- `/app/output/version-lineage.json` (nodes, typed edges, Kahn `topological_order`, `dag_acyclic`)
- `/app/work/sip_brief.md` (complete snapshot: hashes, bytes, permissions, DC fields, edges, plan digest, `output_contract`, questions)
- `/app/work/verbatim_corpus.txt` (anchored full verbatim excerpts for faithful quoting)
- `/app/work/curation_state.json` (structured state consumed by the Step 4 auditor)

### Step 2 (Turn 2) — Inspect Grounded Evidence
Use `read_file` (with `max_chars=24000`) on `/app/work/sip_brief.md` and `/app/work/verbatim_corpus.txt` in parallel (and optionally `canonical-catalog.csv` or `version-lineage.json` via `read_file` only if extra detail is needed). Cross-check every metric, version delta, DOI, and scope boundary directly against verbatim text; mark unsupported queries honestly as `insufficient_evidence`.

### Step 3 (Turn 3) — Author Final Narrative Report & Contract `result.json`
Write both deliverables directly under `/app/output/` via `write_file` (never via a helper Python script):
1. `/app/output/library-repair-report.md` — Auditable report covering all six archival elements (file types, Dublin Core metadata + provenance, directory hierarchy, duplicate clusters, acyclic version lineage, permissions/sources), quarantine recovery steps, rollback verification, and evidence-quoted answers to all workorder questions.
2. `/app/output/result.json` — Concise, valid UTF-8 JSON targeting **12–18 KB** (strictly `<= 22,528 B`):
   - `case_id` matching `/input/case.json` verbatim, and `status` (`complete` or `answered`; `partial`/`insufficient_input`/`failed` with explicit reasons otherwise).
   - Every key declared in `/input/case.json -> output_contract` placed directly at the JSON root, using honest `[]` whenever a count is genuinely zero.
   - Use 12-char `sha256_prefix` and reference `canonical-catalog.csv` / `rename-dedup-plan.json` instead of duplicating full 64-hex hashes or verbose per-file rollback tables inside `result.json`.
   - Grounded verbatim `quote` snippets copied continuously from `/app/work/verbatim_corpus.txt` (never fabricated, spliced, or unit-converted).

### Step 4 (Turn 4) — Audit Parity, Contract & 22 KB Budget
```bash
python3 -B /skills/weekly-skill/bin/curate_cli.py audit --input /input --work /app/work --output /app/output --compact
```
Confirm `"ok": true`, `"contract_keys_missing": []`, `"missing_artifacts": []`, `"within_22kb_cap": true`, and 100% `sha_verified_copies`. Once `"ok": true`, **stop calling tools immediately** and present a concise final summary.

## Evidence & Quality Gates Before Concluding

1. **Contract Completeness**: Every key in `/input/case.json -> output_contract` appears directly at the root of `/app/output/result.json`, and every `type: "path"` artifact exists on disk.
2. **Numeric & Verbatim Conservation**: Every reported value, unit, DOI, and year appears identically in the cited file; every `quote` is a continuous substring of the inspected text without silent unit conversion or ellipsis splicing.
3. **Byte-Level Reversibility**: Every readable input file has an unmodified SHA-256-verified copy under `organized_library/` and a matching entry in `rename-dedup-plan.json -> rollback_manifest`.
4. **Honest Zero-Anomaly & Scope Boundaries**: Emit `[]` when zero duplicates, cycles, or quarantined files exist; return `insufficient_evidence` with a verbatim scope citation whenever a query asks beyond the source material.
5. **Budget & Hygiene**: `result.json <= 22,528 B`, zero secret tokens, zero host filesystem paths, zero fabricated benchmark scores or self-grading prose.

## Reference Modules

| Module | Purpose |
|---|---|
| `references/dublin-core-taxonomy.md` | ISO 15836 field priority, controlled tag folding, canonical naming grammar & degradation |
| `references/oais-dedup-lineage-dag.md` | OAIS SIP/AIP buckets, 3-tier dedup, Union-Find families, Kahn DAG cycle rules, quarantine |
| `references/output-schema-contract.md` | Dynamic `output_contract` binding, sibling file schemas, honest `[]` rules, `<= 22 KB` cap |
| `references/recovery-and-failure-modes.md` | Playbooks for missing/corrupt `case.json`, damaged/encrypted PDFs, scans, cycles, Gate-C fallback |

## Failure Modes & Safe Fallback

| Condition | Deterministic Action |
|---|---|
| Missing or corrupt `/input/case.json` | Still scan readable files if present, emit `status="failed"` in `result.json` via `scripts/run_skill_safe.py`, exit `0`. |
| Empty `/input` directory or `{}` case | Emit `status="insufficient_input"` with honest `missing_information` and empty arrays `[]`, exit `0`. |
| 0-byte, corrupt, or encrypted PDF/JSON/archive | Isolate unmodified copy in `organized_library/quarantine/`, log diagnostic + recovery action, never fabricate text. |
| Image-only PDF / raster scan without text layer | Classify as `scan_needs_ocr`, isolate in `quarantine/` with OCR recommendation, never guess contents. |
| Cyclic version notes (`A -> B -> A`) | Set `dag_acyclic=false`, list `cycle_nodes` in `anomalies`, keep all nodes for manual adjudication. |
| Optional reader (`fitz`, `pypdf`, `docx`, etc.) absent | Gracefully degrade via `try ... except ImportError:` to pure-stdlib readers (Gate-C compliant). |
| `result.json` exceeds `22,528 B` | Run `audit --compact` for lossless-first structural compaction preserving every root contract key. |

## Verification & Offline Self-Test

- Standalone deterministic verification: `python3 -B /skills/weekly-skill/bin/curate_cli.py selftest`
- Three-state crash-proof adapter: `python3 -B /skills/weekly-skill/scripts/run_skill_safe.py --case /input/case.json --output /app/output/result.json`
- Demo verification fixture (synthetic, not a formal evaluation case): `samples/battery_archive_demo/`
- Reproducibility: zero network calls, zero timestamps/randomness in naming or plan digests; repeating `ingest` on identical input yields identical `idempotency_plan_sha256`.
