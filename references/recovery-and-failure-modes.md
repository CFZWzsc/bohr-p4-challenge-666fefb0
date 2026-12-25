# Failure Modes, Gate-C Optional Fallbacks & Deterministic Recovery

This reference specifies how `archive_curate_engine` degrades honestly without crashing or fabricating evidence.

## 1. Input & Case Descriptor Failures

| Symptom | Engine Behavior | Exit Code |
|---|---|---|
| `/input/case.json` missing | `run_skill_safe.py` writes `result.json` with `status="failed"`, `missing_information=["case_file_missing: ..."]`, empty arrays `[]`. `curate_cli.py ingest` still scans readable SIP files and emits `case_warning`. | `0` |
| `/input/case.json` malformed JSON | `run_skill_safe.py` writes `status="failed"` with parse error class (scrubbed of host paths). | `0` |
| `/input/case.json` is empty `{}` or input directory has 0 data files | Writes `status="insufficient_input"`, lists missing descriptor/files in `missing_information`, keeps `anomalies=[]` and `quarantined_items=[]`. | `0` |

## 2. File-Level Health & Media Failures

| Symptom | Classification & Bucket | Recovery Guidance Recorded |
|---|---|---|
| 0-byte file or empty CSV | `empty_zero_byte` -> `quarantine/` | Re-export or re-download from authoritative upstream instrument/publisher; verify non-zero byte count and checksum. |
| Missing `%PDF-`, truncated stream, or PDF parser exception | `corrupt_pdf` -> `quarantine/` | Re-fetch clean PDF from publisher/repository; compare SHA-256 before re-ingesting. |
| Password-locked PDF (`/Encrypt`) | `encrypted_pdf` -> `quarantine/` | Obtain authorized decrypted archival copy from data custodian; never guess contents. |
| Valid PDF or raster image with 0 extracted characters | `scan_no_text_layer` (`role=scan_needs_ocr`) -> `quarantine/` | Run authorized OCR tool (`ocr-tool`) offline to add searchable text layer, then re-run `ingest`. |
| Truncated or invalid JSON / YAML | `corrupt_structured` -> `quarantine/` | Inspect raw byte head, restore valid serialization from source pipeline, and re-verify syntax. |
| Invalid ZIP / DOCX / XLSX / PPTX container | `corrupt_archive` -> `quarantine/` | Re-acquire archive from primary backup and confirm CRC integrity via `zipfile.testzip()`. |
| Garbled encoding / mojibake (`U+FFFD` spike) | `encoding_garbled` | Preserve raw bytes, inspect legacy codepage (`gb18030` / `utf-16`), and re-transcode to UTF-8 without modifying source. |
| OS `PermissionError` | `permission_denied` -> `skipped_unreadable_quarantine` | Log relative path and octal mode; request read permission from custodian; never claim full completion. |

## 3. Lineage, Query & Dependency Edge Cases

- **Contradictory / Cyclic Version Notes**: Kahn's topological sort detects `cycle_nodes` (`dag_acyclic=false`), emits a structured anomaly entry, and refuses to silently demote any cyclic document.
- **Out-of-Scope Workorder Questions**: When the corpus lacks measurements, populations, or conditions asked by a workorder query, answer `insufficient_evidence` citing the exact scope statement from the source document.
- **Gate-C Optional Library Absence**: All non-stdlib imports (`fitz`, `pypdf`, `docx`, `openpyxl`, `pptx`, `lxml`, `yaml`) live inside `try ... except ImportError:` guards. When unavailable, `sip_scanner.py` seamlessly drops to pure-stdlib readers (`zipfile` + `xml.etree.ElementTree`, `pdftotext` / PDF token fallback) and records the exact backend in `optional_backends` and `health_detail`.
- **Host Path Scrubbing**: Exception messages raised by C/Python file parsers are scrubbed of host drive letters and temp prefixes before entering diagnostics or excerpts.
