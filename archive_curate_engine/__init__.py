"""Clean-room OAIS (ISO 14721) & Dublin Core research library curation engine."""
from __future__ import annotations

from .sip_scanner import (
    ArtifactRole,
    DublinCoreMeta,
    ExcerptBlock,
    HealthState,
    SipAsset,
    SipScanner,
    probe_optional_backends,
)
from .dedup_lineage_dag import (
    DedupCluster,
    DisjointSetForest,
    LineageEdge,
    LineageGraph,
    LineageResolver,
    NearDupPair,
)
from .catalog_packager import (
    ArchivePackager,
    CurationBundle,
    MaterializedAction,
)
from .contract_auditor import (
    AuditVerdict,
    ContractAuditor,
    extract_contract_keys,
    extract_path_contracts,
)

ENGINE_VERSION = "1.0.0"

__all__ = [
    "ENGINE_VERSION",
    "ArtifactRole",
    "DublinCoreMeta",
    "ExcerptBlock",
    "HealthState",
    "SipAsset",
    "SipScanner",
    "probe_optional_backends",
    "DedupCluster",
    "DisjointSetForest",
    "LineageEdge",
    "LineageGraph",
    "LineageResolver",
    "NearDupPair",
    "ArchivePackager",
    "CurationBundle",
    "MaterializedAction",
    "AuditVerdict",
    "ContractAuditor",
    "extract_contract_keys",
    "extract_path_contracts",
]
