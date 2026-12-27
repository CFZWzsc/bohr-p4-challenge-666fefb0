## 好任务

This Skill addresses a recurring research-support problem: a batch of downloaded literature and documents arrives as an unstructured directory tree plus scattered metadata, and someone must turn it into an organized, auditable library without losing provenance. The workflow covers classification, tag generation, canonical renaming, deduplication and version distinction, and batch organization with rollback records.

Applicable scenarios include: a researcher's mixed collection of PDFs, preprints, supplementary files, and notes; a lab's shared reading folder that has accumulated duplicate downloads and inconsistent filenames; a project archive that needs a project/topic/type/year hierarchy; and any batch where the same paper exists as preprint, published version, and revision.

Typical inputs are `/input/case.json` (carrying `task_instruction` and `output_contract`), `/input/task.md`, and the material tree under `/input/materials/*`. Working files live in `/app/work`. The primary deliverable is `/app/output/result.json`, which must contain every `output_contract` key at the root plus `case_id`, `status`, `uncertainty`, `missing_information`, `change_log`, and `verification`. Companion deliverables written under `/app/output` are `inventory.json` (original path, new path, category, tags, hash, version), `classification-map.csv` (file, category, tags, canonical name, duplicate group), `rename-plan.json` (rename/move plan with degradation rules and rollback information), and `audit-log.json` (batch record with idempotency, skipped, and unprocessed items).

Out of scope: tasks unrelated to research material organization; requests to write, fabricate, or invent literature, citations, or metadata where no actual materials exist; rewriting files outside the stated scope; and any operation that silently deletes a copy rather than archiving it. The task matters because misclassified or silently overwritten research materials destroy provenance, and because a library that cannot be replayed item by item cannot be trusted or handed to a collaborator.

## 好作品

`SKILL.md` defines the contract-first discipline and the judgment rules; the Python scripts do the mechanical work; `references/` holds the checklists. The division is deliberate: no field name is hardcoded in prose, and no judgment is delegated to a script.

`SKILL.md` owns: enumerating `output_contract` keys (dict keys, list items' `name`/`key`/`field`, or JSON Schema `properties` + `required`), the fact-anchor index (`{source, quote}` with verbatim quotes), the terminology and convention list, the priority directions, the failure-mode table, and the validation gates.

The scripts own deterministic scaffolding and checking, all standard-library only:

- `scripts/runner_flow.py` — reads `/input/case.json`, derives the contract keys, and writes a contract-complete skeleton with unfinished values set to `null`. It also supports `--selftest` for a dependency-free sanity run.
- `scripts/compose_stage.py` — the directory form of the same operation (`--input` / `--out`), plus `--check` to re-verify `case_id` and `status` in an existing `result.json`.
- `scripts/inspect_ctx.py` — measures the serialized size of `result.json` and reports which sections dominate, so prose can be trimmed while evidence is preserved.

Main pipeline stages: (1) contract enumeration into a checklist; (2) early skeleton write to disk; (3) read `task_instruction` and materials, recording `coverage.files_read` and `not_read`; (4) build the fact-anchor index and terminology list; (5) breadth-first minimal `inventory.json` and `classification-map.csv` covering every file, then per-item enrichment; (6) cross-artifact consistency check; (7) write `change_log`, `uncertainty`, `missing_information`, `verification`; (8) gate-by-gate self-check and final `--check`.

Judgment and validation rules: every category, tag, canonical name, and duplicate decision must cite a source location (section, paragraph, table, figure, sentence); duplicate detection uses hash, DOI, and title-plus-author-year, and the retained copy versus archived copy is always stated; version chains are built by content hash and never overwritten; dimensions not stated in the task are recorded as `not_specified_in_materials` rather than invented.

Exact CLI invocations:

```
python3 -B /skills/weekly-skill/scripts/runner_flow.py --case /input/case.json --output /app/output/result.json
python3 -B /skills/weekly-skill/scripts/compose_stage.py --input /input --out /app/output
python3 -B /skills/weekly-skill/scripts/compose_stage.py --check /app/output/result.json
python3 -B /skills/weekly-skill/scripts/runner_flow.py --selftest
python3 -B /skills/weekly-skill/scripts/inspect_ctx.py /app/output/result.json
```

Runtime distinguishes three failure classes explicitly. Missing materials: a required file absent or unreadable leaves the field `null`, is recorded in `uncertainty` and `missing_information`, and sets `status=partial`; a missing or unparseable `case.json` sets `status=failed` with exit code 0 and an explanation in `missing_information`. Insufficient evidence: when materials exist but do not support a decision, no value is fabricated — `null` / `unknown` with a reason, and `insufficient_input` where appropriate; contradictions are recorded on both sides with sources rather than resolved arbitrarily. Execution failure: a script error, missing dependency, or permission-denied directory still writes `result.json` noting the interruption point and completed portion, records the path and reason in `failure_recovery.skipped`, and exits 0 without claiming full completion.

## 好效果

Quality is enforced by checks that run locally and can be replayed, not by assertions in prose.

Contract and schema validation: every `output_contract` key must exist at the root of `result.json` as a non-empty container, verified by `compose_stage.py --check` and by the gate checklist; `case_id` must match `/input/case.json`; the file must parse as JSON. Allowed `status` values are checked against the enum, and `status=complete` is permitted only when all required items are finished.

Evidence verification: each fact, number, unit, figure/table number, and citation marker resolves to a `{source, quote}` anchor where `quote` is copied verbatim from the source text, is `<= 300` characters, and is not concatenated from separate passages. Numbers and citation markers in the artifacts are cross-checked against the materials for conservation, and claim strength is checked against evidence strength with qualifiers and negation scope preserved.

Size control: `result.json` is written in UTF-8 with `json.dump(..., ensure_ascii=False, separators=(',', ':'))`, kept under 20500 bytes and never above 22528 bytes, with `inspect_ctx.py` used to identify and trim verbose prose while retaining evidence and all required keys.

Determinism and fallback: scripts use only the Python standard library, run offline with no network access, no timestamps, and no random numbers, so identical inputs yield identical conclusions. When a platform tool such as `pdf-text-tool`, `ocr-tool`, or `office-renderer` is unavailable, the package records `unavailable` honestly and delivers an editable Markdown equivalent rather than failing silently.

Local verification behavior: the package ships no prebuilt answers, performs no self-scoring, and reports no gain figures. Verification consists of `runner_flow.py --selftest`, a replay of the workflow against the provided sample inputs, and contract self-checks on the resulting `result.json` and companion artifacts (`inventory.json`, `classification-map.csv`, `rename-plan.json`, `audit-log.json`).
