---
name: oais-nanopub-archive-curator
description: Curate research archives into an OAIS layout with Dublin Core provenance, controlled tags, canonical naming, deduplication, Kahn acyclic lineage, conservative quarantine, conditional ORCID/TriG/Trusty checks, and grounded Q&A via a Turn-1 complete 5-turn workflow.
---

# OAIS & Nanopublication Archive Curator

## 5-Turn Fast-Track Workflow (<= 6 Turns, Single-Read Guide)

| Turn | Action | Output / Target |
|---|---|---|
| 1 | Read `SKILL.md` once (`< 6.4 KB`, 1 read) | Full workflow loaded |
| 2 | Run `prepare` via `/skills/weekly-skill/scripts/run_skill.py` | Complete `completed` baseline + `<= 3` dossiers (`< 7 KB`) |
| 3 | Parallel-read all `read_next` files in `/app/work/` | Index + verbatim excerpts in 1 turn |
| 4 | Parallel-write compact enrichment (`<= 8.5 KB` each) | `nanopub_curate_payload.json` + `nanopub_synthesis_report.md` |
| 5 | Run `finalize --autofix`; stop on `DONE_STOP_NOW` | Verified `result.json` (`<= 16.5 KB`) + report |

For fast completion, rely on `prepare`'s `read_next` dossiers and skip inspecting `scripts/*.py`, `/input/*`, `/app/output/*`, or internal JSON backups.

### Step 1 (Turn 2) — Deterministic Complete Baseline (`prepare`)
```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py prepare --input /input --work /app/work --output /app/output
```
Reads `/input` read-only (`input_tree_sha256`), checks file health (`encrypted_pdf`, `corrupt_pdf`, `empty_zero_byte`, `corrupt_structured`, `corrupt_archive`, `scan_no_text_layer`, `permission_denied`), harvests Dublin Core (`sidecar > case_manifest > content_header > bibtex > filename_cue`), runs 3-tier dedup + Kahn DAG proof (`indegree_init`, `topological_order`, `directive_quotes`), and immediately emits a **complete `status="completed"` baseline**:
- `/app/output/organized_library/` (SHA-256 verified), `canonical-catalog.csv`, `rename-dedup-plan.json`, `version-lineage.json`, `library-repair-report.md`, compact `/app/output/result.json` (`<= 16.5 KB`), plus requested siblings.
- Compact dossiers (`<= 3` files, `< 7 KB` each) in stdout `read_next`.

### Step 2 (Turns 3–4) — Parallel Read & Compact Enrichment (`<= 8.5 KB` each)
Read all `read_next` files in parallel, then write two compact semantic files under `/app/work/`:
1. **`/app/work/nanopub_curate_payload.json`** (compact JSON, `3–6 KB`, cap `<= 8.5 KB`):
   - `"status": "completed"` (unless input was missing/empty).
   - `"workorder_answers"` (or exact Q&A contract key): exact values, units, deltas, and unbroken `{source_path, locator, verbatim_quote}` substrings, or `"verdict": "insufficient_evidence"` citing the scope limit.
   - `"version_evolution_analysis"`, `"curation_judgments"`, `"uncertainty"`, `"missing_information"`, `"change_log"` (`[]` if empty).
   - Leave inventory, metadata, dedup/lineage, quarantine, and rollback tables to Step 3 backfill.
2. **`/app/work/nanopub_synthesis_report.md`** (`4.5–6.5 KB`, cap `<= 8.5 KB`):
   - Objective 6-element repair report (types, Dublin Core + nulls, hierarchy, dups, Kahn lineage deltas, permissions/sources), conservative quarantine guidance, rollback proof, and quoted Q&A.

### Step 3 (Turn 5) — Merge, Verify & Stop (`finalize --autofix`)
```bash
python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --output /app/output --autofix
```
Checks `/input` immutability, AIP SHA-256 parity, verbatim quotes, numeric/unit conservation, and zero external DOIs. Merges valid Step-2 files into `/app/output/result.json` (`<= 16.5 KB`, `status="completed"`) and `library-repair-report.md`; if Step-2 files are missing, empty, or malformed, preserves Step 1's `"completed"` outputs intact and exits `0`. Stop on `"signal":"DONE_STOP_NOW"`.

## Scope & Canonical Buckets

- **Triggers**: Mixed archives (papers, preprints, directives, datasets, BibTeX/sidecars, scans, damaged/0-byte files) needing classification, tags, naming, dedup, acyclic lineage, quarantine, and rollback proof.
- **Non-triggers**: Online search (offline only), translation, ghostwriting, or fabricated OCR.

| Role | Target Directory | Naming Pattern | Fallback |
|---|---|---|---|
| `authoritative` | `organized_library/authoritative/` | `{year}_{first_author}_{short_title}_authoritative{ext}` | `nd`/`anon`/stem |
| `superseded` | `organized_library/superseded/` | `{year}_{first_author}_{short_title}_superseded{ext}` | `nd`/`anon`/stem |
| `admin_note`, `supplement_data` | `organized_library/authoritative/` | `{year}_{sanitized_stem}{ext}` | `nd_` prefix |
| `duplicate` | `organized_library/duplicates/` | `{sanitized_stem}{ext}` | SHA keeper link |
| `metadata_bib` | `organized_library/metadata_bib/` | `{sanitized_stem}{ext}` | `metadata_for` |
| `quarantine`, `scan_needs_ocr` | `organized_library/quarantine/` | `{sanitized_stem}{ext}` | Raw bytes; `__c2` |

## Grounding, Quarantine & Provenance

- **Non-Fabrication**: All metadata, DOIs, numbers, and units come from `/input`. Damaged files keep `document_type: null`; unknown fields stay `null` in `unknown_fields`.
- **Conservative Quarantine**: Preserve raw bytes untouched in `quarantine/`, log size/diagnostic, and advise upstream re-acquisition + SHA-256 verification rather than manual patching.
- **Conditional ORCID & TriG/Trusty**: Emit ORCID MOD 11-2 and Trusty / TriG 4-graph checks **only** when present in `/input` or requested—omit vacuous `0/0` blocks.
- **Kahn Acyclicity**: Prove via `indegree_init`, `topological_order`, `cycle_nodes`, and verbatim `directive_quotes`; halt demotion on cycles.

## Failure Modes & Offline Verification

| Condition | Automated Handling (`exit 0`) |
|---|---|
| Missing/corrupt `/input/case.json` | `status="failed"` + `missing_information` |
| Empty `{}` or 0 data files | `status="insufficient_input"` + `[]` |
| Missing/empty/malformed Step-2 files | Step 3 keeps Step 1's `status="completed"` intact |
| Corrupt/encrypted PDF, 0-byte, bad JSON/ZIP | Untouched copy in `quarantine/` + upstream re-acquire |
| Scan lacking text layer | `scan_needs_ocr` in `quarantine/` + offline OCR |
| Missing optional parser (`fitz`, `pypdf`, ...) | `try ... except ImportError:` stdlib fallback |

- References:
  - `references/oais-dublin-core-spec.md`
  - `references/lineage-orcid-trusty-rules.md`
  - `references/split-turn-contract-and-recovery.md`
- Offline self-test:
  - `python3 -B /skills/weekly-skill/scripts/run_skill.py --selftest` (`samples/garnet_archive_demo/`)
