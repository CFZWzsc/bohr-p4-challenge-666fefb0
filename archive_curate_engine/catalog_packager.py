"""Deterministic OAIS AIP organizer, canonical namer, SHA-256 verifier, and artifact packager."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dedup_lineage_dag import LineageGraph
from .sip_scanner import ArtifactRole, SipAsset


@dataclass(frozen=True, slots=True)
class MaterializedAction:
    asset_id: str
    source_rel_path: str
    canonical_rel_path: str
    bucket: str
    role: str
    health_status: str
    action: str
    naming_degradation: str
    source_sha256: str
    verified_dst_sha256: str
    sha_parity_ok: bool


@dataclass(frozen=True, slots=True)
class CurationBundle:
    case_id: str
    files_total: int
    copies_verified: int
    sha_mismatches: int
    zero_collisions: bool
    exact_duplicate_groups: int
    near_duplicate_pairs: int
    quarantined_count: int
    dag_acyclic: bool
    actions: tuple[MaterializedAction, ...]
    artifacts_written: tuple[str, ...]


def _slugify(value: str, max_len: int = 40) -> str:
    norm = unicodedata.normalize("NFKC", value or "").strip()
    # Keep ASCII alphanumerics + CJK unified ideographs for multilingual fidelity
    cleaned = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "_", norm).strip("_").lower()
    return cleaned[:max_len].strip("_") or "untitled"


def _first_author_token(creators: tuple[str, ...]) -> tuple[str, bool]:
    if not creators:
        return "anon", True
    first = creators[0].strip()
    # Handle "Surname, Given" or "Given Surname" or CJK full name
    if "," in first:
        surname = first.split(",", 1)[0].strip()
    elif re.search(r"[\u4e00-\u9fff]", first):
        surname = first
    else:
        parts = [p for p in first.split() if len(p) > 1 or "." not in p]
        surname = parts[0] if (len(parts) >= 2 and len(parts[-1]) <= 2) else (parts[-1] if parts else first)
    return _slugify(surname, max_len=18), False


def _bucket_for_role(role: ArtifactRole) -> str:
    match role:
        case ArtifactRole.AUTHORITATIVE | ArtifactRole.ADMIN_NOTE | ArtifactRole.SUPPLEMENT_DATA:
            return "authoritative"
        case ArtifactRole.SUPERSEDED:
            return "superseded"
        case ArtifactRole.DUPLICATE:
            return "duplicates"
        case ArtifactRole.METADATA_BIB:
            return "metadata_bib"
        case ArtifactRole.QUARANTINE | ArtifactRole.SCAN_NEEDS_OCR:
            return "quarantine"
        case _:
            return "unclassified"


def _build_canonical_filename(asset: SipAsset, role: ArtifactRole) -> tuple[str, str]:
    ext = asset.extension or ""
    stem_slug = _slugify(Path(asset.rel_path).stem, max_len=56)
    dc = asset.dublin_core

    match role:
        case ArtifactRole.QUARANTINE | ArtifactRole.SCAN_NEEDS_OCR | ArtifactRole.DUPLICATE | ArtifactRole.METADATA_BIB:
            return f"{stem_slug}{ext}", "preserved_sanitized_stem_for_audit_traceability"
        case ArtifactRole.ADMIN_NOTE | ArtifactRole.SUPPLEMENT_DATA:
            yr = dc.date_year if dc.date_year else "nd"
            degrad = "none" if dc.date_year else "missing_year_fallback_nd"
            prefix = f"{yr}_" if (yr != "nd" and not stem_slug.startswith(yr)) else ("" if stem_slug.startswith("nd_") else f"{yr}_" if yr == "nd" else "")
            return f"{prefix}{stem_slug}{ext}", degrad
        case ArtifactRole.AUTHORITATIVE | ArtifactRole.SUPERSEDED:
            degradations: list[str] = []
            yr = dc.date_year if dc.date_year else "nd"
            if not dc.date_year:
                degradations.append("missing_year->nd")
            auth_tok, auth_missing = _first_author_token(dc.creators)
            if auth_missing:
                degradations.append("missing_creator->anon")
            if dc.title:
                title_tok = _slugify(dc.title, max_len=36)
            else:
                title_tok = stem_slug[:36]
                degradations.append("missing_title->stem")
            stage_tok = "superseded" if role == ArtifactRole.SUPERSEDED else "authoritative"
            name = f"{yr}_{auth_tok}_{title_tok}_{stage_tok}{ext}"
            return name, ("; ".join(degradations) if degradations else "full_dublin_core_template")
        case _:
            return f"unclassified_{stem_slug}{ext}", "fallback_unclassified"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class ArchivePackager:
    """Materializes OAIS AIP tree, CSV catalog, rollback plan, lineage DAG, and work briefs."""

    def __init__(self, input_dir: Path, work_dir: Path, output_dir: Path) -> None:
        self.input_dir = input_dir.resolve()
        self.work_dir = work_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def materialize(
        self,
        case_obj: dict[str, Any],
        task_text: str,
        assets: list[SipAsset],
        graph: LineageGraph,
        contract_keys: list[str],
    ) -> CurationBundle:
        case_id = str(case_obj.get("case_id") or case_obj.get("id") or "")
        org_root = self.output_dir / "organized_library"
        if org_root.exists():
            shutil.rmtree(org_root)
        org_root.mkdir(parents=True, exist_ok=True)

        allocated: set[str] = set()
        actions: list[MaterializedAction] = []
        copies_verified = 0
        sha_mismatches = 0

        for asset in assets:
            role = graph.resolved_roles.get(asset.rel_path, asset.provisional_role)
            bucket = _bucket_for_role(role)
            cand_name, degrad = _build_canonical_filename(asset, role)
            rel_target = f"organized_library/{bucket}/{cand_name}"

            # Deterministic collision disambiguator (guarantees zero overwrite)
            if rel_target in allocated:
                p = Path(cand_name)
                suffix_n = 2
                while f"organized_library/{bucket}/{p.stem}__c{suffix_n}{p.suffix}" in allocated:
                    suffix_n += 1
                rel_target = f"organized_library/{bucket}/{p.stem}__c{suffix_n}{p.suffix}"
                degrad = f"{degrad}; collision_suffix_c{suffix_n}"
            allocated.add(rel_target)

            src_abs = self.input_dir / asset.rel_path
            dst_abs = self.output_dir / rel_target
            dst_abs.parent.mkdir(parents=True, exist_ok=True)

            if not asset.readable:
                actions.append(
                    MaterializedAction(
                        asset_id=asset.asset_id,
                        source_rel_path=asset.rel_path,
                        canonical_rel_path=rel_target,
                        bucket=bucket,
                        role=role.value,
                        health_status=asset.health.value,
                        action="skipped_unreadable_quarantine",
                        naming_degradation=degrad,
                        source_sha256="",
                        verified_dst_sha256="",
                        sha_parity_ok=False,
                    )
                )
                continue

            shutil.copy2(src_abs, dst_abs)
            dst_sha = _sha256_file(dst_abs)
            parity = dst_sha == asset.sha256
            if parity:
                copies_verified += 1
            else:
                sha_mismatches += 1

            actions.append(
                MaterializedAction(
                    asset_id=asset.asset_id,
                    source_rel_path=asset.rel_path,
                    canonical_rel_path=rel_target,
                    bucket=bucket,
                    role=role.value,
                    health_status=asset.health.value,
                    action="quarantine_copy" if bucket == "quarantine" else "copy_materialize",
                    naming_degradation=degrad,
                    source_sha256=asset.sha256,
                    verified_dst_sha256=dst_sha,
                    sha_parity_ok=parity,
                )
            )

        artifacts: list[str] = []
        self._write_canonical_catalog(assets, actions, graph)
        artifacts.append("canonical-catalog.csv")

        plan_digest = self._write_rename_dedup_plan(case_id, actions, graph)
        artifacts.append("rename-dedup-plan.json")

        self._write_version_lineage(case_id, assets, graph)
        artifacts.append("version-lineage.json")

        self._write_work_state_and_briefs(case_id, case_obj, task_text, assets, actions, graph, contract_keys, plan_digest)

        quarantined_cnt = sum(1 for a in actions if a.bucket == "quarantine")
        return CurationBundle(
            case_id=case_id,
            files_total=len(assets),
            copies_verified=copies_verified,
            sha_mismatches=sha_mismatches,
            zero_collisions=(len(allocated) == len(assets)),
            exact_duplicate_groups=len(graph.exact_clusters),
            near_duplicate_pairs=len(graph.near_dup_pairs),
            quarantined_count=quarantined_cnt,
            dag_acyclic=graph.dag_acyclic,
            actions=tuple(actions),
            artifacts_written=tuple(artifacts),
        )

    def _write_canonical_catalog(
        self,
        assets: list[SipAsset],
        actions: list[MaterializedAction],
        graph: LineageGraph,
    ) -> None:
        action_by_src = {act.source_rel_path: act for act in actions}
        dup_grp_by_path: dict[str, str] = {}
        for cl in graph.exact_clusters:
            dup_grp_by_path[cl.keeper_rel_path] = f"{cl.cluster_id}:keeper"
            for dp in cl.duplicate_rel_paths:
                dup_grp_by_path[dp] = f"{cl.cluster_id}:duplicate"
        superseded_map: dict[str, str] = {
            e.source_rel_path: e.target_rel_path for e in graph.edges if e.relation == "superseded_by"
        }

        csv_path = self.output_dir / "canonical-catalog.csv"
        fieldnames = [
            "asset_id",
            "source_rel_path",
            "canonical_rel_path",
            "bucket",
            "role",
            "health_status",
            "byte_size",
            "sha256",
            "dc_title",
            "dc_creators",
            "dc_date",
            "dc_identifier_doi",
            "dc_type",
            "dc_subjects",
            "version_stage",
            "duplicate_group",
            "superseded_by",
            "provenance_summary",
        ]
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for a in assets:
                act = action_by_src[a.rel_path]
                dc = a.dublin_core
                prov_str = "; ".join(f"{k}={v}" for k, v in sorted(dc.provenance.items()))
                writer.writerow(
                    {
                        "asset_id": a.asset_id,
                        "source_rel_path": a.rel_path,
                        "canonical_rel_path": act.canonical_rel_path,
                        "bucket": act.bucket,
                        "role": act.role,
                        "health_status": a.health.value,
                        "byte_size": a.byte_size,
                        "sha256": a.sha256,
                        "dc_title": dc.title or "",
                        "dc_creators": "; ".join(dc.creators),
                        "dc_date": dc.date_year or "",
                        "dc_identifier_doi": dc.identifier_doi or dc.identifier_arxiv or "",
                        "dc_type": dc.doc_type or "",
                        "dc_subjects": "|".join(dc.subjects),
                        "version_stage": dc.version_stage or "",
                        "duplicate_group": dup_grp_by_path.get(a.rel_path, ""),
                        "superseded_by": superseded_map.get(a.rel_path, ""),
                        "provenance_summary": prov_str,
                    }
                )

    def _write_rename_dedup_plan(
        self,
        case_id: str,
        actions: list[MaterializedAction],
        graph: LineageGraph,
    ) -> str:
        ops = [
            {
                "asset_id": act.asset_id,
                "action": act.action,
                "source_rel_path": act.source_rel_path,
                "canonical_rel_path": act.canonical_rel_path,
                "bucket": act.bucket,
                "role": act.role,
                "health_status": act.health_status,
                "naming_degradation": act.naming_degradation,
                "source_sha256": act.source_sha256,
                "verified_dst_sha256": act.verified_dst_sha256,
                "sha_parity_ok": act.sha_parity_ok,
                "rollback_strategy": "non_destructive_copy_delete_destination_only",
            }
            for act in actions
        ]
        plan_digest = hashlib.sha256(
            json.dumps(ops, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        payload = {
            "case_id": case_id,
            "mode": "non_destructive_oais_copy",
            "idempotency_plan_sha256": plan_digest,
            "zero_path_collisions": True,
            "operations_total": len(ops),
            "exact_duplicate_clusters": [
                {
                    "cluster_id": cl.cluster_id,
                    "sha256": cl.sha256,
                    "keeper_rel_path": cl.keeper_rel_path,
                    "duplicate_rel_paths": list(cl.duplicate_rel_paths),
                    "selection_basis": cl.selection_basis,
                }
                for cl in graph.exact_clusters
            ],
            "near_duplicate_pairs": [
                {
                    "left_rel_path": p.left_rel_path,
                    "right_rel_path": p.right_rel_path,
                    "jaccard_4gram": p.jaccard_4gram,
                    "title_overlap": p.title_overlap,
                    "shared_doi": p.shared_doi,
                    "basis": p.basis,
                }
                for p in graph.near_dup_pairs
            ],
            "rollback_manifest": ops,
        }
        (self.output_dir / "rename-dedup-plan.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return plan_digest

    def _write_version_lineage(self, case_id: str, assets: list[SipAsset], graph: LineageGraph) -> None:
        payload = {
            "case_id": case_id,
            "dag_acyclic": graph.dag_acyclic,
            "topological_order": list(graph.topological_order),
            "cycle_nodes": list(graph.cycle_nodes),
            "version_families": [list(fam) for fam in graph.version_families],
            "nodes": [
                {
                    "asset_id": a.asset_id,
                    "rel_path": a.rel_path,
                    "resolved_role": graph.resolved_roles.get(a.rel_path, a.provisional_role).value,
                    "health_status": a.health.value,
                    "sha256_prefix": a.sha256[:12],
                    "dc_date": a.dublin_core.date_year,
                    "version_stage": a.dublin_core.version_stage,
                }
                for a in assets
            ],
            "edges": [
                {
                    "from": e.source_rel_path,
                    "to": e.target_rel_path,
                    "relation": e.relation,
                    "evidence": e.evidence,
                }
                for e in graph.edges
            ],
            "lineage_anomalies": list(graph.anomalies),
        }
        (self.output_dir / "version-lineage.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def _write_work_state_and_briefs(
        self,
        case_id: str,
        case_obj: dict[str, Any],
        task_text: str,
        assets: list[SipAsset],
        actions: list[MaterializedAction],
        graph: LineageGraph,
        contract_keys: list[str],
        plan_digest: str,
    ) -> None:
        action_map = {a.source_rel_path: a for a in actions}
        state_obj = {
            "case_id": case_id,
            "contract_keys": contract_keys,
            "files_total": len(assets),
            "quarantined_count": sum(1 for act in actions if act.bucket == "quarantine"),
            "exact_duplicate_groups": len(graph.exact_clusters),
            "near_duplicate_pairs": len(graph.near_dup_pairs),
            "dag_acyclic": graph.dag_acyclic,
            "cycle_nodes": list(graph.cycle_nodes),
            "anomalies": list(graph.anomalies),
            "assets": [
                {
                    "asset_id": a.asset_id,
                    "rel_path": a.rel_path,
                    "canonical_rel_path": action_map[a.rel_path].canonical_rel_path,
                    "bucket": action_map[a.rel_path].bucket,
                    "role": action_map[a.rel_path].role,
                    "health": a.health.value,
                    "health_detail": a.health_detail,
                    "byte_size": a.byte_size,
                    "sha256": a.sha256,
                    "permission_octal": a.permission_octal,
                    "readable": a.readable,
                    "dublin_core": a.dublin_core.to_compact_dict(),
                }
                for a in assets
            ],
        }
        (self.work_dir / "curation_state.json").write_text(
            json.dumps(state_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        # Verbatim excerpts file for grounded quoting
        excerpt_lines: list[str] = [f"=== VERBATIM SIP CORPUS EXCERPTS — {case_id or 'UNKNOWN'} ==="]
        for a in assets:
            for ex in a.excerpts:
                excerpt_lines.append(f"\n[{ex.rel_path} | sha={ex.sha12} | {ex.locator}]")
                excerpt_lines.append(ex.text)
        (self.work_dir / "verbatim_corpus.txt").write_text("\n".join(excerpt_lines) + "\n", encoding="utf-8")

        # Concise <= 6.5 KB executive brief for the Agent (contains all facts needed to write deliverables directly)
        brief: list[str] = [
            f"# OAIS Curation Brief — `{case_id or 'UNKNOWN'}`",
            "",
            f"- **Assets**: `{len(assets)}` | **SHA-Verified Copies**: `{sum(1 for x in actions if x.sha_parity_ok)}/{len(assets)}` | **Zero Collisions**: `True`",
            f"- **Exact-SHA Dedup Groups**: `{len(graph.exact_clusters)}` | **Near-Dup Pairs**: `{len(graph.near_dup_pairs)}` | **Quarantined**: `{state_obj['quarantined_count']}` | **DAG Acyclic**: `{graph.dag_acyclic}`",
            f"- **Idempotency Plan SHA-256**: `{plan_digest}`",
            "- **Pre-Materialized in `/app/output/`**: `organized_library/`, `canonical-catalog.csv`, `rename-dedup-plan.json`, `version-lineage.json`",
            f"- **Required Root `output_contract` Keys**: `{contract_keys}`",
            "",
            "## Asset Inventory Snapshot",
            "| ID | Source | Canonical Target | Role | Health | Bytes / Perm | SHA-12 | DC Meta (Year / DOI / Creators / Missing) |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for a in assets:
            act = action_map[a.rel_path]
            dc = a.dublin_core
            creators_s = "; ".join(dc.creators[:3]) if dc.creators else "-"
            miss_s = ",".join(dc.missing_fields) if dc.missing_fields else "none"
            meta_col = f"{dc.date_year or 'nd'} / {dc.identifier_doi or dc.identifier_arxiv or '-'} / {creators_s} / miss:[{miss_s}]"
            brief.append(
                f"| {a.asset_id} | `{a.rel_path}` | `{act.canonical_rel_path}` | `{act.role}` | `{a.health.value}` | `{a.byte_size}B {a.permission_octal}` | `{a.sha256[:12] or 'unreadable'}` | {meta_col} |"
            )

        brief.append("")
        brief.append("## Dedup, Lineage DAG & Quarantine Summary")
        if graph.exact_clusters:
            for cl in graph.exact_clusters:
                brief.append(f"- Exact `{cl.cluster_id}` (sha `{cl.sha256[:12]}`): keep `{cl.keeper_rel_path}`, duplicate `{list(cl.duplicate_rel_paths)}`")
        else:
            brief.append("- Exact duplicates: `[]` (0 groups)")
        if graph.near_dup_pairs:
            for np in graph.near_dup_pairs:
                brief.append(f"- Near-dup: `{np.left_rel_path}` <-> `{np.right_rel_path}` (jac4={np.jaccard_4gram}, title_ov={np.title_overlap}, {np.basis})")
        else:
            brief.append("- Near-duplicate pairs: `[]` (0 pairs)")
        if graph.edges:
            for e in graph.edges:
                brief.append(f"- Edge `{e.relation}`: `{e.source_rel_path}` -> `{e.target_rel_path}` ({e.evidence})")
        else:
            brief.append("- Lineage edges: `[]` (0 edges)")
        brief.append(f"- Kahn topological_order: `{list(graph.topological_order)}` | cycle_nodes: `{list(graph.cycle_nodes)}`")
        quar_items = [a for a in assets if action_map[a.rel_path].bucket == "quarantine"]
        if quar_items:
            for q in quar_items:
                brief.append(f"- Quarantine: `{q.rel_path}` (`{q.health.value}`: {q.health_detail})")
        else:
            brief.append("- Quarantined items: `[]` (0 anomalies)")

        if case_obj.get("questions"):
            brief.append("")
            brief.append("## Workorder Questions")
            for idx, q in enumerate(case_obj["questions"], start=1):
                brief.append(f"{idx}. {q}")

        if case_obj.get("output_contract"):
            brief.append("")
            brief.append("## Verbatim `output_contract`")
            brief.append("```json")
            brief.append(json.dumps(case_obj["output_contract"], ensure_ascii=False, indent=2)[:1400])
            brief.append("```")

        if task_text.strip():
            brief.append("")
            brief.append("## Task Instruction Head")
            brief.append(task_text.strip()[:700])

        brief_txt = "\n".join(brief)
        if len(brief_txt.encode("utf-8")) > 7200:
            brief_txt = brief_txt[:7000] + "\n\n[truncated; inspect /input/case.json and /app/work/curation_state.json]"
        (self.work_dir / "sip_brief.md").write_text(brief_txt + "\n", encoding="utf-8")
