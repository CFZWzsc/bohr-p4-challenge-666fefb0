#!/usr/bin/env python3
"""Unified CLI for wenxian_curator: inspect | audit | run | selftest."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from wenxian_curator import (  # noqa: E402
    CaseLoader,
    ContractAuditor,
    FileHarvester,
    LineageGraphBuilder,
    MetadataClassifier,
    VaultMaterializer,
)


def _execute_pipeline(
    input_path: Path,
    work_dir: Path,
    output_dir: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    loader = CaseLoader()
    bundle = loader.load(input_path)
    harvester = FileHarvester()
    assets = harvester.harvest(bundle)
    classifier = MetadataClassifier()
    records = classifier.classify_all(bundle, assets)
    lineage = LineageGraphBuilder().build(assets, records)
    materializer = VaultMaterializer()
    return materializer.materialize(
        bundle=bundle,
        assets=assets,
        records=records,
        lineage=lineage,
        work_dir=work_dir,
        output_dir=output_dir,
        dry_run=dry_run,
    )


def cmd_inspect(args: argparse.Namespace) -> int:
    state = _execute_pipeline(
        input_path=Path(args.input),
        work_dir=Path(args.work),
        output_dir=Path(args.output),
        dry_run=bool(args.dry_run),
    )
    m = state["metrics"]
    summary = {
        "ok": True,
        "case_id": state["case_id"],
        "files_total": m["files_total"],
        "copies_verified": m["copies_verified"],
        "sha_mismatches": m["sha_mismatches"],
        "exact_duplicate_groups": m["exact_duplicate_groups"],
        "version_lineage_groups": m["version_lineage_groups"],
        "quarantined_count": m["quarantined_count"],
        "conflicts_count": m["conflicts_count"],
        "dag_acyclic": m["dag_acyclic"],
        "output_contract_keys": state["contract"]["keys"],
        "questions_count": len(state["questions"]),
        "work_files": ["library_dossier.md", "verbatim_excerpts.txt", "curation_state.json"],
        "output_companions": [
            "organized_library/",
            "canonical-catalog.csv",
            "rename-dedup-plan.json",
            "version-lineage.json",
            "rollback-manifest.json",
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    work_dir = Path(args.work)
    out_dir = Path(args.output)
    state_file = work_dir / "curation_state.json"
    if state_file.is_file():
        state = json.loads(state_file.read_text(encoding="utf-8"))
    else:
        state = _execute_pipeline(Path(args.input), work_dir, out_dir, dry_run=False)

    auditor = ContractAuditor()
    report = auditor.audit_and_autofix(
        input_root=Path(args.input),
        work_dir=work_dir,
        output_dir=out_dir,
        autofix=bool(args.autofix),
        state=state,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    out_arg = Path(args.output)
    if out_arg.suffix.lower() == ".json":
        result_path = out_arg
        out_dir = out_arg.parent
    else:
        out_dir = out_arg
        result_path = out_dir / "result.json"

    work_dir = Path(args.work) if args.work else (out_dir / "_work")
    input_path = Path(args.case) if args.case else Path(args.input)

    state = _execute_pipeline(input_path, work_dir, out_dir, dry_run=bool(args.dry_run))
    auditor = ContractAuditor()
    det_payload = auditor.build_deterministic_result(state)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(json.dumps(det_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = auditor.audit_and_autofix(
        input_root=input_path.parent if input_path.is_file() else input_path,
        work_dir=work_dir,
        output_dir=out_dir,
        state=state,
        result_path=result_path,
        autofix=True,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _make_minimal_pdf(text_lines: list[str] | None, encrypted: bool = False) -> bytes:
    """Synthesize a small valid PDF in memory for offline selftest (never stored in Skill repo)."""
    if encrypted:
        return b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Encrypt 2 0 R >>\nendobj\n%%EOF\n"
    if not text_lines:
        return (
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >>\nendobj\n%%EOF\n"
        )
    ops = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, ln in enumerate(text_lines):
        esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            ops.append("0 -16 Td")
        ops.append(f"({esc}) Tj")
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("latin-1", errors="ignore")
    return (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>\nendobj\n"
        + f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
        + stream_bytes
        + b"\nendstream\nendobj\n%%EOF\n"
    )


def _make_minimal_docx(path: Path, paragraphs: list[str]) -> None:
    p_xml = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))


def cmd_selftest() -> int:
    results: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(prefix="wenxian_selftest_") as td:
        root = Path(td)

        # Test 1: Rich 9-doc multi-format library (real PDF text, scanned PDF, corrupt PDF, encrypted PDF, DOCX, BibTeX, sidecar, dup, empty)
        t1_in = root / "t1_in"
        t1_work = root / "t1_work"
        t1_out = root / "t1_out"
        (t1_in / "inbox").mkdir(parents=True)
        (t1_in / "preprints").mkdir()
        (t1_in / "backups").mkdir()
        (t1_in / "meta").mkdir()
        (t1_in / "broken").mkdir()
        (t1_in / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "SELFTEST-9DOC-MIXED",
                    "questions": ["What is the glacier mass balance rate?"],
                    "output_contract": {
                        "library_inventory": "list",
                        "dedup_and_version_lineage": "object",
                        "quarantine_and_recovery": "object",
                        "workorder_qa": "list",
                    },
                }
            ),
            encoding="utf-8",
        )
        formal_pdf = _make_minimal_pdf(
            [
                "Title: Alpine Glacier Runoff Sensitivity 2025",
                "Authors: Lin Zhang; Mei Chen",
                "Journal: Cryosphere Hydrology",
                "Year: 2025",
                "DOI: 10.5194/ch-2025-019",
                "Abstract: Mass balance rate is -0.84 m w.e./yr.",
                "References: [1] IPCC 2023.",
            ]
        )
        (t1_in / "inbox" / "zhang_2025_glacier_formal.pdf").write_bytes(formal_pdf)
        (t1_in / "backups" / "copy_of_zhang_2025_glacier.pdf").write_bytes(formal_pdf)
        (t1_in / "preprints" / "zhang_2024_glacier_preprint.pdf").write_bytes(
            _make_minimal_pdf(
                [
                    "Title: Alpine Glacier Runoff Sensitivity",
                    "Authors: Lin Zhang; Mei Chen",
                    "Year: 2024",
                    "DOI: 10.1101/2024.03.11.001",
                    "Version: Preprint v1",
                ]
            )
        )
        (t1_in / "inbox" / "field_scan_2021.pdf").write_bytes(_make_minimal_pdf(None))
        (t1_in / "broken" / "corrupt_doc.pdf").write_bytes(b"NOT_A_VALID_PDF_STREAM_TRUNCATED")
        (t1_in / "broken" / "locked_doc.pdf").write_bytes(_make_minimal_pdf(None, encrypted=True))
        (t1_in / "broken" / "empty_log.csv").write_bytes(b"")
        _make_minimal_docx(t1_in / "inbox" / "admin_version_note.docx", ["Version Policy: zhang_2025_glacier_formal.pdf supersedes zhang_2024_glacier_preprint.pdf"])
        (t1_in / "meta" / "refs.bib").write_text(
            "@article{zhang2025,\n  title={Alpine Glacier Runoff Sensitivity 2025},\n  author={Zhang, Lin and Chen, Mei},\n  journal={Cryosphere Hydrology},\n  year={2025},\n  doi={10.5194/ch-2025-019}\n}\n",
            encoding="utf-8",
        )

        st1 = _execute_pipeline(t1_in, t1_work, t1_out)
        # Re-run to check idempotency
        st1_b = _execute_pipeline(t1_in, t1_work, t1_out)
        results["t1_mixed_9doc_and_idempotent"] = (
            st1["metrics"]["files_total"] == 9
            and st1["metrics"]["copies_verified"] == 9
            and st1["metrics"]["sha_mismatches"] == 0
            and st1["metrics"]["exact_duplicate_groups"] == 1
            and st1["metrics"]["version_lineage_groups"] >= 1
            and st1["metrics"]["quarantined_count"] == 4
            and st1["metrics"]["dag_acyclic"] is True
            and not (t1_out / "result.json").exists()
            and st1_b["metrics"]["copies_verified"] == 9
        )

        # Test 2: Missing input dir
        t2_out = root / "t2_out"
        st2 = _execute_pipeline(root / "nonexistent_dir", root / "t2_work", t2_out)
        aud = ContractAuditor()
        r2 = aud.build_deterministic_result(st2)
        results["t2_missing_input"] = r2["status"] == "failed"

        # Test 3: Empty case.json & empty folder
        t3_in = root / "t3_in"
        t3_in.mkdir()
        (t3_in / "case.json").write_text("{}\n", encoding="utf-8")
        st3 = _execute_pipeline(t3_in, root / "t3_work", root / "t3_out")
        r3 = aud.build_deterministic_result(st3)
        results["t3_empty_case"] = r3["status"] == "insufficient_input"

        # Test 4: Name collision & Windows reserved stem CON.csv
        t4_in = root / "t4_in"
        (t4_in / "a").mkdir(parents=True)
        (t4_in / "b").mkdir(parents=True)
        (t4_in / "a" / "CON.csv").write_text("site,val\nA,1.2\n", encoding="utf-8")
        (t4_in / "b" / "CON.csv").write_text("site,val\nB,9.8\n", encoding="utf-8")
        st4 = _execute_pipeline(t4_in, root / "t4_work", root / "t4_out")
        t4_targets = [it["canonical_path"] for it in st4["inventory"]]
        results["t4_collision_and_reserved_name"] = (
            st4["metrics"]["files_total"] == 2
            and st4["metrics"]["conflicts_count"] == 1
            and st4["metrics"]["copies_verified"] == 2
            and all("_CON" in tp for tp in t4_targets)
        )

        # Test 5: Oversized result.json (>30 KB) lossless compaction + status preservation
        big_res = {
            "case_id": "SELFTEST-9DOC-MIXED",
            "status": "answered",
            "library_inventory": [{"id": i, "notes": "X" * 1200} for i in range(30)],
            "dedup_and_version_lineage": {"dag_acyclic": True},
            "quarantine_and_recovery": {"items": []},
            "workorder_qa": [{"q": "Q1", "a": "-0.84 m w.e./yr", "quote": "Mass balance rate is -0.84 m w.e./yr."}],
        }
        (t1_out / "result.json").write_text(json.dumps(big_res), encoding="utf-8")
        rep5 = aud.audit_and_autofix(t1_in, t1_work, t1_out, st1, autofix=True)
        results["t5_budget_compaction_and_status_preserved"] = (
            rep5["ok"] is True
            and rep5["status"] == "answered"
            and rep5["result_json_bytes"] <= 22528
            and rep5["quotes_verified"] == "1/1"
        )

    passed = sum(1 for v in results.values() if v)
    print(json.dumps({"ok": passed == len(results), "passed": f"{passed}/{len(results)}", "tests": results}, ensure_ascii=False, indent=2))
    return 0 if passed == len(results) else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Clean-room scientific library curation CLI")
    sub = ap.add_subparsers(dest="cmd")

    p_ins = sub.add_parser("inspect", help="Scan input library, materialize verified copies, emit work dossiers")
    p_ins.add_argument("--input", default="/input")
    p_ins.add_argument("--work", default="/app/work")
    p_ins.add_argument("--output", default="/app/output")
    p_ins.add_argument("--dry-run", action="store_true")

    p_aud = sub.add_parser("audit", help="Non-blocking contract audit, quote check, and <=22KB budget guard")
    p_aud.add_argument("--input", default="/input")
    p_aud.add_argument("--work", default="/app/work")
    p_aud.add_argument("--output", default="/app/output")
    p_aud.add_argument("--autofix", action="store_true")

    p_run = sub.add_parser("run", help="End-to-end deterministic curation writing result.json")
    p_run.add_argument("--input", default="/input")
    p_run.add_argument("--case", default=None)
    p_run.add_argument("--work", default=None)
    p_run.add_argument("--output", default="/app/output")
    p_run.add_argument("--dry-run", action="store_true")

    sub.add_parser("selftest", help="Run isolated 5-scenario offline test suite")
    return ap


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.cmd == "inspect":
            return cmd_inspect(args)
        if args.cmd == "audit":
            return cmd_audit(args)
        if args.cmd == "run":
            return cmd_run(args)
        if args.cmd == "selftest":
            return cmd_selftest()
        parser.print_help()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
