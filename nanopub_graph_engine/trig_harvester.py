"""Deterministic OAIS SIP harvester, media health diagnostics, and Dublin Core ISO 15836 extractor."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import stat
import subprocess
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# Gate-C guarded optional dependencies (pure-stdlib fallback always available)
try:
    import fitz as _mod_fitz  # type: ignore
except ImportError:
    _mod_fitz = None

try:
    import pypdf as _mod_pypdf  # type: ignore
except ImportError:
    _mod_pypdf = None

try:
    import docx as _mod_docx  # type: ignore
except ImportError:
    _mod_docx = None

try:
    import openpyxl as _mod_openpyxl  # type: ignore
except ImportError:
    _mod_openpyxl = None

try:
    import pptx as _mod_pptx  # type: ignore
except ImportError:
    _mod_pptx = None

try:
    import lxml.etree as _mod_lxml  # type: ignore
except ImportError:
    _mod_lxml = None

try:
    import yaml as _mod_yaml  # type: ignore
except ImportError:
    _mod_yaml = None


class ArchiveHealth(str, Enum):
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
    def needs_quarantine(self) -> bool:
        return self in {
            ArchiveHealth.EMPTY_ZERO_BYTE,
            ArchiveHealth.CORRUPT_PDF,
            ArchiveHealth.ENCRYPTED_PDF,
            ArchiveHealth.CORRUPT_ARCHIVE,
            ArchiveHealth.CORRUPT_STRUCTURED,
            ArchiveHealth.PERMISSION_DENIED,
            ArchiveHealth.UNREADABLE,
        }


class CatalogRole(str, Enum):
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
class DublinCoreRecord:
    title: str | None
    creators: tuple[str, ...]
    date_year: str | None
    identifier_doi: str | None
    identifier_arxiv: str | None
    venue: str | None
    doc_type: str | None
    subjects: tuple[str, ...]
    version_stage: str | None
    provenance: dict[str, str] = field(default_factory=dict)
    missing_fields: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "dc_title": self.title,
            "dc_creators": list(self.creators),
            "dc_date": self.date_year,
            "dc_identifier_doi": self.identifier_doi,
            "dc_identifier_arxiv": self.identifier_arxiv,
            "dc_source_venue": self.venue,
            "dc_type": self.doc_type,
            "dc_subjects": list(self.subjects),
            "version_stage": self.version_stage,
            "provenance": dict(self.provenance),
            "missing_fields": list(self.missing_fields),
        }


@dataclass(frozen=True, slots=True)
class SnippetAnchor:
    rel_path: str
    sha12: str
    locator: str
    text: str


@dataclass(frozen=True, slots=True)
class ArchiveAsset:
    asset_id: str
    rel_path: str
    extension: str
    byte_size: int
    sha256: str
    readable: bool
    permission_octal: str
    health: ArchiveHealth
    health_detail: str
    provisional_role: CatalogRole
    role_evidence: tuple[str, ...]
    dublin_core: DublinCoreRecord
    raw_text: str
    word_count: int
    excerpts: tuple[SnippetAnchor, ...]
    sidecar_rel_path: str | None
    referenced_files: tuple[str, ...]
    sidecar_target_hint: str | None = None


HARNESS_CONTROL_FILES = {"case.json", "task.md"}
SIDECAR_EXTS = (".meta.json", ".metadata.json", ".sidecar.json")
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
PACKAGE_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz"}
OOXML_EXTS = {".docx", ".xlsx", ".pptx"}

RX_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"'<>\]\)},;]+)", re.I)
RX_PREPRINT_ID = re.compile(r"\b(?:arXiv:\s*|chemrxiv[-:]\s*|biorxiv[-:]\s*)([A-Za-z0-9.\-/]+)", re.I)
RX_YEAR = re.compile(r"(?<!\d)(19[5-9]\d|20[0-3]\d)(?!\d)")
RX_FILE_MENTION = re.compile(
    r"([A-Za-z0-9_\-./]+\.(?:pdf|md|txt|csv|tsv|json|bib|ris|docx|xlsx|pptx|yaml|yml|tex|html|trig))",
    re.I,
)

TAXONOMY_SYNONYMS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("solid-state-electrolyte", ("solid-state electrolyte", "garnet", "llzo", "li7la3zr2o12", "solid electrolyte")),
    ("electrochemical-impedance", ("electrochemical impedance", "eis", "ionic conductivity", "activation energy", "interfacial resistance")),
    ("battery-materials", ("lithium battery", "li-metal", "cathode", "anode", "cycling", "coulombic efficiency")),
    ("remote-sensing-lidar", ("lidar", "airborne laser", "sentinel-2", "above-ground biomass", "canopy")),
    ("x-ray-diffraction", ("xrd", "x-ray diffraction", "2theta", "bragg", "rietveld")),
    ("spectroscopy-characterization", ("raman", "xps", "ftir", "nmr", "spectroscopy")),
    ("microscopy-imaging", ("sem", "tem", "afm", "confocal", "micrograph")),
    ("biomedical-clinical", ("clinical trial", "cohort", "patient", "biomarker", "genomic", "proteomic")),
    ("computational-modeling", ("molecular dynamics", "dft", "finite element", "monte carlo", "neural network")),
    ("nanopublication-provenance", ("nanopublication", "np:hasassertion", "prov:wasderivedfrom", "trusty uri", "orcid")),
    ("experimental-dataset", ("dataset", "benchmark", "raw measurements", "tabular data")),
    ("administrative-version-control", ("supersedes", "version note", "erratum", "corrigendum", "revision log")),
    ("bibliography-metadata", ("bibtex", "dublin core", "sidecar metadata", "citation record")),
)


def probe_reader_backends() -> dict[str, bool]:
    """Return runtime availability map of guarded optional readers."""
    return {
        "fitz": _mod_fitz is not None,
        "pypdf": _mod_pypdf is not None,
        "docx": _mod_docx is not None,
        "openpyxl": _mod_openpyxl is not None,
        "pptx": _mod_pptx is not None,
        "lxml": _mod_lxml is not None,
        "yaml": _mod_yaml is not None,
    }


def compute_input_immutability_map(input_dir: Path) -> tuple[str, dict[str, str]]:
    """Compute per-file and whole-tree SHA-256 over /input for read-only immutability verification."""
    file_hashes: dict[str, str] = {}
    if not input_dir.is_dir():
        return hashlib.sha256(b"").hexdigest(), file_hashes
    tree_hasher = hashlib.sha256()
    for fp in sorted(input_dir.rglob("*")):
        if not fp.is_file() or "__pycache__" in fp.parts:
            continue
        rel = fp.relative_to(input_dir).as_posix()
        try:
            h = hashlib.sha256()
            with fp.open("rb") as stream:
                for blk in iter(lambda: stream.read(65536), b""):
                    h.update(blk)
            digest = h.hexdigest()
        except OSError:
            digest = "unreadable"
        file_hashes[rel] = digest
        tree_hasher.update(f"{rel}\t{digest}\n".encode("utf-8"))
    return tree_hasher.hexdigest(), file_hashes


class HarvesterService:
    """Scans /input read-only into typed ArchiveAsset objects with provenance & health diagnostics."""

    def __init__(self, input_dir: Path, case_obj: dict[str, Any] | None = None) -> None:
        self.input_dir = input_dir.resolve()
        self.case_obj = case_obj or {}

    @staticmethod
    def _scrub_error(msg: str, root: Path, rel: str) -> str:
        text = str(msg or "")
        for cand in (str(root), root.as_posix(), str(root.resolve()), root.resolve().as_posix()):
            if cand:
                text = text.replace(cand, "/input")
        text = re.sub(r"[A-Za-z]:\\[^\s'\"]+", rel, text)
        text = re.sub(r"/tmp/[^\s'\"]+", rel, text)
        return text[:220]

    @staticmethod
    def _decode_bytes(raw: bytes) -> tuple[str, str, bool]:
        for codec in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
            try:
                text = raw.decode(codec)
                repl = text.count("\ufffd")
                ctrl = sum(1 for c in text[:2000] if ord(c) < 32 and c not in "\r\n\t\f")
                garbled = (repl >= 6 and (repl / max(len(text), 1)) > 0.03) or ctrl > 12
                return text, codec, garbled
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "utf-8-replace", True

    def _read_pdf(self, abs_path: Path, raw: bytes, rel: str) -> tuple[ArchiveHealth, str, str, list[tuple[str, str]]]:
        if not raw:
            return ArchiveHealth.EMPTY_ZERO_BYTE, "0-byte PDF file", "", []
        if not raw.lstrip()[:5].startswith(b"%PDF-"):
            return ArchiveHealth.CORRUPT_PDF, "invalid_pdf_signature: missing %PDF- header", "", []

        if _mod_fitz is not None:
            try:
                doc = _mod_fitz.open(stream=raw, filetype="pdf")
                try:
                    if getattr(doc, "is_encrypted", False) and not doc.authenticate(""):
                        return ArchiveHealth.ENCRYPTED_PDF, "encrypted_pdf: password required", "", []
                    pages = [
                        (f"page:{i + 1}", (doc[i].get_text("text") or "").strip())
                        for i in range(len(doc))
                        if (doc[i].get_text("text") or "").strip()
                    ]
                    joined = "\n\n".join(txt for _, txt in pages)
                    if not joined.strip():
                        if b"/Encrypt" in raw:
                            return ArchiveHealth.ENCRYPTED_PDF, "encrypted_pdf: /Encrypt dictionary detected", "", []
                        return ArchiveHealth.SCAN_NO_TEXT, f"valid_pdf_no_text_layer ({len(doc)} pages)", "", []
                    return ArchiveHealth.HEALTHY, f"pdf_ok_fitz ({len(doc)} pages)", joined, pages
                finally:
                    doc.close()
            except Exception as exc:
                err = self._scrub_error(str(exc), self.input_dir, rel)
                if b"/Encrypt" in raw or "encrypt" in err.lower() or "password" in err.lower():
                    return ArchiveHealth.ENCRYPTED_PDF, f"encrypted_pdf: {err}", "", []
                return ArchiveHealth.CORRUPT_PDF, f"corrupt_pdf_fitz: {err}", "", []

        if _mod_pypdf is not None:
            try:
                rdr = _mod_pypdf.PdfReader(io.BytesIO(raw))
                if getattr(rdr, "is_encrypted", False):
                    return ArchiveHealth.ENCRYPTED_PDF, "encrypted_pdf: password required", "", []
                pages = [
                    (f"page:{i + 1}", (pg.extract_text() or "").strip())
                    for i, pg in enumerate(rdr.pages)
                    if (pg.extract_text() or "").strip()
                ]
                joined = "\n\n".join(txt for _, txt in pages)
                if not joined.strip():
                    if b"/Encrypt" in raw:
                        return ArchiveHealth.ENCRYPTED_PDF, "encrypted_pdf: /Encrypt dictionary detected", "", []
                    return ArchiveHealth.SCAN_NO_TEXT, f"valid_pdf_no_text_layer ({len(rdr.pages)} pages)", "", []
                return ArchiveHealth.HEALTHY, f"pdf_ok_pypdf ({len(rdr.pages)} pages)", joined, pages
            except Exception as exc:
                err = self._scrub_error(str(exc), self.input_dir, rel)
                if b"/Encrypt" in raw or "encrypt" in err.lower() or "password" in err.lower():
                    return ArchiveHealth.ENCRYPTED_PDF, f"encrypted_pdf: {err}", "", []
                return ArchiveHealth.CORRUPT_PDF, f"corrupt_pdf_pypdf: {err}", "", []

        if b"/Encrypt" in raw:
            return ArchiveHealth.ENCRYPTED_PDF, "encrypted_pdf: /Encrypt dictionary detected", "", []
        if b"%%EOF" not in raw[-2048:] and len(raw) < 256:
            return ArchiveHealth.CORRUPT_PDF, "corrupt_pdf_stdlib: truncated without %%EOF", "", []

        text = ""
        method = "stdlib_pdf_tokens"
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
                text, method = proc.stdout, "pdftotext_cli"
        except Exception:
            pass
        if not text:
            latin = raw.decode("latin-1", errors="ignore")
            bits: list[str] = []
            for blk in re.findall(r"BT(.*?)ET", latin, flags=re.S):
                for lit in re.findall(r"\(([^()\\]{3,200})\)", blk):
                    clean = "".join(ch for ch in lit if 32 <= ord(ch) <= 126).strip()
                    if len(clean) >= 3:
                        bits.append(clean)
            text = "\n".join(bits)
        if not text.strip():
            return ArchiveHealth.SCAN_NO_TEXT, f"pdf_no_extractable_text ({method})", "", []
        return ArchiveHealth.HEALTHY, f"pdf_ok_{method}", text, [("page:1", text)]

    def _read_ooxml(self, raw: bytes, ext: str, rel: str) -> tuple[ArchiveHealth, str, str, list[tuple[str, str]]]:
        if not raw:
            return ArchiveHealth.EMPTY_ZERO_BYTE, f"0-byte {ext} file", "", []
        bio = io.BytesIO(raw)
        if not zipfile.is_zipfile(bio):
            return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_office_container: invalid zip header ({ext})", "", []
        bio.seek(0)
        try:
            match ext:
                case ".docx":
                    if _mod_docx is not None:
                        doc = _mod_docx.Document(bio)
                        txt = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
                        return ArchiveHealth.HEALTHY, "docx_ok", txt, [("section:body", txt)]
                    with zipfile.ZipFile(bio) as zf:
                        root = ET.fromstring(zf.read("word/document.xml"))
                    txt = "\n".join(el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip())
                    return ArchiveHealth.HEALTHY, "docx_ok_stdlib", txt, [("section:body", txt)]
                case ".xlsx":
                    if _mod_openpyxl is not None:
                        wb = _mod_openpyxl.load_workbook(bio, read_only=True, data_only=True)
                        segs: list[tuple[str, str]] = []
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
                                segs.append((f"sheet:{sname}", "\n".join(rows)))
                        wb.close()
                        return ArchiveHealth.HEALTHY, "xlsx_ok", "\n\n".join(t for _, t in segs), segs
                    with zipfile.ZipFile(bio) as zf:
                        sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
                    return ArchiveHealth.HEALTHY, f"xlsx_ok_stdlib ({len(sheets)} sheets)", f"Workbook sheets: {len(sheets)}", [("workbook:meta", f"sheets={len(sheets)}")]
                case ".pptx":
                    if _mod_pptx is not None:
                        prs = _mod_pptx.Presentation(bio)
                        slides = []
                        for i, sl in enumerate(prs.slides, start=1):
                            bits = [sh.text.strip() for sh in sl.shapes if getattr(sh, "has_text_frame", False) and sh.text.strip()]
                            if bits:
                                slides.append((f"slide:{i}", "\n".join(bits)))
                        return ArchiveHealth.HEALTHY, "pptx_ok", "\n\n".join(t for _, t in slides), slides
                    with zipfile.ZipFile(bio) as zf:
                        snames = sorted(n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml"))
                        slides = []
                        for i, sn in enumerate(snames, start=1):
                            root = ET.fromstring(zf.read(sn))
                            bits = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text and el.text.strip()]
                            if bits:
                                slides.append((f"slide:{i}", "\n".join(bits)))
                        return ArchiveHealth.HEALTHY, "pptx_ok_stdlib", "\n\n".join(t for _, t in slides), slides
                case _:
                    return ArchiveHealth.UNREADABLE, f"unsupported_ooxml:{ext}", "", []
        except Exception as exc:
            return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_office: {self._scrub_error(str(exc), self.input_dir, rel)}", "", []

    def _read_media_or_pkg(self, raw: bytes, ext: str, rel: str) -> tuple[ArchiveHealth, str, str, list[tuple[str, str]]]:
        if not raw:
            return ArchiveHealth.EMPTY_ZERO_BYTE, f"0-byte {ext} file", "", []
        if ext in RASTER_EXTS:
            magic = (b"\x89PNG", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*", b"BM", b"RIFF")
            if not any(raw.startswith(m) for m in magic):
                return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_image_header ({ext})", "", []
            return ArchiveHealth.SCAN_NO_TEXT, f"image_scan_no_text_layer ({ext}, {len(raw)} B)", "", []
        if ext == ".zip":
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    bad = zf.testzip()
                    if bad is not None:
                        return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_zip_member: {bad}", "", []
                    listing = "ZIP members: " + ", ".join(zf.namelist()[:30])
                    return ArchiveHealth.HEALTHY, f"zip_ok ({len(zf.namelist())} entries)", listing, [("archive:index", listing)]
            except Exception as exc:
                return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_zip: {self._scrub_error(str(exc), self.input_dir, rel)}", "", []
        if ext in {".tar", ".gz", ".tgz"}:
            try:
                with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tf:
                    names = tf.getnames()[:30]
                    listing = "TAR members: " + ", ".join(names)
                    return ArchiveHealth.HEALTHY, f"tar_ok ({len(names)} listed)", listing, [("archive:index", listing)]
            except Exception as exc:
                return ArchiveHealth.CORRUPT_ARCHIVE, f"corrupt_tar: {self._scrub_error(str(exc), self.input_dir, rel)}", "", []
        return ArchiveHealth.UNREADABLE, f"unrecognized_binary:{ext}", "", []

    def _inspect_bytes(
        self, abs_path: Path, raw: bytes, ext: str, rel: str
    ) -> tuple[ArchiveHealth, str, str, list[tuple[str, str]], dict[str, Any] | None]:
        if len(raw) == 0:
            return ArchiveHealth.EMPTY_ZERO_BYTE, f"empty_zero_byte_file ({rel})", "", [], None

        match ext:
            case ".pdf":
                h, d, txt, segs = self._read_pdf(abs_path, raw, rel)
                return h, d, txt, segs, None
            case e if e in OOXML_EXTS:
                h, d, txt, segs = self._read_ooxml(raw, e, rel)
                return h, d, txt, segs, None
            case e if e in RASTER_EXTS or e in PACKAGE_ARCHIVE_EXTS:
                h, d, txt, segs = self._read_media_or_pkg(raw, e, rel)
                return h, d, txt, segs, None
            case ".json":
                txt, enc, garbled = self._decode_bytes(raw)
                if garbled:
                    return ArchiveHealth.ENCODING_GARBLED, f"garbled_json ({enc})", txt, [("raw:head", txt[:400])], None
                try:
                    obj = json.loads(txt)
                except Exception as exc:
                    return (
                        ArchiveHealth.CORRUPT_STRUCTURED,
                        f"corrupt_json: {self._scrub_error(str(exc), self.input_dir, rel)}",
                        txt[:400],
                        [("raw:corrupt_head", txt[:400])],
                        None,
                    )
                pretty = json.dumps(obj, ensure_ascii=False, indent=2)
                return ArchiveHealth.HEALTHY, f"json_ok ({enc})", pretty, [("json:full", pretty)], obj if isinstance(obj, dict) else None
            case ".csv" | ".tsv":
                txt, enc, garbled = self._decode_bytes(raw)
                if garbled:
                    return ArchiveHealth.ENCODING_GARBLED, f"garbled_table ({enc})", txt, [("raw:head", txt[:400])], None
                delim = "\t" if ext == ".tsv" else ","
                rows = list(csv.reader(io.StringIO(txt), delimiter=delim))
                if not rows or not any(any(cell.strip() for cell in row) for row in rows):
                    return ArchiveHealth.EMPTY_ZERO_BYTE, "empty_tabular_content", "", [], None
                preview = "\n".join(delim.join(row) for row in rows[:45])
                return ArchiveHealth.HEALTHY, f"table_ok ({len(rows)} rows, {enc})", txt, [(f"rows:1-{min(len(rows), 45)}", preview)], None
            case ".yaml" | ".yml":
                txt, enc, garbled = self._decode_bytes(raw)
                if garbled:
                    return ArchiveHealth.ENCODING_GARBLED, f"garbled_yaml ({enc})", txt, [("raw:head", txt[:400])], None
                if _mod_yaml is not None:
                    try:
                        parsed = _mod_yaml.safe_load(txt)
                    except Exception as exc:
                        return ArchiveHealth.CORRUPT_STRUCTURED, f"corrupt_yaml: {self._scrub_error(str(exc), self.input_dir, rel)}", txt[:400], [("raw:corrupt_head", txt[:400])], None
                    return ArchiveHealth.HEALTHY, f"yaml_ok ({enc})", txt, [("yaml:full", txt)], parsed if isinstance(parsed, dict) else None
                return ArchiveHealth.HEALTHY, f"yaml_text_ok ({enc})", txt, [("yaml:full", txt)], None
            case ".bib" | ".ris" | ".trig":
                txt, enc, garbled = self._decode_bytes(raw)
                if garbled:
                    return ArchiveHealth.ENCODING_GARBLED, f"garbled_{ext[1:]} ({enc})", txt, [("raw:head", txt[:400])], None
                loc = "trig:quads" if ext == ".trig" else "bib:entries"
                return ArchiveHealth.HEALTHY, f"{ext[1:]}_ok ({enc})", txt, [(loc, txt)], None
            case _:
                if b"\x00" in raw[:4096]:
                    return ArchiveHealth.UNREADABLE, f"unrecognized_binary_payload ({ext or 'no_ext'})", "", [], None
                txt, enc, garbled = self._decode_bytes(raw)
                if garbled:
                    return ArchiveHealth.ENCODING_GARBLED, f"encoding_garbled ({enc})", txt, [("raw:head", txt[:400])], None
                lines = txt.splitlines()
                segs: list[tuple[str, str]] = []
                for start in range(0, min(len(lines), 220), 45):
                    chunk = "\n".join(lines[start : start + 45]).strip()
                    if chunk:
                        segs.append((f"lines:{start + 1}-{min(start + 45, len(lines))}", chunk))
                return ArchiveHealth.HEALTHY, f"text_ok ({enc}, {len(lines)} lines)", txt, segs, None

    @staticmethod
    def _parse_header_kv(text: str) -> dict[str, str]:
        meta: dict[str, str] = {}
        for ln in text.splitlines()[:65]:
            s = ln.strip()
            if not s:
                continue
            if "title" not in meta and s.startswith("# ") and len(s) > 4:
                meta["title"] = s[2:].strip()
                continue
            m = re.match(
                r"^(?:\*\*)?(Title|Authors?|Creators?|Year|Date|Journal|Venue|DOI|arXiv|Type|Document Type|Version|Status|Keywords?|Tags?)(?:\*\*)?\s*[:：]\s*(.+)$",
                s,
                flags=re.I,
            )
            if not m:
                continue
            k = m.group(1).lower().strip()
            v = re.sub(r"^\*\*|\*\*$", "", m.group(2).strip()).strip()
            match k:
                case "title":
                    meta.setdefault("title", v)
                case "author" | "authors" | "creator" | "creators":
                    meta.setdefault("authors", v)
                case "year" | "date":
                    ym = RX_YEAR.search(v)
                    if ym:
                        meta.setdefault("year", ym.group(1))
                case "journal" | "venue":
                    meta.setdefault("journal", v)
                case "doi":
                    dm = RX_DOI.search(v)
                    meta.setdefault("doi", dm.group(1).rstrip(".,);") if dm else v)
                case "arxiv":
                    meta.setdefault("arxiv", v)
                case "type" | "document type":
                    meta.setdefault("doc_type", v)
                case "version" | "status":
                    meta.setdefault("version_stage", v)
                case "keyword" | "keywords" | "tag" | "tags":
                    meta.setdefault("keywords", v)
        if "doi" not in meta:
            dm = RX_DOI.search(text[:6000])
            if dm:
                meta["doi"] = dm.group(1).rstrip(".,);")
        if "arxiv" not in meta:
            am = RX_PREPRINT_ID.search(text[:6000])
            if am:
                meta["arxiv"] = am.group(0).strip().rstrip(".,);")
        return meta

    @staticmethod
    def _parse_bib(text: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for k in ("title", "author", "year", "journal", "booktitle", "doi", "keywords"):
            m = re.search(rf"(?mi)^\s*{k}\s*=\s*[\{{\"]([^}}\"]+)[\}}\"]", text)
            if m:
                out[k] = re.sub(r"\s+", " ", m.group(1)).strip()
        return out

    @staticmethod
    def _split_authors(raw_val: Any) -> tuple[str, ...]:
        if isinstance(raw_val, list):
            return tuple(str(x).strip() for x in raw_val if str(x).strip())[:12]
        if not isinstance(raw_val, str) or not raw_val.strip():
            return ()
        parts = re.split(r"\s*;\s*|\s+and\s+|\s*,\s*(?=[A-Z][a-z]+\s+[A-Z])", raw_val.strip())
        return tuple(p.strip() for p in parts if p.strip())[:12]

    @staticmethod
    def _controlled_subjects(text: str, explicit_kw: Any, doc_type: str | None) -> tuple[str, ...]:
        tags: list[str] = []
        seen: set[str] = set()

        def _push(raw_tag: str) -> None:
            norm = re.sub(r"[^a-z0-9\u4e00-\u9fff\-]+", "-", raw_tag.lower().strip()).strip("-")
            if norm and norm not in seen and len(tags) < 8:
                seen.add(norm)
                tags.append(norm)

        if isinstance(explicit_kw, list):
            for kw in explicit_kw:
                _push(str(kw))
        elif isinstance(explicit_kw, str):
            for kw in re.split(r"[,;、|/]+", explicit_kw):
                if 2 <= len(kw.strip()) <= 40:
                    _push(kw)

        low = (text or "")[:12000].lower()
        for canon, aliases in TAXONOMY_SYNONYMS:
            if any(re.search(rf"(?<![a-z0-9]){re.escape(al)}(?![a-z0-9])", low) for al in aliases):
                _push(canon)

        if doc_type and not tags:
            _push(doc_type)
        return tuple(tags)

    @staticmethod
    def _filename_hints(rel: str) -> dict[str, str]:
        stem = Path(rel).stem
        hints: dict[str, str] = {}
        ym = RX_YEAR.search(stem)
        if ym:
            hints["year"] = ym.group(1)
        am = re.match(r"^([A-Za-z]{2,20})[_\-\s]+(?:19|20)\d{2}", stem)
        if am:
            tok = am.group(1)
            if tok.lower() not in {"scan", "copy", "draft", "report", "paper", "final", "admin", "empty", "corrupt"}:
                hints["first_author"] = tok.capitalize()
        low = rel.lower()
        if any(w in low for w in ("preprint", "v1", "draft", "superseded", "working")):
            hints["stage_cue"] = "preprint_or_v1"
        elif any(w in low for w in ("formal", "published", "v2", "v3", "final", "authoritative")):
            hints["stage_cue"] = "formal_published"
        return hints

    def _index_case_manifest(self) -> dict[str, dict[str, Any]]:
        idx: dict[str, dict[str, Any]] = {}
        for key in ("metadata", "documents", "files_metadata", "file_manifest"):
            raw = self.case_obj.get(key)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if isinstance(v, dict):
                        idx[str(k).replace("\\", "/")] = v
                        idx[Path(str(k)).name] = v
            elif isinstance(raw, list):
                for row in raw:
                    if not isinstance(row, dict):
                        continue
                    fn = row.get("file") or row.get("path") or row.get("filename") or row.get("rel_path")
                    if isinstance(fn, str) and fn:
                        idx[fn.replace("\\", "/")] = row
                        idx[Path(fn).name] = row
        return idx

    def _load_sidecars(self, paths: list[Path]) -> tuple[dict[str, tuple[str, dict[str, Any]]], set[str]]:
        mapping: dict[str, tuple[str, dict[str, Any]]] = {}
        sc_rels: set[str] = set()
        for fp in paths:
            rel = fp.relative_to(self.input_dir).as_posix()
            low = fp.name.lower()
            if not any(low.endswith(s) for s in SIDECAR_EXTS):
                continue
            try:
                obj = json.loads(fp.read_text(encoding="utf-8-sig"))
                if not isinstance(obj, dict):
                    continue
            except Exception:
                continue
            sc_rels.add(rel)
            tgt = obj.get("target_file") or obj.get("source_file") or obj.get("file") or obj.get("filename")
            if isinstance(tgt, str) and tgt.strip():
                norm = tgt.strip().replace("\\", "/")
                mapping[norm] = (rel, obj)
                mapping[Path(norm).name] = (rel, obj)
            for s in SIDECAR_EXTS:
                if low.endswith(s):
                    base = fp.name[: -len(s)]
                    mapping[base] = (rel, obj)
                    mapping[Path(base).stem] = (rel, obj)
                    break
        return mapping, sc_rels

    def _build_dublin_core(
        self,
        rel: str,
        ext: str,
        text: str,
        parsed_json: dict[str, Any] | None,
        sidecar_obj: dict[str, Any] | None,
        case_meta: dict[str, Any] | None,
        is_sidecar: bool,
        damaged: bool = False,
    ) -> DublinCoreRecord:
        hdr = {} if damaged else (self._parse_header_kv(text) if text else {})
        bib = {} if damaged else (self._parse_bib(text) if ext == ".bib" else {})
        cue = self._filename_hints(rel)
        prov: dict[str, str] = {}

        def _choose(key: str, ranked: list[tuple[str, Any]]) -> Any:
            for tag, val in ranked:
                if val is not None and val != "" and val != () and val != []:
                    prov[key] = tag
                    return val
            return None

        sc = sidecar_obj or (parsed_json if is_sidecar and isinstance(parsed_json, dict) else {})
        cm = case_meta or {}

        title = _choose(
            "dc_title",
            [
                ("sidecar", sc.get("title") or sc.get("dc_title")),
                ("case_manifest", cm.get("title") or cm.get("dc_title")),
                ("content_header", hdr.get("title")),
                ("bibtex", bib.get("title")),
            ],
        )
        creators_val = _choose(
            "dc_creators",
            [
                ("sidecar", self._split_authors(sc.get("authors") or sc.get("creators") or sc.get("dc_creators"))),
                ("case_manifest", self._split_authors(cm.get("authors") or cm.get("creators"))),
                ("content_header", self._split_authors(hdr.get("authors"))),
                ("bibtex", self._split_authors(bib.get("author"))),
                ("filename_cue", (cue["first_author"],) if (not damaged and "first_author" in cue) else ()),
            ],
        )
        creators = tuple(creators_val) if creators_val else ()
        date_year = _choose(
            "dc_date",
            [
                ("sidecar", str(sc["year"]) if sc.get("year") else (str(sc["date"])[:4] if sc.get("date") else None)),
                ("case_manifest", str(cm["year"]) if cm.get("year") else None),
                ("content_header", hdr.get("year")),
                ("bibtex", bib.get("year")),
                ("filename_cue", None if damaged else cue.get("year")),
            ],
        )
        doi = _choose(
            "dc_identifier_doi",
            [
                ("sidecar", sc.get("doi") or sc.get("dc_identifier")),
                ("case_manifest", cm.get("doi")),
                ("content_header", hdr.get("doi")),
                ("bibtex", bib.get("doi")),
            ],
        )
        arxiv = _choose(
            "dc_identifier_arxiv",
            [
                ("sidecar", sc.get("arxiv") or sc.get("preprint_id")),
                ("content_header", hdr.get("arxiv")),
            ],
        )
        venue = _choose(
            "dc_source_venue",
            [
                ("sidecar", sc.get("journal") or sc.get("venue") or sc.get("publisher")),
                ("case_manifest", cm.get("journal") or cm.get("venue")),
                ("content_header", hdr.get("journal")),
                ("bibtex", bib.get("journal") or bib.get("booktitle")),
            ],
        )
        low_rel = rel.lower()
        low_txt = (text or "")[:3000].lower()
        inferred_doc_type: str | None = None
        inferred_prov = "format_evidence"
        if not damaged:
            if ext in {".bib", ".ris"}:
                inferred_doc_type = "bibtex_metadata"
            elif ext == ".trig":
                inferred_doc_type = "nanopublication_trig"
            elif is_sidecar or (ext == ".json" and isinstance(parsed_json, dict) and ({"title", "doi", "target_file"} & set(parsed_json.keys()))):
                inferred_doc_type = "metadata_sidecar"
            elif any(k in low_rel for k in ("admin", "version_note", "curation_note", "curation_memo", "errata", "changelog")):
                inferred_doc_type = "administrative_version_note"
                inferred_prov = "content_and_path_evidence"
            elif ext in {".csv", ".tsv", ".xlsx"} or any(k in low_rel for k in ("supplement", "dataset", "benchmark", "metrics")):
                inferred_doc_type = "dataset"
            elif any(k in low_rel for k in ("preprint", "draft", "superseded", "_v1")) or (doi and any(p in str(doi).lower() for p in ("10.1101/", "10.26434/", "10.21203/"))):
                inferred_doc_type = "preprint"
                inferred_prov = "content_and_path_evidence"
            elif ext in {".md", ".pdf", ".docx", ".txt"} and ("abstract" in low_txt or doi or any(k in low_rel for k in ("formal", "published", "article"))):
                inferred_doc_type = "journal_article"
                inferred_prov = "content_evidence"

        if is_sidecar and not damaged:
            doc_type = "metadata_sidecar"
            prov["document_type"] = "format_evidence"
        else:
            doc_type = _choose(
                "document_type",
                [
                    ("sidecar", sc.get("document_type") or sc.get("doc_type") or sc.get("type")),
                    ("case_manifest", cm.get("document_type") or cm.get("type")),
                    ("content_header", hdr.get("doc_type")),
                    (inferred_prov, inferred_doc_type),
                ],
            )
        if damaged and "document_type" not in prov:
            doc_type = None
        stage = _choose(
            "version_stage",
            [
                ("sidecar", sc.get("version_stage") or sc.get("version") or sc.get("status")),
                ("case_manifest", cm.get("version_stage") or cm.get("version")),
                ("content_header", hdr.get("version_stage")),
                ("filename_cue", None if damaged else cue.get("stage_cue")),
            ],
        )
        kw_src = sc.get("keywords") or sc.get("tags") or cm.get("keywords") or hdr.get("keywords") or bib.get("keywords")
        subjects = () if damaged else self._controlled_subjects(text, kw_src, str(doc_type) if doc_type else None)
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
        if not doc_type:
            missing.append("document_type")

        return DublinCoreRecord(
            title=str(title) if title else None,
            creators=creators,
            date_year=str(date_year) if date_year else None,
            identifier_doi=str(doi) if doi else None,
            identifier_arxiv=str(arxiv) if arxiv else None,
            venue=str(venue) if venue else None,
            doc_type=str(doc_type) if doc_type else None,
            subjects=subjects,
            version_stage=str(stage) if stage else None,
            provenance=prov,
            missing_fields=tuple(missing),
        )

    @staticmethod
    def _infer_role(
        rel: str,
        ext: str,
        health: ArchiveHealth,
        dc: DublinCoreRecord,
        text: str,
        is_sidecar: bool,
        parsed_json: dict[str, Any] | None,
    ) -> tuple[CatalogRole, tuple[str, ...]]:
        if health.needs_quarantine:
            return CatalogRole.QUARANTINE, (f"health_quarantine:{health.value}",)
        if health == ArchiveHealth.SCAN_NO_TEXT:
            return CatalogRole.SCAN_NEEDS_OCR, ("no_embedded_text_layer",)

        low_rel = rel.lower()
        low_txt = (text or "")[:4000].lower()
        dt = (dc.doc_type or "").lower()
        vs = (dc.version_stage or "").lower()

        if is_sidecar or ext in {".bib", ".ris", ".trig"}:
            return CatalogRole.METADATA_BIB, (f"metadata_artifact:{ext}",)
        if ext == ".json" and isinstance(parsed_json, dict) and ({"title", "doi"} & set(parsed_json.keys()) or "target_file" in parsed_json):
            return CatalogRole.METADATA_BIB, ("json_metadata_schema",)
        if any(k in low_rel for k in ("admin", "version_note", "curation_note", "errata", "changelog")) or "administrative" in dt:
            return CatalogRole.ADMIN_NOTE, ("admin_version_note_cue",)
        if ext in {".csv", ".tsv", ".xlsx"} or any(k in dt for k in ("dataset", "supplement", "benchmark")) or any(k in low_rel for k in ("supplement", "dataset", "benchmark", "metrics")):
            return CatalogRole.SUPPLEMENT_DATA, (f"data_or_supplement:{ext}",)
        if (
            any(k in dt for k in ("preprint", "draft", "working"))
            or any(k in vs for k in ("preprint", "superseded", "v1", "draft"))
            or any(k in low_rel for k in ("preprint", "superseded", "drafts/", "_v1"))
            or (dc.identifier_doi and any(p in dc.identifier_doi.lower() for p in ("10.1101/", "10.26434/", "10.21203/")))
        ):
            return CatalogRole.SUPERSEDED, ("preprint_or_v1_evidence",)
        if any(k in dt for k in ("journal", "article", "formal", "published", "thesis", "conference", "review", "protocol")) or "formal" in vs or "published" in vs or "abstract" in low_txt:
            return CatalogRole.AUTHORITATIVE, ("primary_scholarly_evidence",)
        if ext in {".md", ".txt", ".pdf", ".docx"}:
            return CatalogRole.AUTHORITATIVE, (f"readable_document_default:{ext}",)
        return CatalogRole.UNCLASSIFIED, ("insufficient_classification_cues",)

    def harvest(self) -> list[ArchiveAsset]:
        if not self.input_dir.is_dir():
            return []
        paths = [
            p
            for p in sorted(self.input_dir.rglob("*"))
            if p.is_file()
            and "__pycache__" not in p.parts
            and p.relative_to(self.input_dir).as_posix() not in HARNESS_CONTROL_FILES
            and p.name.lower() not in {".ds_store", "thumbs.db", "desktop.ini"}
        ]
        manifest_idx = self._index_case_manifest()
        sidecar_map, sidecar_rels = self._load_sidecars(paths)
        results: list[ArchiveAsset] = []

        for idx, abs_path in enumerate(paths, start=1):
            rel = abs_path.relative_to(self.input_dir).as_posix()
            ext = abs_path.suffix.lower()
            aid = f"SIP-{idx:03d}"

            try:
                st = abs_path.stat()
                perm = oct(stat.S_IMODE(st.st_mode))
                bsize = int(st.st_size)
            except OSError as exc:
                results.append(self._unreadable_asset(aid, rel, ext, "0o000", ArchiveHealth.PERMISSION_DENIED, f"stat_failed: {self._scrub_error(str(exc), self.input_dir, rel)}"))
                continue

            try:
                raw = abs_path.read_bytes()
            except PermissionError as exc:
                results.append(self._unreadable_asset(aid, rel, ext, perm, ArchiveHealth.PERMISSION_DENIED, f"permission_denied: {self._scrub_error(str(exc), self.input_dir, rel)}"))
                continue
            except OSError as exc:
                results.append(self._unreadable_asset(aid, rel, ext, perm, ArchiveHealth.UNREADABLE, f"read_error: {self._scrub_error(str(exc), self.input_dir, rel)}"))
                continue

            digest = hashlib.sha256(raw).hexdigest()
            sha12 = digest[:12]
            health, detail, text, segs, parsed_json = self._inspect_bytes(abs_path, raw, ext, rel)

            sc_hit = sidecar_map.get(rel) or sidecar_map.get(abs_path.name) or sidecar_map.get(abs_path.stem)
            sc_rel, sc_obj = sc_hit if (sc_hit and rel not in sidecar_rels) else (None, None)
            cm_obj = manifest_idx.get(rel) or manifest_idx.get(abs_path.name)

            dc = self._build_dublin_core(
                rel,
                ext,
                text,
                parsed_json,
                sc_obj,
                cm_obj,
                is_sidecar=(rel in sidecar_rels),
                damaged=(health.needs_quarantine or health == ArchiveHealth.SCAN_NO_TEXT),
            )
            role, ev = self._infer_role(rel, ext, health, dc, text, is_sidecar=(rel in sidecar_rels), parsed_json=parsed_json)

            refs = tuple(sorted({m.group(1) for m in RX_FILE_MENTION.finditer(text) if m.group(1) != abs_path.name}))
            sc_hint = None
            if rel in sidecar_rels and isinstance(parsed_json, dict):
                t = parsed_json.get("target_file") or parsed_json.get("source_file") or parsed_json.get("file")
                if isinstance(t, str) and t.strip():
                    sc_hint = t.strip().replace("\\", "/")

            blocks: list[SnippetAnchor] = []
            if health.needs_quarantine or health == ArchiveHealth.SCAN_NO_TEXT:
                blocks.append(SnippetAnchor(rel_path=rel, sha12=sha12, locator="diagnostic:health", text=detail))
            for loc, seg_txt in segs[:10]:
                cleaned = seg_txt.strip()
                if cleaned:
                    blocks.append(SnippetAnchor(rel_path=rel, sha12=sha12, locator=loc, text=cleaned[:4200]))

            wcount = len(re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", text))
            results.append(
                ArchiveAsset(
                    asset_id=aid,
                    rel_path=rel,
                    extension=ext,
                    byte_size=bsize,
                    sha256=digest,
                    readable=True,
                    permission_octal=perm,
                    health=health,
                    health_detail=detail,
                    provisional_role=role,
                    role_evidence=ev,
                    dublin_core=dc,
                    raw_text=text,
                    word_count=wcount,
                    excerpts=tuple(blocks),
                    sidecar_rel_path=sc_rel,
                    referenced_files=refs,
                    sidecar_target_hint=sc_hint,
                )
            )
        return results

    @staticmethod
    def _unreadable_asset(
        aid: str, rel: str, ext: str, perm: str, health: ArchiveHealth, detail: str
    ) -> ArchiveAsset:
        empty_dc = DublinCoreRecord(
            title=None,
            creators=(),
            date_year=None,
            identifier_doi=None,
            identifier_arxiv=None,
            venue=None,
            doc_type=None,
            subjects=(),
            version_stage=None,
            provenance={},
            missing_fields=("dc_title", "dc_creators", "dc_date", "dc_identifier"),
        )
        return ArchiveAsset(
            asset_id=aid,
            rel_path=rel,
            extension=ext,
            byte_size=0,
            sha256="",
            readable=False,
            permission_octal=perm,
            health=health,
            health_detail=detail,
            provisional_role=CatalogRole.QUARANTINE,
            role_evidence=(f"health:{health.value}", detail),
            dublin_core=empty_dc,
            raw_text="",
            word_count=0,
            excerpts=(SnippetAnchor(rel_path=rel, sha12="unreadable00", locator="diagnostic:health", text=detail),),
            sidecar_rel_path=None,
            referenced_files=(),
        )
