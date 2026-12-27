---
name: library-dataclass-pipeline-workflow
description: Domain-specific analysis and contract-locked deliverable generation workflow.
---

# Research Materials Classification, Naming, and Deduplication Workflow

## Purpose and Trigger Conditions

Use this workflow when the input contains research materials for automated classification of literature and documents, and the task requires producing auditable, reviewable results. Typical inputs include directory trees, metadata tables, version records, annotations/notes, and material inventories.

Trigger: the task asks for classification, tag generation, canonical renaming, deduplication, version distinction, or batch organization of research materials, and requires a verifiable deliverable.

Do not use: tasks unrelated to research material organization; or requests to write, fabricate, or invent data, literature, or citations where no actual materials are provided.

## Inputs and Outputs

- Inputs: `/input/case.json` (contains `task_instruction` and `output_contract`), `/input/task.md`, and `/input/materials/*`. Working directory: `/app/work`.
- Primary deliverable: `/app/output/result.json`, containing every `output_contract` key at the root plus `case_id`, `status`, `uncertainty`, `missing_information`, `change_log`, and `verification`.
- Companion deliverables written under `/app/output`:
  - `inventory.json` — file inventory: original path, new path, category, tags, hash, version.
  - `classification-map.csv` — flat classification mapping: file, category, tags, canonical name, duplicate group.
  - `rename-plan.json` — rename and move plan, including degradation rules and rollback information.
  - `audit-log.json` — batch operation record: idempotency, skipped items, and unprocessed items.

## Acceptance Criteria (Task Statement Scope)

- Each file's category and tags must be verifiable against the original text and metadata.
- Naming, deduplication, and move operations must leave rollback-capable records.
- Re-running on a fresh batch of similar files must yield consistent results.

## Priority Directions

1. **Literature classification**: build directory hierarchy by project, topic, document type, and year; handle cross-topic, multi-label, and ambiguous items with explicit justification for each assignment.
2. **Tag generation**: extract tags for research object, method, and material from title, abstract, keywords, journal, and body structure; control tag granularity, merge synonyms, and respect hypernym/hyponym relations to avoid tag explosion.
3. **Automatic naming**: generate filenames from agreed templates (for example author-year-title, DOI, or journal abbreviation); handle special characters, overlong titles, multilingual titles, and degradation rules for missing fields.
4. **Deduplication and version distinction**: detect duplicate downloads via hash, DOI, and title-plus-author-year; distinguish preprint, published version, supplementary material, and revision; state explicitly which copy is retained and which is archived, never silently deleting.
5. **Batch organization**: perform moves, renames, metadata backfill, and manifest generation at scale; guarantee idempotency, rollback, resumability after failure, and an explicit list of unprocessed items.

## Reference Index

| File | When to read |
|---|---|
| references/evidence-discipline.md | Before writing any factual claim or quotation |
| references/output-contract.md | Before writing `result.json` and companion artifacts, key by key |
| references/quality-gates.md | During self-check and before delivery |
| references/failure-modes.md | When anomalies occur or materials are insufficient |
| examples/minimal-example.md | On the first run or when the interface shape is unclear |

## Workflow

