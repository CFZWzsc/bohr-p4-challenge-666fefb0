"""Immutable domain records, taxonomy vocabularies, and diagnostic sanitizers."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MAX_RESULT_BYTES = 22528
SAFE_RESULT_TARGET = 21800
MAX_FULL_HASH_BYTES = 256 * 1024 * 1024
MAX_TEXT_READ_BYTES = 1024 * 1024
MAX_EXCERPT_LINES_PER_FILE = 42
MAX_TOTAL_EXCERPT_CHARS = 24000

DOCUMENT_TYPES: tuple[str, ...] = (
    "journal_article",
    "review",
    "preprint",
    "conference_paper",
    "thesis",
    "supplement",
    "dataset",
    "admin_note",
    "metadata_record",
    "scan",
    "unclassified",
)

TYPE_ALIAS_TABLE: dict[str, str] = {
    "article": "journal_article",
    "journal": "journal_article",
    "journal article": "journal_article",
    "journal_article": "journal_article",
    "formal": "journal_article",
    "formal_paper": "journal_article",
    "paper": "journal_article",
    "期刊论文": "journal_article",
    "正式论文": "journal_article",
    "review": "review",
    "survey": "review",
    "meta-analysis": "review",
    "综述": "review",
    "preprint": "preprint",
    "pre-print": "preprint",
    "working_paper": "preprint",
    "预印本": "preprint",
    "conference": "conference_paper",
    "conference_paper": "conference_paper",
    "conference paper": "conference_paper",
    "proceedings": "conference_paper",
    "会议论文": "conference_paper",
    "thesis": "thesis",
    "dissertation": "thesis",
    "学位论文": "thesis",
    "博士论文": "thesis",
    "硕士论文": "thesis",
    "supplement": "supplement",
    "supplementary": "supplement",
    "supporting_information": "supplement",
    "appendix": "supplement",
    "补充材料": "supplement",
    "附录": "supplement",
    "dataset": "dataset",
    "data": "dataset",
    "tabular_data": "dataset",
    "数据集": "dataset",
    "admin_note": "admin_note",
    "version_note": "admin_note",
    "memo": "admin_note",
    "administrative_note": "admin_note",
    "版本说明": "admin_note",
    "metadata_record": "metadata_record",
    "bibliography": "metadata_record",
    "bibtex": "metadata_record",
    "sidecar": "metadata_record",
    "元数据": "metadata_record",
    "scan": "scan",
    "scanned": "scan",
    "扫描件": "scan",
    "unclassified": "unclassified",
    "unknown": "unclassified",
}

PREPRINT_DOI_PREFIXES: tuple[str, ...] = (
    "10.1101/",
    "10.21203/",
    "10.20944/",
    "10.48550/",
    "10.31219/",
    "10.26434/",
    "10.22541/",
    "10.36227/",
    "10.5194/egusphere",
    "10.31223/",
)

PREPRINT_REPOSITORIES: tuple[str, ...] = (
    "arxiv",
    "biorxiv",
    "medrxiv",
    "chemrxiv",
    "eartharxiv",
    "ssrn",
    "research square",
    "preprints.org",
    "egusphere",
)

CONTROLLED_TAG_SYNONYMS: dict[str, str] = {
    "pre-print": "preprint",
    "working paper": "preprint",
    "预印本": "preprint",
    "version of record": "version-of-record",
    "formal version": "version-of-record",
    "正式版": "version-of-record",
    "supplementary information": "supplement",
    "supporting information": "supplement",
    "补充材料": "supplement",
    "bibtex": "bibliographic-metadata",
    "sidecar": "bibliographic-metadata",
    "meta.json": "bibliographic-metadata",
    "scanned pdf": "ocr-pending",
    "no text layer": "ocr-pending",
    "corrupt": "quarantined",
    "damaged": "quarantined",
    "zero-byte": "quarantined",
    "empty": "quarantined",
    "duplicate": "exact-duplicate",
    "mirror": "exact-duplicate",
    "superseded": "superseded-version",
    "revision": "revised-version",
}

WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git", ".svn", ".hg", "__pycache__", ".pytest_cache", ".mypy_cache",
        "node_modules", ".venv", "venv", ".idea", ".vscode", ".cache",
    }
)

CONTROL_FILE_NAMES: frozenset[str] = frozenset(
    {
        "case.json", "task.md", "readme.md", "github_url.txt",
        ".ds_store", "thumbs.db", "desktop.ini",
    }
)

IMAGE_SCAN_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}
)

TABULAR_DATA_EXTS: frozenset[str] = frozenset({".csv", ".tsv"})

PLAIN_TEXT_EXTS: frozenset[str] = frozenset(
    {".md", ".txt", ".rst", ".tex", ".yaml", ".yml", ".html", ".htm", ".log"}
)

_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s'\"<>|]+")
_UNIX_TMP_RE = re.compile(r"/(?:tmp|var/folders)/[^\s'\"<>|]+")


def sanitize_diagnostic(message: str, input_root: Path | None = None) -> str:
    """Strip host-specific absolute paths from error strings before serialization."""
    text = str(message or "").strip()
    if not text:
        return ""
    if input_root is not None:
        root_str = str(input_root.resolve())
        root_posix = input_root.resolve().as_posix()
        text = text.replace(root_str, "<input>").replace(root_posix, "<input>")
        text = text.replace(root_str.replace("\\", "\\\\"), "<input>")
    text = _WIN_PATH_RE.sub("<local_path>", text)
    text = _UNIX_TMP_RE.sub("<temp_path>", text)
    return text[:320]


@dataclass
class ContractSpec:
    keys: list[str] = field(default_factory=list)
    path_outputs: dict[str, str] = field(default_factory=dict)
    raw_shape: str = "absent"


@dataclass
class CaseBundle:
    input_root: Path
    case_path: Path | None
    case_found: bool
    case_error: str | None
    case_id: str
    task_instruction: str
    questions: list[str]
    naming_template: str | None
    taxonomy: list[str]
    hierarchy: dict[str, Any]
    metadata_overrides: dict[str, dict[str, Any]]
    contract: ContractSpec
    raw_case: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtractedContent:
    text: str
    health: str  # healthy_text | scanned_no_text | encrypted_pdf | corrupt_pdf | corrupt_json | corrupt_archive | empty_file | permission_denied | symlink_skipped | unreadable_binary
    detail: str
    encoding: str
    page_count: int = 0
    excerpt_lines: list[dict[str, str]] = field(default_factory=list)


@dataclass
class HarvestedAsset:
    rel_path: str
    abs_path: str
    file_size: int
    sha256: str
    sha_scope: str  # full | partial | none
    ext: str
    readable: bool
    is_symlink: bool
    mode_octal: str
    content: ExtractedContent
    is_sidecar: bool = False
    is_bibtex: bool = False
    linked_target_rel: str | None = None
    sidecar_payload: dict[str, Any] = field(default_factory=dict)
    bib_records: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ClassifiedRecord:
    rel_path: str
    doc_type: str
    taxonomy_category: str
    confidence: str
    score: int
    evidence: list[dict[str, Any]]
    metadata: dict[str, Any]
    provenance: dict[str, dict[str, str]]
    unknown_fields: list[str]
    tags: list[str]
    version_variant: str  # formal | revision | preprint | supplement | admin_note | metadata_record | dataset | quarantined | other
    quarantined: bool
    recovery_action: str | None


@dataclass
class DuplicateCluster:
    cluster_id: str
    sha256: str
    keeper_rel: str
    members: list[str]
    archived_copies: list[str]
    rationale: str


@dataclass
class LineageGroup:
    group_id: str
    match_key: str
    relation: str
    authoritative_rel: str
    superseded_rels: list[str]
    supplement_rels: list[str]
    members: list[str]
    edges: list[dict[str, str]]
    notes: list[str]


@dataclass
class MaterializationAction:
    source_rel: str
    target_rel: str
    bucket: str
    action: str  # copied | already_present | skipped_unreadable | skipped_symlink | dry_run_planned
    source_sha256: str
    target_sha256: str
    verified: bool
    conflict_reason: str | None = None
