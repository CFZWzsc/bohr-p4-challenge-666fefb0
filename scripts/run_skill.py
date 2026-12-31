#!/usr/bin/env python3
"""Turn-1 Complete OAIS & Nanopublication Archive Curator CLI (prepare | finalize | selftest)."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

PKG_ROOT = Path(__file__).resolve().parents[1]
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from nanopub_graph_engine import (  # noqa: E402
    AipMaterializer,
    ENGINE_RELEASE,
    HarvesterService,
    KnowledgeMerger,
    MAX_COMPACT_RESULT_BYTES,
    ProvenanceGraphEngine,
    audit_trig_nanopub,
    compute_trusty_artifact_code,
    parse_output_contract_keys,
    parse_output_contract_paths,
    probe_reader_backends,
    verify_orcid_mod11_2,
)
from nanopub_graph_engine.knowledge_merger import build_degraded_result, compact_result_json  # noqa: E402
from nanopub_graph_engine.trig_harvester import compute_input_immutability_map  # noqa: E402


def _read_case_descriptor(input_dir: Path, explicit_case: Path | None = None) -> tuple[dict[str, Any], str, str | None, str]:
    case_path = explicit_case if explicit_case is not None else (input_dir / "case.json")
    task_path = input_dir / "task.md"
    task_text = task_path.read_text(encoding="utf-8-sig", errors="replace") if task_path.is_file() else ""

    if not case_path.is_file():
        return {}, task_text, "case_file_missing", "failed"
    try:
        loaded = json.loads(case_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {}, task_text, f"case_json_parse_error:{type(exc).__name__}", "failed"
    if not isinstance(loaded, dict):
        return {}, task_text, "case_json_root_not_object", "failed"
    if not loaded:
        return {}, task_text, "empty_case_descriptor", "insufficient_input"
    return loaded, task_text, None, "ok"


def _write_json_safe(path: Path, payload: dict[str, Any]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    blob, _ = compact_result_json(payload)
    path.write_bytes(blob)
    return len(blob)


def run_prepare(input_dir: Path, work_dir: Path, output_dir: Path, explicit_case: Path | None = None) -> dict[str, Any]:
    case_obj, task_text, err_code, case_state = _read_case_descriptor(input_dir, explicit_case=explicit_case)
    contract_keys = parse_output_contract_keys(case_obj)
    contract_paths = parse_output_contract_paths(case_obj)
    input_tree_sha, input_hashes = compute_input_immutability_map(input_dir)

    harvester = HarvesterService(input_dir, case_obj=case_obj)
    assets = harvester.harvest() if input_dir.is_dir() else []
    topo = ProvenanceGraphEngine().analyze(assets)
    materializer = AipMaterializer(input_dir, work_dir, output_dir)

    if case_state in {"failed", "insufficient_input"} or not assets:
        degraded_status = case_state if case_state != "ok" else "insufficient_input"
        reason = err_code or "no_source_library_files_found"
        dossier_files: list[str] = []
        plan_sha = ""
        if assets:
            pub = materializer.publish_stage_one(
                case_obj, task_text, assets, topo, contract_keys, contract_paths, input_tree_sha, input_hashes
            )
            dossier_files = list(pub.work_dossier_files)
            plan_sha = pub.idempotency_plan_sha256
        degraded = build_degraded_result(
            case_id=str(case_obj.get("case_id") or case_obj.get("id") or ""),
            contract_keys=contract_keys,
            files_total=len(assets),
            copies_verified=len(assets) if assets else 0,
            quarantined_count=sum(1 for a in assets if a.health.needs_quarantine),
            exact_dup_groups=len(topo.exact_clusters),
            dag_acyclic=topo.dag_acyclic,
            plan_sha=plan_sha,
            input_tree_sha=input_tree_sha,
            dossier_files=dossier_files,
            status=degraded_status,
            note=f"Degraded intake ({reason}).",
        )
        degraded["missing_information"] = [reason]
        degraded["uncertainty"] = [
            {"kind": degraded_status, "item": "input", "detail": reason, "resolution": "Supply valid case.json and source files."}
        ]
        _write_json_safe(output_dir / "result.json", degraded)
        (output_dir / "library-repair-report.md").write_text(
            f"# Archival Intake Diagnostic\n\n- **Status**: `{degraded_status}`\n- **Reason**: `{reason}`\n- **Files Discovered**: `{len(assets)}`\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "stage": "prepare",
            "status": degraded_status,
            "reason": reason,
            "case_id": degraded["case_id"],
            "files_total": len(assets),
            "read_next": [f"/app/work/{fn}" for fn in dossier_files],
        }

    pub = materializer.publish_stage_one(
        case_obj=case_obj,
        task_text=task_text,
        assets=assets,
        topo=topo,
        contract_keys=contract_keys,
        contract_paths=contract_paths,
        input_tree_sha=input_tree_sha,
        input_file_hashes=input_hashes,
    )

    baseline_merger = KnowledgeMerger(
        input_dir=input_dir,
        work_dir=work_dir,
        output_dir=output_dir,
        explicit_case=explicit_case,
    )
    baseline = baseline_merger.finalize(autofix=True, merge_enrichment=False)

    out_summary: dict[str, Any] = {
        "ok": baseline.ok,
        "engine": ENGINE_RELEASE,
        "stage": "prepare",
        "status": baseline.status,
        "case_id": pub.case_id,
        "files_total": pub.files_total,
        "copies_verified": f"{pub.copies_verified}/{pub.files_total}",
        "exact_dups": pub.exact_duplicate_groups,
        "near_dups": pub.near_duplicate_pairs,
        "quarantined": pub.quarantined_count,
        "dag_acyclic": pub.dag_acyclic,
        "result_bytes": baseline.result_bytes,
        "baseline_complete": baseline.ok,
        "contract_keys": contract_keys,
        "read_next": [f"/app/work/{fn}" for fn in pub.work_dossier_files],
        "backends": {k: v for k, v in probe_reader_backends().items() if v},
    }
    if topo.orcid_checks:
        out_summary["orcid_checks"] = f"{sum(1 for x in topo.orcid_checks if x.valid_checksum)}/{len(topo.orcid_checks)}"
    if topo.trig_audits:
        out_summary["trig_audits"] = len(topo.trig_audits)
    return out_summary


def run_finalize(input_dir: Path, work_dir: Path, output_dir: Path, autofix: bool = True) -> dict[str, Any]:
    merger = KnowledgeMerger(input_dir=input_dir, work_dir=work_dir, output_dir=output_dir)
    report = merger.finalize(autofix=autofix, merge_enrichment=True)
    return report.to_stdout_dict()


def run_selftest() -> dict[str, Any]:
    checks: list[tuple[str, bool, str]] = []
    with tempfile.TemporaryDirectory(prefix="nanopub_p1_selftest_") as td:
        root = Path(td)

        # 1. Turn-1 complete zero-anomaly clean library preserves honest [] AND suppresses vacuous ORCID/TriG fields
        c1_in, c1_wk, c1_out = root / "c1_in", root / "c1_wk", root / "c1_out"
        c1_in.mkdir()
        (c1_in / "case.json").write_text(
            json.dumps({"case_id": "ST-CLEAN", "output_contract": {"inventory": "list", "anomalies": "list"}}),
            encoding="utf-8",
        )
        (c1_in / "alpha_2025.md").write_text("# Alpha Study\nAuthors: Lin W.\nYear: 2025\nModulus 12.4 GPa.\n", encoding="utf-8")
        (c1_in / "beta_2025.md").write_text("# Beta Study\nAuthors: Zhou Q.\nYear: 2025\nViscosity 4.1 mPa*s.\n", encoding="utf-8")
        p1 = run_prepare(c1_in, c1_wk, c1_out)
        res1_t1 = json.loads((c1_out / "result.json").read_text(encoding="utf-8"))
        (c1_wk / "nanopub_curate_payload.json").write_text(json.dumps({"status": "completed", "uncertainty": [], "missing_information": [], "change_log": []}), encoding="utf-8")
        (c1_wk / "nanopub_synthesis_report.md").write_text("# Clean Archive Report\n\nBoth documents verified healthy with zero quarantine issues.\n", encoding="utf-8")
        f1 = run_finalize(c1_in, c1_wk, c1_out, autofix=True)
        res1 = json.loads((c1_out / "result.json").read_text(encoding="utf-8"))
        rep1_txt = (c1_out / "library-repair-report.md").read_text(encoding="utf-8")
        prov1 = res1.get("provenance_integrity") or {}
        suppressed_ok = (
            "computed_trusty_digest" not in prov1
            and "orcid_mod11_2_valid" not in prov1
            and "orcid_checks" not in f1
            and "ORCID ISO 7064" not in rep1_txt
            and "Trusty Code" not in rep1_txt
        )
        checks.append((
            "zero_anomaly_and_conditional_orcid_trig_suppression",
            p1["ok"]
            and p1["status"] == "completed"
            and res1_t1["status"] == "completed"
            and res1_t1["anomalies"] == []
            and p1["quarantined"] == 0
            and res1["status"] == "completed"
            and res1["anomalies"] == []
            and suppressed_ok,
            f"t1={res1_t1['status']} final={res1['status']} quar={p1['quarantined']} suppressed={suppressed_ok}",
        ))

        # 2. 4-defect quarantine isolation + encrypted minimal PDF priority + conservative recovery (no manual JSON closing)
        c2_in, c2_wk, c2_out = root / "c2_in", root / "c2_wk", root / "c2_out"
        c2_in.mkdir()
        (c2_in / "case.json").write_text(
            json.dumps({"case_id": "ST-QUAR", "output_contract": {"inventory": "list", "quarantine_and_recovery": "list"}}),
            encoding="utf-8",
        )
        (c2_in / "bad.pdf").write_bytes(b"NOT_A_PDF")
        (c2_in / "locked.pdf").write_bytes(b"%PDF-1.7\n1 0 obj << /Encrypt 2 0 R >> endobj\n%%EOF\n")
        (c2_in / "empty.csv").write_bytes(b"")
        (c2_in / "broken.json").write_text('{"x": [1, 2,', encoding="utf-8")
        p2 = run_prepare(c2_in, c2_wk, c2_out)
        res2_t1 = json.loads((c2_out / "result.json").read_text(encoding="utf-8"))
        q_by_src = {item["source_path"]: item for item in res2_t1["quarantine_and_recovery"]}
        inv2_by_src = {item["source_path"]: item for item in res2_t1["inventory"]}
        locked_ok = q_by_src.get("locked.pdf", {}).get("health_status") == "encrypted_pdf"
        broken_rec = q_by_src.get("broken.json", {}).get("recovery_action", "")
        conservative_ok = ("do not manually patch" in broken_rec.lower()) and (inv2_by_src.get("broken.json", {}).get("document_type") is None)
        checks.append((
            "quarantine_4_defects_encrypted_pdf_and_conservative_recovery",
            p2["ok"] and p2["status"] == "completed" and p2["quarantined"] == 4 and p2["copies_verified"] == "4/4" and locked_ok and conservative_ok,
            f"status={p2['status']} quar={p2['quarantined']} locked_enc={locked_ok} conservative={conservative_ok}",
        ))

        # 3. ISO 7064 MOD 11-2 ORCID + RFC 6906 Trusty URI + TriG 4-named-graph Nanopub audit
        ok_o1, _, _ = verify_orcid_mod11_2("0000-0002-1825-0097")
        ok_o2, _, _ = verify_orcid_mod11_2("0000-0002-1694-233X")
        bad_o3, _, _ = verify_orcid_mod11_2("0000-0002-1825-0099")
        trusty = compute_trusty_artifact_code(b"canonical_rdf_quads_sample")
        sample_trig = (
            f"@prefix : <http://purl.org/np/test.{trusty}#> .\n"
            "@prefix np: <http://www.nanopub.org/nschema#> .\n"
            "@prefix prov: <http://www.w3.org/ns/prov#> .\n"
            "@prefix dct: <http://purl.org/dc/terms/> .\n"
            ":Head { : a np:Nanopublication ; np:hasAssertion :assertion ; np:hasProvenance :provenance ; np:hasPublicationInfo :pubinfo . }\n"
            ":assertion { :s :p :o . }\n"
            ":provenance { :assertion prov:wasDerivedFrom <https://doi.org/10.1007/s10008-025-05812-4> . }\n"
            ":pubinfo { : dct:creator <https://orcid.org/0000-0002-1825-0097> . }\n"
        )
        tr_ok = audit_trig_nanopub(sample_trig, "sample.trig")
        checks.append((
            "orcid_trusty_trig_standards",
            ok_o1 and ok_o2 and (not bad_o3) and len(trusty) == 45 and trusty.startswith("RA") and tr_ok.valid_nanopub_quads,
            f"orcid=({ok_o1},{ok_o2},{not bad_o3}) trusty_len={len(trusty)} trig_ok={tr_ok.valid_nanopub_quads}",
        ))

        # 4. Turn-1 standalone complete on 9-file Garnet demo (<=14.5KB, completed) + lossless finalize fallback on missing & malformed Step-2 files
        demo_src = PKG_ROOT / "samples" / "garnet_archive_demo"
        gd_in, gd_wk, gd_out = root / "gd_in", root / "gd_wk", root / "gd_out"
        shutil.copytree(demo_src, gd_in)
        p_gd = run_prepare(gd_in, gd_wk, gd_out)
        gd_t1_bytes = (gd_out / "result.json").stat().st_size
        gd_t1 = json.loads((gd_out / "result.json").read_text(encoding="utf-8"))
        gd_req_keys = ("classified_inventory", "dedup_and_version_lineage", "quarantine_and_recovery", "workorder_answers", "rollback_verification")
        gd_req_files = ("result.json", "canonical-catalog.csv", "rename-dedup-plan.json", "version-lineage.json", "library-repair-report.md")
        gd_chunks_ok = (
            len(p_gd["read_next"]) <= 3
            and all(len((gd_wk / Path(fn).name).read_text(encoding="utf-8")) <= 6800 for fn in p_gd["read_next"])
        )
        gd_qa = gd_t1.get("workorder_answers") or []
        gd_qa_ok = (
            len(gd_qa) == 3
            and gd_qa[0].get("verdict") == "supported"
            and gd_qa[1].get("verdict") == "supported"
            and gd_qa[2].get("verdict") == "insufficient_evidence"
        )
        t1_gd_ok = (
            p_gd["ok"]
            and p_gd["status"] == "completed"
            and p_gd["files_total"] == 9
            and p_gd["copies_verified"] == "9/9"
            and gd_t1["status"] == "completed"
            and 100 <= gd_t1_bytes <= 14500
            and all(gd_t1.get(k) is not None for k in gd_req_keys)
            and all((gd_out / fn).is_file() for fn in gd_req_files)
            and gd_chunks_ok
            and gd_qa_ok
        )

        # Phase B: finalize --autofix with MISSING Step-2 enrichment files (lossless preservation)
        f_miss = run_finalize(gd_in, gd_wk, gd_out, autofix=True)
        gd_miss = json.loads((gd_out / "result.json").read_text(encoding="utf-8"))
        rep_miss_len = (gd_out / "library-repair-report.md").stat().st_size
        lossless_missing_ok = (
            f_miss["ok"]
            and f_miss.get("verified_all") is True
            and f_miss["signal"] == "DONE_STOP_NOW"
            and f_miss["input_immutable"]
            and f_miss.get("external_doi_alerts") == 0
            and f_miss.get("conservation_warning_count") == 0
            and gd_miss["status"] == "completed"
            and 100 <= f_miss["result_bytes"] <= 14500
            and all(gd_miss.get(k) is not None for k in gd_req_keys)
            and rep_miss_len >= 500
        )

        # Phase C: finalize --autofix with MALFORMED JSON + EMPTY Markdown enrichment (lossless preservation)
        (gd_wk / "nanopub_curate_payload.json").write_text('{"status": "failed", "workorder_answers": [broken', encoding="utf-8")
        (gd_wk / "nanopub_synthesis_report.md").write_text("   \n\t\n", encoding="utf-8")
        f_bad = run_finalize(gd_in, gd_wk, gd_out, autofix=True)
        gd_bad = json.loads((gd_out / "result.json").read_text(encoding="utf-8"))
        rep_bad_len = (gd_out / "library-repair-report.md").stat().st_size
        lossless_malformed_ok = (
            f_bad["ok"]
            and f_bad["signal"] == "DONE_STOP_NOW"
            and f_bad["input_immutable"]
            and gd_bad["status"] == "completed"
            and 100 <= f_bad["result_bytes"] <= 14500
            and all(gd_bad.get(k) is not None for k in gd_req_keys)
            and len(gd_bad.get("workorder_answers") or []) == 3
            and rep_bad_len >= 500
        )
        checks.append((
            "turn1_complete_garnet_demo_and_lossless_finalize_fallback",
            t1_gd_ok and lossless_missing_ok and lossless_malformed_ok,
            f"t1_bytes={gd_t1_bytes} t1_ok={t1_gd_ok} miss_ok={lossless_missing_ok} bad_ok={lossless_malformed_ok}",
        ))

        # 5. Step-2 semantic enrichment merge + split tables + exact field names + grounded doc_types + Kahn directive_quotes + cycle detection
        c3_in, c3_wk, c3_out = root / "c3_in", root / "c3_wk", root / "c3_out"
        (c3_in / "inbox").mkdir(parents=True)
        (c3_in / "mirror").mkdir(parents=True)
        v2 = "# Garnet Study\nAuthors: Chen M.\nORCID: 0000-0002-1825-0097\nYear: 2025\nDOI: 10.1007/s10008-025-05812-4\nVersion: formal\nConductivity is 1.42 mS/cm.\n"
        v1 = "# Garnet Study\nAuthors: Chen M.\nYear: 2024\nDOI: 10.26434/garnet-v1\nVersion: preprint\nConductivity is 0.94 mS/cm.\n"
        (c3_in / "inbox" / "chen_2025_formal.md").write_text(v2, encoding="utf-8")
        (c3_in / "mirror" / "chen_copy.md").write_text(v2, encoding="utf-8")
        (c3_in / "inbox" / "chen_2024_preprint.md").write_text(v1, encoding="utf-8")
        (c3_in / "inbox" / "admin_curation_memo_2025.txt").write_text("Administrative memo: `chen_2025_formal.md` (formal v2) supersedes `chen_2024_preprint.md` (preprint v1).\n", encoding="utf-8")
        (c3_in / "inbox" / "eis_metrics.csv").write_text("sample,cond\nS1,1.42\n", encoding="utf-8")
        (c3_in / "case.json").write_text(
            json.dumps({
                "case_id": "ST-P1-CYCLE",
                "questions": ["What is the formal 2025 conductivity?"],
                "output_contract": {
                    "library_inventory": "list",
                    "classification_and_metadata": "dict",
                    "dedup_and_version_lineage": "dict",
                    "quarantine_and_recovery": "list",
                    "operation_evidence_and_rollback": "dict",
                    "workorder_answers": "list",
                },
            }),
            encoding="utf-8",
        )
        p3 = run_prepare(c3_in, c3_wk, c3_out)
        chunk_sizes_ok = (
            len(p3["read_next"]) <= 3
            and all(len((c3_wk / Path(fn).name).read_text(encoding="utf-8")) <= 6800 for fn in p3["read_next"])
        )
        step2_json = {
            "status": "completed",
            "workorder_answers": [
                {
                    "question": "What is the formal 2025 conductivity?",
                    "verdict": "supported",
                    "answer": "1.42 mS/cm in chen_2025_formal.md (up from 0.94 mS/cm in v1 preprint).",
                    "source_path": "inbox/chen_2025_formal.md",
                    "verbatim_quote": "Conductivity is 1.42 mS/cm.",
                }
            ],
            "version_evolution_analysis": "Formal 2025 paper raised conductivity from 0.94 mS/cm to 1.42 mS/cm.",
            "uncertainty": [],
            "missing_information": [],
            "change_log": [{"action": "dedup_and_supersede", "detail": "Mirror archived; v1 superseded by formal 2025."}],
        }
        s2_raw = json.dumps(step2_json, ensure_ascii=False, separators=(",", ":"))
        (c3_wk / "nanopub_curate_payload.json").write_text(s2_raw, encoding="utf-8")
        (c3_wk / "nanopub_synthesis_report.md").write_text(
            "# Archive Synthesis Report — ST-P1-CYCLE\n\nFormal 2025 paper supersedes v1 preprint; conductivity improved from 0.94 mS/cm to 1.42 mS/cm.\n",
            encoding="utf-8",
        )
        f3 = run_finalize(c3_in, c3_wk, c3_out, autofix=True)
        final_res = json.loads((c3_out / "result.json").read_text(encoding="utf-8"))
        inv3 = final_res.get("library_inventory") or []
        meta3 = final_res.get("classification_and_metadata") or {}
        split_ok = isinstance(inv3, list) and isinstance(meta3, dict) and inv3 != meta3 and "metadata_records" in meta3
        req_inv_fields = {"asset_id", "source_path", "canonical_path", "bucket", "role", "document_type", "version_variant", "health_status", "byte_size", "permission_octal", "sha256_prefix", "tags", "unknown_fields"}
        full_names_ok = bool(inv3) and all(req_inv_fields.issubset(set(row.keys())) for row in inv3)
        by_sp = {row["source_path"]: row for row in inv3}
        doctypes_ok = by_sp.get("inbox/eis_metrics.csv", {}).get("document_type") == "dataset" and by_sp.get("inbox/admin_curation_memo_2025.txt", {}).get("document_type") == "administrative_version_note"
        kahn = (final_res.get("dedup_and_version_lineage") or {}).get("kahn_dag_proof") or {}
        kahn_rich_ok = bool(kahn.get("indegree_init")) and bool(kahn.get("directive_quotes")) and all("source_path" in q and "verbatim_quote" in q for q in kahn["directive_quotes"]) and kahn.get("emitted_nodes_count") == 2
        rb3 = final_res.get("operation_evidence_and_rollback") or {}
        rb_ok = all(k in rb3 for k in ("idempotency_plan_sha256", "zero_path_collisions", "input_tree_sha256", "copies_verified", "permissions_observed", "companion_artifacts", "rollback_manifest_file"))
        orcid_emitted_ok = (final_res.get("provenance_integrity") or {}).get("orcid_mod11_2_valid") == "1/1"

        c4_in = root / "c4_in"
        c4_in.mkdir()
        (c4_in / "a.md").write_text("# A\na.md supersedes b.md\n", encoding="utf-8")
        (c4_in / "b.md").write_text("# B\nb.md supersedes a.md\n", encoding="utf-8")
        g4 = ProvenanceGraphEngine().analyze(HarvesterService(c4_in).harvest())
        cycle_ok = (not g4.dag_acyclic) and len(g4.cycle_nodes) == 2

        checks.append((
            "semantic_enrichment_merge_split_tables_and_kahn_cycle",
            p3["status"] == "completed"
            and chunk_sizes_ok
            and len(s2_raw.encode("utf-8")) < 3000
            and f3["ok"]
            and f3["signal"] == "DONE_STOP_NOW"
            and final_res["status"] == "completed"
            and f3["input_immutable"]
            and f3["result_bytes"] <= min(14500, MAX_COMPACT_RESULT_BYTES)
            and split_ok
            and full_names_ok
            and doctypes_ok
            and kahn_rich_ok
            and rb_ok
            and orcid_emitted_ok
            and cycle_ok,
            f"status={final_res['status']} bytes={f3['result_bytes']} split={split_ok} names={full_names_ok} dt={doctypes_ok} kahn={kahn_rich_ok} cycle={cycle_ok}",
        ))

        # 6. Missing / empty input three-state crash-proof checks
        c5_out = root / "c5_out"
        r_miss = run_prepare(root / "nonexistent_dir", root / "c5_wk", c5_out)
        c6_in, c6_wk, c6_out = root / "c6_in", root / "c6_wk", root / "c6_out"
        c6_in.mkdir()
        (c6_in / "case.json").write_text("{}", encoding="utf-8")
        r_empty = run_prepare(c6_in, c6_wk, c6_out)
        checks.append((
            "three_state_missing_and_empty",
            r_miss["status"] == "failed" and r_empty["status"] == "insufficient_input",
            f"miss={r_miss['status']} empty={r_empty['status']}",
        ))

    passed = sum(1 for _, ok, _ in checks if ok)
    return {
        "selftest_ok": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in checks],
    }


def _emit_compact_stdout(obj: dict[str, Any]) -> None:
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > 1450:
        slim = {
            "ok": bool(obj.get("ok", True)),
            "signal": obj.get("signal", ""),
            "status": obj.get("status", ""),
            "case_id": obj.get("case_id", ""),
            "result_bytes": obj.get("result_bytes", 0),
        }
        text = json.dumps(slim, ensure_ascii=False, separators=(",", ":"))
    print(text)


def main(argv: list[str] | None = None) -> int:
    try:
        raw_argv = list(sys.argv[1:] if argv is None else argv)
        if not raw_argv or raw_argv[0] in {"--selftest", "selftest"}:
            res = run_selftest()
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("selftest_ok") else 1

        if raw_argv[0] in {"prepare", "intake", "harvest", "finalize", "seal"}:
            parser = argparse.ArgumentParser(description="Paradigm-1 OAIS & Nanopub Archive Curator CLI")
            sub = parser.add_subparsers(dest="cmd", required=True)
            for name in ("prepare", "intake", "harvest"):
                p_in = sub.add_parser(name)
                p_in.add_argument("--input", type=Path, default=Path("/input"))
                p_in.add_argument("--work", type=Path, default=Path("/app/work"))
                p_in.add_argument("--output", type=Path, default=Path("/app/output"))
            for name in ("finalize", "seal"):
                p_fi = sub.add_parser(name)
                p_fi.add_argument("--input", type=Path, default=Path("/input"))
                p_fi.add_argument("--work", type=Path, default=Path("/app/work"))
                p_fi.add_argument("--output", type=Path, default=Path("/app/output"))
                p_fi.add_argument("--autofix", action="store_true", default=True)
            args = parser.parse_args(raw_argv)
            match args.cmd:
                case "prepare" | "intake" | "harvest":
                    out = run_prepare(args.input, args.work, args.output)
                    _emit_compact_stdout(out)
                    return 0
                case "finalize" | "seal":
                    out = run_finalize(args.input, args.work, args.output, autofix=args.autofix)
                    _emit_compact_stdout(out)
                    return 0
                case _:
                    return 0

        # Direct flag compatibility mode (--case / --input / --output / --selftest)
        ap = argparse.ArgumentParser(description="Direct OAIS Archive Curator fallback adapter")
        ap.add_argument("--case", type=Path, default=None)
        ap.add_argument("--input", type=Path, default=None)
        ap.add_argument("--work", type=Path, default=None)
        ap.add_argument("--output", type=Path, default=Path("/app/output/result.json"))
        ap.add_argument("--selftest", action="store_true")
        args = ap.parse_args(raw_argv)
        if args.selftest:
            res = run_selftest()
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("selftest_ok") else 1

        out_dir = args.output.parent if args.output.suffix.lower() == ".json" else args.output
        in_dir = args.input if args.input is not None else (args.case.parent if args.case else Path("/input"))
        if args.work is not None:
            out = run_prepare(in_dir, args.work, out_dir, explicit_case=args.case)
        else:
            with tempfile.TemporaryDirectory(prefix="nanopub_direct_wk_") as tmp_wk:
                out = run_prepare(in_dir, Path(tmp_wk), out_dir, explicit_case=args.case)
        _emit_compact_stdout(out)
        return 0
    except Exception as exc:
        fallback = {
            "ok": False,
            "signal": "DONE_STOP_NOW",
            "status": "failed",
            "error": type(exc).__name__,
        }
        try:
            _emit_compact_stdout(fallback)
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        print('{"ok":false,"signal":"DONE_STOP_NOW","status":"failed"}')
        raise SystemExit(0)
