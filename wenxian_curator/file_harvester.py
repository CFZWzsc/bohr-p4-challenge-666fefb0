"""Safe corpus discovery, case/contract loader, and guarded multi-format text extraction."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

from .doc_models import (
    CONTROL_FILE_NAMES,
    EXCLUDED_DIR_NAMES,
    IMAGE_SCAN_EXTS,
    MAX_EXCERPT_LINES_PER_FILE,
    MAX_FULL_HASH_BYTES,
    MAX_TEXT_READ_BYTES,
    PLAIN_TEXT_EXTS,
    TABULAR_DATA_EXTS,
    CaseBundle,
    ContractSpec,
    ExtractedContent,
    HarvestedAsset,
    sanitize_diagnostic,
)

# Guarded optional third-party extractors (Gate-C compliant: never crash on bare containers)
try:
    import fitz as _PYMUPDF  # type: ignore
except ImportError:
    _PYMUPDF = None

try:
    import pypdf as _PYPDF  # type: ignore
except ImportError:
    _PYPDF = None

try:
    import docx as _PYDOCX  # type: ignore
except ImportError:
    _PYDOCX = None

try:
    import openpyxl as _OPENPYXL  # type: ignore
except ImportError:
    _OPENPYXL = None

SIDECAR_SUFFIXES: tuple[str, ...] = (
    ".meta.json",
    ".metadata.json",
    ".sidecar.json",
    "_meta.json",
)


def _normalize_rel_str(path_str: str) -> str:
    cleaned = str(path_str or "").replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _dedup_ordered(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


class CaseLoader:
    """Parse runtime case.json, task.md, output_contract, and workorder questions."""

    def load(self, input_arg: Path) -> CaseBundle:
        target = Path(input_arg)
        if target.is_file() and target.suffix.lower() == ".json":
            input_root = target.parent
            case_path: Path | None = target
        else:
            input_root = target
            cand = input_root / "case.json"
            case_path = cand if cand.is_file() else None

        raw_case: dict[str, Any] = {}
        case_found = False
        case_error: str | None = None

        if not input_root.exists():
            case_error = "input directory does not exist"
        elif case_path is not None and case_path.is_file():
            try:
                loaded = json.loads(case_path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    raw_case = loaded
                    case_found = True
                else:
                    case_error = "case.json root must be a JSON object"
            except Exception as exc:  # noqa: BLE001
                case_error = sanitize_diagnostic(f"case.json parse error: {exc}", input_root)
        else:
            case_error = "case.json missing in input directory"

        case_id = self._resolve_case_id(raw_case, input_root)
        contract = self._parse_contract(raw_case)
        task_text = self._read_task_md(input_root)
        task_instruction = str(
            raw_case.get("task_instruction")
            or raw_case.get("instruction")
            or raw_case.get("description")
            or task_text[:2000]
            or ""
        ).strip()
        questions = self._extract_questions(raw_case, task_text)
        naming_template = self._extract_naming_template(raw_case)
        taxonomy = self._extract_taxonomy(raw_case)
        hierarchy = raw_case.get("hierarchy") if isinstance(raw_case.get("hierarchy"), dict) else {}
        overrides = self._extract_metadata_overrides(raw_case)

        return CaseBundle(
            input_root=input_root,
            case_path=case_path,
            case_found=case_found,
            case_error=case_error,
            case_id=case_id,
            task_instruction=task_instruction,
            questions=questions,
            naming_template=naming_template,
            taxonomy=taxonomy,
            hierarchy=hierarchy,
            metadata_overrides=overrides,
            contract=contract,
            raw_case=raw_case,
        )

    @staticmethod
    def _resolve_case_id(raw_case: dict[str, Any], input_root: Path) -> str:
        for k in ("case_id", "caseId", "caseID", "id"):
            v = raw_case.get(k)
            if isinstance(v, (str, int)) and str(v).strip():
                return str(v).strip()
        return input_root.name or "unknown-case"

    @staticmethod
    def _read_task_md(input_root: Path) -> str:
        tpath = input_root / "task.md"
        if not tpath.is_file():
            return ""
        try:
            return tpath.read_text(encoding="utf-8-sig", errors="replace")[:8000]
        except OSError:
            return ""

    @staticmethod
    def _parse_contract(raw_case: dict[str, Any]) -> ContractSpec:
        spec: Any = None
        for cand in ("output_contract", "outputContract", "output_contract_schema"):
            if cand in raw_case and raw_case[cand] is not None:
                spec = raw_case[cand]
                break
        if spec is None:
            return ContractSpec()

        keys: list[str] = []
        path_outputs: dict[str, str] = {}
        shape = type(spec).__name__

        if isinstance(spec, list):
            for entry in spec:
                if isinstance(entry, str):
                    keys.append(entry)
                elif isinstance(entry, dict):
                    for alt in ("name", "key", "field", "id"):
                        if isinstance(entry.get(alt), str) and entry[alt].strip():
                            k = entry[alt].strip()
                            keys.append(k)
                            if entry.get("type") == "path" and isinstance(entry.get("value"), str):
                                path_outputs[k] = entry["value"].strip()
                            break
            return ContractSpec(keys=_dedup_ordered(keys), path_outputs=path_outputs, raw_shape="list")

        if isinstance(spec, dict):
            props = spec.get("properties")
            if isinstance(props, dict):
                shape = "json_schema"
                for k, v in props.items():
                    keys.append(str(k))
                    if isinstance(v, dict) and v.get("type") == "path" and isinstance(v.get("value"), str):
                        path_outputs[str(k)] = v["value"].strip()
                for req in spec.get("required") or []:
                    if isinstance(req, str):
                        keys.append(req)
                return ContractSpec(keys=_dedup_ordered(keys), path_outputs=path_outputs, raw_shape=shape)

            fields_node = spec.get("fields")
            if isinstance(fields_node, (dict, list)):
                return CaseLoader._parse_contract({"output_contract": fields_node})

            meta_skip = {"$schema", "title", "description", "type", "required", "definitions", "$defs"}
            for k, v in spec.items():
                if str(k).lower() in meta_skip:
                    continue
                keys.append(str(k))
                if isinstance(v, dict) and v.get("type") == "path" and isinstance(v.get("value"), str):
                    path_outputs[str(k)] = v["value"].strip()
            return ContractSpec(keys=_dedup_ordered(keys), path_outputs=path_outputs, raw_shape="dict")

        return ContractSpec()

    @staticmethod
    def _extract_questions(raw_case: dict[str, Any], task_text: str) -> list[str]:
        qs: list[str] = []
        for field_name in ("questions", "queries", "search_questions", "workorder_questions", "prompts"):
            val = raw_case.get(field_name)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        qs.append(item.strip())
                    elif isinstance(item, dict):
                        txt = item.get("question") or item.get("query") or item.get("text")
                        if isinstance(txt, str) and txt.strip():
                            qs.append(txt.strip())
        if not qs and task_text:
            for line in task_text.splitlines():
                stripped = line.strip()
                if re.match(r"^(?:Q\d+[:.)]|[-*]\s*Q\d+[:.)]|\d+[.)]\s+.+\?)", stripped):
                    qs.append(stripped)
        return _dedup_ordered(qs)

    @staticmethod
    def _extract_naming_template(raw_case: dict[str, Any]) -> str | None:
        for key in ("naming_template", "filename_template", "rename_template"):
            v = raw_case.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
        naming = raw_case.get("naming")
        if isinstance(naming, dict) and isinstance(naming.get("template"), str):
            return naming["template"].strip()
        return None

    @staticmethod
    def _extract_taxonomy(raw_case: dict[str, Any]) -> list[str]:
        raw = raw_case.get("taxonomy") or raw_case.get("categories")
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if isinstance(x, str) and x.strip()]
        if isinstance(raw, dict):
            return [str(k).strip() for k in raw.keys() if str(k).strip()]
        return []

    @staticmethod
    def _extract_metadata_overrides(raw_case: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for key in ("metadata", "documents", "files_metadata", "file_metadata", "items"):
            block = raw_case.get(key)
            if isinstance(block, dict):
                for fk, fv in block.items():
                    if isinstance(fv, dict):
                        norm = _normalize_rel_str(fk)
                        out[norm] = dict(fv)
                        out[Path(norm).name.lower()] = dict(fv)
            elif isinstance(block, list):
                for entry in block:
                    if not isinstance(entry, dict):
                        continue
                    fk = entry.get("path") or entry.get("file") or entry.get("filename") or entry.get("name")
                    if isinstance(fk, str) and fk.strip():
                        norm = _normalize_rel_str(fk)
                        out[norm] = dict(entry)
                        out[Path(norm).name.lower()] = dict(entry)
        return out


class BibtexParser:
    """Pure-Python brace-balanced BibTeX parser."""

    _ENTRY_HEAD_RE = re.compile(r"@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,", re.S)

    @classmethod
    def parse(cls, text: str) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        pos = 0
        n = len(text)
        while pos < n:
            m = cls._ENTRY_HEAD_RE.search(text, pos)
            if not m:
                break
            entry_type = m.group(1).lower()
            cite_key = m.group(2).strip()
            body_start = m.end()
            depth = 1
            idx = body_start
            while idx < n and depth > 0:
                ch = text[idx]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                idx += 1
            body = text[body_start : max(body_start, idx - 1)]
            pos = idx
            if entry_type in {"comment", "preamble", "string"}:
                continue
            fields = cls._parse_fields(body)
            fields["entry_type"] = entry_type
            fields["cite_key"] = cite_key
            records.append(fields)
        return records

    @staticmethod
    def _parse_fields(body: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        i = 0
        n = len(body)
        while i < n:
            while i < n and body[i] in " \t\r\n,":
                i += 1
            if i >= n:
                break
            k_start = i
            while i < n and (body[i].isalnum() or body[i] in "_-"):
                i += 1
            key = body[k_start:i].strip().lower()
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i >= n or body[i] != "=":
                while i < n and body[i] != ",":
                    i += 1
                continue
            i += 1
            while i < n and body[i] in " \t\r\n":
                i += 1
            if i >= n:
                break
            if body[i] == "{":
                depth = 1
                i += 1
                v_start = i
                while i < n and depth > 0:
                    if body[i] == "{":
                        depth += 1
                    elif body[i] == "}":
                        depth -= 1
                    i += 1
                val = body[v_start : max(v_start, i - 1)]
            elif body[i] == '"':
                i += 1
                v_start = i
                while i < n and body[i] != '"':
                    if body[i] == "\\" and i + 1 < n:
                        i += 2
                        continue
                    i += 1
                val = body[v_start:i]
                if i < n:
                    i += 1
            else:
                v_start = i
                while i < n and body[i] not in ",\r\n":
                    i += 1
                val = body[v_start:i]
            cleaned = re.sub(r"\s+", " ", val.replace("{", "").replace("}", "")).strip()
            if key and cleaned:
                out[key] = cleaned
        return out


class FileHarvester:
    """Walk input directory, hash files, extract content safely, and bind sidecars/BibTeX."""

    def harvest(self, bundle: CaseBundle) -> list[HarvestedAsset]:
        root = bundle.input_root
        if not root.is_dir():
            return []

        raw_paths: list[tuple[str, Path]] = []
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIR_NAMES)
            cur = Path(dirpath)
            for fname in sorted(filenames):
                fp = cur / fname
                rel = fp.relative_to(root).as_posix()
                if cur == root and fname.lower() in CONTROL_FILE_NAMES:
                    continue
                if fname.lower() in {".ds_store", "thumbs.db", "desktop.ini"}:
                    continue
                raw_paths.append((rel, fp))

        assets: list[HarvestedAsset] = []
        for rel, fp in raw_paths:
            assets.append(self._inspect_single_file(rel, fp, root))

        self._bind_sidecars(assets)
        return assets

    def _inspect_single_file(self, rel: str, fp: Path, input_root: Path) -> HarvestedAsset:
        ext = fp.suffix.lower()
        is_sym = fp.is_symlink()
        try:
            st = os.lstat(fp)
            mode_octal = oct(stat.S_IMODE(st.st_mode))
            fsize = int(st.st_size)
        except OSError:
            mode_octal = "0o000"
            fsize = 0

        if is_sym:
            return HarvestedAsset(
                rel_path=rel,
                abs_path=str(fp),
                file_size=fsize,
                sha256="",
                sha_scope="none",
                ext=ext,
                readable=False,
                is_symlink=True,
                mode_octal=mode_octal,
                content=ExtractedContent("", "symlink_skipped", "symbolic link not followed", "none"),
            )

        sha_hex, sha_scope, sha_err = self._compute_sha256(fp, fsize, input_root)
        if sha_err is not None:
            return HarvestedAsset(
                rel_path=rel,
                abs_path=str(fp),
                file_size=fsize,
                sha256="",
                sha_scope="none",
                ext=ext,
                readable=False,
                is_symlink=False,
                mode_octal=mode_octal,
                content=ExtractedContent("", "permission_denied", sha_err, "none"),
            )

        if fsize == 0:
            return HarvestedAsset(
                rel_path=rel,
                abs_path=str(fp),
                file_size=0,
                sha256=sha_hex,
                sha_scope=sha_scope,
                ext=ext,
                readable=True,
                is_symlink=False,
                mode_octal=mode_octal,
                content=ExtractedContent("", "empty_file", "0-byte empty file", "none"),
            )

        content = self._extract_content(fp, ext, input_root)
        is_bib = ext == ".bib"
        bib_records = BibtexParser.parse(content.text) if (is_bib and content.health == "healthy_text") else []

        is_sidecar = False
        sidecar_payload: dict[str, Any] = {}
        if ext == ".json" and content.health == "healthy_text":
            try:
                parsed = json.loads(content.text)
                if isinstance(parsed, dict):
                    low_name = fp.name.lower()
                    if any(low_name.endswith(suf) for suf in SIDECAR_SUFFIXES) or any(
                        k in parsed for k in ("title", "authors", "doi", "journal", "document_type", "target_file")
                    ):
                        is_sidecar = True
                        sidecar_payload = parsed
            except Exception:  # noqa: BLE001
                pass

        return HarvestedAsset(
            rel_path=rel,
            abs_path=str(fp),
            file_size=fsize,
            sha256=sha_hex,
            sha_scope=sha_scope,
            ext=ext,
            readable=True,
            is_symlink=False,
            mode_octal=mode_octal,
            content=content,
            is_sidecar=is_sidecar,
            is_bibtex=is_bib,
            sidecar_payload=sidecar_payload,
            bib_records=bib_records,
        )

    @staticmethod
    def _compute_sha256(fp: Path, fsize: int, input_root: Path) -> tuple[str, str, str | None]:
        h = hashlib.sha256()
        scope = "full" if fsize <= MAX_FULL_HASH_BYTES else "partial"
        budget = fsize if scope == "full" else MAX_FULL_HASH_BYTES
        remaining = budget
        try:
            with fp.open("rb") as fh:
                while remaining > 0:
                    chunk = fh.read(min(1048576, remaining))
                    if not chunk:
                        break
                    h.update(chunk)
                    remaining -= len(chunk)
            return h.hexdigest(), scope, None
        except OSError as exc:
            return "", "none", sanitize_diagnostic(f"read failed: {exc}", input_root)

    def _extract_content(self, fp: Path, ext: str, input_root: Path) -> ExtractedContent:
        if ext in IMAGE_SCAN_EXTS:
            return ExtractedContent("", "scanned_no_text", "raster image without embedded text layer", "binary")
        if ext == ".pdf":
            return self._extract_pdf(fp, input_root)
        if ext == ".docx":
            return self._extract_docx(fp, input_root)
        if ext == ".xlsx":
            return self._extract_xlsx(fp, input_root)
        if ext == ".json":
            return self._extract_json(fp, input_root)
        if ext in PLAIN_TEXT_EXTS or ext in TABULAR_DATA_EXTS or ext == ".bib":
            return self._extract_plain_text(fp, input_root)
        return self._extract_unknown_or_text(fp, input_root)

    def _extract_pdf(self, fp: Path, input_root: Path) -> ExtractedContent:
        try:
            raw = fp.read_bytes()
        except OSError as exc:
            return ExtractedContent("", "permission_denied", sanitize_diagnostic(str(exc), input_root), "none")

        header_idx = raw[:1024].find(b"%PDF-")
        if header_idx < 0 or len(raw) < 64:
            return ExtractedContent(
                "",
                "corrupt_pdf",
                "missing %PDF- signature or truncated PDF header",
                "binary",
            )
        if b"/Encrypt" in raw and b"/EncryptMetadata" not in raw[:4096]:
            if re.search(rb"/Encrypt\s+\d+\s+\d+\s+R|/Encrypt\s*<<", raw):
                return ExtractedContent("", "encrypted_pdf", "PDF encryption dictionary detected", "binary")

        # Tier 1: guarded PyMuPDF (fitz)
        if _PYMUPDF is not None:
            try:
                doc = _PYMUPDF.open(str(fp))
                try:
                    if getattr(doc, "needs_pass", False):
                        return ExtractedContent("", "encrypted_pdf", "password-protected PDF", "binary")
                    pcount = int(len(doc))
                    chunks: list[str] = []
                    for pno in range(min(pcount, 25)):
                        ptxt = doc[pno].get_text("text") or ""
                        if ptxt.strip():
                            chunks.append(f"[Page {pno + 1}]\n{ptxt.strip()}")
                    joined = "\n".join(chunks).strip()
                    if joined:
                        return ExtractedContent(
                            text=joined[:MAX_TEXT_READ_BYTES],
                            health="healthy_text",
                            detail=f"extracted via pymupdf ({pcount} page(s))",
                            encoding="utf-8",
                            page_count=pcount,
                            excerpt_lines=self._sample_lines(joined),
                        )
                    return ExtractedContent(
                        "",
                        "scanned_no_text",
                        f"valid PDF ({pcount} page(s)) with no extractable text layer",
                        "binary",
                        page_count=pcount,
                    )
                finally:
                    doc.close()
            except Exception as exc:  # noqa: BLE001
                err_msg = sanitize_diagnostic(f"pymupdf open/parse failed: {exc}", input_root)
                # Fall through to stdlib probe in case of synthetic minimal PDF
                stdlib_res = self._extract_pdf_stdlib(raw, err_msg)
                if stdlib_res.health == "healthy_text":
                    return stdlib_res
                return ExtractedContent("", "corrupt_pdf", err_msg, "binary")

        # Tier 2: guarded pypdf
        if _PYPDF is not None:
            try:
                reader = _PYPDF.PdfReader(str(fp))
                if getattr(reader, "is_encrypted", False):
                    return ExtractedContent("", "encrypted_pdf", "password-protected PDF", "binary")
                pcount = len(reader.pages)
                chunks = []
                for idx, page in enumerate(reader.pages[:25]):
                    ptxt = (page.extract_text() or "").strip()
                    if ptxt:
                        chunks.append(f"[Page {idx + 1}]\n{ptxt}")
                joined = "\n".join(chunks).strip()
                if joined:
                    return ExtractedContent(
                        text=joined[:MAX_TEXT_READ_BYTES],
                        health="healthy_text",
                        detail=f"extracted via pypdf ({pcount} page(s))",
                        encoding="utf-8",
                        page_count=pcount,
                        excerpt_lines=self._sample_lines(joined),
                    )
                return ExtractedContent(
                    "",
                    "scanned_no_text",
                    f"valid PDF ({pcount} page(s)) with no extractable text layer",
                    "binary",
                    page_count=pcount,
                )
            except Exception as exc:  # noqa: BLE001
                err_msg = sanitize_diagnostic(f"pypdf failed: {exc}", input_root)
                stdlib_res = self._extract_pdf_stdlib(raw, err_msg)
                if stdlib_res.health == "healthy_text":
                    return stdlib_res
                return ExtractedContent("", "corrupt_pdf", err_msg, "binary")

        # Tier 3: pdftotext CLI if present
        pdftotext_bin = shutil.which("pdftotext")
        if pdftotext_bin:
            try:
                proc = subprocess.run(
                    [pdftotext_bin, "-enc", "UTF-8", str(fp), "-"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=15,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    txt = proc.stdout.strip()[:MAX_TEXT_READ_BYTES]
                    return ExtractedContent(
                        text=txt,
                        health="healthy_text",
                        detail="extracted via pdftotext",
                        encoding="utf-8",
                        page_count=max(1, txt.count("\f") + 1),
                        excerpt_lines=self._sample_lines(txt),
                    )
            except Exception:  # noqa: BLE001
                pass

        # Tier 4: pure-Python stdlib PDF stream extractor
        return self._extract_pdf_stdlib(raw, "stdlib pdf stream inspection")

    def _extract_pdf_stdlib(self, raw: bytes, note: str) -> ExtractedContent:
        has_eof = b"%%EOF" in raw[-1024:]
        has_obj = b"endobj" in raw or b"/Type" in raw
        if not has_eof and not has_obj:
            return ExtractedContent("", "corrupt_pdf", f"truncated PDF missing structure ({note})", "binary")

        streams: list[bytes] = []
        for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, re.S):
            blob = match.group(1)
            try:
                streams.append(zlib.decompress(blob))
            except zlib.error:
                streams.append(blob)

        text_parts: list[str] = []
        for stream in streams:
            for lit in re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", stream):
                decoded = self._unescape_pdf_literal(lit)
                if decoded:
                    text_parts.append(decoded)
            for arr in re.findall(rb"\[(.*?)\]\s*TJ", stream, re.S):
                pieces = [self._unescape_pdf_literal(x) for x in re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", arr)]
                joined = "".join(pieces).strip()
                if joined:
                    text_parts.append(joined)

        pages = max(1, len(re.findall(rb"/Type\s*/Page\b", raw)))
        combined = "\n".join(text_parts).strip()
        if combined and any(ch.isalnum() for ch in combined):
            return ExtractedContent(
                text=combined[:MAX_TEXT_READ_BYTES],
                health="healthy_text",
                detail=f"extracted via stdlib PDF stream parser ({pages} page(s))",
                encoding="utf-8",
                page_count=pages,
                excerpt_lines=self._sample_lines(combined),
            )
        if b"/Type" in raw and (b"/Page" in raw or has_eof):
            return ExtractedContent(
                "",
                "scanned_no_text",
                f"valid PDF container ({pages} page(s)) with zero extractable text operators",
                "binary",
                page_count=pages,
            )
        return ExtractedContent("", "corrupt_pdf", f"corrupt or unreadable PDF stream ({note})", "binary")

    @staticmethod
    def _unescape_pdf_literal(raw_lit: bytes) -> str:
        s = raw_lit.replace(b"\\n", b"\n").replace(b"\\r", b"\r").replace(b"\\t", b"\t")
        s = s.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\")
        try:
            return s.decode("utf-8", errors="ignore").strip()
        except Exception:  # noqa: BLE001
            return ""

    def _extract_docx(self, fp: Path, input_root: Path) -> ExtractedContent:
        if _PYDOCX is not None:
            try:
                doc = _PYDOCX.Document(str(fp))
                lines = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
                for tbl in doc.tables:
                    for row in tbl.rows:
                        vals = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                        if vals:
                            lines.append(" | ".join(vals))
                joined = "\n".join(lines).strip()
                if joined:
                    return ExtractedContent(
                        joined[:MAX_TEXT_READ_BYTES],
                        "healthy_text",
                        "extracted via python-docx",
                        "utf-8",
                        excerpt_lines=self._sample_lines(joined),
                    )
                return ExtractedContent("", "empty_file", "DOCX contains no text paragraphs", "utf-8")
            except Exception:  # noqa: BLE001
                pass  # Fall back to stdlib OOXML zip parser below

        try:
            with zipfile.ZipFile(fp, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            lines: list[str] = []
            for p_node in root.iter():
                if p_node.tag.endswith("}p"):
                    runs = [t.text for t in p_node.iter() if t.tag.endswith("}t") and t.text]
                    joined_p = "".join(runs).strip()
                    if joined_p:
                        lines.append(joined_p)
            joined = "\n".join(lines).strip()
            if joined:
                return ExtractedContent(
                    joined[:MAX_TEXT_READ_BYTES],
                    "healthy_text",
                    "extracted via stdlib OOXML zip parser",
                    "utf-8",
                    excerpt_lines=self._sample_lines(joined),
                )
            return ExtractedContent("", "empty_file", "DOCX document.xml has no text", "utf-8")
        except Exception as exc:  # noqa: BLE001
            return ExtractedContent("", "corrupt_archive", sanitize_diagnostic(f"invalid docx archive: {exc}", input_root), "binary")

    def _extract_xlsx(self, fp: Path, input_root: Path) -> ExtractedContent:
        if _OPENPYXL is not None:
            try:
                wb = _OPENPYXL.load_workbook(str(fp), read_only=True, data_only=True)
                try:
                    lines: list[str] = []
                    for sname in wb.sheetnames[:6]:
                        ws = wb[sname]
                        lines.append(f"[Sheet: {sname}]")
                        for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                            if r_idx >= 60:
                                break
                            vals = ["" if v is None else str(v).strip() for v in row]
                            if any(vals):
                                lines.append("\t".join(vals))
                    joined = "\n".join(lines).strip()
                    return ExtractedContent(
                        joined[:MAX_TEXT_READ_BYTES],
                        "healthy_text" if joined else "empty_file",
                        "extracted via openpyxl",
                        "utf-8",
                        excerpt_lines=self._sample_lines(joined),
                    )
                finally:
                    wb.close()
            except Exception:  # noqa: BLE001
                pass  # Fall back to stdlib xlsx zip parser below

        try:
            with zipfile.ZipFile(fp, "r") as zf:
                shared: list[str] = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in sroot.iter():
                        if si.tag.endswith("}si"):
                            shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
                sheet_names = sorted(n for n in zf.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
                lines = []
                for sn in sheet_names[:4]:
                    wroot = ET.fromstring(zf.read(sn))
                    lines.append(f"[{sn}]")
                    for row in wroot.iter():
                        if row.tag.endswith("}row"):
                            cells: list[str] = []
                            for cell in row:
                                if not cell.tag.endswith("}c"):
                                    continue
                                ctype = cell.attrib.get("t", "")
                                vnode = next((ch for ch in cell if ch.tag.endswith("}v")), None)
                                if vnode is None or vnode.text is None:
                                    continue
                                raw_v = vnode.text
                                if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                                    cells.append(shared[int(raw_v)])
                                else:
                                    cells.append(raw_v)
                            if cells:
                                lines.append("\t".join(cells))
                joined = "\n".join(lines).strip()
                return ExtractedContent(
                    joined[:MAX_TEXT_READ_BYTES],
                    "healthy_text" if joined else "empty_file",
                    "extracted via stdlib xlsx zip parser",
                    "utf-8",
                    excerpt_lines=self._sample_lines(joined),
                )
        except Exception as exc:  # noqa: BLE001
            return ExtractedContent("", "corrupt_archive", sanitize_diagnostic(f"invalid xlsx archive: {exc}", input_root), "binary")

    def _extract_json(self, fp: Path, input_root: Path) -> ExtractedContent:
        txt, enc, detail = self._decode_file_bytes(fp, input_root)
        if enc == "error":
            return ExtractedContent("", "permission_denied", detail, "none")
        if not txt.strip():
            return ExtractedContent("", "empty_file", "whitespace-only JSON file", enc)
        try:
            json.loads(txt)
            return ExtractedContent(
                txt[:MAX_TEXT_READ_BYTES],
                "healthy_text",
                f"valid JSON ({enc})",
                enc,
                excerpt_lines=self._sample_lines(txt),
            )
        except Exception as exc:  # noqa: BLE001
            return ExtractedContent(
                txt[:2000],
                "corrupt_json",
                sanitize_diagnostic(f"malformed JSON: {exc}", input_root),
                enc,
                excerpt_lines=self._sample_lines(txt[:1000]),
            )

    def _extract_plain_text(self, fp: Path, input_root: Path) -> ExtractedContent:
        txt, enc, detail = self._decode_file_bytes(fp, input_root)
        if enc == "error":
            return ExtractedContent("", "permission_denied", detail, "none")
        if not txt.strip():
            return ExtractedContent("", "empty_file", "whitespace-only text file", enc)
        return ExtractedContent(
            txt[:MAX_TEXT_READ_BYTES],
            "healthy_text",
            detail,
            enc,
            excerpt_lines=self._sample_lines(txt),
        )

    def _extract_unknown_or_text(self, fp: Path, input_root: Path) -> ExtractedContent:
        try:
            sample = fp.read_bytes()[:4096]
        except OSError as exc:
            return ExtractedContent("", "permission_denied", sanitize_diagnostic(str(exc), input_root), "none")
        if b"\x00" in sample:
            return ExtractedContent("", "unreadable_binary", "binary format without registered text extractor", "binary")
        return self._extract_plain_text(fp, input_root)

    @staticmethod
    def _decode_file_bytes(fp: Path, input_root: Path) -> tuple[str, str, str]:
        try:
            raw = fp.read_bytes()[:MAX_TEXT_READ_BYTES]
        except OSError as exc:
            return "", "error", sanitize_diagnostic(str(exc), input_root)
        for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "cp1252"):
            try:
                text = raw.decode(enc)
                note = f"decoded cleanly as {enc}" if enc.startswith("utf-8") else f"fallback encoding {enc} (non-UTF-8 source)"
                return text, enc, note
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", errors="replace"), "utf-8-replace", "encoding anomaly detected; replacement chars used"

    @staticmethod
    def _sample_lines(text: str) -> list[dict[str, str]]:
        lines = text.splitlines()
        out: list[dict[str, str]] = []
        for idx, raw_ln in enumerate(lines, start=1):
            clean = raw_ln.strip()
            if not clean:
                continue
            out.append({"locator": f"L{idx}", "text": clean[:260]})
            if len(out) >= MAX_EXCERPT_LINES_PER_FILE:
                break
        return out

    @staticmethod
    def _bind_sidecars(assets: list[HarvestedAsset]) -> None:
        """Link sidecar .meta.json files to their primary documents across same or sibling folders."""
        non_meta = [a for a in assets if not a.is_sidecar and not a.is_bibtex]
        by_rel = {a.rel_path.lower(): a for a in non_meta}
        by_name = {Path(a.rel_path).name.lower(): a for a in non_meta}
        by_stem = {Path(a.rel_path).stem.lower(): a for a in non_meta}

        def _norm_toks(s: str) -> set[str]:
            return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", s.lower())) - {
                "meta", "metadata", "sidecar", "json", "md", "pdf", "txt",
            }

        for sc in assets:
            if not sc.is_sidecar:
                continue
            payload = sc.sidecar_payload
            # 1. Explicit pointer inside sidecar JSON
            for pk in ("target_file", "source_file", "file", "filename", "path", "document"):
                pv = payload.get(pk)
                if isinstance(pv, str) and pv.strip():
                    norm_pv = _normalize_rel_str(pv).lower()
                    if norm_pv in by_rel:
                        sc.linked_target_rel = by_rel[norm_pv].rel_path
                        break
                    bname = Path(norm_pv).name.lower()
                    if bname in by_name:
                        sc.linked_target_rel = by_name[bname].rel_path
                        break
            if sc.linked_target_rel:
                continue

            # 2. Strip sidecar suffix and match exact filename or stem
            sc_name = Path(sc.rel_path).name.lower()
            stripped = sc_name
            for suf in SIDECAR_SUFFIXES:
                if stripped.endswith(suf):
                    stripped = stripped[: -len(suf)]
                    break
            if stripped.endswith(".json"):
                stripped = stripped[:-5]
            if stripped in by_name:
                sc.linked_target_rel = by_name[stripped].rel_path
                continue
            if stripped in by_stem:
                sc.linked_target_rel = by_stem[stripped].rel_path
                continue

            # 3. Underscore-flattened match (e.g., paper_2025_formal_md_meta.json -> paper_2025_formal.md)
            sc_toks = _norm_toks(stripped)
            best_target: HarvestedAsset | None = None
            best_score = 0.0
            for cand in non_meta:
                if cand.content.health in {"empty_file", "corrupt_pdf", "corrupt_json"}:
                    continue
                ctoks = _norm_toks(Path(cand.rel_path).name)
                if not sc_toks or not ctoks:
                    continue
                inter = len(sc_toks & ctoks)
                ratio = inter / max(len(sc_toks), len(ctoks))
                if ratio > best_score and ratio >= 0.72:
                    best_score = ratio
                    best_target = cand
            if best_target is not None:
                sc.linked_target_rel = best_target.rel_path
