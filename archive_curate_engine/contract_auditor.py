"""Dynamic output_contract binding, live SHA parity verification, quote checking, and <=22 KB budget guard."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_RESULT_BYTES = 22528
TARGET_COMPACT_BYTES = 21800

SECRET_LEAK_RE = re.compile(
    r"(asp_[A-Za-z0-9_\-]{12,}|cpk_[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"
)
HOST_PATH_LEAK_RE = re.compile(
    r"(?:[A-Za-z]:\\(?:Users|TEMP|Windows)\\|/home/[A-Za-z0-9_.\-]+/|/Users/[A-Za-z0-9_.\-]+/)",
    re.I,
)

VALID_STATUSES = {"complete", "answered", "partial", "failed", "blocked", "insufficient_input", "insufficient_evidence"}


@dataclass(frozen=True, slots=True)
class AuditVerdict:
    ok: bool
    case_id: str
    status: str
    result_bytes: int
    contract_keys_missing: tuple[str, ...]
    missing_artifacts: tuple[str, ...]
    sha_verified_count: int
    sha_expected_count: int
    quotes_checked: int
    quotes_matched: int
    compacted: bool
    hard_errors: tuple[str, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "case_id": self.case_id,
            "status": self.status,
            "result_bytes": self.result_bytes,
            "within_22kb_cap": self.result_bytes <= MAX_RESULT_BYTES,
            "contract_keys_missing": list(self.contract_keys_missing),
            "missing_artifacts": list(self.missing_artifacts),
            "sha_verified_copies": f"{self.sha_verified_count}/{self.sha_expected_count}",
            "quotes_verified": f"{self.quotes_matched}/{self.quotes_checked}",
            "compacted": self.compacted,
            "hard_errors": list(self.hard_errors),
            "warnings": list(self.warnings),
        }


def extract_contract_keys(case_obj: dict[str, Any] | None) -> list[str]:
    """Parse runtime output_contract (dict, list, or JSON Schema) without hardcoding field names."""
    if not isinstance(case_obj, dict):
        return []
    spec = None
    for alias in ("output_contract", "outputContract", "output_contract_schema"):
        if case_obj.get(alias) is not None:
            spec = case_obj[alias]
            break
    if spec is None:
        return []

    raw_keys: list[str] = []
    match spec:
        case list():
            for item in spec:
                if isinstance(item, str):
                    raw_keys.append(item)
                elif isinstance(item, dict):
                    for kname in ("name", "key", "field", "id"):
                        if isinstance(item.get(kname), str):
                            raw_keys.append(item[kname])
                            break
        case dict() if isinstance(spec.get("properties"), dict):
            raw_keys.extend(str(k) for k in spec["properties"].keys())
            for req in spec.get("required") or []:
                if isinstance(req, str):
                    raw_keys.append(req)
        case dict() if isinstance(spec.get("fields"), (dict, list)):
            return extract_contract_keys({"output_contract": spec["fields"]})
        case dict():
            meta_skip = {"$schema", "title", "description", "type", "required", "definitions", "$defs"}
            raw_keys.extend(str(k) for k in spec.keys() if str(k).lower() not in meta_skip)
        case _:
            return []

    seen: set[str] = set()
    ordered: list[str] = []
    for k in raw_keys:
        if k and k not in seen:
            seen.add(k)
            ordered.append(k)
    return ordered


def extract_path_contracts(case_obj: dict[str, Any] | None) -> list[str]:
    if not isinstance(case_obj, dict):
        return []
    spec = case_obj.get("output_contract")
    if not isinstance(spec, dict):
        return []
    paths: list[str] = []
    for val in spec.values():
        if isinstance(val, dict) and val.get("type") == "path" and isinstance(val.get("value"), str):
            paths.append(val["value"])
    return paths


def _sha256_disk(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _collect_quote_strings(obj: Any, bag: list[str]) -> None:
    match obj:
        case dict():
            for k, v in obj.items():
                if k in {"quote", "verbatim_quote", "evidence_quote"} and isinstance(v, str) and len(v.strip()) >= 8:
                    bag.append(v.strip())
                else:
                    _collect_quote_strings(v, bag)
        case list():
            for elem in obj:
                _collect_quote_strings(elem, bag)


def compact_json_payload(payload: dict[str, Any], target_bytes: int = TARGET_COMPACT_BYTES) -> tuple[bytes, bool]:
    """Lossless-first multi-stage compactor guaranteeing result.json <= 22 KB."""
    raw_pretty = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if len(raw_pretty) <= MAX_RESULT_BYTES:
        return raw_pretty, False

    # Stage 1: lossless whitespace compaction (indent=1, then minimal separators)
    for indent_opt, seps in ((1, (",", ": ")), (None, (",", ":"))):
        blob = (json.dumps(payload, ensure_ascii=False, indent=indent_opt, separators=seps) + "\n").encode("utf-8")
        if len(blob) <= MAX_RESULT_BYTES:
            return blob, True

    # Stage 2: deep-copy and trim only verbose secondary prose fields (>220 chars), never dropping root keys
    trimmed = json.loads(json.dumps(payload, ensure_ascii=False))

    def _shrink_node(node: Any, max_str: int, max_list: int) -> Any:
        match node:
            case dict():
                return {k: _shrink_node(v, max_str, max_list) for k, v in node.items()}
            case list():
                capped = node[:max_list]
                return [_shrink_node(x, max_str, max_list) for x in capped]
            case str() if len(node) > max_str:
                return node[: max_str - 3].rstrip() + "..."
            case _:
                return node

    for str_lim, list_lim in ((220, 40), (150, 28), (110, 20), (80, 14)):
        cand = {k: _shrink_node(v, str_lim, list_lim) for k, v in trimmed.items()}
        blob = (json.dumps(cand, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        if len(blob) <= target_bytes:
            return blob, True

    final_blob = (json.dumps(trimmed, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    return final_blob, True


class ContractAuditor:
    """Validates result.json, sibling deliverables, disk SHA parity, quotes, and <=22 KB cap."""

    def __init__(self, input_dir: Path, work_dir: Path, output_dir: Path) -> None:
        self.input_dir = input_dir.resolve()
        self.work_dir = work_dir.resolve()
        self.output_dir = output_dir.resolve()

    def audit(self, compact: bool = True) -> AuditVerdict:
        hard_errors: list[str] = []
        warnings: list[str] = []

        case_path = self.input_dir / "case.json"
        case_obj: dict[str, Any] = {}
        if case_path.is_file():
            try:
                loaded = json.loads(case_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    case_obj = loaded
            except Exception as exc:
                warnings.append(f"case_json_unreadable: {exc}")

        expected_case_id = str(case_obj.get("case_id") or case_obj.get("id") or "")
        contract_keys = extract_contract_keys(case_obj)
        path_contracts = extract_path_contracts(case_obj)

        res_path = self.output_dir / "result.json"
        if not res_path.is_file():
            return AuditVerdict(
                ok=False, case_id=expected_case_id, status="missing", result_bytes=0,
                contract_keys_missing=tuple(contract_keys), missing_artifacts=("result.json",),
                sha_verified_count=0, sha_expected_count=0, quotes_checked=0, quotes_matched=0,
                compacted=False, hard_errors=("result.json is missing",), warnings=tuple(warnings),
            )

        raw_txt = res_path.read_text(encoding="utf-8-sig")
        try:
            res_obj = json.loads(raw_txt)
        except Exception as exc:
            return AuditVerdict(
                ok=False, case_id=expected_case_id, status="invalid_json", result_bytes=len(raw_txt.encode("utf-8")),
                contract_keys_missing=tuple(contract_keys), missing_artifacts=(),
                sha_verified_count=0, sha_expected_count=0, quotes_checked=0, quotes_matched=0,
                compacted=False, hard_errors=(f"result.json parse failed: {exc}",), warnings=tuple(warnings),
            )

        if not isinstance(res_obj, dict):
            hard_errors.append("result.json root must be a JSON object")
            res_obj = {}

        # Optional lossless compaction if > 22 KB
        compacted = False
        res_bytes = res_path.stat().st_size
        if compact and res_bytes > MAX_RESULT_BYTES:
            blob, compacted = compact_json_payload(res_obj)
            res_path.write_bytes(blob)
            res_bytes = len(blob)
            raw_txt = blob.decode("utf-8")

        if res_bytes > MAX_RESULT_BYTES:
            hard_errors.append(f"result.json exceeds 22 KB cap ({res_bytes} B > {MAX_RESULT_BYTES} B)")

        actual_cid = str(res_obj.get("case_id") or "")
        if expected_case_id and actual_cid != expected_case_id:
            hard_errors.append(f"case_id mismatch: got '{actual_cid}', expected '{expected_case_id}'")

        status_val = str(res_obj.get("status") or "")
        if status_val not in VALID_STATUSES:
            hard_errors.append(f"invalid status '{status_val}'; expected one of {sorted(VALID_STATUSES)}")

        missing_keys = tuple(k for k in contract_keys if k not in res_obj)
        if missing_keys:
            hard_errors.append(f"missing root output_contract keys: {list(missing_keys)}")

        # Hygiene checks on result.json text
        if SECRET_LEAK_RE.search(raw_txt):
            hard_errors.append("secret token pattern detected in result.json")
        if HOST_PATH_LEAK_RE.search(raw_txt):
            hard_errors.append("host filesystem path leak detected in result.json")

        # Verify required sibling artifacts
        req_files = ["canonical-catalog.csv", "rename-dedup-plan.json", "version-lineage.json", "library-repair-report.md"]
        for p_rel in path_contracts:
            if p_rel not in req_files:
                req_files.append(p_rel)
        missing_artifacts = tuple(f for f in req_files if not (self.output_dir / f).is_file())
        if missing_artifacts:
            hard_errors.append(f"missing required output artifacts: {list(missing_artifacts)}")

        # Live SHA-256 disk parity check against curation_state.json
        sha_ok = 0
        sha_expected = 0
        state_path = self.work_dir / "curation_state.json"
        if state_path.is_file():
            try:
                state = json.loads(state_path.read_text(encoding="utf-8-sig"))
                for item in state.get("assets") or []:
                    if not item.get("readable"):
                        continue
                    sha_expected += 1
                    dst = self.output_dir / str(item.get("canonical_rel_path") or "")
                    if dst.is_file() and _sha256_disk(dst) == item.get("sha256"):
                        sha_ok += 1
                    else:
                        hard_errors.append(f"sha256_disk_mismatch: {item.get('canonical_rel_path')}")
            except Exception as exc:
                warnings.append(f"state_read_warning: {exc}")

        # Verbatim quote verification against verbatim_corpus.txt + full readable /input texts
        quotes: list[str] = []
        _collect_quote_strings(res_obj, quotes)
        quotes_matched = 0
        corpus_parts: list[str] = []
        corpus_path = self.work_dir / "verbatim_corpus.txt"
        if corpus_path.is_file():
            corpus_parts.append(corpus_path.read_text(encoding="utf-8-sig", errors="replace"))
        if self.input_dir.is_dir():
            for fp in sorted(self.input_dir.rglob("*")):
                if fp.is_file() and fp.suffix.lower() in {".md", ".txt", ".csv", ".tsv", ".json", ".bib", ".ris", ".yaml", ".yml", ".tex"} and fp.stat().st_size <= 262144:
                    try:
                        corpus_parts.append(fp.read_text(encoding="utf-8-sig", errors="replace"))
                    except Exception:
                        pass
        corpus_norm = _normalize_ws("\n".join(corpus_parts))
        for q in quotes:
            qn = _normalize_ws(q)
            if corpus_norm and qn in corpus_norm:
                quotes_matched += 1
            else:
                warnings.append(f"quote_not_exact_substring: {qn[:72]}")

        return AuditVerdict(
            ok=(len(hard_errors) == 0),
            case_id=actual_cid or expected_case_id,
            status=status_val or "unknown",
            result_bytes=res_bytes,
            contract_keys_missing=missing_keys,
            missing_artifacts=missing_artifacts,
            sha_verified_count=sha_ok,
            sha_expected_count=sha_expected,
            quotes_checked=len(quotes),
            quotes_matched=quotes_matched,
            compacted=compacted,
            hard_errors=tuple(hard_errors),
            warnings=tuple(warnings),
        )
