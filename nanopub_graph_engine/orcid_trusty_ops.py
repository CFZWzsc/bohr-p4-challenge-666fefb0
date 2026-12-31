"""ISO 7064 MOD 11-2 ORCID verification, RFC 6906 Trusty URI / TriG audit, and Kahn Lineage DAG."""
from __future__ import annotations

import base64
import hashlib
import re
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .trig_harvester import ArchiveAsset, CatalogRole

ORCID_FINDER_RE = re.compile(
    r"(?:https?://orcid\.org/)?\b(\d{4}-\d{4}-\d{4}-\d{3}[0-9Xx])\b"
)
TRUSTY_CODE_RE = re.compile(r"\b(R[A-Z][A-Za-z0-9_-]{20,64})\b")
TRUSTY_RA_VALID_RE = re.compile(r"^RA[A-Za-z0-9_-]{43}$")
TRIG_PREFIX_RE = re.compile(r"@prefix\s+([A-Za-z0-9_-]*):\s*<([^>]+)>\s*\.")
TRIG_GRAPH_BLOCK_RE = re.compile(r"([A-Za-z0-9_.-]*:[A-Za-z0-9_./-]*|<[^>]+>)\s*\{([^{}]*)\}", re.S)

WORD_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")
FILE_TOK = r"`?\"?([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|docx|tex|trig))\"?`?"
DIR_SUPERSEDES_RE = re.compile(
    FILE_TOK + r"[^\n]{0,80}?\b(?:supersedes|replaces|updates|revises|取代|替代)\b[^\n]{0,80}?" + FILE_TOK,
    re.I,
)
DIR_SUPERSEDED_BY_RE = re.compile(
    FILE_TOK + r"[^\n]{0,80}?\b(?:is\s+superseded\s+by|superseded\s+by|replaced\s+by|被[^\n]{0,12}取代)\b[^\n]{0,80}?" + FILE_TOK,
    re.I,
)
DIR_HEADER_SUPERSEDES_RE = re.compile(
    r"^\s*(?:supersedes|replaces)\s*[:：]\s*" + FILE_TOK,
    re.I | re.M,
)
ADMIN_DIRECTIVE_CUE_RE = re.compile(
    r"\b(?:supersede[sd]?|replace[sd]?|authoritative|preprint|formal|version|archive[sd]?|mirror|duplicate|取代|替代)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class OrcidCheckRecord:
    orcid: str
    source_rel_path: str
    valid_checksum: bool
    expected_check_digit: str
    observed_check_digit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "orcid": self.orcid,
            "source_rel_path": self.source_rel_path,
            "valid_checksum": self.valid_checksum,
            "expected_check_digit": self.expected_check_digit,
            "observed_check_digit": self.observed_check_digit,
        }


@dataclass(frozen=True, slots=True)
class TrustyCheckRecord:
    artifact_code: str
    source_rel_path: str
    syntax_valid_ra43: bool
    char_length: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "artifact_code": self.artifact_code,
            "source_rel_path": self.source_rel_path,
            "syntax_valid_ra43": self.syntax_valid_ra43,
            "char_length": self.char_length,
        }


@dataclass(frozen=True, slots=True)
class TrigAuditRecord:
    source_rel_path: str
    graph_count: int
    distinct_five_uris: bool
    has_head_declarations: bool
    provenance_cites_assertion: bool
    pubinfo_cites_root: bool
    zero_default_graph_triples: bool
    valid_nanopub_quads: bool
    issues: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_rel_path": self.source_rel_path,
            "graph_count": self.graph_count,
            "distinct_five_uris": self.distinct_five_uris,
            "has_head_declarations": self.has_head_declarations,
            "provenance_cites_assertion": self.provenance_cites_assertion,
            "pubinfo_cites_root": self.pubinfo_cites_root,
            "zero_default_graph_triples": self.zero_default_graph_triples,
            "valid_nanopub_quads": self.valid_nanopub_quads,
            "issues": list(self.issues),
        }


