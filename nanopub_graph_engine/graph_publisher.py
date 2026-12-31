"""Non-destructive OAIS AIP materializer, companion artifact emitter, and <=6KB chunked dossier writer."""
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

from .orcid_trusty_ops import LineageTopology
from .trig_harvester import ArchiveAsset, CatalogRole

MAX_WORK_CHUNK_BYTES = 6500
MAX_WORK_CHUNK_CHARS = 6500
MAX_WORK_CHUNKS = 2


@dataclass(frozen=True, slots=True)
class PublishedOp:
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
class PublishedArchive:
    case_id: str
    files_total: int
    copies_verified: int
    sha_mismatches: int
    zero_collisions: bool
    exact_duplicate_groups: int
    near_duplicate_pairs: int
    quarantined_count: int
    dag_acyclic: bool
    idempotency_plan_sha256: str
    input_tree_sha256: str
    operations: tuple[PublishedOp, ...]
    artifacts_written: tuple[str, ...]
    work_dossier_files: tuple[str, ...]


class AipMaterializer:
    """Materializes byte-verified OAIS AIP tree, sibling catalogs, and <=6KB /app/work/nanopub_*.md chunks."""

    def __init__(self, input_dir: Path, work_dir: Path, output_dir: Path) -> None:
        self.input_dir = input_dir.resolve()
        self.work_dir = work_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _slug(val: str, limit: int = 40) -> str:
        norm = unicodedata.normalize("NFKC", val or "").strip()
        cleaned = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "_", norm).strip("_").lower()
        return cleaned[:limit].strip("_") or "untitled"

    @classmethod
    def _creator_slug(cls, creators: tuple[str, ...]) -> tuple[str, bool]:
        if not creators:
            return "anon", True
        lead = creators[0].strip()
        if "," in lead:
            fam = lead.split(",", 1)[0].strip()
        elif re.search(r"[\u4e00-\u9fff]", lead):
            fam = lead
        else:
            toks = [t for t in lead.split() if len(t) > 1 or "." not in t]
            fam = toks[0] if (len(toks) >= 2 and len(toks[-1]) <= 2) else (toks[-1] if toks else lead)
        return cls._slug(fam, limit=18), False

    @staticmethod
    def _role_bucket(role: CatalogRole) -> str:
        match role:
            case CatalogRole.AUTHORITATIVE | CatalogRole.ADMIN_NOTE | CatalogRole.SUPPLEMENT_DATA:
                return "authoritative"
            case CatalogRole.SUPERSEDED:
                return "superseded"
            case CatalogRole.DUPLICATE:
                return "duplicates"
            case CatalogRole.METADATA_BIB:
                return "metadata_bib"
            case CatalogRole.QUARANTINE | CatalogRole.SCAN_NEEDS_OCR:
                return "quarantine"
            case _:
                return "unclassified"

    @classmethod
    def _canonical_name(cls, asset: ArchiveAsset, role: CatalogRole) -> tuple[str, str]:
        ext = asset.extension or ""
        stem = cls._slug(Path(asset.rel_path).stem, limit=56)
        dc = asset.dublin_core

        match role:
            case CatalogRole.QUARANTINE | CatalogRole.SCAN_NEEDS_OCR | CatalogRole.DUPLICATE | CatalogRole.METADATA_BIB:
                return f"{stem}{ext}", "preserved_sanitized_stem_for_audit_traceability"
            case CatalogRole.ADMIN_NOTE | CatalogRole.SUPPLEMENT_DATA:
                yr = dc.date_year or "nd"
                note = "none" if dc.date_year else "missing_year_fallback_nd"
                if yr != "nd" and not stem.startswith(yr):
                    prefix = f"{yr}_"
                elif yr == "nd" and not stem.startswith("nd_"):
                    prefix = "nd_"
                else:
                    prefix = ""
                return f"{prefix}{stem}{ext}", note
            case CatalogRole.AUTHORITATIVE | CatalogRole.SUPERSEDED:
                notes: list[str] = []
                yr = dc.date_year or "nd"
                if not dc.date_year:
                    notes.append("missing_year->nd")
                auth, missing_auth = cls._creator_slug(dc.creators)
                if missing_auth:
                    notes.append("missing_creator->anon")
                if dc.title:
                    t_slug = cls._slug(dc.title, limit=36)
                else:
                    t_slug = stem[:36]
                    notes.append("missing_title->stem")
                tag = "superseded" if role == CatalogRole.SUPERSEDED else "authoritative"
                return f"{yr}_{auth}_{t_slug}_{tag}{ext}", ("; ".join(notes) if notes else "full_dublin_core_template")
            case _:
                return f"unclassified_{stem}{ext}", "fallback_unclassified"

    @staticmethod
    def _file_sha256(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for blk in iter(lambda: fh.read(65536), b""):
                h.update(blk)
        return h.hexdigest()

    @staticmethod
    def _provenance_flags(case_obj: dict[str, Any], task_text: str, topo: LineageTopology) -> tuple[bool, bool]:
        filtered_case = {k: v for k, v in (case_obj or {}).items() if k not in {"case_id", "id"}}
        hint = (json.dumps(filtered_case, ensure_ascii=False) + "\n" + (task_text or "")).lower()
        inc_orcid = len(topo.orcid_checks) > 0 or bool(re.search(r"\borcid\b", hint))
        inc_trig = (
            len(topo.trig_audits) > 0
            or len(topo.trusty_checks) > 0
            or bool(re.search(r"\b(?:trig|trusty|nanopub|nanopublication)\b", hint))
        )
        return inc_orcid, inc_trig

    def publish_stage_one(
        self,
        case_obj: dict[str, Any],
        task_text: str,
        assets: list[ArchiveAsset],
        topo: LineageTopology,
        contract_keys: list[str],
        contract_paths: list[str],
        input_tree_sha: str,
        input_file_hashes: dict[str, str],
    ) -> PublishedArchive:
        case_id = str(case_obj.get("case_id") or case_obj.get("id") or "")
        inc_orcid, inc_trig = self._provenance_flags(case_obj, task_text, topo)
        lib_dir = self.output_dir / "organized_library"
        if lib_dir.exists():
            shutil.rmtree(lib_dir)
        lib_dir.mkdir(parents=True, exist_ok=True)

        reserved: set[str] = set()
        ops: list[PublishedOp] = []
        verified_n = 0
        mismatch_n = 0

        for asset in assets:
            role = topo.resolved_roles.get(asset.rel_path, asset.provisional_role)
            bucket = self._role_bucket(role)
            cname, degrad = self._canonical_name(asset, role)
            target_rel = f"organized_library/{bucket}/{cname}"

            if target_rel in reserved:
                cand_p = Path(cname)
                idx = 2
                while f"organized_library/{bucket}/{cand_p.stem}__c{idx}{cand_p.suffix}" in reserved:
                    idx += 1
                target_rel = f"organized_library/{bucket}/{cand_p.stem}__c{idx}{cand_p.suffix}"
                degrad = f"{degrad}; collision_suffix_c{idx}"
            reserved.add(target_rel)

            src_abs = self.input_dir / asset.rel_path
            dst_abs = self.output_dir / target_rel
            dst_abs.parent.mkdir(parents=True, exist_ok=True)

            if not asset.readable:
                ops.append(
                    PublishedOp(
                        asset_id=asset.asset_id,
                        source_rel_path=asset.rel_path,
                        canonical_rel_path=target_rel,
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
            dst_sha = self._file_sha256(dst_abs)
            parity = dst_sha == asset.sha256
            if parity:
                verified_n += 1
            else:
                mismatch_n += 1

            ops.append(
                PublishedOp(
                    asset_id=asset.asset_id,
                    source_rel_path=asset.rel_path,
                    canonical_rel_path=target_rel,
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

        written: list[str] = []
        self._emit_catalog_csv(assets, ops, topo, include_orcid=inc_orcid)
        written.append("canonical-catalog.csv")

        plan_sha = self._emit_rename_dedup_json(case_id, ops, topo, include_trig=inc_trig)
        written.append("rename-dedup-plan.json")

        self._emit_lineage_json(case_id, assets, topo, include_orcid=inc_orcid, include_trig=inc_trig)
        written.append("version-lineage.json")

        # Emit optional alias/companion deliverables if explicitly mentioned in contract/task
        extra_written = self.emit_optional_contract_siblings(
            case_id=case_id,
            case_obj=case_obj,
            task_text=task_text,
            assets=assets,
            ops=ops,
            topo=topo,
            contract_paths=contract_paths,
            plan_sha=plan_sha,
        )
        written.extend(extra_written)

        dossier_files = self._emit_chunked_work_dossiers(
            case_id=case_id,
            case_obj=case_obj,
            task_text=task_text,
            assets=assets,
            ops=ops,
            topo=topo,
            contract_keys=contract_keys,
            contract_paths=contract_paths,
            plan_sha=plan_sha,
            input_tree_sha=input_tree_sha,
            input_file_hashes=input_file_hashes,
            include_orcid=inc_orcid,
            include_trig=inc_trig,
            companion_artifacts=["organized_library/"] + list(written) + ["library-repair-report.md"],
        )

        quar_n = sum(1 for o in ops if o.bucket == "quarantine")
        return PublishedArchive(
            case_id=case_id,
            files_total=len(assets),
            copies_verified=verified_n,
            sha_mismatches=mismatch_n,
            zero_collisions=(len(reserved) == len(assets)),
            exact_duplicate_groups=len(topo.exact_clusters),
            near_duplicate_pairs=len(topo.near_pairs),
            quarantined_count=quar_n,
            dag_acyclic=topo.dag_acyclic,
            idempotency_plan_sha256=plan_sha,
            input_tree_sha256=input_tree_sha,
            operations=tuple(ops),
            artifacts_written=tuple(written),
            work_dossier_files=tuple(dossier_files),
        )

    def _emit_catalog_csv(
        self,
        assets: list[ArchiveAsset],
        ops: list[PublishedOp],
        topo: LineageTopology,
        include_orcid: bool = False,
    ) -> None:
        op_by_src = {op.source_rel_path: op for op in ops}
        dup_tag: dict[str, str] = {}
        for cl in topo.exact_clusters:
            dup_tag[cl.keeper_rel_path] = f"{cl.cluster_id}:keeper"
            for dp in cl.duplicate_rel_paths:
                dup_tag[dp] = f"{cl.cluster_id}:duplicate"
        sup_map = {e.source_rel_path: e.target_rel_path for e in topo.edges if e.relation == "superseded_by"}
        orcid_map: dict[str, list[str]] = {}
        for oc in topo.orcid_checks:
            orcid_map.setdefault(oc.source_rel_path, []).append(f"{oc.orcid}({'valid' if oc.valid_checksum else 'invalid'})")

        cols = [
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
        ]
        if include_orcid:
            cols.append("orcid_validation")
        cols.append("provenance_summary")
        with (self.output_dir / "canonical-catalog.csv").open("w", encoding="utf-8", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=cols)
            wr.writeheader()
            for a in assets:
                op = op_by_src[a.rel_path]
                dc = a.dublin_core
                row = {
                    "asset_id": a.asset_id,
                    "source_rel_path": a.rel_path,
                    "canonical_rel_path": op.canonical_rel_path,
                    "bucket": op.bucket,
                    "role": op.role,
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
                    "duplicate_group": dup_tag.get(a.rel_path, ""),
                    "superseded_by": sup_map.get(a.rel_path, ""),
                    "provenance_summary": "; ".join(f"{k}={v}" for k, v in sorted(dc.provenance.items())),
                }
                if include_orcid:
                    row["orcid_validation"] = "; ".join(orcid_map.get(a.rel_path, []))
                wr.writerow(row)

    def _emit_rename_dedup_json(
        self,
        case_id: str,
        ops: list[PublishedOp],
        topo: LineageTopology,
        include_trig: bool = False,
    ) -> str:
        manifest_rows = [
            {
                "asset_id": op.asset_id,
                "action": op.action,
                "source_rel_path": op.source_rel_path,
                "canonical_rel_path": op.canonical_rel_path,
                "bucket": op.bucket,
                "role": op.role,
                "health_status": op.health_status,
                "naming_degradation": op.naming_degradation,
                "source_sha256": op.source_sha256,
                "verified_dst_sha256": op.verified_dst_sha256,
                "sha_parity_ok": op.sha_parity_ok,
                "rollback_strategy": "non_destructive_copy_delete_destination_only",
            }
            for op in ops
        ]
        plan_sha = hashlib.sha256(
            json.dumps(manifest_rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        doc: dict[str, Any] = {
            "case_id": case_id,
            "mode": "non_destructive_oais_copy",
            "idempotency_plan_sha256": plan_sha,
            "zero_path_collisions": True,
            "operations_total": len(manifest_rows),
            "exact_duplicate_clusters": [
                {
                    "cluster_id": cl.cluster_id,
                    "sha256": cl.sha256,
                    "keeper_rel_path": cl.keeper_rel_path,
                    "duplicate_rel_paths": list(cl.duplicate_rel_paths),
                    "selection_basis": cl.selection_basis,
                }
                for cl in topo.exact_clusters
            ],
            "near_duplicate_pairs": [
                {
                    "left_rel_path": np.left_rel_path,
                    "right_rel_path": np.right_rel_path,
                    "jaccard_4gram": np.jaccard_4gram,
                    "title_overlap": np.title_overlap,
                    "shared_doi": np.shared_doi,
                    "basis": np.basis,
                }
                for np in topo.near_pairs
            ],
            "rollback_manifest": manifest_rows,
        }
        if include_trig:
            doc["computed_provenance_trusty"] = topo.computed_provenance_trusty
        (self.output_dir / "rename-dedup-plan.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return plan_sha

    def _emit_lineage_json(
        self,
        case_id: str,
        assets: list[ArchiveAsset],
        topo: LineageTopology,
        include_orcid: bool = False,
        include_trig: bool = False,
    ) -> None:
        doc: dict[str, Any] = {
            "case_id": case_id,
            "dag_acyclic": topo.dag_acyclic,
            "indegree_init": dict(topo.indegree_init),
            "topological_order": list(topo.topological_order),
            "emitted_nodes_count": len(topo.topological_order),
            "cycle_nodes": list(topo.cycle_nodes),
            "directive_quotes": list(topo.directive_quotes),
            "version_families": [list(fam) for fam in topo.version_families],
            "nodes": [
                {
                    "asset_id": a.asset_id,
                    "rel_path": a.rel_path,
                    "resolved_role": topo.resolved_roles.get(a.rel_path, a.provisional_role).value,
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
                for e in topo.edges
            ],
            "lineage_anomalies": list(topo.anomalies),
        }
        if include_orcid or include_trig:
            prov_block: dict[str, Any] = {}
            if include_trig:
                prov_block["computed_local_trusty_digest"] = topo.computed_provenance_trusty
                prov_block["trusty_uri_checks"] = [tc.to_dict() for tc in topo.trusty_checks]
                prov_block["trig_nanopub_audits"] = [ta.to_dict() for ta in topo.trig_audits]
            if include_orcid:
                prov_block["orcid_mod11_2_checks"] = [oc.to_dict() for oc in topo.orcid_checks]
            doc["provenance_audit"] = prov_block
        (self.output_dir / "version-lineage.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def emit_optional_contract_siblings(
        self,
        case_id: str,
        case_obj: dict[str, Any],
        task_text: str,
        assets: list[ArchiveAsset],
        ops: list[PublishedOp],
        topo: LineageTopology,
        contract_paths: list[str],
        plan_sha: str,
    ) -> list[str]:
        """Emit optional requested sibling files (inventory.json, classification-map.csv, rename-plan.json, audit-log.json, *.trig)."""
        hint_blob = json.dumps(case_obj, ensure_ascii=False) + "\n" + (task_text or "")
        requested = set(contract_paths)
        for cand in ("inventory.json", "classification-map.csv", "rename-plan.json", "audit-log.json"):
            if cand in hint_blob:
                requested.add(cand)

        emitted: list[str] = []
        op_map = {o.source_rel_path: o for o in ops}

        if "inventory.json" in requested:
            inv = {
                "case_id": case_id,
                "files_total": len(assets),
                "items": [
                    {
                        "id": a.asset_id,
                        "source_path": a.rel_path,
                        "canonical_path": op_map[a.rel_path].canonical_rel_path,
                        "bucket": op_map[a.rel_path].bucket,
                        "role": op_map[a.rel_path].role,
                        "health_status": a.health.value,
                        "sha256": a.sha256,
                        "tags": list(a.dublin_core.subjects),
                        "version_stage": a.dublin_core.version_stage,
                        "dublin_core": a.dublin_core.as_dict(),
                    }
                    for a in assets
                ],
            }
            (self.output_dir / "inventory.json").write_text(json.dumps(inv, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            emitted.append("inventory.json")

        if "classification-map.csv" in requested:
            shutil.copy2(self.output_dir / "canonical-catalog.csv", self.output_dir / "classification-map.csv")
            emitted.append("classification-map.csv")

        if "rename-plan.json" in requested:
            shutil.copy2(self.output_dir / "rename-dedup-plan.json", self.output_dir / "rename-plan.json")
            emitted.append("rename-plan.json")

        if "audit-log.json" in requested:
            log = {
                "case_id": case_id,
                "idempotency_plan_sha256": plan_sha,
                "dag_acyclic": topo.dag_acyclic,
                "copies_verified": sum(1 for o in ops if o.sha_parity_ok),
                "skipped_or_quarantined": [
                    {"id": o.asset_id, "source_rel_path": o.source_rel_path, "health_status": o.health_status, "action": o.action}
                    for o in ops
                    if o.bucket == "quarantine" or not o.sha_parity_ok
                ],
                "anomalies": list(topo.anomalies),
            }
            (self.output_dir / "audit-log.json").write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            emitted.append("audit-log.json")

        for p_rel in sorted(requested):
            if p_rel.endswith(".trig"):
                trig_target = self.output_dir / p_rel
                trig_target.parent.mkdir(parents=True, exist_ok=True)
                trig_target.write_text(self._render_provenance_trig(case_id, assets, topo), encoding="utf-8")
                emitted.append(p_rel)

        return emitted

    @staticmethod
    def _render_provenance_trig(case_id: str, assets: list[ArchiveAsset], topo: LineageTopology) -> str:
        safe_cid = re.sub(r"[^A-Za-z0-9_-]+", "_", case_id or "archive")
        code = topo.computed_provenance_trusty
        lines = [
            f"@prefix : <http://purl.org/np/{safe_cid}.{code}#> .",
            "@prefix np: <http://www.nanopub.org/nschema#> .",
            "@prefix dct: <http://purl.org/dc/terms/> .",
            "@prefix prov: <http://www.w3.org/ns/prov#> .",
            "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
            "",
            ":Head {",
            "  : a np:Nanopublication ;",
            "    np:hasAssertion :assertion ;",
            "    np:hasProvenance :provenance ;",
            "    np:hasPublicationInfo :pubinfo .",
            "}",
            "",
            ":assertion {",
        ]
        for a in assets[:20]:
            role = topo.resolved_roles.get(a.rel_path, a.provisional_role).value
            aid = re.sub(r"[^A-Za-z0-9_-]+", "_", a.asset_id)
            lines.append(f'  :{aid} dct:identifier "{a.rel_path}" ; dct:type "{role}" .')
        lines.extend(
            [
                "}",
                "",
                ":provenance {",
                f'  :assertion prov:wasDerivedFrom "{safe_cid}" ;',
                f'    dct:description "OAIS deterministic inventory ({len(assets)} assets, dag_acyclic={str(topo.dag_acyclic).lower()})" .',
                "}",
                "",
                ":pubinfo {",
                '  : dct:creator "oais-nanopub-archive-curator" ;',
                f'    dct:identifier "{code}" .',
                "}",
            ]
        )
        return "\n".join(lines) + "\n"

    def _emit_chunked_work_dossiers(
        self,
        case_id: str,
        case_obj: dict[str, Any],
        task_text: str,
        assets: list[ArchiveAsset],
        ops: list[PublishedOp],
        topo: LineageTopology,
        contract_keys: list[str],
        contract_paths: list[str],
        plan_sha: str,
        input_tree_sha: str,
        input_file_hashes: dict[str, str],
        include_orcid: bool = False,
        include_trig: bool = False,
        companion_artifacts: list[str] | None = None,
    ) -> list[str]:
        # Clean previous chunk files to prevent stale reads
        for stale in self.work_dir.glob("nanopub_chunk_*.md"):
            try:
                stale.unlink()
            except OSError:
                pass

        op_map = {o.source_rel_path: o for o in ops}

        # 1. Chunked verbatim excerpts strictly <= 6,500 chars per file and <= 2 chunks (<= 3 dossier files total)
        # Skip exact-duplicate mirrors (identical bytes already verbatim under their keeper) to keep dossiers compact.
        chunk_files: list[str] = []
        raw_sections: list[str] = []
        role_priority = {
            "authoritative": 0,
            "admin_note": 1,
            "superseded": 2,
            "supplement_data": 3,
            "metadata_bib": 4,
            "quarantine": 5,
            "scan_needs_ocr": 5,
        }
        ordered_assets = sorted(
            assets,
            key=lambda x: (role_priority.get(op_map[x.rel_path].role, 6), x.rel_path),
        )
        for a in ordered_assets:
            if op_map[a.rel_path].role == "duplicate":
                continue
            for ex in a.excerpts:
                header = f"## [{ex.rel_path} | id={a.asset_id} | sha12={ex.sha12} | {ex.locator}]\n"
                body = ex.text.strip()
                if not body:
                    continue
                if len(header + body + "\n\n") <= MAX_WORK_CHUNK_CHARS - 250 and len((header + body + "\n\n").encode("utf-8")) <= MAX_WORK_CHUNK_BYTES - 250:
                    raw_sections.append(header + body + "\n")
                else:
                    # Split long excerpt cleanly across chunks without losing verbatim substrings
                    buf_lines: list[str] = []
                    buf_chars = len(header) + 64
                    part_idx = 1
                    for ln in body.splitlines():
                        ln_chars = len(ln) + 1
                        if buf_lines and buf_chars + ln_chars > MAX_WORK_CHUNK_CHARS - 250:
                            raw_sections.append(f"## [{ex.rel_path} | id={a.asset_id} | {ex.locator} | part {part_idx}]\n" + "\n".join(buf_lines) + "\n")
                            buf_lines = [ln]
                            buf_chars = len(header) + 64 + ln_chars
                            part_idx += 1
                        else:
                            buf_lines.append(ln)
                            buf_chars += ln_chars
                    if buf_lines:
                        raw_sections.append(f"## [{ex.rel_path} | id={a.asset_id} | {ex.locator} | part {part_idx}]\n" + "\n".join(buf_lines) + "\n")

        if not raw_sections:
            raw_sections.append("## [empty_corpus]\nNo readable source text excerpts extracted.\n")

        current_parts: list[str] = []
        current_chars = 0
        chunk_idx = 1

        def _flush_chunk() -> None:
            nonlocal chunk_idx, current_parts, current_chars
            if not current_parts:
                return
            fname = f"nanopub_chunk_{chunk_idx:02d}.md"
            banner = f"# Verbatim Source Chunk {chunk_idx:02d} — `{case_id or 'UNKNOWN'}`\n\n"
            content = banner + "\n".join(current_parts)
            if len(content) > 6800:
                content = content[:6770].rstrip() + "\n"
            encoded = content.encode("utf-8")
            if len(encoded) > 6900:
                content = encoded[:6870].decode("utf-8", errors="ignore").rstrip() + "\n"
            (self.work_dir / fname).write_text(content, encoding="utf-8")
            chunk_files.append(fname)
            chunk_idx += 1
            current_parts = []
            current_chars = 0

        for sec in raw_sections:
            sec_c = len(sec) + 1
            if current_parts and (current_chars + sec_c + 120) > MAX_WORK_CHUNK_CHARS:
                if chunk_idx >= MAX_WORK_CHUNKS:
                    # Keep <= MAX_WORK_CHUNKS chunks (<= 3 dossier files total); pack concise excerpt tail into final chunk
                    rem = max(0, MAX_WORK_CHUNK_CHARS - current_chars - 160)
                    if rem >= 180:
                        current_parts.append(sec[:rem].rstrip() + "\n")
                        current_chars += rem
                    break
                _flush_chunk()
            current_parts.append(sec)
            current_chars += sec_c
        _flush_chunk()

        # 2. Compact index dossier (/app/work/nanopub_index.md strictly <= 6,400 chars)
        meta_line = f"- **Input Tree SHA**: `{input_tree_sha[:16]}` | **Plan SHA**: `{plan_sha[:16]}`"
        if include_trig:
            meta_line += f" | **Trusty**: `{topo.computed_provenance_trusty}`"
        idx_lines: list[str] = [
            f"# Archive Curation Index — `{case_id or 'UNKNOWN'}`",
            "",
            f"- **Assets**: `{len(assets)}` | **SHA Parity**: `{sum(1 for x in ops if x.sha_parity_ok)}/{len(assets)}` | **Exact Dups**: `{len(topo.exact_clusters)}` | **Near Dups**: `{len(topo.near_pairs)}` | **Quarantined**: `{sum(1 for x in ops if x.bucket == 'quarantine')}` | **DAG Acyclic**: `{topo.dag_acyclic}`",
            meta_line,
            f"- **Read Next Chunks**: `{chunk_files}`",
            f"- **Root `output_contract` Keys**: `{contract_keys}`",
            "",
            "## Asset Inventory",
            "| ID | Source -> Canonical | Role/Health | Bytes/Perm/SHA10 | Year/DOI/Miss |",
            "|---|---|---|---|---|",
        ]
        for a in assets:
            op = op_map[a.rel_path]
            dc = a.dublin_core
            ms = ",".join(dc.missing_fields[:4]) if dc.missing_fields else "none"
            idx_lines.append(
                f"| {a.asset_id} | `{a.rel_path}` -> `{op.canonical_rel_path}` | `{op.role}`/`{a.health.value}` | `{a.byte_size}B {a.permission_octal} {a.sha256[:10] or 'unread'}` | {dc.date_year or 'nd'} / {dc.identifier_doi or dc.identifier_arxiv or '-'} / [{ms}] |"
            )

        idx_lines.append("")
        idx_lines.append("## Dedup, Kahn DAG & Quarantine")
        if topo.exact_clusters:
            for cl in topo.exact_clusters:
                idx_lines.append(f"- Exact `{cl.cluster_id}` (`{cl.sha256[:12]}`): keep `{cl.keeper_rel_path}`, dup `{list(cl.duplicate_rel_paths)}`")
        else:
            idx_lines.append("- Exact duplicates: `[]`")
        if topo.near_pairs:
            for np in topo.near_pairs[:6]:
                idx_lines.append(f"- Near-dup: `{np.left_rel_path}` <-> `{np.right_rel_path}` ({np.basis})")
        if topo.edges:
            for e in topo.edges[:10]:
                idx_lines.append(f"- Edge `{e.relation}`: `{e.source_rel_path}` -> `{e.target_rel_path}` ({e.evidence})")
        idx_lines.append(f"- Kahn: `indegree_init={dict(topo.indegree_init)}` | `topo={list(topo.topological_order)}` | `cycles={list(topo.cycle_nodes)}`")

        quar = [a for a in assets if op_map[a.rel_path].bucket == "quarantine"]
        if quar:
            for q in quar:
                idx_lines.append(f"- Quarantine: `{q.rel_path}` (`{q.health.value}`, `{q.byte_size}B`: {q.health_detail})")
        else:
            idx_lines.append("- Quarantined items: `[]`")

        if include_orcid and topo.orcid_checks:
            for oc in topo.orcid_checks:
                idx_lines.append(f"- ORCID `{oc.orcid}` ({oc.source_rel_path}): valid_mod11_2=`{oc.valid_checksum}`")
        if include_trig and topo.trusty_checks:
            for tc in topo.trusty_checks:
                idx_lines.append(f"- Trusty `{tc.artifact_code}` ({tc.source_rel_path}): valid_ra43=`{tc.syntax_valid_ra43}`")
        if include_trig and topo.trig_audits:
            for ta in topo.trig_audits:
                idx_lines.append(f"- TriG `{ta.source_rel_path}`: graphs={ta.graph_count}, valid_4graph=`{ta.valid_nanopub_quads}`, issues={list(ta.issues)}")

        if case_obj.get("questions"):
            idx_lines.append("")
            idx_lines.append("## Workorder Questions")
            for i, q in enumerate(case_obj["questions"], start=1):
                idx_lines.append(f"{i}. {q}")

        if case_obj.get("output_contract"):
            idx_lines.append("")
            idx_lines.append("## `output_contract` Keys")
            idx_lines.append("```json")
            idx_lines.append(json.dumps(case_obj["output_contract"], ensure_ascii=False, indent=2)[:850])
            idx_lines.append("```")

        if task_text.strip():
            idx_lines.append("")
            idx_lines.append("## Task Focus")
            idx_lines.append(task_text.strip()[:320])

        handoff_footer = (
            "\n## Fast Semantic Enrichment & Finalize\n"
            "- Baseline `/app/output/result.json` (`status=\"completed\"`) and companion artifacts are already materialized.\n"
            "- **Write `/app/work/nanopub_curate_payload.json`** (compact JSON, `<= 8.5 KB`): supply `status` (`\"completed\"`), `workorder_answers` (exact verbatim quotes + deltas, or `insufficient_evidence`), `version_evolution_analysis`, `curation_judgments`, `uncertainty`, `missing_information`, `change_log`. Per-file inventory, metadata, dedup/lineage, quarantine, and rollback tables are populated automatically by `finalize`.\n"
            "- **Write `/app/work/nanopub_synthesis_report.md`** (`<= 8.5 KB`): cohesive 6-element archival repair report + grounded Q&A. Keep quarantined bytes untouched and recommend upstream re-acquisition + SHA-256 verification.\n"
            "- **Finalize & Stop**: run `python3 -B /skills/weekly-skill/scripts/run_skill.py finalize --input /input --work /app/work --output /app/output --autofix` and stop once `DONE_STOP_NOW` is returned.\n"
        )
        body_budget = 6400 - len(handoff_footer)
        idx_body = "\n".join(idx_lines)
        if len(idx_body) > body_budget:
            idx_body = idx_body[: max(800, body_budget - 40)].rstrip() + "\n...[see chunks]"
        idx_full = idx_body + handoff_footer
        if len(idx_full.encode("utf-8")) > 6850:
            trim_n = max(600, body_budget - 300)
            idx_full = idx_body[:trim_n].rstrip() + "\n...[see chunks]" + handoff_footer
        (self.work_dir / "nanopub_index.md").write_text(idx_full, encoding="utf-8")

        # 3. Full deterministic state JSON for Step-3 finalize verifier
        state = {
            "case_id": case_id,
            "contract_keys": contract_keys,
            "contract_paths": contract_paths,
            "companion_artifacts": list(companion_artifacts or ["organized_library/", "canonical-catalog.csv", "rename-dedup-plan.json", "version-lineage.json", "library-repair-report.md"]),
            "include_orcid_audit": include_orcid,
            "include_trig_trusty_audit": include_trig,
            "input_tree_sha256": input_tree_sha,
            "input_file_hashes": input_file_hashes,
            "idempotency_plan_sha256": plan_sha,
            "computed_provenance_trusty": topo.computed_provenance_trusty if include_trig else "",
            "files_total": len(assets),
            "copies_verified": sum(1 for o in ops if o.sha_parity_ok),
            "quarantined_count": sum(1 for o in ops if o.bucket == "quarantine"),
            "exact_duplicate_groups": len(topo.exact_clusters),
            "near_duplicate_pairs": len(topo.near_pairs),
            "dag_acyclic": topo.dag_acyclic,
            "indegree_init": dict(topo.indegree_init),
            "topological_order": list(topo.topological_order),
            "emitted_nodes_count": len(topo.topological_order),
            "cycle_nodes": list(topo.cycle_nodes),
            "directive_quotes": list(topo.directive_quotes),
            "exact_clusters": [
                {
                    "cluster_id": cl.cluster_id,
                    "sha256_prefix": cl.sha256[:12],
                    "keeper_path": cl.keeper_rel_path,
                    "duplicate_paths": list(cl.duplicate_rel_paths),
                    "selection_basis": cl.selection_basis,
                }
                for cl in topo.exact_clusters
            ],
            "near_pairs": [
                {
                    "left_path": np.left_rel_path,
                    "right_path": np.right_rel_path,
                    "jaccard_4gram": np.jaccard_4gram,
                    "basis": np.basis,
                }
                for np in topo.near_pairs
            ],
            "edges": [
                {
                    "from_path": e.source_rel_path,
                    "to_path": e.target_rel_path,
                    "relation": e.relation,
                    "evidence": e.evidence,
                }
                for e in topo.edges
            ],
            "anomalies": list(topo.anomalies),
            "orcid_checks": [oc.to_dict() for oc in topo.orcid_checks],
            "trusty_checks": [tc.to_dict() for tc in topo.trusty_checks],
            "trig_audits": [ta.to_dict() for ta in topo.trig_audits],
            "questions": list(case_obj.get("questions") or []),
            "work_dossier_files": ["nanopub_index.md"] + chunk_files,
            "assets": [
                {
                    "asset_id": a.asset_id,
                    "rel_path": a.rel_path,
                    "canonical_rel_path": op_map[a.rel_path].canonical_rel_path,
                    "bucket": op_map[a.rel_path].bucket,
                    "role": op_map[a.rel_path].role,
                    "naming_degradation": op_map[a.rel_path].naming_degradation,
                    "sha_parity_ok": op_map[a.rel_path].sha_parity_ok,
                    "health": a.health.value,
                    "health_detail": a.health_detail,
                    "byte_size": a.byte_size,
                    "sha256": a.sha256,
                    "permission_octal": a.permission_octal,
                    "readable": a.readable,
                    "dublin_core": a.dublin_core.as_dict(),
                }
                for a in assets
            ],
        }
        (self.work_dir / "nanopub_state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return ["nanopub_index.md"] + chunk_files
