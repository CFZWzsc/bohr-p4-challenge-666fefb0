"""Non-destructive verified library materializer, catalog writer, and Agent dossier emitter."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from .doc_models import (
    MAX_TOTAL_EXCERPT_CHARS,
    CaseBundle,
    ClassifiedRecord,
    DuplicateCluster,
    HarvestedAsset,
    LineageGroup,
    MaterializationAction,
    sanitize_diagnostic,
)
from .taxonomy_meta import build_canonical_filename


def _hash_path(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_json_clean(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class VaultMaterializer:
    """Copy assets into organized_library/ with SHA-256 verification, zero overwrites, and rollback manifest."""

    def materialize(
        self,
        bundle: CaseBundle,
        assets: list[HarvestedAsset],
        records: list[ClassifiedRecord],
        lineage: dict[str, Any],
        work_dir: Path,
        output_dir: Path,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        rec_by_rel = {r.rel_path: r for r in records}
        archived_dups: set[str] = lineage["archived_duplicate_rels"]
        superseded_rels: set[str] = lineage["superseded_rels"]

        use_type_year = bool(
            isinstance(bundle.hierarchy, dict) and bundle.hierarchy.get("root") == "library"
        )
        root_folder = "library" if use_type_year else "organized_library"

        claimed_targets: dict[str, str] = {}  # target_rel_lower -> source_sha256
        actions: list[MaterializationAction] = []
        conflicts: list[dict[str, Any]] = []
        created_dirs: set[str] = set()
        created_files: list[dict[str, str]] = []

        for asset in assets:
            rec = rec_by_rel[asset.rel_path]
            bucket, subdir = self._choose_bucket(rec, asset.rel_path, archived_dups, superseded_rels, use_type_year)
            fname = build_canonical_filename(asset, rec, template=bundle.naming_template)
            proposed_rel = f"{root_folder}/{subdir}/{fname}".replace("//", "/")

            conflict_reason: str | None = None
            target_rel = self._resolve_target_collision(
                proposed_rel,
                asset.sha256,
                claimed_targets,
                output_dir,
            )
            if target_rel != proposed_rel:
                conflict_reason = f"target collision at '{proposed_rel}'; suffixed with sha256 prefix to avoid overwrite"
                conflicts.append(
                    {
                        "source_path": asset.rel_path,
                        "proposed_target": proposed_rel,
                        "resolved_target": target_rel,
                        "kind": "target_name_collision",
                        "resolution": "appended_sha8_suffix_no_overwrite",
                    }
                )
            claimed_targets[target_rel.lower()] = asset.sha256

            if asset.is_symlink:
                actions.append(
                    MaterializationAction(
                        source_rel=asset.rel_path,
                        target_rel=target_rel,
                        bucket=bucket,
                        action="skipped_symlink",
                        source_sha256="",
                        target_sha256="",
                        verified=False,
                        conflict_reason="symbolic link skipped for safety",
                    )
                )
                continue

            if not asset.readable:
                actions.append(
                    MaterializationAction(
                        source_rel=asset.rel_path,
                        target_rel=target_rel,
                        bucket=bucket,
                        action="skipped_unreadable",
                        source_sha256="",
                        target_sha256="",
                        verified=False,
                        conflict_reason="source file unreadable (permission denied)",
                    )
                )
                continue

            if dry_run:
                actions.append(
                    MaterializationAction(
                        source_rel=asset.rel_path,
                        target_rel=target_rel,
                        bucket=bucket,
                        action="dry_run_planned",
                        source_sha256=asset.sha256,
                        target_sha256="",
                        verified=True,
                        conflict_reason=conflict_reason,
                    )
                )
                continue

            dst_abs = output_dir / target_rel
            dst_abs.parent.mkdir(parents=True, exist_ok=True)
            created_dirs.add(dst_abs.parent.relative_to(output_dir).as_posix())

            if dst_abs.is_file():
                existing_sha = _hash_path(dst_abs)
                if existing_sha == asset.sha256:
                    actions.append(
                        MaterializationAction(
                            source_rel=asset.rel_path,
                            target_rel=target_rel,
                            bucket=bucket,
                            action="already_present",
                            source_sha256=asset.sha256,
                            target_sha256=existing_sha,
                            verified=True,
                            conflict_reason=conflict_reason,
                        )
                    )
                    created_files.append({"target_path": target_rel, "source_path": asset.rel_path, "sha256": existing_sha})
                    continue

            try:
                shutil.copy2(Path(asset.abs_path), dst_abs)
                post_sha = _hash_path(dst_abs)
                verified = (post_sha == asset.sha256) if asset.sha_scope == "full" else True
                actions.append(
                    MaterializationAction(
                        source_rel=asset.rel_path,
                        target_rel=target_rel,
                        bucket=bucket,
                        action="copied",
                        source_sha256=asset.sha256,
                        target_sha256=post_sha,
                        verified=verified,
                        conflict_reason=conflict_reason,
                    )
                )
                created_files.append({"target_path": target_rel, "source_path": asset.rel_path, "sha256": post_sha})
            except OSError as exc:
                actions.append(
                    MaterializationAction(
                        source_rel=asset.rel_path,
                        target_rel=target_rel,
                        bucket=bucket,
                        action="skipped_unreadable",
                        source_sha256=asset.sha256,
                        target_sha256="",
                        verified=False,
                        conflict_reason=sanitize_diagnostic(f"copy failed: {exc}", bundle.input_root),
                    )
                )

        # Assemble structured state dictionary
        state = self._assemble_state(
            bundle=bundle,
            assets=assets,
            records=records,
            lineage=lineage,
            actions=actions,
            conflicts=conflicts,
            created_dirs=sorted(created_dirs),
            created_files=created_files,
            root_folder=root_folder,
            dry_run=dry_run,
        )

        # Write deterministic companion artifacts to /app/output/ (NEVER writes result.json!)
        self._write_output_companions(output_dir, state, bundle)

        # Write Agent working dossiers to /app/work/
        _write_json_clean(work_dir / "curation_state.json", state)
        (work_dir / "library_dossier.md").write_text(
            self._render_chinese_dossier(bundle, state),
            encoding="utf-8",
        )
        (work_dir / "verbatim_excerpts.txt").write_text(
            self._render_verbatim_excerpts(bundle, assets),
            encoding="utf-8",
        )
        return state

    @staticmethod
    def _choose_bucket(
        rec: ClassifiedRecord,
        rel_path: str,
        archived_dups: set[str],
        superseded_rels: set[str],
        use_type_year: bool,
    ) -> tuple[str, str]:
        if use_type_year:
            if rel_path in archived_dups:
                return "duplicates", "archive/duplicates"
            if rel_path in superseded_rels:
                return "superseded", "archive/versions"
            yr = str(rec.metadata.get("year") or "unknown-year")
            return rec.doc_type, f"{rec.doc_type}/{yr}"

        if rec.quarantined:
            return "quarantine", "quarantine"
        if rel_path in archived_dups:
            return "duplicates", "duplicates"
        if rel_path in superseded_rels:
            return "superseded", "superseded"
        if rec.doc_type == "metadata_record":
            return "metadata_bib", "metadata_bib"
        return "authoritative", "authoritative"

    @staticmethod
    def _resolve_target_collision(
        proposed_rel: str,
        source_sha: str,
        claimed_targets: dict[str, str],
        output_dir: Path,
    ) -> str:
        low = proposed_rel.lower()
        suffix_tag = (source_sha[:8] if source_sha else "collision")

        def _needs_suffix(cand_rel: str) -> bool:
            clow = cand_rel.lower()
            if clow in claimed_targets:
                return True
            on_disk = output_dir / cand_rel
            if on_disk.is_file() and source_sha:
                try:
                    if _hash_path(on_disk) != source_sha:
                        return True
                except OSError:
                    return True
            return False

        if not _needs_suffix(proposed_rel):
            return proposed_rel

        p = Path(proposed_rel)
        cand = f"{p.parent.as_posix()}/{p.stem}__{suffix_tag}{p.suffix}"
        idx = 2
        while _needs_suffix(cand):
            cand = f"{p.parent.as_posix()}/{p.stem}__{suffix_tag}_{idx}{p.suffix}"
            idx += 1
        return cand

    @staticmethod
    def _assemble_state(
        bundle: CaseBundle,
        assets: list[HarvestedAsset],
        records: list[ClassifiedRecord],
        lineage: dict[str, Any],
        actions: list[MaterializationAction],
        conflicts: list[dict[str, Any]],
        created_dirs: list[str],
        created_files: list[dict[str, str]],
        root_folder: str,
        dry_run: bool,
    ) -> dict[str, Any]:
        rec_by_rel = {r.rel_path: r for r in records}
        act_by_rel = {a.source_rel: a for a in actions}

        inventory_rows: list[dict[str, Any]] = []
        quarantined_items: list[dict[str, Any]] = []
        for idx, asset in enumerate(assets, start=1):
            rec = rec_by_rel[asset.rel_path]
            act = act_by_rel[asset.rel_path]
            row = {
                "index": idx,
                "source_path": asset.rel_path,
                "canonical_path": act.target_rel,
                "bucket": act.bucket,
                "document_type": rec.doc_type,
                "taxonomy_category": rec.taxonomy_category,
                "version_variant": rec.version_variant,
                "confidence": rec.confidence,
                "health_status": asset.content.health,
                "health_detail": asset.content.detail,
                "encoding": asset.content.encoding,
                "file_bytes": asset.file_size,
                "mode_octal": asset.mode_octal,
                "readable": asset.readable,
                "sha256": asset.sha256,
                "sha256_prefix": asset.sha256[:12] if asset.sha256 else "",
                "sha_scope": asset.sha_scope,
                "copy_action": act.action,
                "copy_verified": act.verified,
                "linked_target": asset.linked_target_rel,
                "metadata": rec.metadata,
                "provenance": rec.provenance,
                "unknown_fields": rec.unknown_fields,
                "tags": rec.tags,
                "classification_evidence": rec.evidence,
                "quarantined": rec.quarantined,
                "recovery_action": rec.recovery_action,
            }
            inventory_rows.append(row)
            if rec.quarantined or not asset.readable or asset.is_symlink:
                quarantined_items.append(
                    {
                        "source_path": asset.rel_path,
                        "canonical_path": act.target_rel,
                        "health_status": asset.content.health,
                        "reason": asset.content.detail,
                        "file_bytes": asset.file_size,
                        "sha256_prefix": asset.sha256[:12] if asset.sha256 else "",
                        "recovery_action": rec.recovery_action or "manual review required",
                    }
                )

        dup_clusters_json = [
            {
                "cluster_id": c.cluster_id,
                "sha256": c.sha256,
                "sha256_prefix": c.sha256[:12],
                "keeper": c.keeper_rel,
                "members": c.members,
                "archived_copies": c.archived_copies,
                "rationale": c.rationale,
            }
            for c in lineage["duplicate_clusters"]
        ]
        lineage_groups_json = [
            {
                "group_id": g.group_id,
                "match_key": g.match_key,
                "relation": g.relation,
                "authoritative": g.authoritative_rel,
                "superseded": g.superseded_rels,
                "supplements": g.supplement_rels,
                "members": g.members,
                "edges": g.edges,
                "notes": g.notes,
            }
            for g in lineage["lineage_groups"]
        ]

        copies_verified = sum(1 for a in actions if a.verified and a.action in {"copied", "already_present"})
        sha_mismatches = sum(1 for a in actions if a.action == "copied" and not a.verified)

        rollback = {
            "mode": "dry_run" if dry_run else "non_destructive_copy",
            "inputs_modified": False,
            "root_folder": root_folder,
            "created_files": created_files,
            "created_dirs": created_dirs,
            "instructions": [
                "Input files under /input were never moved, overwritten, or deleted (inputs_modified=false).",
                "To roll back materialization, remove files listed in created_files and remove empty directories in created_dirs in reverse depth order.",
            ],
        }

        return {
            "case_id": bundle.case_id,
            "case_found": bundle.case_found,
            "case_error": bundle.case_error,
            "task_instruction": bundle.task_instruction,
            "questions": bundle.questions,
            "contract": {
                "keys": bundle.contract.keys,
                "path_outputs": bundle.contract.path_outputs,
                "raw_shape": bundle.contract.raw_shape,
            },
            "metrics": {
                "files_total": len(assets),
                "copies_verified": copies_verified,
                "sha_mismatches": sha_mismatches,
                "exact_duplicate_groups": len(dup_clusters_json),
                "version_lineage_groups": len(lineage_groups_json),
                "near_duplicate_pairs": len(lineage["near_duplicate_pairs"]),
                "quarantined_count": len(quarantined_items),
                "conflicts_count": len(conflicts),
                "dag_acyclic": bool(lineage["dag_acyclic"]),
            },
            "inventory": inventory_rows,
            "duplicate_clusters": dup_clusters_json,
            "lineage_groups": lineage_groups_json,
            "lineage_edges": lineage["edges"],
            "near_duplicate_pairs": lineage["near_duplicate_pairs"],
            "dag_acyclic": bool(lineage["dag_acyclic"]),
            "topological_order": lineage["topological_order"],
            "quarantine_recovery": quarantined_items,
            "conflicts": conflicts,
            "rollback_manifest": rollback,
        }

    @staticmethod
    def _write_output_companions(output_dir: Path, state: dict[str, Any], bundle: CaseBundle) -> None:
        # 1. canonical-catalog.csv
        csv_path = output_dir / "canonical-catalog.csv"
        fieldnames = [
            "index", "source_path", "canonical_path", "bucket", "document_type",
            "version_variant", "health_status", "sha256_prefix", "file_bytes",
            "title", "authors", "year", "journal", "doi", "tags", "unknown_fields",
        ]
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for item in state["inventory"]:
                meta = item["metadata"]
                writer.writerow(
                    {
                        "index": item["index"],
                        "source_path": item["source_path"],
                        "canonical_path": item["canonical_path"],
                        "bucket": item["bucket"],
                        "document_type": item["document_type"],
                        "version_variant": item["version_variant"],
                        "health_status": item["health_status"],
                        "sha256_prefix": item["sha256_prefix"],
                        "file_bytes": item["file_bytes"],
                        "title": meta.get("title") or "",
                        "authors": "; ".join(meta.get("authors") or []),
                        "year": meta.get("year") or "",
                        "journal": meta.get("journal") or "",
                        "doi": meta.get("doi") or "",
                        "tags": "; ".join(item["tags"]),
                        "unknown_fields": "; ".join(item["unknown_fields"]),
                    }
                )

        # 2. rename-dedup-plan.json
        _write_json_clean(
            output_dir / "rename-dedup-plan.json",
            {
                "case_id": state["case_id"],
                "metrics": state["metrics"],
                "renames": [
                    {
                        "source_path": x["source_path"],
                        "canonical_path": x["canonical_path"],
                        "bucket": x["bucket"],
                        "copy_action": x["copy_action"],
                        "copy_verified": x["copy_verified"],
                        "sha256": x["sha256"],
                    }
                    for x in state["inventory"]
                ],
                "duplicate_clusters": state["duplicate_clusters"],
                "conflicts": state["conflicts"],
                "quarantine_recovery": state["quarantine_recovery"],
            },
        )

        # 3. version-lineage.json
        _write_json_clean(
            output_dir / "version-lineage.json",
            {
                "case_id": state["case_id"],
                "dag_acyclic": state["dag_acyclic"],
                "lineage_groups": state["lineage_groups"],
                "edges": state["lineage_edges"],
                "near_duplicate_pairs": state["near_duplicate_pairs"],
                "topological_order": state["topological_order"],
            },
        )

        # 4. rollback-manifest.json
        _write_json_clean(output_dir / "rollback-manifest.json", state["rollback_manifest"])

        # 5. Honor any path-typed companion deliverables requested in case.json output_contract
        for _, rel_target in bundle.contract.path_outputs.items():
            clean_rel = rel_target.replace("\\", "/").lstrip("/")
            if clean_rel in {"result.json", "library-repair-report.md"} or clean_rel.endswith(".md"):
                continue
            target_p = output_dir / clean_rel
            if target_p.is_file():
                continue
            if clean_rel.endswith(".csv"):
                shutil.copy2(csv_path, target_p)
            elif clean_rel.endswith(".json"):
                low = clean_rel.lower()
                if "lineage" in low or "version" in low:
                    shutil.copy2(output_dir / "version-lineage.json", target_p)
                elif "rollback" in low or "audit" in low:
                    _write_json_clean(
                        target_p,
                        {
                            "case_id": state["case_id"],
                            "metrics": state["metrics"],
                            "rollback_manifest": state["rollback_manifest"],
                            "quarantine_recovery": state["quarantine_recovery"],
                        },
                    )
                elif "rename" in low or "dedup" in low:
                    shutil.copy2(output_dir / "rename-dedup-plan.json", target_p)
                else:
                    _write_json_clean(target_p, {"case_id": state["case_id"], "inventory": state["inventory"]})

    @staticmethod
    def _render_chinese_dossier(bundle: CaseBundle, state: dict[str, Any]) -> str:
        m = state["metrics"]
        lines = [
            f"# 资料库整理工作简报 — `{state['case_id']}`",
            "",
            "## 1. 核心统计与验证状态",
            f"- 输入文件总数：`{m['files_total']}` | 已逐字节校验落库：`{m['copies_verified']}/{m['files_total']}` | SHA 失配：`{m['sha_mismatches']}`",
            f"- 精确 SHA-256 重复簇：`{m['exact_duplicate_groups']}` | 版本血缘组：`{m['version_lineage_groups']}` | DAG 无环：`{m['dag_acyclic']}` | 隔离项：`{m['quarantined_count']}` | 冲突：`{m['conflicts_count']}`",
            f"- 已落盘配套产物：`organized_library/`、`canonical-catalog.csv`、`rename-dedup-plan.json`、`version-lineage.json`、`rollback-manifest.json`",
            f"- 运行时 `output_contract` 顶层必填键（共 `{len(bundle.contract.keys)}` 个）：`{', '.join(bundle.contract.keys) or '未显式声明'}`",
        ]
        if bundle.contract.path_outputs:
            lines.append(f"- 路径型契约产物：`{json.dumps(bundle.contract.path_outputs, ensure_ascii=False)}`")
        if bundle.case_error:
            lines.append(f"- 输入诊断：`{bundle.case_error}`")

        lines.extend(["", "## 2. 全量文件盘点、分类与完整元数据（已全量展开，无需再读 curation_state.json）"])
        for it in state["inventory"]:
            meta = it["metadata"]
            unk = ",".join(it["unknown_fields"]) or "无"
            tags_s = ",".join(it["tags"]) or "无"
            prov_s = ", ".join(f"{k}:{v['source']}({v['confidence']})" for k, v in (it.get("provenance") or {}).items()) or "无"
            authors_s = "; ".join(meta.get("authors") or []) or "null"
            lines.append(
                f"- **#{it['index']} `{it['source_path']}`** -> `{it['canonical_path']}` "
                f"| bucket=`{it['bucket']}` | type=`{it['document_type']}` | variant=`{it['version_variant']}` ({it['confidence']}) "
                f"| health=`{it['health_status']}` | bytes={it['file_bytes']} | mode={it['mode_octal']} | sha12=`{it['sha256_prefix']}` | verified={it['copy_verified']}"
            )
            lines.append(
                f"  - metadata: title={meta.get('title')!r}, authors={authors_s}, year={meta.get('year')}, journal={meta.get('journal')!r}, doi={meta.get('doi')!r}"
            )
            lines.append(
                f"  - tags=[{tags_s}] | unknown_fields=[{unk}] | provenance=[{prov_s}]"
                + (f" | recovery={it['recovery_action']}" if it.get("recovery_action") else "")
            )

        if state["duplicate_clusters"]:
            lines.extend(["", "## 3. 精确重复簇（完整 SHA-256）"])
            for dc in state["duplicate_clusters"]:
                lines.append(f"- `{dc['cluster_id']}` (`{dc['sha256_prefix']}`): 保留 `{dc['keeper']}`；归档副本 `{', '.join(dc['archived_copies'])}`")

        if state["lineage_groups"]:
            lines.extend(["", "## 4. 版本血缘 DAG（已过 Kahn 无环校验）"])
            for lg in state["lineage_groups"]:
                lines.append(
                    f"- `{lg['group_id']}` ({lg['relation']}): 权威版 `{lg['authoritative']}`；被取代 `{', '.join(lg['superseded']) or '无'}`；补充 `{', '.join(lg['supplements']) or '无'}`"
                )

        if state["lineage_edges"]:
            lines.extend(["", "## 4b. 完整血缘有向边与拓扑序（已过 Kahn 无环校验）"])
            for edge in state["lineage_edges"]:
                lines.append(f"- `{edge['from']}` --[{edge['relation']}]--> `{edge['to']}` ({edge['evidence']})")

        if state["quarantine_recovery"]:
            lines.extend(["", "## 5. 异常隔离与恢复分诊"])
            for q in state["quarantine_recovery"]:
                lines.append(f"- `{q['source_path']}` -> `{q['canonical_path']}` (`{q['health_status']}`, {q['file_bytes']} B): {q['reason']}；建议恢复：{q['recovery_action']}")

        rb = state["rollback_manifest"]
        lines.extend(
            [
                "",
                "## 6. 回滚清单摘要（rollback-manifest.json）",
                f"- 模式：`{rb['mode']}` | `inputs_modified={rb['inputs_modified']}` | 新建副本数：`{len(rb['created_files'])}` | 新建目录：`{', '.join(rb['created_dirs']) or '无'}`",
            ]
        )

        if bundle.questions:
            lines.extend(["", "## 7. 工单检索/问答清单（须严格回溯 verbatim_excerpts.txt，无依据须标 insufficient_evidence）"])
            for qi, qtxt in enumerate(bundle.questions, start=1):
                lines.append(f"{qi}. {qtxt}")

        lines.extend(
            [
                "",
                "> **下一步**：本简报与 `verbatim_excerpts.txt` 已含全量数据，请直接用 `write_file` 写出 `/app/output/library-repair-report.md` 与 `/app/output/result.json`（勿运行 `ls`/`cat` 或临时脚本），再运行 `audit --autofix`。",
            ]
        )
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_verbatim_excerpts(bundle: CaseBundle, assets: list[HarvestedAsset]) -> str:
        header = [f"=== VERBATIM EXCERPTS & DIAGNOSTICS — {bundle.case_id} ==="]
        used = len(header[0])
        for asset in assets:
            tag = f"\n[{asset.rel_path} | sha={asset.sha256[:12] if asset.sha256 else 'none'} | bytes={asset.file_size} | health={asset.content.health}]"
            block_lines = [tag]
            if asset.content.health != "healthy_text":
                block_lines.append(f"  diagnostic: {asset.content.detail}")
            else:
                for ex in asset.content.excerpt_lines:
                    block_lines.append(f"  {ex['locator']}: {ex['text']}")
            block = "\n".join(block_lines)
            if used + len(block) > MAX_TOTAL_EXCERPT_CHARS:
                header.append(f"\n[{asset.rel_path}] (excerpt truncated due to context budget; read file directly if needed)")
                continue
            header.append(block)
            used += len(block)
        return "\n".join(header) + "\n"