@dataclass(frozen=True, slots=True)
class ExactDupCluster:
    cluster_id: str
    sha256: str
    keeper_rel_path: str
    duplicate_rel_paths: tuple[str, ...]
    selection_basis: str


@dataclass(frozen=True, slots=True)
class NearMatchPair:
    left_rel_path: str
    right_rel_path: str
    jaccard_4gram: float
    title_overlap: float
    shared_doi: bool
    basis: str


@dataclass(frozen=True, slots=True)
class LineageLink:
    source_rel_path: str
    target_rel_path: str
    relation: str
    evidence: str


@dataclass(frozen=True, slots=True)
class LineageTopology:
    resolved_roles: dict[str, CatalogRole]
    exact_clusters: tuple[ExactDupCluster, ...]
    near_pairs: tuple[NearMatchPair, ...]
    edges: tuple[LineageLink, ...]
    version_families: tuple[tuple[str, ...], ...]
    topological_order: tuple[str, ...]
    indegree_init: dict[str, int]
    dag_acyclic: bool
    cycle_nodes: tuple[str, ...]
    directive_quotes: tuple[dict[str, str], ...]
    anomalies: tuple[dict[str, Any], ...]
    orcid_checks: tuple[OrcidCheckRecord, ...]
    trusty_checks: tuple[TrustyCheckRecord, ...]
    trig_audits: tuple[TrigAuditRecord, ...]
    computed_provenance_trusty: str


def verify_orcid_mod11_2(orcid_raw: str) -> tuple[bool, str, str]:
    """Validate an ORCID iD under ISO/IEC 7064:2003 MOD 11-2."""
    compact = re.sub(r"[^0-9Xx]", "", orcid_raw or "").upper()
    if len(compact) != 16 or not compact[:15].isdigit():
        return False, "?", compact[-1:] if compact else "?"
    acc = 0
    for ch in compact[:15]:
        acc = (acc + int(ch)) * 2
    rem = acc % 11
    val = (12 - rem) % 11
    expected = "X" if val == 10 else str(val)
    observed = compact[15]
    return (expected == observed), expected, observed


def compute_trusty_artifact_code(canonical_payload: bytes) -> str:
    """Compute a deterministic RFC 6906 / Trusty URI RA+43 URL-safe Base64 SHA-256 code."""
    digest = hashlib.sha256(canonical_payload).digest()
    encoded = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"RA{encoded}"


def extract_and_validate_orcids(text: str, source_rel_path: str) -> list[OrcidCheckRecord]:
    found: list[OrcidCheckRecord] = []
    seen: set[str] = set()
    for match in ORCID_FINDER_RE.finditer(text or ""):
        cand = match.group(1).upper()
        if cand in seen:
            continue
        seen.add(cand)
        ok, exp, obs = verify_orcid_mod11_2(cand)
        found.append(
            OrcidCheckRecord(
                orcid=cand,
                source_rel_path=source_rel_path,
                valid_checksum=ok,
                expected_check_digit=exp,
                observed_check_digit=obs,
            )
        )
    return found


def extract_and_validate_trusty_uris(text: str, source_rel_path: str) -> list[TrustyCheckRecord]:
    records: list[TrustyCheckRecord] = []
    seen: set[str] = set()
    for match in TRUSTY_CODE_RE.finditer(text or ""):
        code = match.group(1)
        if not code.startswith("RA") or code in seen:
            continue
        seen.add(code)
        records.append(
            TrustyCheckRecord(
                artifact_code=code,
                source_rel_path=source_rel_path,
                syntax_valid_ra43=bool(TRUSTY_RA_VALID_RE.match(code)),
                char_length=len(code),
            )
        )
    return records


