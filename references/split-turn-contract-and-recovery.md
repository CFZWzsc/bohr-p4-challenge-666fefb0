# Split-Turn Output Contract, Verification & Conservative Recovery Playbook

This reference governs dynamic contract binding, semantic-vs-deterministic split-turn handoff, and conservative failure recovery in `nanopub_graph_engine/knowledge_merger.py` and `scripts/run_skill.py`.

## 1. 3-Step Artifact Flow (`/app/work/nanopub_*` -> `/app/output/*`)

- **Step 1 (`prepare`)** immediately emits the complete deterministic baseline (`status="completed"`, compact `/app/output/result.json <= 16,500 B`, full 6-element `/app/output/library-repair-report.md`, byte-verified `organized_library/`, `canonical-catalog.csv`, `rename-dedup-plan.json`, `version-lineage.json`, and any requested contract siblings) alongside `<= 6,000 B` review dossiers `/app/work/nanopub_index.md` + `/app/work/nanopub_chunk_01.md`.. and structured state `/app/work/nanopub_state.json`.
- **Step 2 (optional semantic enrichment, compact writes `<= 10,500 B` each)**:
  - `/app/work/nanopub_curate_payload.json` (target `3–6 KB`, ceiling `<= 10,500 B`): writes ONLY the semantic layer (`status: "completed"`, `workorder_answers`/`workorder_qa` with verbatim quotes + numeric deltas or `insufficient_evidence`, `version_evolution_analysis`, `curation_judgments`, `uncertainty`, `missing_information`, `change_log`). Per-file inventory, metadata, dedup/lineage, quarantine, and rollback tables are populated deterministically from `/app/work/nanopub_state.json`.
  - `/app/work/nanopub_synthesis_report.md` (target `5–7 KB`, ceiling `<= 10,500 B`): writes cohesive scientific synthesis prose (zero meta-commentary).
- **Step 3 (`finalize --autofix`)** non-destructively merges valid Step-2 enrichment + deterministic OAIS/Kahn tables into final `/app/output/library-repair-report.md` and compact `/app/output/result.json` (`<= 16.5 KB`, `status="completed"`), emitting `"signal":"DONE_STOP_NOW"` with exit code `0`. If Step-2 files are missing, empty, or malformed, Step 3 preserves Step 1's complete `"completed"` outputs intact and exits `0`.

## 2. Conservation, Conditional Provenance & Dynamic Contract Gates

1. **Dynamic `output_contract`**: Supports dict, list, JSON Schema (`properties` + `required`), and `type: "path"` sibling deliverables (dynamically emits `inventory.json`, `classification-map.csv`, `rename-plan.json`, `audit-log.json`, or `*.trig` if requested).
2. **Conditional ORCID & TriG/Trusty Emission**: Emit ORCID MOD 11-2, Trusty URI (`RA`+43), and TriG 4-named-graph audit fields ONLY when `>= 1` ORCID/TriG/Trusty artifact appears in `/input` OR when `case.json`/`task.md` explicitly requests them. Never inject vacuous `0/0` entries on unrelated corpora.
3. **Verbatim Quote & Numeric Conservation**: Verifies continuous substrings against corpus text, numeric+unit tokens, zero external DOIs, foreign keys (`SIP-XXX`), and honest `[]` when zero anomalies exist.

## 3. Conservative Quarantine Recovery & Degradation Matrix

**Rule**: Preserve quarantined bytes completely untouched. Report exact byte size and failure diagnostic, and require upstream re-acquisition + SHA-256 verification. **NEVER** suggest manually closing/patching truncated JSON or reconstructing damaged file content.

| Failure Condition | Quarantine / Status Action | Exit Code |
|---|---|---|
| Missing or unparseable `/input/case.json` | Write `status="failed"` + `missing_information`, scan readable files if any | `0` |
| Empty `{}` case or 0 source files | Write `status="insufficient_input"` with honest empty arrays `[]` | `0` |
| 0-byte file, corrupt/encrypted PDF, truncated JSON/YAML/ZIP | Isolate untouched bytes in `organized_library/quarantine/`, keep `document_type: null`, instruct upstream re-acquisition + SHA-256 check | `0` |
| Image-only PDF / raster scan without text layer | Classify `scan_needs_ocr`, isolate untouched in `quarantine/`, recommend authorized offline OCR | `0` |
| Cyclic version directives (`A -> B -> A`) | Set `dag_acyclic=false`, log `cycle_nodes` in `anomalies`, keep all nodes | `0` |
| Optional parser (`fitz`, `pypdf`, `docx`, etc.) missing | Fall back via `try ... except ImportError:` to pure-stdlib readers | `0` |
