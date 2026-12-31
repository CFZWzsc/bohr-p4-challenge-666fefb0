"""Clean-room Paradigm-1 OAIS, Dublin Core, ORCID/Trusty/TriG, and Lineage Graph Engine."""
from __future__ import annotations

from .trig_harvester import (
    ArchiveAsset,
    ArchiveHealth,
    CatalogRole,
    DublinCoreRecord,
    HarvesterService,
    SnippetAnchor,
    probe_reader_backends,
)
from .orcid_trusty_ops import (
    ArchiveEquivalenceForest,
    ExactDupCluster,
    LineageLink,
    LineageTopology,
    NearMatchPair,
    OrcidCheckRecord,
    ProvenanceGraphEngine,
    TrigAuditRecord,
    TrustyCheckRecord,
    audit_trig_nanopub,
    compute_trusty_artifact_code,
    extract_and_validate_orcids,
    extract_and_validate_trusty_uris,
    verify_orcid_mod11_2,
)
from .graph_publisher import (
    AipMaterializer,
    PublishedArchive,
    PublishedOp,
)
from .knowledge_merger import (
    FinalizationReport,
    KnowledgeMerger,
    MAX_COMPACT_RESULT_BYTES,
    TARGET_RESULT_BYTES,
    compact_result_json,
    parse_output_contract_keys,
    parse_output_contract_paths,
)

ENGINE_RELEASE = "4.5.0-p1"

__all__ = [
    "ENGINE_RELEASE",
    "ArchiveAsset",
    "ArchiveHealth",
    "CatalogRole",
    "DublinCoreRecord",
    "HarvesterService",
    "SnippetAnchor",
    "probe_reader_backends",
    "ArchiveEquivalenceForest",
    "ExactDupCluster",
    "LineageLink",
    "LineageTopology",
    "NearMatchPair",
    "OrcidCheckRecord",
    "ProvenanceGraphEngine",
    "TrigAuditRecord",
    "TrustyCheckRecord",
    "audit_trig_nanopub",
    "compute_trusty_artifact_code",
    "extract_and_validate_orcids",
    "extract_and_validate_trusty_uris",
    "verify_orcid_mod11_2",
    "AipMaterializer",
    "PublishedArchive",
    "PublishedOp",
    "FinalizationReport",
    "KnowledgeMerger",
    "MAX_COMPACT_RESULT_BYTES",
    "TARGET_RESULT_BYTES",
    "compact_result_json",
    "parse_output_contract_keys",
    "parse_output_contract_paths",
]
