# Dublin Core Metadata & Canonical Taxonomy Protocol

This reference defines the metadata harvesting priority, controlled vocabulary rules, and canonical filename synthesis used by `archive_curate_engine/sip_scanner.py` and `catalog_packager.py`.

## 1. ISO 15836 (Dublin Core) Field Mapping & Evidence Priority

Every harvested metadata attribute records its provenance source tag (`provenance[field]`) so reviewers can independently verify why a value was accepted. Fields are resolved in strict descending trust order:

1. **`sidecar`** — Paired JSON sidecar (`<file>.meta.json`, `<stem>.metadata.json`, `<stem>.sidecar.json`, or explicit `target_file` pointer).
2. **`case_manifest`** — Structured metadata table inside `/input/case.json` (`metadata`, `documents`, `files_metadata`, or `file_manifest`).
3. **`content_header`** — Explicit labeled fields extracted from real document content (`# Title`, `Title:`, `Authors:`, `Year:`, `Journal:`, `DOI:`, `arXiv:`, `Document Type:`, `Version:`, `Keywords:`).
4. **`bibtex`** — Structured fields parsed from `.bib` citation entries (`title`, `author`, `year`, `journal`, `booktitle`, `doi`, `keywords`).
5. **`filename_cue`** — Strictly limited to explicit 4-digit years (`1950–2039`), clear leading surname tokens, and version cues (`preprint`, `v1`, `formal`, `final`) when higher-trust sources are absent.

### Strict Non-Fabrication Rule
- If none of the five grounded sources provides a field, store `null` (JSON) or `""` (CSV) and add the field name to `missing_fields`.
- Never infer an author, publication year, journal, or DOI from background memory or neighboring unrelated papers.

## 2. Controlled Subject Tagging (Anti-Tag-Explosion Discipline)

- Combine explicit author keywords with deterministic synonym folding (`CONTROLLED_VOCAB` in `sip_scanner.py`) mapping domain synonyms into lowercase hyphenated canonical concepts (e.g., `garnet`, `li7la3zr2o12`, `llzo` -> `solid-state-electrolyte`; `eis`, `ionic conductivity`, `interfacial resistance` -> `electrochemical-impedance`).
- Normalize each tag to `[a-z0-9\u4e00-\u9fff-]+` and cap each file at **at most 8 controlled tags** to avoid noisy tag sprawl.

## 3. Canonical Naming Grammar & Graceful Degradation

Canonical filenames inside `/app/output/organized_library/<bucket>/` follow deterministic, filesystem-safe, Unicode-NFKC normalized slugs:

| Role | Target Bucket | Naming Rule | Missing-Field Degradation |
|---|---|---|---|
| `authoritative` | `authoritative/` | `{year}_{first_author}_{short_title}_authoritative{ext}` | Missing year -> `nd`; missing creator -> `anon`; missing title -> sanitized original stem |
| `superseded` | `superseded/` | `{year}_{first_author}_{short_title}_superseded{ext}` | Same deterministic fallbacks; always marked `_superseded` |
| `admin_note`, `supplement_data` | `authoritative/` | `{year}_{sanitized_stem}{ext}` | Missing year -> `nd_` prefix |
| `duplicate` | `duplicates/` | `{sanitized_stem}{ext}` | Preserves original stem for exact audit traceability |
| `metadata_bib` | `metadata_bib/` | `{sanitized_stem}{ext}` | Preserves sidecar/BibTeX basename for cross-link verification |
| `quarantine`, `scan_needs_ocr` | `quarantine/` | `{sanitized_stem}{ext}` | Preserves original recognizable name for remediation teams |

### Collision Disambiguation
- If two distinct SIP files ever project onto the same bucket and canonical filename, append deterministic suffixes (`__c2`, `__c3`, ...) in sorted input-path order and record `collision_suffix_cN` in `naming_degradation`. Overwriting is structurally impossible.
