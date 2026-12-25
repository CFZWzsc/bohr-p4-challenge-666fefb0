"""3-tier deduplication, Disjoint-Set Union-Find clustering, and Kahn acyclic version DAG."""
from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .sip_scanner import ArtifactRole, SipAsset


class DisjointSetForest:
    """Path-compressed Union-Find structure for duplicate & version family equivalence."""

    def __init__(self, items: list[str]) -> None:
        self._parent: dict[str, str] = {x: x for x in items}
        self._rank: dict[str, int] = {x: 0 for x in items}

    def find(self, item: str) -> str:
        root = item
        while self._parent[root] != root:
            root = self._parent[root]
        curr = item
        while self._parent[curr] != root:
            nxt = self._parent[curr]
            self._parent[curr] = root
            curr = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        if self._rank[ra] < self._rank[rb]:
            ra, rb = rb, ra
        self._parent[rb] = ra
        if self._rank[ra] == self._rank[rb]:
            self._rank[ra] += 1

    def clusters(self) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = defaultdict(list)
        for key in sorted(self._parent):
            grouped[self.find(key)].append(key)
        return dict(grouped)


@dataclass(frozen=True, slots=True)
class DedupCluster:
    cluster_id: str
    sha256: str
    keeper_rel_path: str
    duplicate_rel_paths: tuple[str, ...]
    selection_basis: str


@dataclass(frozen=True, slots=True)
class NearDupPair:
    left_rel_path: str
    right_rel_path: str
    jaccard_4gram: float
    title_overlap: float
    shared_doi: bool
    basis: str


@dataclass(frozen=True, slots=True)
class LineageEdge:
    source_rel_path: str
    target_rel_path: str
    relation: str
    evidence: str


@dataclass(frozen=True, slots=True)
class LineageGraph:
    resolved_roles: dict[str, ArtifactRole]
    exact_clusters: tuple[DedupCluster, ...]
    near_dup_pairs: tuple[NearDupPair, ...]
    edges: tuple[LineageEdge, ...]
    version_families: tuple[tuple[str, ...], ...]
    topological_order: tuple[str, ...]
    dag_acyclic: bool
    cycle_nodes: tuple[str, ...]
    anomalies: tuple[dict[str, Any], ...]


TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")
SUPERSEDE_SENTENCE_RE = re.compile(
    r"([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|docx|tex))\s+(?:supersedes|replaces|updates|revises|取代|替代)\s+([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|docx|tex))",
    re.I,
)
SUPERSEDED_BY_RE = re.compile(
    r"([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|docx|tex))\s+(?:is\s+superseded\s+by|replaced\s+by|被.*?取代)\s+([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|docx|tex))",
    re.I,
)


def _shingle_set(text: str, k: int = 4) -> set[str]:
    toks = TOKEN_RE.findall(text.lower())
    if len(toks) < k:
        return {" ".join(toks)} if toks else set()
    return {"|".join(toks[i : i + k]) for i in range(len(toks) - k + 1)}


def _set_jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union_n = len(a | b)
    return round(len(a & b) / union_n, 4) if union_n else 0.0


def _title_tokens(title: str | None) -> set[str]:
    if not title:
        return set()
    stops = {"the", "and", "for", "with", "from", "using", "study", "analysis", "a", "an", "of", "in", "on", "to"}
    return {t for t in TOKEN_RE.findall(title.lower()) if len(t) >= 2 and t not in stops}


def _keeper_rank_key(asset: SipAsset) -> tuple[int, int, int, int, str]:
    low = asset.rel_path.lower()
    dup_penalty = 1 if any(tok in low for tok in ("duplicate", "backup", "mirror", "copy", "(1)", "_dup", "-copy")) else 0
    no_sidecar = 0 if asset.sidecar_rel_path else 1
    depth = len(Path(asset.rel_path).parts)
    missing_cnt = len(asset.dublin_core.missing_fields)
    return (dup_penalty, no_sidecar, depth, missing_cnt, asset.rel_path)


