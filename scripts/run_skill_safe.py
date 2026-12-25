#!/usr/bin/env python3
"""Crash-proof runtime adapter for three-state smoke tests and safe OAIS fallback execution."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from archive_curate_engine import (  # noqa: E402
    ArchivePackager,
    LineageResolver,
    SipScanner,
    extract_contract_keys,
)
from archive_curate_engine.contract_auditor import compact_json_payload  # noqa: E402


def _emit_json_atomic(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    blob, _ = compact_json_payload(payload)
    target.write_bytes(blob)


def _safe_run(case_path: Path | None, input_dir: Path | None, work_dir: Path | None, output_target: Path) -> dict[str, Any]:
    out_json = output_target if output_target.suffix.lower() == ".json" else (output_target / "result.json")
    out_dir = out_json.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    resolved_case = case_path if case_path is not None else ((input_dir / "case.json") if input_dir else None)
    resolved_in = input_dir if input_dir is not None else (resolved_case.parent if resolved_case else None)

    if resolved_case is None or not resolved_case.is_file():
        payload: dict[str, Any] = {
            "case_id": "",
            "status": "failed",
            "missing_information": [f"case_file_missing: {resolved_case.name if resolved_case else 'case.json'}"],
            "uncertainty": [{"kind": "missing_input", "item": "case.json", "detail": "Input case descriptor does not exist.", "resolution": "Supply valid case.json path."}],
            "change_log": [],
            "anomalies": [],
            "quarantined_items": [],
            "verification": {"case_input": "fail"},
        }
        _emit_json_atomic(out_json, payload)
        return payload

    try:
        loaded = json.loads(resolved_case.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        payload = {
            "case_id": "",
            "status": "failed",
            "missing_information": [f"case_json_parse_error: {type(exc).__name__}"],
            "uncertainty": [{"kind": "corrupt_case", "item": "case.json", "detail": "Unable to parse case.json.", "resolution": "Repair JSON syntax."}],
            "change_log": [],
            "anomalies": [],
            "quarantined_items": [],
            "verification": {"case_input": "fail"},
        }
        _emit_json_atomic(out_json, payload)
        return payload

    if not isinstance(loaded, dict) or not loaded:
        payload = {
            "case_id": "",
            "status": "insufficient_input",
            "missing_information": ["empty_case_descriptor: no case_id or output_contract fields present"],
            "uncertainty": [{"kind": "empty_input", "item": "case.json", "detail": "Case JSON object is empty.", "resolution": "Provide case_id, output_contract, and source files."}],
            "change_log": [],
            "anomalies": [],
            "quarantined_items": [],
            "verification": {"case_input": "partial"},
        }
        _emit_json_atomic(out_json, payload)
        return payload

    case_id = str(loaded.get("case_id") or loaded.get("id") or "")
    contract_keys = extract_contract_keys(loaded)

    with tempfile.TemporaryDirectory(prefix="oais_safe_wk_") as tmp_wk:
        wk = work_dir if work_dir is not None else Path(tmp_wk)
        assets = SipScanner(resolved_in, case_obj=loaded).scan_all() if (resolved_in and resolved_in.is_dir()) else []
        graph = LineageResolver().resolve(assets)
        if assets and resolved_in and resolved_in.is_dir():
            bundle = ArchivePackager(resolved_in, wk, out_dir).materialize(loaded, "", assets, graph, contract_keys)
            status_val = "partial"
            summary_note = (
                f"OAIS safe pass materialized {bundle.files_total} asset(s) "
                f"(verified={bundle.copies_verified}, exact_dups={bundle.exact_duplicate_groups}, quarantined={bundle.quarantined_count})."
            )
        else:
            status_val = "insufficient_input"
            summary_note = "Case descriptor parsed cleanly, but zero source library artifacts were present in input directory."

    payload = {
        "case_id": case_id,
        "status": status_val,
        "summary": summary_note,
        "missing_information": [] if assets else ["no_source_library_files_found"],
        "uncertainty": [],
        "change_log": [],
        "anomalies": list(graph.anomalies),
        "quarantined_items": [a.rel_path for a in assets if a.health.requires_quarantine],
        "verification": {"case_input": "pass", "dag_acyclic": "pass" if graph.dag_acyclic else "fail"},
    }
    for ck in contract_keys:
        if ck not in payload:
            payload[ck] = [] if any(tok in ck.lower() for tok in ("list", "items", "inventory", "anomal", "quarant", "answers", "log")) else {"status": status_val, "note": summary_note}

    _emit_json_atomic(out_json, payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Crash-proof OAIS safe runner (always exits 0)")
    ap.add_argument("--case", type=Path, default=None)
    ap.add_argument("--input", type=Path, default=None)
    ap.add_argument("--work", type=Path, default=None)
    ap.add_argument("--output", type=Path, default=Path("/app/output/result.json"))
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        from bin.curate_cli import cmd_selftest
        return cmd_selftest()

    try:
        res = _safe_run(args.case, args.input, args.work, args.output)
        print(json.dumps({"ok": True, "case_id": res.get("case_id", ""), "status": res.get("status", "")}, ensure_ascii=False))
    except Exception as exc:
        out_json = args.output if args.output.suffix.lower() == ".json" else (args.output / "result.json")
        fallback = {
            "case_id": "",
            "status": "failed",
            "missing_information": [f"unhandled_runtime_error: {type(exc).__name__}"],
            "uncertainty": [],
            "change_log": [],
            "anomalies": [],
            "verification": {"runtime": "fail"},
        }
        try:
            _emit_json_atomic(out_json, fallback)
        except Exception:
            pass
        print(json.dumps({"ok": False, "status": "failed", "error": type(exc).__name__}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
