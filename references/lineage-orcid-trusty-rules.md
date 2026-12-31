# Deduplication, Kahn Version DAG, ORCID MOD 11-2 & Nanopublication Provenance

This module documents the provenance graph verifier implemented in `nanopub_graph_engine/orcid_trusty_ops.py`.

## 1. Three-Tier Deduplication & Acyclic Version Lineage

1. **Exact SHA-256 Deduplication**: Healthy non-empty files sharing identical 64-hex SHA-256 digests form exact clusters (`EXACT-01`, ...). A single deterministic keeper is chosen by minimizing `(backup_path_cue, missing_sidecar, path_depth, missing_dc_count, rel_path)`. Mirrors receive role `duplicate` and edge `exact_sha256_duplicate -> keeper`.
2. **Near-Duplicate Family Clustering**: Pairwise comparison over primary documents checks normalized 4-gram Jaccard (`>= 0.16`), identical DOI, and title overlap (`>= 0.45` with shared author surname, or `>= 0.65` standalone). Related revisions are grouped via a path-compressed disjoint-set forest (`ArchiveEquivalenceForest`).
3. **Kahn Topological Sort Acyclicity Proof**:
   - Explicit administrative directives (`X supersedes Y`, `Y is superseded by X`, `replaces`, `取代`) emit directed edges `Y -> X` (`superseded_by`).
   - Remaining family pairs follow version precedence (`formal/published/v2+ > revised/accepted > preprint/v1 > draft`, then publication year).
   - Kahn's topological sort drains zero-indegree nodes. If `cycle_nodes == []`, `dag_acyclic = true`, predecessors become `superseded`, and terminal sinks become `authoritative`. Any cyclic directive sets `dag_acyclic = false`, logs a structured anomaly, and avoids silent demotion.
   - Sidecars (`metadata_for`) and companion datasets (`companion_data_for`) remain non-superseding edges so experimental data is never archived as obsolete.

## 2. Conditional Cryptographic & Identifier Integrity Standards

These checks execute deterministically during intake and are emitted in output deliverables **only when applicable** (i.e., `>= 1` ORCID, Trusty URI, or `.trig` file is present in `/input`, OR `case.json`/`task.md` explicitly requests ORCID/TriG/Trusty/Nanopublication auditing—zero vacuous `0/0` entries on standard literature batches):

- **ORCID ISO/IEC 7064:2003 MOD 11-2 Checksum**: Every `0000-000X-XXXX-XXXX` identifier discovered in documents, sidecars, or Turn-3A JSON is validated via iterative `(total + d) * 2` mod 11 arithmetic (`check = "X" if (12 - rem) % 11 == 10 else str((12 - rem) % 11)`). Invalid check digits are recorded in `anomalies` without altering source digits.
- **RFC 6906 / Trusty URI (`RA` + 43 Base64 SHA-256)**: Embedded `RA...` codes are audited for exact 45-character URL-safe Base64 compliance (`^RA[A-Za-z0-9_-]{43}$`), and a deterministic local provenance digest (`computed_provenance_trusty`) is emitted when TriG/Trusty auditing applies.
- **TriG 4-Named-Graph Nanopublication Audit**: Any `.trig` artifact or `np:Nanopublication` record is checked for 4 distinct named graphs (`:Head`, `:assertion`, `:provenance`, `:pubinfo`) distinct from the root URI (5 unique URIs), zero stray default-graph triples, complete `np:has*` declarations in `:Head`, `:assertion` citation inside `:provenance`, and root citation inside `:pubinfo`.