def _version_precedence(asset: SipAsset) -> tuple[int, int, str]:
    low = f"{asset.rel_path} {asset.dublin_core.doc_type or ''} {asset.dublin_core.version_stage or ''}".lower()
    if any(k in low for k in ("formal", "published", "final", "authoritative", "v3", "v2")):
        tier = 40
    elif "revised" in low or "accepted" in low:
        tier = 30
    elif any(k in low for k in ("preprint", "chemrxiv", "arxiv", "biorxiv", "medrxiv", "v1", "superseded")):
        tier = 15
    elif "draft" in low or "working" in low:
        tier = 10
    else:
        tier = 25
    year_num = int(asset.dublin_core.date_year) if (asset.dublin_core.date_year and asset.dublin_core.date_year.isdigit()) else 0
    return (tier, year_num, asset.rel_path)


def _resolve_basename_to_rel(candidate: str, by_rel: dict[str, SipAsset], by_name: dict[str, list[str]]) -> str | None:
    norm = candidate.strip().replace("\\", "/")
    if norm in by_rel:
        return norm
    bname = Path(norm).name
    hits = by_name.get(bname, [])
    return hits[0] if len(hits) == 1 else None


class LineageResolver:
    """Runs exact-SHA dedup, near-dup clustering, Union-Find families, and Kahn DAG verification."""

    def resolve(self, assets: list[SipAsset]) -> LineageGraph:
        by_rel = {a.rel_path: a for a in assets}
        by_name: dict[str, list[str]] = defaultdict(list)
        for a in assets:
            by_name[Path(a.rel_path).name].append(a.rel_path)

        roles: dict[str, ArtifactRole] = {a.rel_path: a.provisional_role for a in assets}
        edges: list[LineageEdge] = []
        anomalies: list[dict[str, Any]] = []

        # --- Tier 1: Byte-level SHA-256 exact duplicate clustering ---
        sha_buckets: dict[str, list[SipAsset]] = defaultdict(list)
        for a in assets:
            if a.readable and a.byte_size > 0 and not a.health.requires_quarantine:
                sha_buckets[a.sha256].append(a)

        exact_clusters: list[DedupCluster] = []
        exact_dup_set: set[str] = set()
        cluster_idx = 0
        for digest, members in sorted(sha_buckets.items()):
            if len(members) < 2:
                continue
            cluster_idx += 1
            ordered = sorted(members, key=_keeper_rank_key)
            keeper = ordered[0]
            dups = ordered[1:]
            exact_clusters.append(
                DedupCluster(
                    cluster_id=f"EXACT-{cluster_idx:02d}",
                    sha256=digest,
                    keeper_rel_path=keeper.rel_path,
                    duplicate_rel_paths=tuple(d.rel_path for d in dups),
                    selection_basis="non-backup path, sidecar pairing, shallower hierarchy, deterministic path order",
                )
            )
            for d in dups:
                roles[d.rel_path] = ArtifactRole.DUPLICATE
                exact_dup_set.add(d.rel_path)
                edges.append(
                    LineageEdge(
                        source_rel_path=d.rel_path,
                        target_rel_path=keeper.rel_path,
                        relation="exact_sha256_duplicate",
                        evidence=f"identical sha256={digest[:12]} ({d.byte_size} B)",
                    )
                )

        # --- Tier 2: Near-duplicate & version family clustering via Union-Find ---
        primary_candidates = [
            a for a in assets
            if a.readable
            and not a.health.requires_quarantine
            and a.rel_path not in exact_dup_set
            and roles[a.rel_path] not in {ArtifactRole.METADATA_BIB, ArtifactRole.ADMIN_NOTE, ArtifactRole.SUPPLEMENT_DATA}
        ]
        shingles = {a.rel_path: _shingle_set(a.raw_text) for a in primary_candidates}
        titles = {a.rel_path: _title_tokens(a.dublin_core.title) for a in primary_candidates}

        dsu = DisjointSetForest([a.rel_path for a in primary_candidates])
        near_pairs: list[NearDupPair] = []

        for i in range(len(primary_candidates)):
            for j in range(i + 1, len(primary_candidates)):
                left, right = primary_candidates[i], primary_candidates[j]
                jac = _set_jaccard(shingles[left.rel_path], shingles[right.rel_path])
                t_ov = _set_jaccard(titles[left.rel_path], titles[right.rel_path])
                same_doi = bool(
                    left.dublin_core.identifier_doi
                    and right.dublin_core.identifier_doi
                    and left.dublin_core.identifier_doi.lower() == right.dublin_core.identifier_doi.lower()
                )
                shared_author = bool(
                    {c.split()[-1].lower() for c in left.dublin_core.creators if c.split()}
                    & {c.split()[-1].lower() for c in right.dublin_core.creators if c.split()}
                )

                reasons: list[str] = []
                if same_doi:
                    reasons.append("matching_doi")
                if jac >= 0.16:
                    reasons.append(f"shingle_jaccard={jac:.4f}")
                if t_ov >= 0.45 and shared_author:
                    reasons.append(f"title_overlap={t_ov:.4f}+shared_author")
                elif t_ov >= 0.65:
                    reasons.append(f"title_overlap={t_ov:.4f}")

                if reasons:
                    dsu.union(left.rel_path, right.rel_path)
                    near_pairs.append(
                        NearDupPair(
                            left_rel_path=left.rel_path,
                            right_rel_path=right.rel_path,
                            jaccard_4gram=jac,
                            title_overlap=t_ov,
                            shared_doi=same_doi,
                            basis="; ".join(reasons),
                        )
                    )

        # --- Parse explicit superseding directives in admin notes & documents ---
        version_edges: list[LineageEdge] = []
        seen_version_pairs: set[tuple[str, str]] = set()

        def _add_supersede(pred_rel: str, succ_rel: str, ev: str) -> None:
            if pred_rel == succ_rel or (pred_rel, succ_rel) in seen_version_pairs:
                return
            seen_version_pairs.add((pred_rel, succ_rel))
            version_edges.append(
                LineageEdge(
                    source_rel_path=pred_rel,
                    target_rel_path=succ_rel,
                    relation="superseded_by",
                    evidence=ev,
                )
            )
            if pred_rel in dsu._parent and succ_rel in dsu._parent:
                dsu.union(pred_rel, succ_rel)

        for a in assets:
            if not a.raw_text:
                continue
            for m in SUPERSEDE_SENTENCE_RE.finditer(a.raw_text):
                succ = _resolve_basename_to_rel(m.group(1), by_rel, by_name)
                pred = _resolve_basename_to_rel(m.group(2), by_rel, by_name)
                if pred and succ:
                    _add_supersede(pred, succ, f"explicit_directive_in:{a.rel_path}")
            for m in SUPERSEDED_BY_RE.finditer(a.raw_text):
                pred = _resolve_basename_to_rel(m.group(1), by_rel, by_name)
                succ = _resolve_basename_to_rel(m.group(2), by_rel, by_name)
                if pred and succ:
                    _add_supersede(pred, succ, f"explicit_directive_in:{a.rel_path}")

        # Implicitly order version families where no explicit directive was emitted
        families: list[tuple[str, ...]] = []
        for _, members in sorted(dsu.clusters().items()):
            if len(members) < 2:
                continue
            families.append(tuple(sorted(members)))
            ranked = sorted((by_rel[m] for m in members), key=_version_precedence)
            for k in range(len(ranked) - 1):
                older, newer = ranked[k], ranked[k + 1]
                has_explicit_either = (older.rel_path, newer.rel_path) in seen_version_pairs or (newer.rel_path, older.rel_path) in seen_version_pairs
                if not has_explicit_either and _version_precedence(older)[:2] < _version_precedence(newer)[:2]:
                    _add_supersede(
                        older.rel_path,
                        newer.rel_path,
                        f"version_precedence ({older.dublin_core.version_stage or older.dublin_core.date_year} -> {newer.dublin_core.version_stage or newer.dublin_core.date_year})",
                    )

        # --- Tier 3: Kahn's Topological Sort for strict DAG acyclicity proof ---
        dag_nodes = sorted({e.source_rel_path for e in version_edges} | {e.target_rel_path for e in version_edges})
        indeg: dict[str, int] = {n: 0 for n in dag_nodes}
        adj: dict[str, list[str]] = defaultdict(list)
        for e in version_edges:
            adj[e.source_rel_path].append(e.target_rel_path)
            indeg[e.target_rel_path] += 1

        q: deque[str] = deque(sorted(n for n, d in indeg.items() if d == 0))
        topo_order: list[str] = []
        while q:
            u = q.popleft()
            topo_order.append(u)
            for v in sorted(adj.get(u, [])):
                indeg[v] -= 1
                if indeg[v] == 0:
                    q.append(v)

        cycle_nodes = tuple(sorted(n for n in dag_nodes if n not in set(topo_order)))
        dag_acyclic = len(cycle_nodes) == 0

        if dag_acyclic:
            superseded_sources = {e.source_rel_path for e in version_edges}
            terminal_sinks = {e.target_rel_path for e in version_edges} - superseded_sources
            for s in superseded_sources:
                if roles.get(s) != ArtifactRole.QUARANTINE:
                    roles[s] = ArtifactRole.SUPERSEDED
            for t in terminal_sinks:
                if roles.get(t) not in {ArtifactRole.QUARANTINE, ArtifactRole.METADATA_BIB}:
                    roles[t] = ArtifactRole.AUTHORITATIVE
        else:
            anomalies.append(
                {
                    "kind": "lineage_cycle_detected",
                    "nodes": list(cycle_nodes),
                    "detail": "Contradictory version directives formed a cycle; no node was silently demoted.",
                    "resolution": "Retain all cyclic items for manual archival adjudication.",
                }
            )

        # --- Link metadata sidecars and companion data edges (deduplicated) ---
        seen_meta_edges: set[tuple[str, str, str]] = set()

        def _append_rel_edge(src: str, dst: str, rel_kind: str, ev: str) -> None:
            key = (src, dst, rel_kind)
            if key not in seen_meta_edges:
                seen_meta_edges.add(key)
                edges.append(LineageEdge(source_rel_path=src, target_rel_path=dst, relation=rel_kind, evidence=ev))

        for a in assets:
            if a.sidecar_rel_path and a.sidecar_rel_path in by_rel:
                _append_rel_edge(a.sidecar_rel_path, a.rel_path, "metadata_for", "sidecar_pairing")
            elif a.sidecar_target_hint:
                tgt = _resolve_basename_to_rel(a.sidecar_target_hint, by_rel, by_name)
                if tgt:
                    _append_rel_edge(a.rel_path, tgt, "metadata_for", "sidecar_target_field")
            if roles.get(a.rel_path) == ArtifactRole.SUPPLEMENT_DATA:
                for other in assets:
                    if Path(a.rel_path).name in other.raw_text and other.rel_path != a.rel_path and roles.get(other.rel_path) in {ArtifactRole.AUTHORITATIVE, ArtifactRole.ADMIN_NOTE}:
                        _append_rel_edge(a.rel_path, other.rel_path, "companion_data_for", f"referenced_in:{other.rel_path}")
                        break

        all_edges = tuple(edges + version_edges)
        return LineageGraph(
            resolved_roles=roles,
            exact_clusters=tuple(exact_clusters),
            near_dup_pairs=tuple(near_pairs),
            edges=all_edges,
            version_families=tuple(families),
            topological_order=tuple(topo_order),
            dag_acyclic=dag_acyclic,
            cycle_nodes=cycle_nodes,
            anomalies=tuple(anomalies),
        )