1. Read `output_contract` first and enumerate every required key and artifact file into a checklist before doing anything else. The contract may be a dict (key names are the contract keys), a list (take each item's `name`/`key`/`field`), or a JSON Schema (`properties` + `required`) — never hardcode field names.
2. Immediately write a complete valid skeleton to disk: `python3 -B /skills/weekly-skill/scripts/runner_flow.py --case /input/case.json --output /app/output/result.json` (equivalent: `python3 -B /skills/weekly-skill/scripts/compose_stage.py --input /input --out /app/output`). This yields a `result.json` with all contract keys present and unfinished values set to `null`. Write this initial file EARLY, before over-exploring, then refine it incrementally and never drop a key.
3. Read `task_instruction` and the materials to confirm audience, discipline, genre, format, and hard constraints. Any dimension not stated in the task must be recorded as `not_specified_in_materials` rather than invented.
4. Inventory the materials: list every file actually opened and read under `coverage.files_read`; anything unread, unreadable, or truncated goes into `not_read`. For long documents, state which chapter was reached.
5. Build a "fact anchor → source location" index: key conclusions, numbers and units, comparison baselines, sample sizes, statistical definitions, qualifying conditions, figure/table numbers, citation markers, and first occurrence of terms. Each entry carries `{source, quote}` where `quote` is copied verbatim from the original text.
6. Build a terminology and convention list: expand abbreviations at first use, converge synonyms, preserve unit spellings, symbols, and identifiers exactly. Register every observed variant; do not silently normalize.
7. Execute each priority direction above and land the results in the corresponding artifact; every judgment must cite its original location (section / paragraph / table / figure / sentence).
8. Breadth before depth: first produce minimal valid versions of `inventory.json` and `classification-map.csv` covering all files, then enrich evidence and detail item by item.
9. Cross-check consistency across artifacts (numbers, terms, locations, conclusions). Where conflicts exist, do not arbitrarily choose a side; record them in `change_log` and `uncertainty`.
10. Write `change_log` (what was done, why, open items), `uncertainty` (`kind` / `item` / `detail` / `resolution`), `missing_information`, and `verification` (per-gate pass / partial / fail with reasons).
11. Run the Validation checklist and `references/quality-gates.md` gate by gate; fix failures. Under budget pressure, prioritize contract-key completeness and existence of the core artifacts.
12. Finish by running `python3 -B /skills/weekly-skill/scripts/compose_stage.py --check /app/output/result.json` to re-verify `case_id` and `status`.

## Compact JSON and Size Requirements

- Write `/app/output/result.json` in UTF-8 using `json.dump(..., ensure_ascii=False, separators=(',', ':'))` (compact separators, no pretty-printing whitespace).
- Keep `/app/output/result.json` strictly `<= 20500` bytes and never above `22528` bytes, without omitting any required `output_contract` key or violating the allowed `status` values.
- Write a complete valid initial `/app/output/result.json` early, then verify and refine it. Execute the provided Python scripts via Bash/Python rather than guessing their behavior.
- Example case top-level keys that must all appear in `result.json`: `library_result`, `operation_evidence`, `failure_recovery`, `change_log` (see `references/output-contract.md` for shapes).
- If verbose evidence pushes the file over budget, run `python3 -B /skills/weekly-skill/scripts/inspect_ctx.py /app/output/result.json` and trim prose while preserving evidence.

## Validation

1. Every `output_contract` key exists at the root of `result.json` and is a non-empty container; where a value genuinely cannot be determined, use `null` and explain in `uncertainty`.
2. `case_id` matches `/input/case.json`; `result.json` parses as JSON; no tokens and no internal path leakage.
3. Every fact, number, and quotation resolves to a `{source, quote}` anchor; `quote` is verbatim, `<= 300` characters, and not concatenated.
4. Conservation of numbers and citations: numbers, units, figure/table numbers, and citation markers in the artifacts match the materials; no facts outside the materials are introduced.
5. Claim strength matches evidence; qualifiers, negation scope, and hedging are preserved.
6. Every change or judgment has an entry and a reason so another person can replay it item by item; items needing human confirmation are listed separately.
7. The `verification` block gives pass / partial / fail plus a reason per gate; set `status` to `complete` only when all required items are finished.
8. No self-evaluation statements, no scores or gain figures; artifact filenames match `references/output-contract.md`.

## Failure Modes

| Symptom | Action |
|---|---|
| `case.json` missing or unparseable | Write `result.json` with `status=failed`, exit code 0, and explain the missing item in `missing_information` |
| Required material missing or unreadable | Leave the field `null`, record in `uncertainty` and `missing_information`, set `status=partial` |
| Unknown contract key (added at runtime) | Keep the key with `null` or a minimal structure; flag it as pending confirmation in `uncertainty` |
| Materials contradict each other | Record both sides with conflict sources; do not choose arbitrarily; add to `change_log` and the open-items list |
| Task conventions conflict with constraints | Record both; follow task-statement priority and state the reason; mark pending confirmation if undecidable |
| Insufficient material to decide | Do not fabricate; use `null` / `unknown` with a reason, and `insufficient_input` where appropriate |
| Output over length or format limits | Preserve required fields and core artifacts first, trim the rest; never delete evidence |
| Script error or missing dependency | Still write `result.json` noting the interruption point and completed portion; exit code 0 |
| Budget nearly exhausted | Stop expanding, save the current partial result, and honestly mark `partial` |
| Cannot produce docx / pdf | Deliver an editable Markdown equivalent and state why; record the tool as `unavailable` |
| Permission-denied directory | Skip, record path and reason in `failure_recovery.skipped`; never claim full completion |
| Same-name file conflict | Build a version chain by content hash; never overwrite; state which entry is retained and why |
| Very large file or deep directory | Record the skip or batching strategy and describe the unprocessed range |
| Corrupted archive | Record the damaged entry and recovery method; put unexpanded parts in `failure_recovery` |

See `references/failure-modes.md` for details.

## Budget and Determinism

Produce the full deliverable in a single run without relying on a second pass: 64 model requests / 900 seconds / 16384 tokens per response. Judgments are yours to make, but evidence is not free-form: no network access, no timestamps or random numbers, and identical inputs must yield identical conclusions.

## Reproduction and Dependencies

Python standard library only; no third-party dependencies.

- `python3 -B /skills/weekly-skill/scripts/runner_flow.py --case /input/case.json --output /app/output/result.json` — write the contract-complete skeleton.
- `python3 -B /skills/weekly-skill/scripts/compose_stage.py --input /input --out /app/output` — same, directory form.
- `python3 -B /skills/weekly-skill/scripts/compose_stage.py --check /app/output/result.json` — re-verify `case_id` and `status`.
- `python3 -B /skills/weekly-skill/scripts/runner_flow.py --selftest` — self-test the scripts.
- `python3 -B /skills/weekly-skill/scripts/inspect_ctx.py /app/output/result.json` — inspect and guard the output size budget.

Reading PDFs and scans relies on the platform-provided `pdf-text-tool` / `pdf-render-tool` / `ocr-tool`; when the task requires Office artifacts, use `office-renderer` to produce real previews; record `unavailable` honestly when a tool is missing.

`environment/resources.yaml` lists bundled resources and the output manifest for verification.

## Boundaries and Known Limitations

- The actual input files and original materials are the sole factual basis; never add data, literature, or conclusions beyond them.
- Perform only the actions specified by this task; do not rewrite anything outside scope.
- A public GitHub link is an optional bonus item: not submitted in this run; publish later as required and backfill `GITHUB_URL.txt`.
- Not found in the materials does not mean nonexistent; record missing items as `null` / `unknown` and list them in `missing_information`.
- This package deliberately provides no prebuilt answers, performs no self-scoring, and reports no gain figures.
</final>