def audit_trig_nanopub(text: str, source_rel_path: str) -> TrigAuditRecord:
    """Audit TriG 4-named-graph Nanopublication compliance (Head/assertion/provenance/pubinfo)."""
    issues: list[str] = []
    prefixes = {m.group(1): m.group(2) for m in TRIG_PREFIX_RE.finditer(text or "")}
    blocks = list(TRIG_GRAPH_BLOCK_RE.finditer(text or ""))
    stripped_no_blocks = TRIG_GRAPH_BLOCK_RE.sub("", text or "")
    stripped_no_prefix = TRIG_PREFIX_RE.sub("", stripped_no_blocks)
    stray_lines = [
        ln.strip()
        for ln in stripped_no_prefix.splitlines()
        if ln.strip() and not ln.strip().startswith("#") and not ln.strip().lower().startswith("prefix ")
    ]
    zero_default = len(stray_lines) == 0
    if not zero_default:
        issues.append(f"default_graph_stray_triples:{len(stray_lines)}")

    graph_map: dict[str, str] = {}
    for blk in blocks:
        g_uri = blk.group(1).strip()
        graph_map[g_uri] = blk.group(2).strip()

    g_count = len(graph_map)
    if g_count != 4:
        issues.append(f"expected_4_named_graphs_got_{g_count}")

    head_body = ""
    prov_body = ""
    pub_body = ""
    assertion_uri = ""
    root_uri = ":"
    head_uri = ""
    prov_uri = ""
    pub_uri = ""

    for g_uri, body in graph_map.items():
        low = g_uri.lower()
        if low.endswith("head") or "np:nanopublication" in body.lower():
            head_uri, head_body = g_uri, body
        elif low.endswith("provenance"):
            prov_uri, prov_body = g_uri, body
        elif low.endswith("pubinfo"):
            pub_uri, pub_body = g_uri, body
        elif low.endswith("assertion"):
            assertion_uri = g_uri

    m_root = re.search(r"([A-Za-z0-9_.-]*:[A-Za-z0-9_./-]*|<[^>]+>)\s+(?:a|rdf:type)\s+np:Nanopublication", head_body)
    if m_root:
        root_uri = m_root.group(1).strip()

    has_head = bool(
        head_body
        and "np:Nanopublication" in head_body
        and "np:hasAssertion" in head_body
        and "np:hasProvenance" in head_body
        and "np:hasPublicationInfo" in head_body
    )
    if not has_head:
        issues.append("incomplete_head_nanopub_declarations")

    if "np" in prefixes and "nanopub.org/nschema" not in prefixes["np"]:
        issues.append(f"unexpected_np_namespace:{prefixes['np']}")

    distinct_uris = {u for u in (root_uri, head_uri, assertion_uri, prov_uri, pub_uri) if u}
    distinct_five = len(distinct_uris) == 5
    if not distinct_five:
        issues.append(f"non_distinct_five_uris:{len(distinct_uris)}/5")

    prov_cites = bool(assertion_uri and assertion_uri in prov_body)
    if not prov_cites:
        issues.append("provenance_missing_assertion_uri_ref")

    pub_cites = bool(root_uri and root_uri in pub_body)
    if not pub_cites:
        issues.append("pubinfo_missing_root_uri_ref")

    valid_all = g_count == 4 and distinct_five and has_head and prov_cites and pub_cites and zero_default
    return TrigAuditRecord(
        source_rel_path=source_rel_path,
        graph_count=g_count,
        distinct_five_uris=distinct_five,
        has_head_declarations=has_head,
        provenance_cites_assertion=prov_cites,
        pubinfo_cites_root=pub_cites,
        zero_default_graph_triples=zero_default,
        valid_nanopub_quads=valid_all,
        issues=tuple(issues),
    )


