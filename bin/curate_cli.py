#!/usr/bin/env python3
"""OAIS Research Archive Curator CLI (ingest | audit | selftest)."""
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
    ContractAuditor,
    ENGINE_VERSION,
    LineageResolver,
    SipScanner,
    extract_contract_keys,
    probe_optional_backends,
)
from archive_curate_engine.contract_auditor import MAX_RESULT_BYTES  # noqa: E402


def _load_case_and_task(input_dir: Path) -> tuple[dict[str, Any], str, str | None]:
    case_path = input_dir / "case.json"
    task_path = input_dir / "task.md"
    task_txt = task_path.read_text(encoding="utf-8-sig", errors="replace") if task_path.is_file() else ""
    if not case_path.is_file():
        return {}, task_txt, "case.json not found in input directory"
    try:
        obj = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict):
            return {}, task_txt, "case.json root is not a JSON object"
        return obj, task_txt, None
    except Exception as exc:
        return {}, task_txt, f"case.json unreadable: {exc}"


def cmd_ingest(input_dir: Path, work_dir: Path, output_dir: Path) -> int:
    case_obj, task_txt, case_err = _load_case_and_task(input_dir)
    contract_keys = extract_contract_keys(case_obj)
    scanner = SipScanner(input_dir, case_obj=case_obj)
    assets = scanner.scan_all()
    resolver = LineageResolver()
    graph = resolver.resolve(assets)
    packager = ArchivePackager(input_dir, work_dir, output_dir)
    bundle = packager.materialize(case_obj, task_txt, assets, graph, contract_keys)

    summary = {
        "ok": True,
        "engine_version": ENGINE_VERSION,
        "case_id": bundle.case_id,
        "case_warning": case_err,
        "files_total": bundle.files_total,
        "copies_verified": bundle.copies_verified,
        "sha_mismatches": bundle.sha_mismatches,
        "zero_collisions": bundle.zero_collisions,
        "exact_duplicate_groups": bundle.exact_duplicate_groups,
        "near_duplicate_pairs": bundle.near_duplicate_pairs,
        "quarantined_count": bundle.quarantined_count,
        "dag_acyclic": bundle.dag_acyclic,
        "cycle_nodes": list(graph.cycle_nodes),
        "output_contract_keys": contract_keys,
        "artifacts_written": list(bundle.artifacts_written),
        "work_files": ["sip_brief.md", "verbatim_corpus.txt", "curation_state.json"],
        "optional_backends": probe_optional_backends(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_audit(input_dir: Path, work_dir: Path, output_dir: Path, compact: bool) -> int:
    auditor = ContractAuditor(input_dir, work_dir, output_dir)
    verdict = auditor.audit(compact=compact)
    print(json.dumps(verdict.to_dict(), ensure_ascii=False, indent=2))
    return 0 if verdict.ok else 1


def cmd_selftest() -> int:
    checks: list[tuple[str, bool, str]] = []
    with tempfile.TemporaryDirectory(prefix="oais_curate_selftest_") as td:
        base = Path(td)

        # Check 1: Zero-anomaly clean library keeps honest empty arrays []
        c1_in, c1_wk, c1_out = base / "c1_in", base / "c1_wk", base / "c1_out"
        c1_in.mkdir()
        (c1_in / "case.json").write_text(
            json.dumps({"case_id": "SELFTEST-CLEAN", "output_contract": {"inventory": "list", "anomalies": "list"}}),
            encoding="utf-8",
        )
        (c1_in / "alpha_2025.md").write_text("# Alpha Study\nAuthors: Lin W.\nYear: 2025\nMeasured modulus 12.4 GPa.\n", encoding="utf-8")
        (c1_in / "beta_2025.md").write_text("# Beta Study\nAuthors: Zhou Q.\nYear: 2025\nMeasured viscosity 4.1 mPa*s.\n", encoding="utf-8")
        s1 = SipScanner(c1_in).scan_all()
        g1 = LineageResolver().resolve(s1)
        b1 = ArchivePackager(c1_in, c1_wk, c1_out).materialize({"case_id": "SELFTEST-CLEAN"}, "", s1, g1, ["inventory", "anomalies"])
        checks.append((
            "zero_anomaly_honest_empty",
            b1.files_total == 2 and b1.quarantined_count == 0 and b1.exact_duplicate_groups == 0 and g1.dag_acyclic,
            f"files={b1.files_total} quar={b1.quarantined_count} dup={b1.exact_duplicate_groups}",
        ))

        # Check 2: Corrupt PDF, encrypted PDF, 0-byte CSV, corrupt JSON -> quarantine isolation
        c2_in, c2_wk, c2_out = base / "c2_in", base / "c2_wk", base / "c2_out"
        c2_in.mkdir()
        (c2_in / "case.json").write_text(json.dumps({"case_id": "SELFTEST-QUAR", "output_contract": {"report": "str"}}), encoding="utf-8")
        (c2_in / "bad.pdf").write_bytes(b"NOT_A_PDF_STREAM")
        (c2_in / "locked.pdf").write_bytes(b"%PDF-1.7\n1 0 obj << /Encrypt 2 0 R >> endobj\n%%EOF\n")
        (c2_in / "empty.csv").write_bytes(b"")
        (c2_in / "broken.json").write_text('{"sensor": [1, 2,', encoding="utf-8")
        s2 = SipScanner(c2_in).scan_all()
        g2 = LineageResolver().resolve(s2)
        b2 = ArchivePackager(c2_in, c2_wk, c2_out).materialize({"case_id": "SELFTEST-QUAR"}, "", s2, g2, ["report"])
        checks.append((
            "quarantine_isolation_4_defects",
            b2.quarantined_count == 4 and b2.copies_verified == 4 and b2.sha_mismatches == 0,
            f"quar={b2.quarantined_count}/4 sha_ok={b2.copies_verified}",
        ))

        # Check 3: Exact SHA duplicate + v1 -> v2 acyclic DAG + Kahn order
        c3_in, c3_wk, c3_out = base / "c3_in", base / "c3_wk", base / "c3_out"
        (c3_in / "inbox").mkdir(parents=True)
        (c3_in / "backup").mkdir(parents=True)
        v2_body = "# Garnet Electrolyte Study\nAuthors: Chen M.\nYear: 2025\nDOI: 10.1000/garnet.v2\nVersion: formal\nConductivity is 1.42 mS/cm.\n"
        v1_body = "# Garnet Electrolyte Study\nAuthors: Chen M.\nYear: 2024\nDOI: 10.26434/garnet.v1\nVersion: preprint\nConductivity is 0.94 mS/cm.\n"
        (c3_in / "inbox" / "chen_2025_formal.md").write_text(v2_body, encoding="utf-8")
        (c3_in / "backup" / "chen_copy.md").write_text(v2_body, encoding="utf-8")
        (c3_in / "inbox" / "chen_2024_preprint.md").write_text(v1_body, encoding="utf-8")
        (c3_in / "inbox" / "admin_note.txt").write_text("chen_2025_formal.md supersedes chen_2024_preprint.md.\n", encoding="utf-8")
        s3 = SipScanner(c3_in).scan_all()
        g3 = LineageResolver().resolve(s3)
        b3 = ArchivePackager(c3_in, c3_wk, c3_out).materialize({"case_id": "SELFTEST-DAG"}, "", s3, g3, ["lineage"])
        checks.append((
            "exact_dedup_and_acyclic_dag",
            b3.exact_duplicate_groups == 1 and g3.dag_acyclic and len(g3.topological_order) == 2 and g3.topological_order[0].endswith("chen_2024_preprint.md"),
            f"exact={b3.exact_duplicate_groups} acyclic={g3.dag_acyclic} topo={list(g3.topological_order)}",
        ))

        # Check 4: Cyclic version directives detected by Kahn sort
        c4_in = base / "c4_in"
        c4_in.mkdir()
        (c4_in / "doc_a.md").write_text("# Doc A\ndoc_a.md supersedes doc_b.md\n", encoding="utf-8")
        (c4_in / "doc_b.md").write_text("# Doc B\ndoc_b.md supersedes doc_a.md\n", encoding="utf-8")
        s4 = SipScanner(c4_in).scan_all()
        g4 = LineageResolver().resolve(s4)
        checks.append((
            "kahn_cycle_detection",
            (not g4.dag_acyclic) and len(g4.cycle_nodes) == 2 and len(g4.anomalies) == 1,
            f"acyclic={g4.dag_acyclic} cycles={list(g4.cycle_nodes)}",
        ))

        # Check 5: Audit + <= 22 KB lossless compaction guard
        (c1_out / "library-repair-report.md").write_text("# Repair Report\n", encoding="utf-8")
        oversized = {
            "case_id": "SELFTEST-CLEAN",
            "status": "complete",
            "inventory": [{"note": "x" * 600, "quote": "Measured modulus 12.4 GPa."} for _ in range(45)],
            "anomalies": [],
        }
        (c1_out / "result.json").write_text(json.dumps(oversized, indent=2), encoding="utf-8")
        v5 = ContractAuditor(c1_in, c1_wk, c1_out).audit(compact=True)
        checks.append((
            "audit_and_22kb_compaction",
            v5.ok and v5.compacted and v5.result_bytes <= MAX_RESULT_BYTES and v5.sha_verified_count == 2,
            f"ok={v5.ok} bytes={v5.result_bytes} compacted={v5.compacted}",
        ))

    all_pass = all(flag for _, flag, _ in checks)
    print(json.dumps({
        "selftest_ok": all_pass,
        "passed": sum(1 for _, flag, _ in checks if flag),
        "total": len(checks),
        "checks": [{"name": n, "ok": f, "detail": d} for n, f, d in checks],
    }, ensure_ascii=False, indent=2))
    return 0 if all_pass else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="OAIS Research Archive Curator CLI")
    sub = ap.add_subparsers(dest="command", required=True)

    p_in = sub.add_parser("ingest", help="Scan SIP directory, deduplicate, verify DAG, and materialize OAIS AIP")
    p_in.add_argument("--input", type=Path, default=Path("/input"))
    p_in.add_argument("--work", type=Path, default=Path("/app/work"))
    p_in.add_argument("--output", type=Path, default=Path("/app/output"))

    p_au = sub.add_parser("audit", help="Audit result.json, SHA-256 disk parity, quotes, and <=22 KB budget")
    p_au.add_argument("--input", type=Path, default=Path("/input"))
    p_au.add_argument("--work", type=Path, default=Path("/app/work"))
    p_au.add_argument("--output", type=Path, default=Path("/app/output"))
    p_au.add_argument("--compact", action="store_true", help="Compact result.json to <=22 KB if over budget")

    sub.add_parser("selftest", help="Run deterministic offline self-test suite")
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    match args.command:
        case "ingest":
            return cmd_ingest(args.input, args.work, args.output)
        case "audit":
            return cmd_audit(args.input, args.work, args.output, compact=args.compact)
        case "selftest":
            return cmd_selftest()
        case _:
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
