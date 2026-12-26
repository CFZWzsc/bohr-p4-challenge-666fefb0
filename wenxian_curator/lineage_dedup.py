"""Exact SHA-256 deduplication and Kahn-verified acyclic version lineage DAG."""
from __future__ import annotations

import re
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from .doc_models import (
    ClassifiedRecord,
    DuplicateCluster,
    HarvestedAsset,
    LineageGroup,
)

COPY_NAME_MARKERS: tuple[str, ...] = (
    "copy", "backup", "mirror", "dup", "duplicate", "(1)", "(2)", "副本", "备份",
)
COPY_DIR_MARKERS: tuple[str, ...] = (
    "backup", "backups", "dup", "dups", "duplicate", "duplicates", "duplicates_raw", "mirror", "mirror_backup", "archive",
)

VARIANT_RANK: dict[str, int] = {
    "formal": 0,
    "revision": 1,
    "preprint": 2,
    "other": 3,
    "supplement": 4,
    "dataset": 5,
    "admin_note": 6,
    "metadata_record": 7,
    "quarantined": 8,
}


def _title_tokens(title: str | None) -> set[str]:
    if not title:
        return set()
    toks = set(re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", title.lower()))
    stop = {"the", "and", "for", "with", "from", "using", "study", "analysis", "based", "paper", "preprint", "formal"}
    return toks - stop


def _token_jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class _DisjointSet:
    def __init__(self, nodes: list[str]) -> None:
        self.parent = {n: n for n in nodes}

    def find(self, x: str) -> str:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


class LineageGraphBuilder:
    """Detect exact byte duplicates, near-duplicates, and verified acyclic version lineage DAG."""

    def build(
        self,
        assets: list[HarvestedAsset],
        records: list[ClassifiedRecord],
    ) -> dict[str, Any]:
        asset_by_rel = {a.rel_path: a for a in assets}
        rec_by_rel = {r.rel_path: r for r in records}
        sidecar_targets = {a.linked_target_rel for a in assets if a.is_sidecar and a.linked_target_rel}

        # 1. Exact byte duplicates (full SHA-256, readable, non-empty)
        sha_buckets: dict[str, list[str]] = defaultdict(list)
        for asset in assets:
            if asset.readable and asset.file_size > 0 and asset.sha_scope == "full" and asset.sha256:
                sha_buckets[asset.sha256].append(asset.rel_path)

        dup_clusters: list[DuplicateCluster] = []
        archived_dup_rels: set[str] = set()
        dup_keeper_of: dict[str, str] = {}

        cluster_idx = 0
        for sha_hex in sorted(sha_buckets.keys()):
            members = sorted(sha_buckets[sha_hex])
            if len(members) < 2:
                continue
            cluster_idx += 1
            ordered = sorted(
                members,
                key=lambda rel: self._dup_keeper_sort_key(asset_by_rel[rel], rec_by_rel[rel], rel in sidecar_targets),
            )
            keeper = ordered[0]
            others = ordered[1:]
            for m in others:
                archived_dup_rels.add(m)
                dup_keeper_of[m] = keeper
            dup_clusters.append(
                DuplicateCluster(
                    cluster_id=f"DUP-{cluster_idx:02d}",
                    sha256=sha_hex,
                    keeper_rel=keeper,
                    members=ordered,
                    archived_copies=others,
                    rationale=f"exact SHA-256 ({sha_hex[:12]}) match; retained '{keeper}' over backup/copy path(s)",
                )
            )

        # 2. Extract cross-document hints from admin notes
        admin_hints = self._extract_admin_note_hints(assets, rec_by_rel)

        # 3. Pairwise scholarly version/near-duplicate linking (excluding archived exact duplicates and quarantined files)
        scholarly_rels = [
            r.rel_path
            for r in records
            if r.rel_path not in archived_dup_rels
            and not r.quarantined
            and r.doc_type not in {"metadata_record", "admin_note", "dataset"}
        ]

        dsu = _DisjointSet(scholarly_rels)
        pair_reasons: dict[tuple[str, str], list[str]] = defaultdict(list)
        near_dup_pairs: list[dict[str, Any]] = []

        for i in range(len(scholarly_rels)):
            ra = scholarly_rels[i]
            rec_a = rec_by_rel[ra]
            toks_a = _title_tokens(rec_a.metadata.get("title") or Path(ra).stem)
            doi_a = (rec_a.metadata.get("doi") or "").lower()
            arx_a = (rec_a.metadata.get("arxiv_id") or "").lower()
            auth_a = (rec_a.metadata.get("first_author") or "").lower()

            for j in range(i + 1, len(scholarly_rels)):
                rb = scholarly_rels[j]
                rec_b = rec_by_rel[rb]
                toks_b = _title_tokens(rec_b.metadata.get("title") or Path(rb).stem)
                doi_b = (rec_b.metadata.get("doi") or "").lower()
                arx_b = (rec_b.metadata.get("arxiv_id") or "").lower()
                auth_b = (rec_b.metadata.get("first_author") or "").lower()

                reasons: list[str] = []
                sim = _token_jaccard(toks_a, toks_b)
                if doi_a and doi_a == doi_b:
                    reasons.append(f"shared_doi:{doi_a}")
                if arx_a and arx_a == arx_b:
                    reasons.append(f"shared_arxiv:{arx_a}")
                if (ra, rb) in admin_hints or (rb, ra) in admin_hints:
                    reasons.append("admin_version_note_link")
                if sim >= 0.55 and (not auth_a or not auth_b or auth_a == auth_b):
                    reasons.append(f"title_jaccard:{sim:.2f}")
                elif sim >= 0.40 and auth_a and auth_a == auth_b:
                    reasons.append(f"same_author_and_topic:{auth_a}:{sim:.2f}")

                if reasons:
                    dsu.union(ra, rb)
                    key_pair = (ra, rb) if ra < rb else (rb, ra)
                    pair_reasons[key_pair].extend(reasons)
                    near_dup_pairs.append(
                        {
                            "file_a": ra,
                            "file_b": rb,
                            "title_similarity": round(sim, 3),
                            "reasons": sorted(set(reasons)),
                        }
                    )

        # Build lineage groups from connected components with >= 2 members
        components: dict[str, list[str]] = defaultdict(list)
        for rel in scholarly_rels:
            components[dsu.find(rel)].append(rel)

        lineage_groups: list[LineageGroup] = []
        superseded_rels_all: set[str] = set()
        all_edges: list[dict[str, str]] = []

        grp_idx = 0
        for root_key in sorted(components.keys()):
            members = sorted(components[root_key])
            if len(members) < 2:
                continue
            grp_idx += 1
            non_supps = [m for m in members if rec_by_rel[m].version_variant != "supplement"]
            supps = [m for m in members if rec_by_rel[m].version_variant == "supplement"]
            ranked = sorted(
                non_supps or members,
                key=lambda rel: self._version_keeper_sort_key(rec_by_rel[rel], rel in sidecar_targets),
            )
            authoritative = ranked[0]
            superseded = [m for m in ranked[1:] if m not in supps]
            for s in superseded:
                superseded_rels_all.add(s)

            edges: list[dict[str, str]] = []
            for s in superseded:
                edge = {
                    "from": s,
                    "to": authoritative,
                    "relation": "superseded_by",
                    "evidence": self._collect_pair_reason(s, authoritative, pair_reasons),
                }
                edges.append(edge)
                all_edges.append(edge)
            for sp in supps:
                if sp != authoritative:
                    edge = {
                        "from": sp,
                        "to": authoritative,
                        "relation": "supplement_of",
                        "evidence": self._collect_pair_reason(sp, authoritative, pair_reasons),
                    }
                    edges.append(edge)
                    all_edges.append(edge)

            variants_present = {rec_by_rel[m].version_variant for m in members}
            if "preprint" in variants_present and ("formal" in variants_present or "revision" in variants_present):
                relation_label = "preprint_to_formal"
            elif "revision" in variants_present:
                relation_label = "revision_chain"
            elif supps:
                relation_label = "main_with_supplement"
            else:
                relation_label = "related_versions"

            auth_meta = rec_by_rel[authoritative].metadata
            match_key = (
                auth_meta.get("doi")
                or f"{auth_meta.get('first_author') or 'anon'}:{auth_meta.get('year') or 'nd'}:{Path(authoritative).stem}"
            )
            notes = [
                f"Authoritative keeper '{authoritative}' selected over {len(superseded)} superseded version(s); heuristic lineage requires human confirmation when DOI differs."
            ]
            lineage_groups.append(
                LineageGroup(
                    group_id=f"VER-{grp_idx:02d}",
                    match_key=str(match_key),
                    relation=relation_label,
                    authoritative_rel=authoritative,
                    superseded_rels=superseded,
                    supplement_rels=supps,
                    members=members,
                    edges=edges,
                    notes=notes,
                )
            )

        # Add exact duplicate edges & sidecar descriptor edges into the unified DAG
        for dc in dup_clusters:
            for dup_rel in dc.archived_copies:
                all_edges.append(
                    {
                        "from": dup_rel,
                        "to": dc.keeper_rel,
                        "relation": "exact_duplicate_of",
                        "evidence": f"sha256={dc.sha256[:12]}",
                    }
                )
        for asset in assets:
            if asset.is_sidecar and asset.linked_target_rel:
                all_edges.append(
                    {
                        "from": asset.rel_path,
                        "to": asset.linked_target_rel,
                        "relation": "metadata_for",
                        "evidence": "sidecar_binding",
                    }
                )

        # 4. Kahn topological sort verifying strict DAG acyclicity
        all_nodes = sorted({a.rel_path for a in assets})
        dag_acyclic, topo_order, dropped_cycles = self._verify_dag_kahn(all_nodes, all_edges)

        return {
            "duplicate_clusters": dup_clusters,
            "archived_duplicate_rels": archived_dup_rels,
            "dup_keeper_of": dup_keeper_of,
            "lineage_groups": lineage_groups,
            "superseded_rels": superseded_rels_all,
            "near_duplicate_pairs": near_dup_pairs,
            "edges": all_edges,
            "dag_acyclic": dag_acyclic,
            "topological_order": topo_order,
            "cycle_breaks": dropped_cycles,
        }

    @staticmethod
    def _dup_keeper_sort_key(asset: HarvestedAsset, rec: ClassifiedRecord, has_sidecar: bool) -> tuple[Any, ...]:
        low_path = asset.rel_path.lower()
        parts = [p.lower() for p in Path(asset.rel_path).parts[:-1]]
        in_copy_dir = any(d in COPY_DIR_MARKERS for d in parts)
        has_copy_name = any(m in Path(asset.rel_path).name.lower() for m in COPY_NAME_MARKERS)
        return (
            1 if rec.quarantined else 0,
            1 if in_copy_dir else 0,
            1 if has_copy_name else 0,
            VARIANT_RANK.get(rec.version_variant, 5),
            0 if has_sidecar else 1,
            len(Path(asset.rel_path).parts),
            len(low_path),
            asset.rel_path,
        )

    @staticmethod
    def _version_keeper_sort_key(rec: ClassifiedRecord, has_sidecar: bool) -> tuple[Any, ...]:
        yr = rec.metadata.get("year")
        neg_year = -int(yr) if isinstance(yr, int) else 0
        has_formal_doi = 0 if (rec.metadata.get("doi") and rec.version_variant == "formal") else 1
        return (
            VARIANT_RANK.get(rec.version_variant, 5),
            has_formal_doi,
            0 if has_sidecar else 1,
            neg_year,
            rec.rel_path,
        )

    @staticmethod
    def _extract_admin_note_hints(
        assets: list[HarvestedAsset],
        rec_by_rel: dict[str, ClassifiedRecord],
    ) -> set[tuple[str, str]]:
        hints: set[tuple[str, str]] = set()
        all_names = {Path(a.rel_path).name.lower(): a.rel_path for a in assets}
        for asset in assets:
            rec = rec_by_rel[asset.rel_path]
            if rec.doc_type != "admin_note" or asset.content.health != "healthy_text":
                continue
            txt_low = asset.content.text.lower()
            mentioned = [rel for bname, rel in all_names.items() if bname != Path(asset.rel_path).name.lower() and bname in txt_low]
            if len(mentioned) >= 2:
                for i in range(len(mentioned)):
                    for j in range(i + 1, len(mentioned)):
                        hints.add((mentioned[i], mentioned[j]))
        return hints

    @staticmethod
    def _collect_pair_reason(a: str, b: str, pair_reasons: dict[tuple[str, str], list[str]]) -> str:
        k = (a, b) if a < b else (b, a)
        reasons = pair_reasons.get(k) or ["lineage_component_member"]
        return "; ".join(sorted(set(reasons)))

    @staticmethod
    def _verify_dag_kahn(nodes: list[str], edges: list[dict[str, str]]) -> tuple[bool, list[str], list[dict[str, str]]]:
        adj: dict[str, list[str]] = defaultdict(list)
        indeg: dict[str, int] = {n: 0 for n in nodes}
        for e in edges:
            u, v = e["from"], e["to"]
            if u == v or u not in indeg or v not in indeg:
                continue
            adj[u].append(v)
            indeg[v] += 1

        q: deque[str] = deque(sorted(n for n, d in indeg.items() if d == 0))
        order: list[str] = []
        while q:
            cur = q.popleft()
            order.append(cur)
            for nxt in sorted(adj.get(cur, [])):
                indeg[nxt] -= 1
                if indeg[nxt] == 0:
                    q.append(nxt)

        if len(order) == len(nodes):
            return True, order, []

        # Break cycle deterministically by removing edges whose source was not visited
        visited = set(order)
        dropped: list[dict[str, str]] = []
        kept: list[dict[str, str]] = []
        for e in edges:
            if e["from"] not in visited and e["to"] not in visited:
                dropped.append(e)
            else:
                kept.append(e)
        edges[:] = kept
        return False, order, dropped