class ArchiveEquivalenceForest:
    """Path-compressed disjoint-set forest grouping exact and near-duplicate families."""

    def __init__(self, keys: list[str]) -> None:
        self._roots: dict[str, str] = {k: k for k in keys}
        self._heights: dict[str, int] = {k: 0 for k in keys}

    def contains(self, key: str) -> bool:
        return key in self._roots

    def representative(self, key: str) -> str:
        node = key
        while self._roots[node] != node:
            node = self._roots[node]
        cursor = key
        while self._roots[cursor] != node:
            nxt = self._roots[cursor]
            self._roots[cursor] = node
            cursor = nxt
        return node

    def merge(self, first: str, second: str) -> None:
        r1, r2 = self.representative(first), self.representative(second)
        if r1 == r2:
            return
        if self._heights[r1] < self._heights[r2]:
            r1, r2 = r2, r1
        self._roots[r2] = r1
        if self._heights[r1] == self._heights[r2]:
            self._heights[r1] += 1

    def partition(self) -> dict[str, list[str]]:
        buckets: dict[str, list[str]] = defaultdict(list)
        for key in sorted(self._roots):
            buckets[self.representative(key)].append(key)
        return dict(buckets)


class ProvenanceGraphEngine:
    """Executes 3-tier dedup, Kahn DAG verification, and ORCID/Trusty/TriG provenance audits."""

    @staticmethod
    def _ngrams(text: str, width: int = 4) -> set[str]:
        toks = WORD_TOKEN_RE.findall((text or "").lower())
        if len(toks) < width:
            return {" ".join(toks)} if toks else set()
        return {"|".join(toks[idx : idx + width]) for idx in range(len(toks) - width + 1)}

    @staticmethod
    def _jaccard(left: set[str], right: set[str]) -> float:
        if not left or not right:
            return 0.0
        denom = len(left | right)
        return round(len(left & right) / denom, 4) if denom else 0.0

    @staticmethod
    def _title_words(title: str | None) -> set[str]:
        if not title:
            return set()
        stop = {"the", "and", "for", "with", "from", "using", "study", "analysis", "a", "an", "of", "in", "on", "to"}
        return {tok for tok in WORD_TOKEN_RE.findall(title.lower()) if len(tok) >= 2 and tok not in stop}

    @staticmethod
    def _keeper_priority(asset: ArchiveAsset) -> tuple[int, int, int, int, str]:
        low = asset.rel_path.lower()
        backup_flag = 1 if any(w in low for w in ("duplicate", "backup", "mirror", "copy", "(1)", "_dup", "-copy")) else 0
        sidecar_flag = 0 if asset.sidecar_rel_path else 1
        depth = len(Path(asset.rel_path).parts)
        missing_n = len(asset.dublin_core.missing_fields)
        return (backup_flag, sidecar_flag, depth, missing_n, asset.rel_path)

    @staticmethod
    def _stage_rank(asset: ArchiveAsset) -> tuple[int, int, str]:
        probe = f"{asset.rel_path} {asset.dublin_core.doc_type or ''} {asset.dublin_core.version_stage or ''}".lower()
        if any(tok in probe for tok in ("formal", "published", "final", "authoritative", "v3", "v2")):
            rank = 40
        elif "revised" in probe or "accepted" in probe:
            rank = 30
        elif any(tok in probe for tok in ("preprint", "chemrxiv", "arxiv", "biorxiv", "medrxiv", "v1", "superseded")):
            rank = 15
        elif "draft" in probe or "working" in probe:
            rank = 10
        else:
            rank = 25
        yr = int(asset.dublin_core.date_year) if (asset.dublin_core.date_year and asset.dublin_core.date_year.isdigit()) else 0
        return (rank, yr, asset.rel_path)

    @staticmethod
    def _lookup_rel(candidate: str, by_rel: dict[str, ArchiveAsset], by_base: dict[str, list[str]]) -> str | None:
        norm = candidate.strip().replace("\\", "/")
        if norm in by_rel:
            return norm
        hits = by_base.get(Path(norm).name, [])
        return hits[0] if len(hits) == 1 else None

    def analyze(self, assets: list[ArchiveAsset]) -> LineageTopology:
        by_rel = {a.rel_path: a for a in assets}
        by_base: dict[str, list[str]] = defaultdict(list)
        for a in assets:
            by_base[Path(a.rel_path).name].append(a.rel_path)

        roles: dict[str, CatalogRole] = {a.rel_path: a.provisional_role for a in assets}
        links: list[LineageLink] = []
        anomalies: list[dict[str, Any]] = []

        # --- Identifier & Nanopub provenance checks (ORCID MOD 11-2, Trusty URI, TriG) ---
        orcid_records: list[OrcidCheckRecord] = []
        trusty_records: list[TrustyCheckRecord] = []
        trig_records: list[TrigAuditRecord] = []

        for asset in assets:
            if not asset.readable or not asset.raw_text:
                continue
            orcids = extract_and_validate_orcids(asset.raw_text, asset.rel_path)
            orcid_records.extend(orcids)
            for oc in orcids:
                if not oc.valid_checksum:
                    anomalies.append(
                        {
                            "kind": "invalid_orcid_checksum",
                            "source_rel_path": oc.source_rel_path,
                            "orcid": oc.orcid,
                            "detail": f"ISO 7064 MOD 11-2 mismatch: observed '{oc.observed_check_digit}', expected '{oc.expected_check_digit}'.",
                            "resolution": "Verify ORCID against authoritative registry; do not alter digits silently.",
                        }
                    )
            trusties = extract_and_validate_trusty_uris(asset.raw_text, asset.rel_path)
            trusty_records.extend(trusties)
            for tc in trusties:
                if not tc.syntax_valid_ra43:
                    anomalies.append(
                        {
                            "kind": "malformed_trusty_uri_code",
                            "source_rel_path": tc.source_rel_path,
                            "artifact_code": tc.artifact_code,
                            "detail": f"Trusty URI code length {tc.char_length} violates RFC 6906 RA+43 URL-safe Base64 spec.",
                            "resolution": "Recompute SHA-256 RDF-quad digest with canonical serialization.",
                        }
                    )
            if asset.extension == ".trig" or ("np:Nanopublication" in asset.raw_text and "np:hasAssertion" in asset.raw_text):
                tr = audit_trig_nanopub(asset.raw_text, asset.rel_path)
                trig_records.append(tr)
                if not tr.valid_nanopub_quads:
                    anomalies.append(
                        {
                            "kind": "invalid_trig_nanopub_structure",
                            "source_rel_path": tr.source_rel_path,
                            "issues": list(tr.issues),
                            "detail": "TriG Nanopublication failed 4-named-graph structural verification.",
                            "resolution": "Ensure distinct Head/assertion/provenance/pubinfo + root URIs with zero stray default-graph triples.",
                        }
                    )

        # --- Tier 1: Byte-identical SHA-256 deduplication ---
        sha_groups: dict[str, list[ArchiveAsset]] = defaultdict(list)
        for asset in assets:
            if asset.readable and asset.byte_size > 0 and not asset.health.needs_quarantine:
                sha_groups[asset.sha256].append(asset)

        exact_clusters: list[ExactDupCluster] = []
        exact_dups: set[str] = set()
        for idx, (digest, members) in enumerate(
            ((d, m) for d, m in sorted(sha_groups.items()) if len(m) >= 2),
            start=1,
        ):
            ranked = sorted(members, key=self._keeper_priority)
            keeper, mirrors = ranked[0], ranked[1:]
            exact_clusters.append(
                ExactDupCluster(
                    cluster_id=f"EXACT-{idx:02d}",
                    sha256=digest,
                    keeper_rel_path=keeper.rel_path,
                    duplicate_rel_paths=tuple(m.rel_path for m in mirrors),
                    selection_basis="non-backup path, sidecar pairing, shallower path, fewer missing DC fields",
                )
            )
            for dup in mirrors:
                roles[dup.rel_path] = CatalogRole.DUPLICATE
                exact_dups.add(dup.rel_path)
                links.append(
                    LineageLink(
                        source_rel_path=dup.rel_path,
                        target_rel_path=keeper.rel_path,
                        relation="exact_sha256_duplicate",
                        evidence=f"identical sha256={digest[:12]} ({dup.byte_size} B)",
                    )
                )

        # --- Tier 2: Near-duplicate clustering & Disjoint-Set version families ---
        primaries = [
            a
            for a in assets
            if a.readable
            and not a.health.needs_quarantine
            and a.rel_path not in exact_dups
            and roles[a.rel_path] not in {CatalogRole.METADATA_BIB, CatalogRole.ADMIN_NOTE, CatalogRole.SUPPLEMENT_DATA}
        ]
        shingle_map = {a.rel_path: self._ngrams(a.raw_text) for a in primaries}
        title_map = {a.rel_path: self._title_words(a.dublin_core.title) for a in primaries}
        forest = ArchiveEquivalenceForest([a.rel_path for a in primaries])
        near_pairs: list[NearMatchPair] = []

        for left_i, left in enumerate(primaries):
            left_surnames = {c.split()[-1].lower() for c in left.dublin_core.creators if c.split()}
            for right in primaries[left_i + 1 :]:
                jac = self._jaccard(shingle_map[left.rel_path], shingle_map[right.rel_path])
                t_ov = self._jaccard(title_map[left.rel_path], title_map[right.rel_path])
                same_doi = bool(
                    left.dublin_core.identifier_doi
                    and right.dublin_core.identifier_doi
                    and left.dublin_core.identifier_doi.lower() == right.dublin_core.identifier_doi.lower()
                )
                right_surnames = {c.split()[-1].lower() for c in right.dublin_core.creators if c.split()}
                shared_author = bool(left_surnames & right_surnames)

                cues: list[str] = []
                if same_doi:
                    cues.append("matching_doi")
                if jac >= 0.16:
                    cues.append(f"shingle_jaccard={jac:.4f}")
                if t_ov >= 0.45 and shared_author:
                    cues.append(f"title_overlap={t_ov:.4f}+shared_author")
                elif t_ov >= 0.65:
                    cues.append(f"title_overlap={t_ov:.4f}")

                if cues:
                    forest.merge(left.rel_path, right.rel_path)
                    near_pairs.append(
                        NearMatchPair(
                            left_rel_path=left.rel_path,
                            right_rel_path=right.rel_path,
                            jaccard_4gram=jac,
                            title_overlap=t_ov,
                            shared_doi=same_doi,
                            basis="; ".join(cues),
                        )
                    )

        # --- Explicit version directives & implicit family ordering ---
        version_links: list[LineageLink] = []
        seen_ver: set[tuple[str, str]] = set()
        directive_quotes: list[dict[str, str]] = []
        seen_dir_quotes: set[tuple[str, str, str]] = set()

        def _extract_verbatim_line(full_text: str, start_idx: int) -> str:
            ln_start = full_text.rfind("\n", 0, start_idx) + 1
            ln_end = full_text.find("\n", start_idx)
            if ln_end < 0:
                ln_end = len(full_text)
            return full_text[ln_start:ln_end].strip()[:240]

        def _register_supersede(older_rel: str, newer_rel: str, basis: str, quote_src: str = "", quote_txt: str = "") -> None:
            if quote_src and quote_txt:
                qkey = (older_rel, newer_rel, quote_src)
                if qkey not in seen_dir_quotes:
                    seen_dir_quotes.add(qkey)
                    directive_quotes.append(
                        {"source_path": quote_src, "from_path": older_rel, "to_path": newer_rel, "verbatim_quote": quote_txt}
                    )
            if older_rel == newer_rel or (older_rel, newer_rel) in seen_ver:
                return
            seen_ver.add((older_rel, newer_rel))
            version_links.append(
                LineageLink(
                    source_rel_path=older_rel,
                    target_rel_path=newer_rel,
                    relation="superseded_by",
                    evidence=basis,
                )
            )
            if forest.contains(older_rel) and forest.contains(newer_rel):
                forest.merge(older_rel, newer_rel)

        # Scan administrative notes first so authoritative memo quotes lead directive_quotes
        ordered_for_dirs = sorted(
            assets,
            key=lambda x: (0 if roles.get(x.rel_path) == CatalogRole.ADMIN_NOTE else 1, x.rel_path),
        )
        for asset in ordered_for_dirs:
            if not asset.raw_text:
                continue
            for m in DIR_SUPERSEDES_RE.finditer(asset.raw_text):
                newer = self._lookup_rel(m.group(1), by_rel, by_base)
                older = self._lookup_rel(m.group(2), by_rel, by_base)
                if older and newer and older != newer:
                    _register_supersede(
                        older,
                        newer,
                        f"explicit_directive_in:{asset.rel_path}",
                        quote_src=asset.rel_path,
                        quote_txt=_extract_verbatim_line(asset.raw_text, m.start()),
                    )
            for m in DIR_SUPERSEDED_BY_RE.finditer(asset.raw_text):
                older = self._lookup_rel(m.group(1), by_rel, by_base)
                newer = self._lookup_rel(m.group(2), by_rel, by_base)
                if older and newer and older != newer:
                    _register_supersede(
                        older,
                        newer,
                        f"explicit_directive_in:{asset.rel_path}",
                        quote_src=asset.rel_path,
                        quote_txt=_extract_verbatim_line(asset.raw_text, m.start()),
                    )
            for m in DIR_HEADER_SUPERSEDES_RE.finditer(asset.raw_text):
                older = self._lookup_rel(m.group(1), by_rel, by_base)
                if older and older != asset.rel_path:
                    _register_supersede(
                        older,
                        asset.rel_path,
                        f"explicit_header_in:{asset.rel_path}",
                        quote_src=asset.rel_path,
                        quote_txt=_extract_verbatim_line(asset.raw_text, m.start()),
                    )

        # Fallback: capture verbatim directive lines from administrative memos even if phrased across clauses
        if not directive_quotes:
            for asset in ordered_for_dirs:
                if roles.get(asset.rel_path) != CatalogRole.ADMIN_NOTE or not asset.raw_text:
                    continue
                for ln in asset.raw_text.splitlines():
                    stripped = ln.strip()
                    if len(stripped) >= 16 and ADMIN_DIRECTIVE_CUE_RE.search(stripped):
                        directive_quotes.append(
                            {"source_path": asset.rel_path, "verbatim_quote": stripped[:240]}
                        )
                        if len(directive_quotes) >= 3:
                            break

        families: list[tuple[str, ...]] = []
        for members in forest.partition().values():
            if len(members) < 2:
                continue
            families.append(tuple(sorted(members)))
            ordered = sorted((by_rel[m] for m in members), key=self._stage_rank)
            for idx in range(len(ordered) - 1):
                prev_a, next_a = ordered[idx], ordered[idx + 1]
                already = (prev_a.rel_path, next_a.rel_path) in seen_ver or (next_a.rel_path, prev_a.rel_path) in seen_ver
                if not already and self._stage_rank(prev_a)[:2] < self._stage_rank(next_a)[:2]:
                    _register_supersede(
                        prev_a.rel_path,
                        next_a.rel_path,
                        f"version_precedence ({prev_a.dublin_core.version_stage or prev_a.dublin_core.date_year} -> {next_a.dublin_core.version_stage or next_a.dublin_core.date_year})",
                    )

        # --- Tier 3: Kahn topological sort for DAG acyclicity proof ---
        dag_nodes = sorted({e.source_rel_path for e in version_links} | {e.target_rel_path for e in version_links})
        indegree: dict[str, int] = {n: 0 for n in dag_nodes}
        outgoing: dict[str, list[str]] = defaultdict(list)
        for edge in version_links:
            outgoing[edge.source_rel_path].append(edge.target_rel_path)
            indegree[edge.target_rel_path] += 1
        indegree_init = dict(indegree)

        ready: deque[str] = deque(sorted(n for n, deg in indegree.items() if deg == 0))
        topo: list[str] = []
        while ready:
            curr = ready.popleft()
            topo.append(curr)
            for nxt in sorted(outgoing.get(curr, [])):
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    ready.append(nxt)

        cycle_nodes = tuple(sorted(n for n in dag_nodes if n not in set(topo)))
        acyclic = len(cycle_nodes) == 0

        if acyclic:
            predecessors = {e.source_rel_path for e in version_links}
            sinks = {e.target_rel_path for e in version_links} - predecessors
            for p_rel in predecessors:
                if roles.get(p_rel) != CatalogRole.QUARANTINE:
                    roles[p_rel] = CatalogRole.SUPERSEDED
            for s_rel in sinks:
                if roles.get(s_rel) not in {CatalogRole.QUARANTINE, CatalogRole.METADATA_BIB}:
                    roles[s_rel] = CatalogRole.AUTHORITATIVE
        else:
            anomalies.append(
                {
                    "kind": "lineage_cycle_detected",
                    "nodes": list(cycle_nodes),
                    "detail": "Contradictory version directives formed a cycle; no node was silently demoted.",
                    "resolution": "Retain all cyclic items for manual archival adjudication.",
                }
            )

        # --- Link sidecar metadata and companion data ---
        seen_rel_edges: set[tuple[str, str, str]] = set()

        def _add_assoc(src: str, dst: str, rel_kind: str, basis: str) -> None:
            key = (src, dst, rel_kind)
            if key not in seen_rel_edges:
                seen_rel_edges.add(key)
                links.append(LineageLink(source_rel_path=src, target_rel_path=dst, relation=rel_kind, evidence=basis))

        for asset in assets:
            if asset.sidecar_rel_path and asset.sidecar_rel_path in by_rel:
                _add_assoc(asset.sidecar_rel_path, asset.rel_path, "metadata_for", "sidecar_pairing")
            elif asset.sidecar_target_hint:
                tgt = self._lookup_rel(asset.sidecar_target_hint, by_rel, by_base)
                if tgt:
                    _add_assoc(asset.rel_path, tgt, "metadata_for", "sidecar_target_field")
            if roles.get(asset.rel_path) == CatalogRole.SUPPLEMENT_DATA:
                bname = Path(asset.rel_path).name
                for peer in assets:
                    if peer.rel_path != asset.rel_path and bname in peer.raw_text and roles.get(peer.rel_path) in {CatalogRole.AUTHORITATIVE, CatalogRole.ADMIN_NOTE}:
                        _add_assoc(asset.rel_path, peer.rel_path, "companion_data_for", f"referenced_in:{peer.rel_path}")
                        break

        all_edges = tuple(links + version_links)
        prov_canon = "\n".join(
            f"{a.rel_path}|{a.sha256}|{roles[a.rel_path].value}" for a in sorted(assets, key=lambda x: x.rel_path)
        ) + "\n" + "\n".join(
            f"{e.source_rel_path}|{e.relation}|{e.target_rel_path}" for e in all_edges
        )
        computed_trusty = compute_trusty_artifact_code(prov_canon.encode("utf-8"))

        return LineageTopology(
            resolved_roles=roles,
            exact_clusters=tuple(exact_clusters),
            near_pairs=tuple(near_pairs),
            edges=all_edges,
            version_families=tuple(families),
            topological_order=tuple(topo),
            indegree_init=indegree_init,
            dag_acyclic=acyclic,
            cycle_nodes=cycle_nodes,
            directive_quotes=tuple(directive_quotes),
            anomalies=tuple(anomalies),
            orcid_checks=tuple(orcid_records),
            trusty_checks=tuple(trusty_records),
            trig_audits=tuple(trig_records),
            computed_provenance_trusty=computed_trusty,
        )
