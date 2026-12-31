# OAIS Archival Packaging & Dublin Core Metadata Standard

This specification governs deterministic ingestion (`nanopub_graph_engine/trig_harvester.py`) and non-destructive archival publication (`nanopub_graph_engine/graph_publisher.py`).

## 1. Read-Only SIP Immutability (ISO 14721)

- `/input/` is a strictly immutable Submission Information Package (SIP). Before reading payloads, Step 1 (`prepare`) hashes every file under `/input/` into `input_tree_sha256` and stores per-file SHA-256 digests in `/app/work/nanopub_state.json`.
- Step 3 (`finalize`) re-hashes `/input/` to prove `input_immutable: true`.
- Every readable file is materialized via non-destructive copy (`shutil.copy2`) into `/app/output/organized_library/<bucket>/`, followed by immediate destination SHA-256 verification (`sha_parity_ok: true`).

## 2. Dublin Core Metadata Trust Hierarchy (ISO 15836)

Every harvested field records its provenance source tag in descending authority order:

1. **`sidecar`**: Paired JSON metadata file (`*.meta.json`, `*.metadata.json`, `*.sidecar.json`, or `target_file` pointer).
2. **`case_manifest`**: Structured entries declared in `/input/case.json` (`metadata`, `documents`, `files_metadata`, `file_manifest`).
3. **`content_header`**: Explicit headers parsed from inspected text (`# Title`, `Title:`, `Authors:`, `Year:`, `Journal:`, `DOI:`, `arXiv:`, `Document Type:`, `Version:`, `Keywords:`).
4. **`bibtex`**: Structured fields extracted from `.bib` citation entries.
5. **`filename_cue`**: Restricted strictly to unambiguous 4-digit years (`1950–2039`), leading surname stems, and explicit stage cues (`preprint`, `v1`, `formal`, `final`) when higher-trust sources are absent.

Missing fields remain `null` (JSON) or empty (CSV) and are enumerated in `missing_fields`. Never guess authors, years, journals, DOIs, or ORCIDs from memory.

## 3. Controlled Subject Folding & Canonical Naming Grammar

- Domain synonyms are folded into canonical hyphenated lowercase tags (`TAXONOMY_SYNONYMS`) and capped at 8 tags per asset to prevent uncontrolled tag sprawl.
- Canonical paths inside `/app/output/organized_library/` apply Unicode-NFKC ASCII+CJK-safe slugs:
  - `authoritative/` -> `{year}_{first_author}_{short_title}_authoritative{ext}` (fallbacks: `nd`, `anon`, sanitized stem)
  - `superseded/` -> `{year}_{first_author}_{short_title}_superseded{ext}`
  - `authoritative/` (admin notes & companion datasets) -> `{year}_{sanitized_stem}{ext}`
  - `duplicates/`, `metadata_bib/`, `quarantine/` -> `{sanitized_stem}{ext}` for direct forensic traceability
- Path collisions are eliminated deterministically via `__c2`, `__c3`, ... suffixes logged in `naming_degradation`.
