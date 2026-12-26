"""Clean-room research library curation, deduplication, and lineage engine."""
from __future__ import annotations

__all__ = [
    "__version__",
    "CaseLoader",
    "FileHarvester",
    "MetadataClassifier",
    "LineageGraphBuilder",
    "VaultMaterializer",
    "ContractAuditor",
]

__version__ = "2.0.0"

from .audit_finalizer import ContractAuditor
from .file_harvester import CaseLoader, FileHarvester
from .lineage_dedup import LineageGraphBuilder
from .taxonomy_meta import MetadataClassifier
from .vault_builder import VaultMaterializer
