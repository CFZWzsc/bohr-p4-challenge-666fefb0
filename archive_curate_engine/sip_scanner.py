"""OAIS SIP intake scanner, content health diagnostics, and Dublin Core metadata harvester."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tarfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# Gate-C compliant optional dependency probes (pure stdlib fallback guaranteed)
try:
    import fitz as _fitz  # type: ignore
except ImportError:
    _fitz = None

try:
    import pypdf as _pypdf  # type: ignore
except ImportError:
    _pypdf = None

try:
    import docx as _python_docx  # type: ignore
except ImportError:
    _python_docx = None

try:
    import openpyxl as _openpyxl  # type: ignore
except ImportError:
    _openpyxl = None

try:
    import pptx as _python_pptx  # type: ignore
except ImportError:
    _python_pptx = None

try:
    import lxml.etree as _lxml_etree  # type: ignore
except ImportError:
    _lxml_etree = None

try:
    import yaml as _pyyaml  # type: ignore
except ImportError:
    _pyyaml = None


class HealthState(str, Enum):
    HEALTHY = "healthy"
    EMPTY_ZERO_BYTE = "empty_zero_byte"
    CORRUPT_PDF = "corrupt_pdf"
    ENCRYPTED_PDF = "encrypted_pdf"
    SCAN_NO_TEXT = "scan_no_text_layer"
    CORRUPT_ARCHIVE = "corrupt_archive"
    CORRUPT_STRUCTURED = "corrupt_structured"
    ENCODING_GARBLED = "encoding_garbled"
    PERMISSION_DENIED = "permission_denied"
    UNREADABLE = "unreadable"

    @property
    def requires_quarantine(self) -> bool:
        return self in {
            HealthState.EMPTY_ZERO_BYTE,
            HealthState.CORRUPT_PDF,
            HealthState.ENCRYPTED_PDF,
            HealthState.CORRUPT_ARCHIVE,
            HealthState.CORRUPT_STRUCTURED,
            HealthState.PERMISSION_DENIED,
            HealthState.UNREADABLE,
        }


class ArtifactRole(str, Enum):
    AUTHORITATIVE = "authoritative"
    SUPERSEDED = "superseded"
    DUPLICATE = "duplicate"
    METADATA_BIB = "metadata_bib"
    SUPPLEMENT_DATA = "supplement_data"
    ADMIN_NOTE = "admin_note"
    SCAN_NEEDS_OCR = "scan_needs_ocr"
    QUARANTINE = "quarantine"
    UNCLASSIFIED = "unclassified"


@dataclass(frozen=True, slots=True)
class DublinCoreMeta:
    title: str | None
    creators: tuple[str, ...]
    date_year: str | None
    identifier_doi: str | None
    identifier_arxiv: str | None
    journal_or_venue: str | None
    doc_type: str | None
    subjects: tuple[str, ...]
    version_stage: str | None
    provenance: dict[str, str] = field(default_factory=dict)
    missing_fields: tuple[str, ...] = ()

    def to_compact_dict(self) -> dict[str, Any]:
        return {
            "dc_title": self.title,
            "dc_creators": list(self.creators),
            "dc_date": self.date_year,
            "dc_identifier_doi": self.identifier_doi,
            "dc_identifier_arxiv": self.identifier_arxiv,
            "dc_source_venue": self.journal_or_venue,
            "dc_type": self.doc_type,
            "dc_subjects": list(self.subjects),
            "version_stage": self.version_stage,
            "provenance": dict(self.provenance),
            "missing_fields": list(self.missing_fields),
        }


@dataclass(frozen=True, slots=True)
class ExcerptBlock:
    rel_path: str
    sha12: str
    locator: str
    text: str


@dataclass(frozen=True, slots=True)
class SipAsset:
    asset_id: str
    rel_path: str
    extension: str
    byte_size: int
    sha256: str
    readable: bool
    permission_octal: str
    health: HealthState
    health_detail: str
    provisional_role: ArtifactRole
    role_evidence: tuple[str, ...]
    dublin_core: DublinCoreMeta
    raw_text: str
    word_count: int
    excerpts: tuple[ExcerptBlock, ...]
    sidecar_rel_path: str | None
    referenced_targets: tuple[str, ...]
    sidecar_target_hint: str | None = None


CONTROL_FILES = {"case.json", "task.md"}
SIDECAR_SUFFIXES = (".meta.json", ".metadata.json", ".sidecar.json")
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz"}
OFFICE_EXTS = {".docx", ".xlsx", ".pptx"}
TEXT_EXTS = {".md", ".txt", ".rst", ".tex", ".html", ".htm", ".csv", ".tsv", ".bib", ".ris", ".json", ".yaml", ".yml", ".py"}

DOI_PATTERN = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)},;]+)", re.I)
ARXIV_PATTERN = re.compile(r"\b(?:arXiv:\s*|chemrxiv[-:]\s*|biorxiv[-:]\s*)([A-Za-z0-9.\-/]+)", re.I)
YEAR_PATTERN = re.compile(r"(?<!\d)(19[5-9]\d|20[0-3]\d)(?!\d)")
FILENAME_REF_PATTERN = re.compile(
    r"([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|csv|tsv|json|bib|ris|docx|xlsx|pptx|yaml|yml|tex|html))",
    re.I,
)

# Controlled vocabulary synonym folding table (prevents tag explosion)
CONTROLLED_VOCAB: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("solid-state-electrolyte", ("solid-state electrolyte", "garnet", "llzo", "li7la3zr2o12", "solid electrolyte")),
    ("electrochemical-impedance", ("electrochemical impedance", "eis", "ionic conductivity", "activation energy", "interfacial resistance")),
    ("battery-materials", ("lithium battery", "li-metal", "cathode", "anode", "cycling", "coulombic efficiency")),
    ("remote-sensing-lidar", ("lidar", "airborne laser", "sentinel-2", "above-ground biomass", "canopy")),
    ("x-ray-diffraction", ("xrd", "x-ray diffraction", "2theta", "bragg", "rietveld")),
    ("spectroscopy-characterization", ("raman", "xps", "ftir", "nmr", "spectroscopy")),
    ("microscopy-imaging", ("sem", "tem", "afm", "confocal", "micrograph")),
    ("biomedical-clinical", ("clinical trial", "cohort", "patient", "biomarker", "genomic", "proteomic")),
    ("computational-modeling", ("molecular dynamics", "dft", "finite element", "monte carlo", "neural network")),
    ("experimental-dataset", ("dataset", "benchmark", "raw measurements", "tabular data")),
    ("administrative-version-control", ("supersedes", "version note", "erratum", "corrigendum", "revision log")),
    ("bibliography-metadata", ("bibtex", "dublin core", "sidecar metadata", "citation record")),
)


def probe_optional_backends() -> dict[str, bool]:
    """Report availability of optional non-stdlib readers (Gate-C)."""
    return {
        "fitz": _fitz is not None,
        "pypdf": _pypdf is not None,
        "docx": _python_docx is not None,
        "openpyxl": _openpyxl is not None,
        "pptx": _python_pptx is not None,
        "lxml": _lxml_etree is not None,
        "yaml": _pyyaml is not None,
    }


def _scrub_host_paths(msg: str, root: Path, rel_path: str) -> str:
    cleaned = str(msg or "")
    for variant in (str(root), root.as_posix(), str(root.resolve()), root.resolve().as_posix()):
        if variant:
            cleaned = cleaned.replace(variant, "/input")
    # Strip any remaining drive-letter or temp path leaks
    cleaned = re.sub(r"[A-Za-z]:\\[^\s'\"]+", rel_path, cleaned)
    cleaned = re.sub(r"/tmp/[^\s'\"]+", rel_path, cleaned)
    return cleaned[:220]


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _detect_mojibake(text: str) -> bool:
    if not text:
        return False
    repl_count = text.count("\ufffd")
    if repl_count >= 6 and (repl_count / max(len(text), 1)) > 0.03:
        return True
    ctrl_count = sum(1 for ch in text[:2000] if ord(ch) < 32 and ch not in "\r\n\t\f")
    return ctrl_count > 12


def _decode_text_bytes(raw: bytes) -> tuple[str, str, bool]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            decoded = raw.decode(enc)
            garbled = _detect_mojibake(decoded)
            return decoded, enc, garbled
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace", True


def _extract_pdf_text_stdlib(raw: bytes, abs_path: Path) -> tuple[str, str]:
    """Best-effort pure-stdlib PDF text probe with optional pdftotext CLI fallback."""
    try:
        proc = subprocess.run(
            ["pdftotext", "-q", str(abs_path), "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout, "pdftotext_cli"
    except Exception:
        pass
    # Extract literal strings inside BT...ET blocks as lightweight fallback
    latin = raw.decode("latin-1", errors="ignore")
    chunks: list[str] = []
    for blk in re.findall(r"BT(.*?)ET", latin, flags=re.S):
        for lit in re.findall(r"\(([^()\\]{3,200})\)", blk):
            printable = "".join(ch for ch in lit if 32 <= ord(ch) <= 126)
            if len(printable.strip()) >= 3:
                chunks.append(printable.strip())
    return "\n".join(chunks), "stdlib_pdf_tokens"


def _read_pdf_asset(abs_path: Path, raw: bytes, root: Path, rel_path: str) -> tuple[HealthState, str, str, list[tuple[str, str]]]:
    if not raw:
        return HealthState.EMPTY_ZERO_BYTE, "0-byte PDF file", "", []
    if not raw.lstrip()[:5].startswith(b"%PDF-"):
        return HealthState.CORRUPT_PDF, "invalid_pdf_signature: missing %PDF- header", "", []

    # Primary backend: PyMuPDF (fitz)
    if _fitz is not None:
        try:
            doc = _fitz.open(stream=raw, filetype="pdf")
            try:
                if getattr(doc, "is_encrypted", False) and not doc.authenticate(""):
                    return HealthState.ENCRYPTED_PDF, "encrypted_pdf: password required", "", []
                pages: list[tuple[str, str]] = []
                for idx in range(len(doc)):
                    ptxt = (doc[idx].get_text("text") or "").strip()
                    if ptxt:
                        pages.append((f"page:{idx + 1}", ptxt))
                joined = "\n\n".join(t for _, t in pages)
                if not joined.strip():
                    return HealthState.SCAN_NO_TEXT, f"valid_pdf_no_text_layer ({len(doc)} pages)", "", []
                return HealthState.HEALTHY, f"pdf_ok_fitz ({len(doc)} pages)", joined, pages
            finally:
                doc.close()
        except Exception as exc:
            err_msg = _scrub_host_paths(str(exc), root, rel_path)
            if "encrypt" in err_msg.lower() or "password" in err_msg.lower():
                return HealthState.ENCRYPTED_PDF, f"encrypted_pdf: {err_msg}", "", []
            return HealthState.CORRUPT_PDF, f"corrupt_pdf_fitz: {err_msg}", "", []

    # Secondary backend: pypdf
    if _pypdf is not None:
        try:
            reader = _pypdf.PdfReader(io.BytesIO(raw))
            if getattr(reader, "is_encrypted", False):
                return HealthState.ENCRYPTED_PDF, "encrypted_pdf: password required", "", []
            pages = []
            for idx, pg in enumerate(reader.pages):
                ptxt = (pg.extract_text() or "").strip()
                if ptxt:
                    pages.append((f"page:{idx + 1}", ptxt))
            joined = "\n\n".join(t for _, t in pages)
            if not joined.strip():
                return HealthState.SCAN_NO_TEXT, f"valid_pdf_no_text_layer ({len(reader.pages)} pages)", "", []
            return HealthState.HEALTHY, f"pdf_ok_pypdf ({len(reader.pages)} pages)", joined, pages
        except Exception as exc:
            err_msg = _scrub_host_paths(str(exc), root, rel_path)
            return HealthState.CORRUPT_PDF, f"corrupt_pdf_pypdf: {err_msg}", "", []

    # Pure-stdlib fallback
    if b"/Encrypt" in raw:
        return HealthState.ENCRYPTED_PDF, "encrypted_pdf: /Encrypt dictionary detected", "", []
    if b"%%EOF" not in raw[-2048:] and len(raw) < 256:
        return HealthState.CORRUPT_PDF, "corrupt_pdf_stdlib: truncated without %%EOF", "", []
    text, method = _extract_pdf_text_stdlib(raw, abs_path)
    if not text.strip():
        return HealthState.SCAN_NO_TEXT, f"pdf_no_extractable_text ({method})", "", []
    return HealthState.HEALTHY, f"pdf_ok_{method}", text, [("page:1", text)]


def _read_office_asset(raw: bytes, ext: str, root: Path, rel_path: str) -> tuple[HealthState, str, str, list[tuple[str, str]]]:
    if not raw:
        return HealthState.EMPTY_ZERO_BYTE, f"0-byte {ext} file", "", []
    bio = io.BytesIO(raw)
    if not zipfile.is_zipfile(bio):
        return HealthState.CORRUPT_ARCHIVE, f"corrupt_office_container: invalid zip header for {ext}", "", []
    bio.seek(0)
    try:
        match ext:
            case ".docx":
                if _python_docx is not None:
                    d = _python_docx.Document(bio)
                    lines = [p.text.strip() for p in d.paragraphs if p.text.strip()]
                    txt = "\n".join(lines)
                    return HealthState.HEALTHY, "docx_ok", txt, [("section:body", txt)]
                with zipfile.ZipFile(bio) as zf:
                    xml_bytes = zf.read("word/document.xml")
                tree = ET.fromstring(xml_bytes)
                txt = "\n".join(el.text.strip() for el in tree.iter() if el.tag.endswith("}t") and el.text and el.text.strip())
                return HealthState.HEALTHY, "docx_ok_stdlib", txt, [("section:body", txt)]
            case ".xlsx":
                if _openpyxl is not None:
                    wb = _openpyxl.load_workbook(bio, read_only=True, data_only=True)
                    segments: list[tuple[str, str]] = []
                    for sname in wb.sheetnames[:6]:
                        ws = wb[sname]
                        rows = []
                        for ridx, row in enumerate(ws.iter_rows(values_only=True)):
                            if ridx >= 40:
                                break
                            cells = [str(c) if c is not None else "" for c in row]
                            if any(cells):
                                rows.append(", ".join(cells))
                        if rows:
                            segments.append((f"sheet:{sname}", "\n".join(rows)))
                    wb.close()
                    return HealthState.HEALTHY, "xlsx_ok", "\n\n".join(t for _, t in segments), segments
                with zipfile.ZipFile(bio) as zf:
                    names = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
                return HealthState.HEALTHY, f"xlsx_ok_stdlib ({len(names)} sheets)", f"Workbook sheets: {len(names)}", [("workbook:meta", f"sheets={len(names)}")]
            case ".pptx":
                if _python_pptx is not None:
                    prs = _python_pptx.Presentation(bio)
                    slides: list[tuple[str, str]] = []
                    for idx, slide in enumerate(prs.slides, start=1):
                        bits = [sh.text.strip() for sh in slide.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                        if bits:
                            slides.append((f"slide:{idx}", "\n".join(bits)))
                    return HealthState.HEALTHY, "pptx_ok", "\n\n".join(t for _, t in slides), slides
                with zipfile.ZipFile(bio) as zf:
                    sfiles = sorted(n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
                    slides = []
                    for idx, sf in enumerate(sfiles, start=1):
                        tree = ET.fromstring(zf.read(sf))
                        bits = [el.text.strip() for el in tree.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                        if bits:
                            slides.append((f"slide:{idx}", "\n".join(bits)))
                    return HealthState.HEALTHY, "pptx_ok_stdlib", "\n\n".join(t for _, t in slides), slides
            case _:
                return HealthState.UNREADABLE, f"unsupported_office_ext:{ext}", "", []
    except Exception as exc:
        return HealthState.CORRUPT_ARCHIVE, f"corrupt_office: {_scrub_host_paths(str(exc), root, rel_path)}", "", []


def _read_image_or_archive(raw: bytes, ext: str, root: Path, rel_path: str) -> tuple[HealthState, str, str, list[tuple[str, str]]]:
    if not raw:
        return HealthState.EMPTY_ZERO_BYTE, f"0-byte {ext} file", "", []
    if ext in IMAGE_EXTS:
        sigs = (b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"BM", b"RIFF")
        if not any(raw.startswith(s) for s in sigs):
            return HealthState.CORRUPT_ARCHIVE, f"corrupt_image_header ({ext})", "", []
        return HealthState.SCAN_NO_TEXT, f"image_scan_no_text_layer ({ext}, {len(raw)} B)", "", []
    if ext == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                bad = zf.testzip()
                if bad is not None:
                    return HealthState.CORRUPT_ARCHIVE, f"corrupt_zip_member: {bad}", "", []
                members = zf.namelist()[:30]
                summary = "ZIP members: " + ", ".join(members)
                return HealthState.HEALTHY, f"zip_ok ({len(zf.namelist())} entries)", summary, [("archive:index", summary)]
        except Exception as exc:
            return HealthState.CORRUPT_ARCHIVE, f"corrupt_zip: {_scrub_host_paths(str(exc), root, rel_path)}", "", []
    if ext in {".tar", ".gz", ".tgz"}:
        try:
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tf:
                names = tf.getnames()[:30]
                summary = "TAR members: " + ", ".join(names)
                return HealthState.HEALTHY, f"tar_ok ({len(names)} listed)", summary, [("archive:index", summary)]
        except Exception as exc:
            return HealthState.CORRUPT_ARCHIVE, f"corrupt_tar: {_scrub_host_paths(str(exc), root, rel_path)}", "", []
    return HealthState.UNREADABLE, f"unrecognized_binary:{ext}", "", []


def _parse_bibtex_fields(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in ("title", "author", "year", "journal", "booktitle", "doi", "note", "file", "keywords"):
        m = re.search(rf"(?mi)^\s*{key}\s*=\s*[\{{\"]([^}}\"]+)[\}}\"]", text)
        if m:
            out[key] = re.sub(r"\s+", " ", m.group(1)).strip()
    return out


def _extract_header_metadata(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    lines = text.splitlines()[:60]
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if "title" not in out and s.startswith("# ") and len(s) > 4:
            out["title"] = s[2:].strip()
            continue
        m = re.match(
            r"^(?:\*\*)?(Title|Authors?|Creators?|Year|Date|Journal|Venue|DOI|arXiv|Type|Document Type|Version|Status|Keywords?|Tags?|Supersedes)(?:\*\*)?\s*[:：]\s*(.+)$",
            s,
            flags=re.I,
        )
        if m:
            k = m.group(1).lower().strip()
            v = re.sub(r"^\*\*|\*\*$", "", m.group(2).strip()).strip()
            match k:
                case "title":
                    out.setdefault("title", v)
                case "author" | "authors" | "creator" | "creators":
                    out.setdefault("authors", v)
                case "year" | "date":
                    ym = YEAR_PATTERN.search(v)
                    if ym:
                        out.setdefault("year", ym.group(1))
                case "journal" | "venue":
                    out.setdefault("journal", v)
                case "doi":
                    dm = DOI_PATTERN.search(v)
                    out.setdefault("doi", dm.group(1).rstrip(".,);") if dm else v)
                case "arxiv":
                    out.setdefault("arxiv", v)
                case "type" | "document type":
                    out.setdefault("doc_type", v)
                case "version" | "status":
                    out.setdefault("version_stage", v)
                case "keyword" | "keywords" | "tag" | "tags":
                    out.setdefault("keywords", v)
                case "supersedes":
                    out.setdefault("supersedes", v)
    if "doi" not in out:
        dm = DOI_PATTERN.search(text[:6000])
        if dm:
            out["doi"] = dm.group(1).rstrip(".,);")
    if "arxiv" not in out:
        am = ARXIV_PATTERN.search(text[:6000])
        if am:
            out["arxiv"] = am.group(0).strip().rstrip(".,);")
    return out


def _split_creators(raw_val: Any) -> tuple[str, ...]:
    if isinstance(raw_val, list):
        return tuple(str(x).strip() for x in raw_val if str(x).strip())
    if not isinstance(raw_val, str) or not raw_val.strip():
        return ()
    parts = re.split(r"\s*;\s*|\s+and\s+|\s*,\s*(?=[A-Z][a-z]+\s+[A-Z])", raw_val.strip())
    return tuple(p.strip() for p in parts if p.strip())[:12]


def _harvest_controlled_tags(text: str, explicit_keywords: str | list[str] | None, role_hint: str | None) -> tuple[str, ...]:
    tags: list[str] = []
    seen: set[str] = set()

    def _add(tag: str) -> None:
        norm = re.sub(r"[^a-z0-9\u4e00-\u9fff\-]+", "-", tag.lower().strip()).strip("-")
        if norm and norm not in seen and len(tags) < 8:
            seen.add(norm)
            tags.append(norm)

    if isinstance(explicit_keywords, list):
        for kw in explicit_keywords:
            _add(str(kw))
    elif isinstance(explicit_keywords, str):
        for kw in re.split(r"[,;、|/]+", explicit_keywords):
            if 2 <= len(kw.strip()) <= 40:
                _add(kw)

    low_corpus = text[:12000].lower()
    for canonical_tag, synonyms in CONTROLLED_VOCAB:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(syn)}(?![a-z0-9])", low_corpus) for syn in synonyms):
            _add(canonical_tag)

    if role_hint and not tags:
        _add(role_hint)
    return tuple(tags)


def _filename_cues(rel_path: str) -> dict[str, Any]:
    stem = Path(rel_path).stem
    out: dict[str, Any] = {}
    ym = YEAR_PATTERN.search(stem)
    if ym:
        out["year"] = ym.group(1)
    # Match leading surname before year: e.g., chen_2025_llzo_garnet_formal
    am = re.match(r"^([A-Za-z]{2,20})[_\-\s]+(?:19|20)\d{2}", stem)
    if am:
        cand = am.group(1)
        if cand.lower() not in {"scan", "copy", "draft", "report", "paper", "final", "admin", "empty", "corrupt"}:
            out["first_author"] = cand.capitalize()
    low = rel_path.lower()
    if any(tok in low for tok in ("preprint", "v1", "draft", "superseded", "working")):
        out["stage_cue"] = "preprint_or_v1"
    elif any(tok in low for tok in ("formal", "published", "v2", "v3", "final", "authoritative")):
        out["stage_cue"] = "formal_published"
    return out


def _build_excerpts(rel_path: str, sha12: str, segments: list[tuple[str, str]], health: HealthState, detail: str) -> tuple[ExcerptBlock, ...]:
    blocks: list[ExcerptBlock] = []
    if health.requires_quarantine or health == HealthState.SCAN_NO_TEXT:
        blocks.append(ExcerptBlock(rel_path=rel_path, sha12=sha12, locator="diagnostic:health", text=detail))
    for loc, txt in segments[:8]:
        cleaned = txt.strip()
        if not cleaned:
            continue
        blocks.append(ExcerptBlock(rel_path=rel_path, sha12=sha12, locator=loc, text=cleaned[:4000]))
    return tuple(blocks)


class SipScanner:
    """Scans an OAIS input directory into immutable SipAsset records."""

    def __init__(self, input_dir: Path, case_obj: dict[str, Any] | None = None) -> None:
        self.input_dir = input_dir.resolve()
        self.case_obj = case_obj or {}

    def _case_manifest_meta(self) -> dict[str, dict[str, Any]]:
        index: dict[str, dict[str, Any]] = {}
        for field_name in ("metadata", "documents", "files_metadata", "file_manifest"):
            raw = self.case_obj.get(field_name)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict):
                        index[str(k).replace("\\", "/")] = v
                        index[Path(str(k)).name] = v
            elif isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    fname = item.get("file") or item.get("path") or item.get("filename") or item.get("rel_path")
                    if isinstance(fname, str) and fname:
                        index[fname.replace("\\", "/")] = item
                        index[Path(fname).name] = item
        return index

    def _discover_paths(self) -> list[Path]:
        if not self.input_dir.is_dir():
            return []
        found: list[Path] = []
        for p in sorted(self.input_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(self.input_dir).as_posix()
            if rel in CONTROL_FILES or p.name.lower() in {".ds_store", "thumbs.db", "desktop.ini"}:
                continue
            if "__pycache__" in p.parts:
                continue
            found.append(p)
        return found

    def _preload_sidecars(self, paths: list[Path]) -> tuple[dict[str, tuple[str, dict[str, Any]]], set[str]]:
        sidecar_by_target: dict[str, tuple[str, dict[str, Any]]] = {}
        sidecar_rels: set[str] = set()
        for p in paths:
            rel = p.relative_to(self.input_dir).as_posix()
            low = p.name.lower()
            if not any(low.endswith(suf) for suf in SIDECAR_SUFFIXES):
                continue
            try:
                parsed = json.loads(p.read_text(encoding="utf-8-sig"))
                if not isinstance(parsed, dict):
                    continue
            except Exception:
                continue
            sidecar_rels.add(rel)
            explicit_target = parsed.get("target_file") or parsed.get("source_file") or parsed.get("file") or parsed.get("filename")
            if isinstance(explicit_target, str) and explicit_target.strip():
                t = explicit_target.strip().replace("\\", "/")
                sidecar_by_target[t] = (rel, parsed)
                sidecar_by_target[Path(t).name] = (rel, parsed)
            # Also infer stem-based mapping (e.g. foo.md.meta.json -> foo.md, foo.meta.json -> foo.*)
            for suf in SIDECAR_SUFFIXES:
                if low.endswith(suf):
                    base_name = p.name[: -len(suf)]
                    sidecar_by_target[base_name] = (rel, parsed)
                    sidecar_by_target[Path(base_name).stem] = (rel, parsed)
                    break
        return sidecar_by_target, sidecar_rels

    def scan_all(self) -> list[SipAsset]:
        paths = self._discover_paths()
        manifest_idx = self._case_manifest_meta()
        sidecar_map, sidecar_rels = self._preload_sidecars(paths)
        assets: list[SipAsset] = []

        for idx, abs_path in enumerate(paths, start=1):
            rel = abs_path.relative_to(self.input_dir).as_posix()
            ext = abs_path.suffix.lower()
            asset_id = f"SIP-{idx:03d}"

            try:
                st = abs_path.stat()
                perm_oct = oct(stat.S_IMODE(st.st_mode))
                byte_size = int(st.st_size)
            except OSError as exc:
                perm_oct = "0o000"
                byte_size = 0
                assets.append(
                    self._make_unreadable_asset(
                        asset_id, rel, ext, perm_oct, HealthState.PERMISSION_DENIED,
                        f"stat_failed: {_scrub_host_paths(str(exc), self.input_dir, rel)}",
                    )
                )
                continue

            try:
                raw = abs_path.read_bytes()
            except PermissionError as exc:
                assets.append(
                    self._make_unreadable_asset(
                        asset_id, rel, ext, perm_oct, HealthState.PERMISSION_DENIED,
                        f"permission_denied: {_scrub_host_paths(str(exc), self.input_dir, rel)}",
                    )
                )
                continue
            except OSError as exc:
                assets.append(
                    self._make_unreadable_asset(
                        asset_id, rel, ext, perm_oct, HealthState.UNREADABLE,
                        f"read_error: {_scrub_host_paths(str(exc), self.input_dir, rel)}",
                    )
                )
                continue

            digest = _sha256_bytes(raw)
            sha12 = digest[:12]
            health, detail, text, segments, parsed_json = self._inspect_payload(abs_path, raw, ext, rel)

            # Match sidecar & case manifest
            sc_hit = sidecar_map.get(rel) or sidecar_map.get(abs_path.name) or sidecar_map.get(abs_path.stem)
            sc_rel, sc_obj = sc_hit if (sc_hit and rel not in sidecar_rels) else (None, None)
            cm_obj = manifest_idx.get(rel) or manifest_idx.get(abs_path.name)

            dc_meta = self._assemble_dublin_core(
                rel=rel,
                ext=ext,
                text=text,
                parsed_json=parsed_json,
                sidecar_obj=sc_obj,
                case_meta_obj=cm_obj,
                is_sidecar=(rel in sidecar_rels),
            )
            role, evidence = self._classify_provisional_role(
                rel=rel,
                ext=ext,
                health=health,
                dc=dc_meta,
                text=text,
                is_sidecar=(rel in sidecar_rels),
                parsed_json=parsed_json,
            )

            refs = tuple(sorted({m.group(1) for m in FILENAME_REF_PATTERN.finditer(text) if m.group(1) != abs_path.name}))
            sidecar_hint = None
            if rel in sidecar_rels and isinstance(parsed_json, dict):
                t = parsed_json.get("target_file") or parsed_json.get("source_file") or parsed_json.get("file")
                if isinstance(t, str) and t.strip():
                    sidecar_hint = t.strip().replace("\\", "/")

            excerpts = _build_excerpts(rel, sha12, segments, health, detail)
            word_count = len(re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", text))

            assets.append(
                SipAsset(
                    asset_id=asset_id,
                    rel_path=rel,
                    extension=ext,
                    byte_size=byte_size,
                    sha256=digest,
                    readable=True,
                    permission_octal=perm_oct,
                    health=health,
                    health_detail=detail,
                    provisional_role=role,
                    role_evidence=evidence,
                    dublin_core=dc_meta,
                    raw_text=text,
                    word_count=word_count,
                    excerpts=excerpts,
                    sidecar_rel_path=sc_rel,
                    referenced_targets=refs,
                    sidecar_target_hint=sidecar_hint,
                )
            )
        return assets

    def _make_unreadable_asset(
        self, asset_id: str, rel: str, ext: str, perm_oct: str, health: HealthState, detail: str
    ) -> SipAsset:
        empty_dc = DublinCoreMeta(
            title=None, creators=(), date_year=None, identifier_doi=None, identifier_arxiv=None,
            journal_or_venue=None, doc_type=None, subjects=(), version_stage=None,
            provenance={}, missing_fields=("dc_title", "dc_creators", "dc_date", "dc_identifier_doi"),
        )
        return SipAsset(
            asset_id=asset_id,
            rel_path=rel,
            extension=ext,
            byte_size=0,
            sha256="",
            readable=False,
            permission_octal=perm_oct,
            health=health,
            health_detail=detail,
            provisional_role=ArtifactRole.QUARANTINE,
            role_evidence=(f"health:{health.value}", detail),
            dublin_core=empty_dc,
            raw_text="",
            word_count=0,
            excerpts=(ExcerptBlock(rel_path=rel, sha12="unreadable00", locator="diagnostic:health", text=detail),),
            sidecar_rel_path=None,
            referenced_targets=(),
        )

    def _inspect_payload(
        self, abs_path: Path, raw: bytes, ext: str, rel: str
    ) -> tuple[HealthState, str, str, list[tuple[str, str]], dict[str, Any] | None]:
        if len(raw) == 0:
            return HealthState.EMPTY_ZERO_BYTE, f"empty_zero_byte_file ({rel})", "", [], None

        match ext:
            case ".pdf":
                h, d, txt, segs = _read_pdf_asset(abs_path, raw, self.input_dir, rel)
                return h, d, txt, segs, None
            case e if e in OFFICE_EXTS:
                h, d, txt, segs = _read_office_asset(raw, e, self.input_dir, rel)
                return h, d, txt, segs, None
            case e if e in IMAGE_EXTS or e in ARCHIVE_EXTS:
                h, d, txt, segs = _read_image_or_archive(raw, e, self.input_dir, rel)
                return h, d, txt, segs, None
            case ".json":
                txt, enc, garbled = _decode_text_bytes(raw)
                if garbled:
                    return HealthState.ENCODING_GARBLED, f"garbled_json ({enc})", txt, [("raw:head", txt[:400])], None
                try:
                    parsed = json.loads(txt)
                except Exception as exc:
                    return (
                        HealthState.CORRUPT_STRUCTURED,
                        f"corrupt_json: {_scrub_host_paths(str(exc), self.input_dir, rel)}",
                        txt[:400],
                        [("raw:corrupt_head", txt[:400])],
                        None,
                    )
                pretty = json.dumps(parsed, ensure_ascii=False, indent=2)
                return HealthState.HEALTHY, f"json_ok ({enc})", pretty, [("json:full", pretty)], parsed if isinstance(parsed, dict) else None
            case ".csv" | ".tsv":
                txt, enc, garbled = _decode_text_bytes(raw)
                if garbled:
                    return HealthState.ENCODING_GARBLED, f"garbled_table ({enc})", txt, [("raw:head", txt[:400])], None
                delim = "\t" if ext == ".tsv" else ","
                rows = list(csv.reader(io.StringIO(txt), delimiter=delim))
                if not rows or not any(any(c.strip() for c in r) for r in rows):
                    return HealthState.EMPTY_ZERO_BYTE, "empty_tabular_content", "", [], None
                preview_lines = [delim.join(r) for r in rows[:40]]
                return (
                    HealthState.HEALTHY,
                    f"table_ok ({len(rows)} rows, {enc})",
                    txt,
                    [(f"rows:1-{min(len(rows), 40)}", "\n".join(preview_lines))],
                    None,
                )
            case ".yaml" | ".yml":
                txt, enc, garbled = _decode_text_bytes(raw)
                if garbled:
                    return HealthState.ENCODING_GARBLED, f"garbled_yaml ({enc})", txt, [("raw:head", txt[:400])], None
                if _pyyaml is not None:
                    try:
                        parsed_y = _pyyaml.safe_load(txt)
                    except Exception as exc:
                        return HealthState.CORRUPT_STRUCTURED, f"corrupt_yaml: {_scrub_host_paths(str(exc), self.input_dir, rel)}", txt[:400], [("raw:corrupt_head", txt[:400])], None
                    return HealthState.HEALTHY, f"yaml_ok ({enc})", txt, [("yaml:full", txt)], parsed_y if isinstance(parsed_y, dict) else None
                return HealthState.HEALTHY, f"yaml_text_ok ({enc})", txt, [("yaml:full", txt)], None
            case ".bib" | ".ris":
                txt, enc, garbled = _decode_text_bytes(raw)
                if garbled:
                    return HealthState.ENCODING_GARBLED, f"garbled_bib ({enc})", txt, [("raw:head", txt[:400])], None
                return HealthState.HEALTHY, f"bib_ok ({enc})", txt, [("bib:entries", txt)], None
            case _:
                if b"\x00" in raw[:4096]:
                    return HealthState.UNREADABLE, f"unrecognized_binary_payload ({ext or 'no_ext'})", "", [], None
                txt, enc, garbled = _decode_text_bytes(raw)
                if garbled:
                    return HealthState.ENCODING_GARBLED, f"encoding_garbled ({enc})", txt, [("raw:head", txt[:400])], None
                segs = self._chunk_text_segments(txt)
                return HealthState.HEALTHY, f"text_ok ({enc}, {len(txt.splitlines())} lines)", txt, segs, None

    def _chunk_text_segments(self, text: str) -> list[tuple[str, str]]:
        lines = text.splitlines()
        if not lines:
            return []
        segs: list[tuple[str, str]] = []
        step = 45
        for start in range(0, min(len(lines), 180), step):
            chunk = "\n".join(lines[start : start + step]).strip()
            if chunk:
                segs.append((f"lines:{start + 1}-{min(start + step, len(lines))}", chunk))
        return segs

    def _assemble_dublin_core(
        self,
        rel: str,
        ext: str,
        text: str,
        parsed_json: dict[str, Any] | None,
        sidecar_obj: dict[str, Any] | None,
        case_meta_obj: dict[str, Any] | None,
        is_sidecar: bool,
    ) -> DublinCoreMeta:
        hdr = _extract_header_metadata(text) if text else {}
        bib = _parse_bibtex_fields(text) if ext == ".bib" else {}
        cue = _filename_cues(rel)
        prov: dict[str, str] = {}

        def _pick(field_key: str, candidates: list[tuple[str, Any]]) -> Any:
            for src_tag, val in candidates:
                if val is not None and val != "" and val != () and val != []:
                    prov[field_key] = src_tag
                    return val
            return None

        sc = sidecar_obj or (parsed_json if is_sidecar and isinstance(parsed_json, dict) else {})
        cm = case_meta_obj or {}

        title = _pick(
            "dc_title",
            [
                ("sidecar", sc.get("title") or sc.get("dc_title")),
                ("case_manifest", cm.get("title") or cm.get("dc_title")),
                ("content_header", hdr.get("title")),
                ("bibtex", bib.get("title")),
            ],
        )
        creators_raw = _pick(
            "dc_creators",
            [
                ("sidecar", _split_creators(sc.get("authors") or sc.get("creators") or sc.get("dc_creators"))),
                ("case_manifest", _split_creators(cm.get("authors") or cm.get("creators"))),
                ("content_header", _split_creators(hdr.get("authors"))),
                ("bibtex", _split_creators(bib.get("author"))),
                ("filename_cue", (cue["first_author"],) if "first_author" in cue else ()),
            ],
        )
        creators = tuple(creators_raw) if creators_raw else ()

        date_year = _pick(
            "dc_date",
            [
                ("sidecar", str(sc["year"]) if sc.get("year") else (str(sc["date"])[:4] if sc.get("date") else None)),
                ("case_manifest", str(cm["year"]) if cm.get("year") else None),
                ("content_header", hdr.get("year")),
                ("bibtex", bib.get("year")),
                ("filename_cue", cue.get("year")),
            ],
        )
        doi = _pick(
            "dc_identifier_doi",
            [
                ("sidecar", sc.get("doi") or sc.get("dc_identifier")),
                ("case_manifest", cm.get("doi")),
                ("content_header", hdr.get("doi")),
                ("bibtex", bib.get("doi")),
            ],
        )
        arxiv = _pick(
            "dc_identifier_arxiv",
            [
                ("sidecar", sc.get("arxiv") or sc.get("preprint_id")),
                ("content_header", hdr.get("arxiv")),
            ],
        )
        venue = _pick(
            "dc_source_venue",
            [
                ("sidecar", sc.get("journal") or sc.get("venue") or sc.get("publisher")),
                ("case_manifest", cm.get("journal") or cm.get("venue")),
                ("content_header", hdr.get("journal")),
                ("bibtex", bib.get("journal") or bib.get("booktitle")),
            ],
        )
        doc_type = _pick(
            "dc_type",
            [
                ("sidecar", sc.get("document_type") or sc.get("doc_type") or sc.get("type")),
                ("case_manifest", cm.get("document_type") or cm.get("type")),
                ("content_header", hdr.get("doc_type")),
                ("bibtex", "bibliography_record" if ext == ".bib" else None),
            ],
        )
        version_stage = _pick(
            "version_stage",
            [
                ("sidecar", sc.get("version_stage") or sc.get("version") or sc.get("status")),
                ("case_manifest", cm.get("version_stage") or cm.get("version")),
                ("content_header", hdr.get("version_stage")),
                ("filename_cue", cue.get("stage_cue")),
            ],
        )
        kw_src = sc.get("keywords") or sc.get("tags") or cm.get("keywords") or hdr.get("keywords") or bib.get("keywords")
        subjects = _harvest_controlled_tags(text, kw_src, doc_type)
        if subjects:
            prov["dc_subjects"] = "controlled_vocab_and_keywords"

        missing: list[str] = []
        if not title:
            missing.append("dc_title")
        if not creators:
            missing.append("dc_creators")
        if not date_year:
            missing.append("dc_date")
        if not doi and not arxiv:
            missing.append("dc_identifier")

        return DublinCoreMeta(
            title=str(title) if title else None,
            creators=creators,
            date_year=str(date_year) if date_year else None,
            identifier_doi=str(doi) if doi else None,
            identifier_arxiv=str(arxiv) if arxiv else None,
            journal_or_venue=str(venue) if venue else None,
            doc_type=str(doc_type) if doc_type else None,
            subjects=subjects,
            version_stage=str(version_stage) if version_stage else None,
            provenance=prov,
            missing_fields=tuple(missing),
        )

    def _classify_provisional_role(
        self,
        rel: str,
        ext: str,
        health: HealthState,
        dc: DublinCoreMeta,
        text: str,
        is_sidecar: bool,
        parsed_json: dict[str, Any] | None,
    ) -> tuple[ArtifactRole, tuple[str, ...]]:
        if health.requires_quarantine:
            return ArtifactRole.QUARANTINE, (f"health_quarantine:{health.value}",)
        if health == HealthState.SCAN_NO_TEXT:
            return ArtifactRole.SCAN_NEEDS_OCR, ("no_embedded_text_layer",)

        low_rel = rel.lower()
        low_txt = text[:4000].lower()
        dt = (dc.doc_type or "").lower()
        vs = (dc.version_stage or "").lower()

        if is_sidecar or ext in {".bib", ".ris"}:
            return ArtifactRole.METADATA_BIB, (f"metadata_artifact:{ext}",)
        if ext == ".json" and isinstance(parsed_json, dict) and ({"title", "doi"} & set(parsed_json.keys()) or "target_file" in parsed_json):
            return ArtifactRole.METADATA_BIB, ("json_metadata_schema",)

        if any(k in low_rel for k in ("admin", "version_note", "curation_note", "errata", "changelog")) or "administrative" in dt:
            return ArtifactRole.ADMIN_NOTE, ("admin_version_note_cue",)

        if ext in {".csv", ".tsv", ".xlsx"} or any(k in dt for k in ("dataset", "supplement", "benchmark")) or any(k in low_rel for k in ("supplement", "dataset", "benchmark", "metrics")):
            return ArtifactRole.SUPPLEMENT_DATA, (f"data_or_supplement:{ext}",)

        if (
            any(k in dt for k in ("preprint", "draft", "working"))
            or any(k in vs for k in ("preprint", "superseded", "v1", "draft"))
            or any(k in low_rel for k in ("preprint", "superseded", "drafts/", "_v1"))
            or (dc.identifier_doi and any(p in dc.identifier_doi.lower() for p in ("10.1101/", "10.26434/", "10.21203/")))
        ):
            return ArtifactRole.SUPERSEDED, ("preprint_or_v1_evidence",)

        if any(k in dt for k in ("journal", "article", "formal", "published", "thesis", "conference", "review", "protocol")) or "formal" in vs or "published" in vs or "abstract" in low_txt:
            return ArtifactRole.AUTHORITATIVE, ("primary_scholarly_evidence",)

        if ext in {".md", ".txt", ".pdf", ".docx"}:
            return ArtifactRole.AUTHORITATIVE, (f"readable_document_default:{ext}",)

        return ArtifactRole.UNCLASSIFIED, ("insufficient_classification_cues",)
