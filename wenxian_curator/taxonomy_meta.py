"""Four-tier provenance metadata resolver, evidence-weighted classifier, and safe namer."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from .doc_models import (
    CONTROLLED_TAG_SYNONYMS,
    PREPRINT_DOI_PREFIXES,
    PREPRINT_REPOSITORIES,
    TABULAR_DATA_EXTS,
    TYPE_ALIAS_TABLE,
    WINDOWS_RESERVED_STEMS,
    CaseBundle,
    ClassifiedRecord,
    HarvestedAsset,
)

DOI_PATTERN = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
ARXIV_PATTERN = re.compile(r"\b(?:arXiv[:\s]*)(\d{4}\.\d{4,5}(?:v\d+)?)\b", re.I)
YEAR_PATTERN = re.compile(r"(?:^|[^0-9])(19\d{2}|20[0-3]\d)(?:[^0-9]|$)")

QUARANTINE_HEALTHS: frozenset[str] = frozenset(
    {
        "corrupt_pdf",
        "corrupt_json",
        "corrupt_archive",
        "encrypted_pdf",
        "empty_file",
        "permission_denied",
        "symlink_skipped",
        "unreadable_binary",
    }
)

AUTHOR_STOPWORDS: frozenset[str] = frozenset(
    {
        "journal", "article", "paper", "document", "scan", "scanned", "supplement",
        "supplementary", "preprint", "thesis", "copy", "final", "draft", "version",
        "rev", "revision", "untitled", "file", "new", "old", "admin", "backup",
        "mirror", "empty", "corrupt", "truncated", "nd", "anon",
    }
)

GENERIC_TITLE_SET: frozenset[str] = frozenset(
    {
        "journal article", "article", "paper", "document", "scan", "supplement",
        "supplementary", "preprint", "thesis", "untitled", "file", "copy", "backup",
    }
)


def normalize_doc_type(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    key = re.sub(r"\s+", " ", raw.strip().lower())
    return TYPE_ALIAS_TABLE.get(key)


def clean_doi(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    m = DOI_PATTERN.search(raw)
    if not m:
        return None
    return m.group(1).rstrip(".,;)]}")


def normalize_year(raw: Any) -> int | None:
    if isinstance(raw, int) and 1900 <= raw <= 2039:
        return raw
    if isinstance(raw, str):
        m = YEAR_PATTERN.search(raw)
        if m:
            yr = int(m.group(1))
            if 1900 <= yr <= 2039:
                return yr
    return None


def parse_authors_value(raw: Any) -> list[str]:
    if isinstance(raw, list):
        out = [re.sub(r"\s+", " ", str(a)).strip() for a in raw if str(a).strip()]
        return [a for a in out if a.lower() not in AUTHOR_STOPWORDS]
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if " and " in s.lower() or ";" in s or "、" in s:
            parts = re.split(r"\s+and\s+|;|、", s, flags=re.I)
        elif "," in s and len(s.split(",")) >= 3:
            parts = s.split(",")
        else:
            parts = [s]
        out = [re.sub(r"\s+", " ", p).strip() for p in parts if p.strip()]
        return [a for a in out if a.lower() not in AUTHOR_STOPWORDS]
    return []


def extract_first_author_token(authors: list[str] | None) -> str | None:
    if not authors:
        return None
    first = authors[0].strip()
    if not first:
        return None
    if "," in first:
        surname = first.split(",", 1)[0].strip()
        return surname or first
    parts = first.split()
    if len(parts) >= 2 and all(ord(c) < 128 for c in first):
        return parts[-1]
    return first


class MetadataClassifier:
    """Resolve 4-tier provenance metadata, weighted classification, controlled tags, and safe filenames."""

    def classify_all(
        self,
        bundle: CaseBundle,
        assets: list[HarvestedAsset],
    ) -> list[ClassifiedRecord]:
        sidecar_by_target: dict[str, HarvestedAsset] = {}
        bib_index: list[tuple[str, dict[str, Any]]] = []
        for asset in assets:
            if asset.is_sidecar and asset.linked_target_rel:
                sidecar_by_target[asset.linked_target_rel] = asset
            if asset.is_bibtex:
                for rec in asset.bib_records:
                    bib_index.append((asset.rel_path, rec))

        records: list[ClassifiedRecord] = []
        for asset in assets:
            records.append(self._classify_one(bundle, asset, sidecar_by_target.get(asset.rel_path), bib_index))
        return records

    def _classify_one(
        self,
        bundle: CaseBundle,
        asset: HarvestedAsset,
        sidecar: HarvestedAsset | None,
        bib_index: list[tuple[str, dict[str, Any]]],
    ) -> ClassifiedRecord:
        text_fields = (
            self._extract_text_metadata(asset.content.text)
            if (asset.content.health == "healthy_text" and asset.ext not in TABULAR_DATA_EXTS)
            else {}
        )
        fname_fields = self._extract_filename_hints(asset.rel_path)
        case_meta = self._lookup_case_override(bundle, asset.rel_path)
        sc_meta = sidecar.sidecar_payload if sidecar is not None else {}

        # Determine early whether asset is an administrative note or tabular dataset
        low_path_pre = asset.rel_path.lower()
        is_tabular_pre = asset.ext in TABULAR_DATA_EXTS or asset.ext == ".xlsx"
        is_admin_pre = any(
            k in low_path_pre
            for k in ("admin", "version_note", "curation_note", "curation_memo", "changelog", "release_note")
        )

        # Match BibTeX record by exact DOI or compatible title/year (never attach paper BibTeX to admin notes/datasets)
        bib_src_rel: str | None = None
        bib_meta: dict[str, Any] = {}
        bib_exact_doi = False
        if (
            not asset.is_bibtex
            and not asset.is_sidecar
            and not is_tabular_pre
            and not is_admin_pre
            and asset.content.health not in QUARANTINE_HEALTHS
        ):
            bib_src_rel, bib_meta, bib_exact_doi = self._match_bibtex(
                asset, text_fields, sc_meta, case_meta, fname_fields, bib_index
            )
        if is_tabular_pre or is_admin_pre:
            fname_fields = {k: v for k, v in fname_fields.items() if k != "authors"}
        if asset.is_sidecar or asset.is_bibtex:
            fname_fields = {}

        # Resolve each field independently with strict provenance priority:
        # sidecar > case_json > exact-DOI bibtex > embedded_text > fuzzy bibtex > filename_hint
        metadata: dict[str, Any] = {}
        provenance: dict[str, dict[str, str]] = {}

        def _pick(field_name: str, candidates: list[tuple[Any, str, str, str]]) -> Any:
            for val, src_kind, conf, loc in candidates:
                if val is None:
                    continue
                if isinstance(val, str) and not val.strip():
                    continue
                if isinstance(val, list) and not val:
                    continue
                metadata[field_name] = val
                provenance[field_name] = {"source": src_kind, "confidence": conf, "locator": loc}
                return val
            metadata[field_name] = None
            return None

        sc_loc = sidecar.rel_path if sidecar else ""
        bib_loc = bib_src_rel or ""
        exact_bib = bib_meta if bib_exact_doi else {}
        fuzzy_bib = {} if bib_exact_doi else bib_meta

        _pick(
            "title",
            [
                (self._clean_title(sc_meta.get("title")), "sidecar", "high", sc_loc),
                (self._clean_title(case_meta.get("title")), "case_json", "high", "case.json"),
                (self._clean_title(exact_bib.get("title")), "bibtex", "high", bib_loc),
                (self._clean_title(text_fields.get("title")), "embedded_text", "medium", asset.rel_path),
                (self._clean_title(fuzzy_bib.get("title")), "bibtex", "medium", bib_loc),
                (self._clean_title(fname_fields.get("title")), "filename_hint", "low", asset.rel_path),
            ],
        )
        _pick(
            "authors",
            [
                (parse_authors_value(sc_meta.get("authors") or sc_meta.get("author")), "sidecar", "high", sc_loc),
                (parse_authors_value(case_meta.get("authors") or case_meta.get("author")), "case_json", "high", "case.json"),
                (parse_authors_value(exact_bib.get("author")), "bibtex", "high", bib_loc),
                (parse_authors_value(text_fields.get("authors")), "embedded_text", "medium", asset.rel_path),
                (parse_authors_value(fuzzy_bib.get("author")), "bibtex", "medium", bib_loc),
                (parse_authors_value(fname_fields.get("authors")), "filename_hint", "low", asset.rel_path),
            ],
        )
        _pick(
            "year",
            [
                (normalize_year(sc_meta.get("year") or sc_meta.get("date")), "sidecar", "high", sc_loc),
                (normalize_year(case_meta.get("year") or case_meta.get("date")), "case_json", "high", "case.json"),
                (normalize_year(exact_bib.get("year")), "bibtex", "high", bib_loc),
                (normalize_year(text_fields.get("year")), "embedded_text", "medium", asset.rel_path),
                (normalize_year(fuzzy_bib.get("year")), "bibtex", "medium", bib_loc),
                (normalize_year(fname_fields.get("year")), "filename_hint", "low", asset.rel_path),
            ],
        )
        _pick(
            "journal",
            [
                (self._clean_str(sc_meta.get("journal") or sc_meta.get("venue") or sc_meta.get("publisher")), "sidecar", "high", sc_loc),
                (self._clean_str(case_meta.get("journal") or case_meta.get("venue")), "case_json", "high", "case.json"),
                (self._clean_str(exact_bib.get("journal") or exact_bib.get("booktitle")), "bibtex", "high", bib_loc),
                (self._clean_str(text_fields.get("journal")), "embedded_text", "medium", asset.rel_path),
                (self._clean_str(fuzzy_bib.get("journal") or fuzzy_bib.get("booktitle")), "bibtex", "medium", bib_loc),
            ],
        )
        _pick(
            "doi",
            [
                (clean_doi(sc_meta.get("doi")), "sidecar", "high", sc_loc),
                (clean_doi(case_meta.get("doi")), "case_json", "high", "case.json"),
                (clean_doi(exact_bib.get("doi")), "bibtex", "high", bib_loc),
                (clean_doi(text_fields.get("doi")), "embedded_text", "medium", asset.rel_path),
                (clean_doi(fuzzy_bib.get("doi")), "bibtex", "medium", bib_loc),
                (clean_doi(fname_fields.get("doi")), "filename_hint", "low", asset.rel_path),
            ],
        )
        _pick(
            "arxiv_id",
            [
                (self._clean_str(sc_meta.get("arxiv_id") or sc_meta.get("eprint")), "sidecar", "high", sc_loc),
                (self._clean_str(bib_meta.get("eprint")), "bibtex", "high", bib_loc),
                (self._clean_str(text_fields.get("arxiv_id")), "embedded_text", "medium", asset.rel_path),
            ],
        )
        _pick(
            "version_label",
            [
                (self._clean_str(sc_meta.get("version") or sc_meta.get("version_label") or sc_meta.get("status")), "sidecar", "high", sc_loc),
                (self._clean_str(case_meta.get("version") or case_meta.get("version_label")), "case_json", "high", "case.json"),
                (self._clean_str(text_fields.get("version_label")), "embedded_text", "medium", asset.rel_path),
                (self._clean_str(fname_fields.get("version_label")), "filename_hint", "low", asset.rel_path),
            ],
        )

        metadata["first_author"] = extract_first_author_token(metadata.get("authors"))
        metadata["language"] = self._detect_language(asset.content.text or (metadata.get("title") or ""))

        core_fields = ("title", "authors", "year", "journal", "doi")
        unknown_fields = [k for k in core_fields if metadata.get(k) is None]

        # Weighted Evidence Classification
        doc_type, score, confidence, evidence, quarantined, recovery_action = self._score_classification(
            asset, sc_meta, case_meta, text_fields, metadata
        )
        taxonomy_cat = self._map_taxonomy(doc_type, bundle.taxonomy)
        variant = self._resolve_version_variant(asset, doc_type, metadata, quarantined)
        tags = self._generate_controlled_tags(asset, doc_type, variant, metadata, quarantined)

        return ClassifiedRecord(
            rel_path=asset.rel_path,
            doc_type=doc_type,
            taxonomy_category=taxonomy_cat,
            confidence=confidence,
            score=score,
            evidence=evidence,
            metadata=metadata,
            provenance=provenance,
            unknown_fields=unknown_fields,
            tags=tags,
            version_variant=variant,
            quarantined=quarantined,
            recovery_action=recovery_action,
        )

    @staticmethod
    def _lookup_case_override(bundle: CaseBundle, rel_path: str) -> dict[str, Any]:
        norm = rel_path.replace("\\", "/").lstrip("/")
        if norm in bundle.metadata_overrides:
            return bundle.metadata_overrides[norm]
        bname = Path(norm).name.lower()
        return bundle.metadata_overrides.get(bname, {})

    @staticmethod
    def _clean_str(val: Any) -> str | None:
        if not isinstance(val, str):
            return None
        s = re.sub(r"\s+", " ", val).strip()
        return s if s else None

    @staticmethod
    def _clean_title(val: Any) -> str | None:
        if not isinstance(val, str):
            return None
        s = re.sub(r"\s+", " ", val).strip().strip("#").strip()
        if len(s) < 4:
            return None
        if s.lower() in GENERIC_TITLE_SET:
            return None
        if DOI_PATTERN.fullmatch(s):
            return None
        return s

    @staticmethod
    def _extract_text_metadata(text: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        head = text[:8000]
        lines = [ln.strip() for ln in head.splitlines() if ln.strip()]

        label_patterns: list[tuple[str, re.Pattern[str]]] = [
            ("title", re.compile(r"^(?:title|标题|题目)\s*[:：]\s*(.+)$", re.I)),
            ("authors", re.compile(r"^(?:authors?|作者)\s*[:：]\s*(.+)$", re.I)),
            ("journal", re.compile(r"^(?:journal|venue|published\s+in|期刊|出版物)\s*[:：]\s*(.+)$", re.I)),
            ("year", re.compile(r"^(?:year|date|published|年份|日期)\s*[:：]\s*(.+)$", re.I)),
            ("doi", re.compile(r"^(?:doi)\s*[:：]\s*(.+)$", re.I)),
            ("doc_type", re.compile(r"^(?:document\s*type|type|类别|文献类型)\s*[:：]\s*(.+)$", re.I)),
            ("version_label", re.compile(r"^(?:version|status|版本|状态)\s*[:：]\s*(.+)$", re.I)),
        ]
        for ln in lines[:40]:
            cleaned_ln = re.sub(r"^[-*•]\s*|\*\*", "", ln).strip()
            for key, pat in label_patterns:
                if key in out:
                    continue
                m = pat.match(cleaned_ln)
                if m:
                    out[key] = m.group(1).strip()

        # Markdown H1 title fallback if no explicit Title: label
        if "title" not in out:
            for ln in lines[:8]:
                if ln.startswith("# "):
                    cand = ln[2:].strip()
                    if len(cand) >= 5 and not cand.lower().startswith(("admin", "curation", "note", "memo")):
                        out["title"] = cand
                        break

        if "doi" not in out:
            m_doi = DOI_PATTERN.search(head)
            if m_doi:
                out["doi"] = m_doi.group(1)

        m_arxiv = ARXIV_PATTERN.search(head)
        if m_arxiv:
            out["arxiv_id"] = m_arxiv.group(1)

        if "year" not in out:
            for ln in lines[:12]:
                if re.search(r"(?:20[0-3]\d|19\d{2})", ln) and any(
                    k in ln.lower() for k in ("published", "preprint", "submitted", "copyright", "journal", "year", "date", "v1", "v2")
                ):
                    m_yr = YEAR_PATTERN.search(ln)
                    if m_yr:
                        out["year"] = m_yr.group(1)
                        break
        return out

    @staticmethod
    def _extract_filename_hints(rel_path: str) -> dict[str, Any]:
        stem = Path(rel_path).stem
        out: dict[str, Any] = {}
        m_doi = DOI_PATTERN.search(stem.replace("_", "/"))
        if m_doi:
            out["doi"] = m_doi.group(1)

        tokens = [t for t in re.split(r"[\s_\-]+", stem) if t]
        year_idx = -1
        for i, tok in enumerate(tokens):
            if re.fullmatch(r"(?:19\d{2}|20[0-3]\d)", tok):
                out["year"] = int(tok)
                year_idx = i
                break

        low_stem = stem.lower()
        for vtag in ("preprint", "superseded", "formal", "v1", "v2", "v3", "rev2", "revised", "accepted"):
            if re.search(rf"(?:^|[_\-\s]){re.escape(vtag)}(?:$|[_\-\s])", low_stem):
                out["version_label"] = vtag
                break

        if year_idx > 0:
            cand_author = tokens[year_idx - 1]
            if cand_author.isalpha() and len(cand_author) >= 2 and cand_author.lower() not in AUTHOR_STOPWORDS:
                out["authors"] = [cand_author.capitalize()]
            tail_tokens = [
                t for t in tokens[year_idx + 1 :]
                if t.lower() not in {"copy", "backup", "mirror", "final", "formal", "preprint", "superseded", "v1", "v2", "md", "pdf"}
            ]
            if tail_tokens:
                out["title"] = " ".join(tail_tokens)
        elif year_idx == 0 and len(tokens) >= 3:
            cand_author = tokens[1]
            if cand_author.isalpha() and len(cand_author) >= 2 and cand_author.lower() not in AUTHOR_STOPWORDS:
                out["authors"] = [cand_author.capitalize()]
            tail_tokens = [
                t for t in tokens[2:]
                if t.lower() not in {"copy", "backup", "mirror", "final", "formal", "preprint", "superseded", "v1", "v2"}
            ]
            if tail_tokens:
                out["title"] = " ".join(tail_tokens)
        return out

    @staticmethod
    def _match_bibtex(
        asset: HarvestedAsset,
        text_fields: dict[str, Any],
        sc_meta: dict[str, Any],
        case_meta: dict[str, Any],
        fname_fields: dict[str, Any],
        bib_index: list[tuple[str, dict[str, Any]]],
    ) -> tuple[str | None, dict[str, Any], bool]:
        if not bib_index:
            return None, {}, False
        known_doi = clean_doi(sc_meta.get("doi") or case_meta.get("doi") or text_fields.get("doi") or fname_fields.get("doi"))
        if known_doi:
            for brel, rec in bib_index:
                if clean_doi(rec.get("doi")) == known_doi:
                    return brel, rec, True

        known_year = normalize_year(sc_meta.get("year") or case_meta.get("year") or text_fields.get("year") or fname_fields.get("year"))
        cand_title = str(sc_meta.get("title") or case_meta.get("title") or text_fields.get("title") or fname_fields.get("title") or "")
        cand_toks = set(re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", cand_title.lower()))
        if len(cand_toks) < 2:
            return None, {}, False
        best_pair: tuple[str | None, dict[str, Any], bool] = (None, {}, False)
        best_sim = 0.0
        for brel, rec in bib_index:
            rec_doi = clean_doi(rec.get("doi"))
            if known_doi and rec_doi and known_doi.lower() != rec_doi.lower():
                continue
            rec_year = normalize_year(rec.get("year"))
            if known_year and rec_year and known_year != rec_year:
                continue
            bt = str(rec.get("title") or "")
            btoks = set(re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", bt.lower()))
            if not btoks:
                continue
            sim = len(cand_toks & btoks) / max(len(cand_toks | btoks), 1)
            if sim > best_sim and sim >= 0.60:
                best_sim = sim
                best_pair = (brel, rec, False)
        return best_pair

    @staticmethod
    def _detect_language(text: str) -> str | None:
        if not text:
            return None
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text[:2000]))
        latin = len(re.findall(r"[A-Za-z]", text[:2000]))
        if cjk >= 10 and latin >= 30:
            return "zh-en"
        if cjk >= 10:
            return "zh"
        if latin >= 10:
            return "en"
        return None

    def _score_classification(
        self,
        asset: HarvestedAsset,
        sc_meta: dict[str, Any],
        case_meta: dict[str, Any],
        text_fields: dict[str, Any],
        metadata: dict[str, Any],
    ) -> tuple[str, int, str, list[dict[str, Any]], bool, str | None]:
        evidence: list[dict[str, Any]] = []
        candidates: list[tuple[int, str]] = []

        # Health quarantine overrides normal classification when file cannot be parsed
        if asset.content.health in QUARANTINE_HEALTHS:
            recovery_map = {
                "corrupt_pdf": "re-download or restore clean PDF from publisher/upstream backup; verify %PDF header and page stream",
                "corrupt_json": "repair malformed JSON syntax or regenerate sidecar from authoritative bibliographic source",
                "corrupt_archive": "re-acquire intact OOXML archive (.docx/.xlsx) from source repository",
                "encrypted_pdf": "obtain authorized unencrypted copy from rights holder; do not attempt password bypass",
                "empty_file": "replace 0-byte placeholder with non-empty data/document from original instrumentation or archive",
                "permission_denied": "grant read permission on source file before re-running curation",
                "symlink_skipped": "resolve symbolic link target manually and copy actual file into input workspace",
                "unreadable_binary": "inspect with domain-specific binary viewer or supply exported UTF-8/PDF rendition",
            }
            evidence.append(
                {"signal": f"health:{asset.content.health}", "weight": 95, "detail": asset.content.detail}
            )
            return (
                "unclassified",
                95,
                "high",
                evidence,
                True,
                recovery_map.get(asset.content.health, "manual inspection required"),
            )

        if asset.content.health == "scanned_no_text":
            evidence.append({"signal": "scanned_no_text_layer", "weight": 85, "detail": asset.content.detail})
            return (
                "scan",
                85,
                "high",
                evidence,
                True,
                "run offline OCR pipeline (ocr-tool) on verified scan copy and re-index once text layer is confirmed",
            )

        if asset.is_bibtex or asset.is_sidecar:
            kind = "bibtex_bibliography" if asset.is_bibtex else "sidecar_metadata_json"
            evidence.append({"signal": kind, "weight": 92, "detail": f"structured metadata record ({asset.ext})"})
            return "metadata_record", 92, "high", evidence, False, None

        # Explicit declared types (sidecar / case.json / text header)
        for declared_val, src_name, wt in (
            (sc_meta.get("document_type") or sc_meta.get("type") or sc_meta.get("kind"), "sidecar_declared", 100),
            (case_meta.get("document_type") or case_meta.get("type") or case_meta.get("kind"), "case_json_declared", 100),
            (text_fields.get("doc_type"), "embedded_text_type_label", 85),
        ):
            mapped = normalize_doc_type(declared_val)
            if mapped:
                candidates.append((wt, mapped))
                evidence.append({"signal": src_name, "weight": wt, "detail": f"declared={declared_val} -> {mapped}"})

        low_path = asset.rel_path.lower()
        low_title = str(metadata.get("title") or "").lower()
        low_head = asset.content.text[:4000].lower()

        # Tabular datasets
        if asset.ext in TABULAR_DATA_EXTS or asset.ext == ".xlsx":
            candidates.append((86, "dataset"))
            evidence.append({"signal": "tabular_extension", "weight": 86, "detail": f"tabular dataset ({asset.ext})"})

        # Administrative version notes / curation memos
        if any(
            k in low_path
            for k in ("admin", "version_note", "curation_note", "curation_memo", "changelog", "release_note")
        ) or (
            asset.ext == ".txt"
            and any(k in low_head for k in ("supersedes", "authoritative version", "version policy", "版本说明", "取代"))
        ):
            candidates.append((88, "admin_note"))
            evidence.append({"signal": "admin_version_note", "weight": 88, "detail": "administrative curation/version note"})

        # Preprint DOI or preprint repository signals
        doi_str = str(metadata.get("doi") or "").lower()
        if any(doi_str.startswith(pref) for pref in PREPRINT_DOI_PREFIXES) or metadata.get("arxiv_id"):
            candidates.append((78, "preprint"))
            evidence.append({"signal": "preprint_identifier", "weight": 78, "detail": f"preprint DOI/arXiv ({doi_str or metadata.get('arxiv_id')})"})
        if any(host in low_head[:1500] or host in low_path for host in PREPRINT_REPOSITORIES):
            candidates.append((72, "preprint"))
            evidence.append({"signal": "preprint_repository", "weight": 72, "detail": "preprint host marker detected"})

        # Filename & title markers (avoids false positives from body text for supplement/review)
        marker_rules: list[tuple[str, tuple[str, ...], int]] = [
            ("supplement", ("supplement", "supplementary", "supporting information", "appendix", "补充材料", "附录"), 70),
            ("thesis", ("thesis", "dissertation", "doctoral", "学位论文", "博士论文", "硕士论文"), 70),
            ("preprint", ("preprint", "pre-print", "superseded", "working paper", "预印本"), 68),
            ("conference_paper", ("conference", "proceedings", "symposium", "workshop", "会议论文"), 66),
            ("review", ("review", "survey", "meta-analysis", "综述"), 64),
            ("dataset", ("dataset", "data_set", "zenodo", "figshare", "dryad", "数据集"), 64),
        ]
        for dtype, kws, wt in marker_rules:
            hit = next((kw for kw in kws if kw in low_path or kw in low_title), None)
            if hit:
                candidates.append((wt, dtype))
                evidence.append({"signal": f"path_or_title_marker:{hit}", "weight": wt, "detail": f"matched '{hit}' -> {dtype}"})

        # Body structural evidence for journal articles / formal papers
        if any(k in low_head for k in ("abstract", "摘要")) and any(k in low_head for k in ("references", "methods", "results", "结论", "参考文献")):
            wt = 58 if (metadata.get("journal") or (doi_str and not any(doi_str.startswith(p) for p in PREPRINT_DOI_PREFIXES))) else 44
            candidates.append((wt, "journal_article"))
            evidence.append({"signal": "scholarly_structure", "weight": wt, "detail": "contains abstract + methods/results/references"})
        elif metadata.get("journal") and not any(h in str(metadata.get("journal")).lower() for h in PREPRINT_REPOSITORIES):
            candidates.append((54, "journal_article"))
            evidence.append({"signal": "journal_metadata", "weight": 54, "detail": f"journal={metadata.get('journal')}"})

        # Extension fallback
        if not candidates:
            if asset.ext in {".pdf", ".docx", ".md"}:
                candidates.append((20, "journal_article"))
                evidence.append({"signal": "document_ext_fallback", "weight": 20, "detail": f"weak fallback on {asset.ext}"})
            else:
                candidates.append((10, "unclassified"))
                evidence.append({"signal": "no_strong_signal", "weight": 10, "detail": "insufficient evidence for classification"})

        # Pick highest weight deterministically
        candidates.sort(key=lambda pair: (-pair[0], pair[1]))
        top_score, top_type = candidates[0]
        conf = "high" if top_score >= 80 else ("medium" if top_score >= 45 else "low")
        return top_type, top_score, conf, evidence, False, None

    @staticmethod
    def _map_taxonomy(doc_type: str, taxonomy: list[str]) -> str:
        if not taxonomy:
            return doc_type
        low_map = {t.lower(): t for t in taxonomy}
        if doc_type.lower() in low_map:
            return low_map[doc_type.lower()]
        for t in taxonomy:
            if normalize_doc_type(t) == doc_type:
                return t
        return doc_type

    @staticmethod
    def _resolve_version_variant(
        asset: HarvestedAsset,
        doc_type: str,
        metadata: dict[str, Any],
        quarantined: bool,
    ) -> str:
        if quarantined:
            return "quarantined"
        if doc_type in {"admin_note", "metadata_record", "dataset", "supplement"}:
            return doc_type
        blob = f"{asset.rel_path} {metadata.get('version_label') or ''} {asset.content.text[:600]}".lower()
        if doc_type == "preprint" or any(k in blob for k in ("preprint", "superseded", "draft", "v1_preprint", "预印本")):
            return "preprint"
        if any(k in blob for k in ("formal", "version of record", "published", "v2_formal", "authoritative", "正式版")):
            return "formal"
        if any(k in blob for k in ("revision", "revised", "accepted manuscript", "修订版")):
            return "revision"
        if doc_type in {"journal_article", "review", "conference_paper", "thesis"}:
            return "formal"
        return "other"

    @staticmethod
    def _generate_controlled_tags(
        asset: HarvestedAsset,
        doc_type: str,
        variant: str,
        metadata: dict[str, Any],
        quarantined: bool,
    ) -> list[str]:
        raw_tags: list[str] = [doc_type.replace("_", "-")]
        if quarantined:
            raw_tags.append(CONTROLLED_TAG_SYNONYMS.get("corrupt", "quarantined"))
            raw_tags.append(asset.content.health.replace("_", "-"))
        else:
            if variant == "formal":
                raw_tags.append("version-of-record")
            elif variant == "preprint":
                raw_tags.append("preprint")
            elif variant == "revision":
                raw_tags.append("revised-version")
            if metadata.get("year"):
                raw_tags.append(f"year-{metadata['year']}")
            if metadata.get("doi"):
                raw_tags.append("doi-indexed")
        seen: set[str] = set()
        folded: list[str] = []
        for t in raw_tags:
            norm = CONTROLLED_TAG_SYNONYMS.get(t.lower(), t.lower())
            if norm not in seen:
                seen.add(norm)
                folded.append(norm)
        return folded[:6]


def sanitize_filename_part(value: str, max_bytes: int = 80) -> str:
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", text)
    text = re.sub(r"\s+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip(".- ")
    if not text:
        return ""
    if text.upper() in WINDOWS_RESERVED_STEMS:
        text = f"_{text}"
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    cut = encoded[:max_bytes]
    while cut:
        try:
            return cut.decode("utf-8").rstrip(".- ")
        except UnicodeDecodeError:
            cut = cut[:-1]
    return ""


def build_canonical_filename(
    asset: HarvestedAsset,
    record: ClassifiedRecord,
    template: str | None = None,
) -> str:
    ext = asset.ext.lower()
    if record.quarantined or record.doc_type in {"metadata_record", "admin_note"}:
        stem = sanitize_filename_part(Path(asset.rel_path).stem, max_bytes=120) or "unnamed"
        if record.doc_type == "admin_note" and record.metadata.get("year") and not stem.startswith(str(record.metadata["year"])):
            stem = f"{record.metadata['year']}_{stem}"
        return f"{stem}{ext}"

    meta = record.metadata
    author_tok = sanitize_filename_part(meta.get("first_author") or "anon", max_bytes=32) or "anon"
    year_tok = str(meta.get("year")) if meta.get("year") else "nd"
    title_tok = sanitize_filename_part(meta.get("title") or Path(asset.rel_path).stem or "untitled", max_bytes=72) or "untitled"
    journal_tok = sanitize_filename_part(meta.get("journal") or "unknown-journal", max_bytes=32) or "unknown-journal"
    doi_tok = sanitize_filename_part(meta.get("doi") or "no-doi", max_bytes=40) or "no-doi"
    type_tok = sanitize_filename_part(record.doc_type, max_bytes=24) or "unclassified"

    if template:
        filled = template
        replacements = {
            "{first_author}": author_tok,
            "{author}": author_tok,
            "{year}": year_tok,
            "{title}": title_tok,
            "{journal}": journal_tok,
            "{doi}": doi_tok,
            "{type}": type_tok,
            "{document_type}": type_tok,
            "{ext}": ext.lstrip("."),
        }
        for placeholder, val in replacements.items():
            filled = filled.replace(placeholder, val)
        stem = sanitize_filename_part(filled, max_bytes=140) or f"{author_tok}-{year_tok}-{title_tok}"
        if ext and not stem.lower().endswith(ext):
            return f"{stem}{ext}"
        return stem

    if record.doc_type == "dataset":
        base_stem = sanitize_filename_part(Path(asset.rel_path).stem, max_bytes=96) or "dataset"
        has_year = bool(re.search(r"(?:19\d{2}|20[0-3]\d)", base_stem))
        if has_year:
            stem = base_stem
        else:
            stem = f"{year_tok}_{base_stem}"
        return f"{stem}{ext}"

    suffix = ""
    if record.version_variant == "preprint":
        suffix = "_preprint"
    elif record.version_variant == "formal":
        suffix = "_formal"
    elif record.version_variant == "revision":
        suffix = "_revised"
    short_title = sanitize_filename_part(title_tok, max_bytes=56) or "untitled"
    stem = sanitize_filename_part(f"{year_tok}_{author_tok}_{short_title}{suffix}", max_bytes=140)
    return f"{stem}{ext}"
