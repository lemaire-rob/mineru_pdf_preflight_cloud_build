from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event
from typing import Callable, Dict, Iterable, List, Optional

import fitz  # PyMuPDF

from .config import APP_NAME, APP_VERSION, RuleConfig
from .pdf_rules import PDFInfo, estimate_part_count, initial_ranges, split_ranges_by_pages
from .utils import (
    bytes_to_mb,
    ensure_unique_path,
    find_ghostscript,
    format_output_filename,
    now_iso,
    safe_path_str,
    write_json,
    write_text,
)

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int], None]


@dataclass
class TempOutput:
    original_start: int
    original_end: int
    temp_path: Path
    output_pages: int
    output_size_bytes: int
    compressed: bool
    compliant: bool
    reason_if_not_compliant: str = ""


class StopRequested(RuntimeError):
    pass


def scan_pdf(path: Path) -> PDFInfo:
    path = Path(path)
    size = path.stat().st_size
    try:
        doc = fitz.open(safe_path_str(path))
        try:
            if doc.needs_pass:
                return PDFInfo(path=path, file_name=path.name, page_count=0, size_bytes=size, error="PDF is encrypted or requires a password")
            page_count = int(doc.page_count)
            return PDFInfo(path=path, file_name=path.name, page_count=page_count, size_bytes=size)
        finally:
            doc.close()
    except Exception as exc:
        return PDFInfo(path=path, file_name=path.name, page_count=0, size_bytes=size, error=f"Cannot open PDF: {exc}")


def evaluate_pdf(path: Path, rule: RuleConfig) -> Dict[str, object]:
    size = Path(path).stat().st_size if Path(path).exists() else 0
    pages = 0
    error = ""
    try:
        doc = fitz.open(safe_path_str(path))
        try:
            pages = int(doc.page_count)
        finally:
            doc.close()
    except Exception as exc:
        error = str(exc)
    compliant = (not error) and pages <= rule.max_pages and size <= rule.max_size_bytes
    reasons: List[str] = []
    if error:
        reasons.append(f"cannot reopen output: {error}")
    if pages > rule.max_pages:
        reasons.append(f"page count {pages} exceeds limit {rule.max_pages}")
    if size > rule.max_size_bytes:
        reasons.append(f"size {bytes_to_mb(size)}MB exceeds limit {rule.max_size_mb}MB")
    return {
        "pages": pages,
        "size_bytes": size,
        "size_mb": bytes_to_mb(size),
        "compliant": compliant,
        "reason_if_not_compliant": "; ".join(reasons),
    }


def _save_document_safely(doc: fitz.Document, path: Path, kwargs: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_kwargs = dict(kwargs)
    while True:
        try:
            doc.save(safe_path_str(path), **safe_kwargs)
            return
        except TypeError as exc:
            # Some PyMuPDF versions may not support newer save flags.
            text = str(exc)
            removed = False
            for key in ("deflate_images", "deflate_fonts", "use_objstms", "clean"):
                if key in safe_kwargs and key in text:
                    safe_kwargs.pop(key, None)
                    removed = True
                    break
            if not removed:
                # Fallback to broadly supported optimization arguments.
                reduced = {k: v for k, v in safe_kwargs.items() if k in {"garbage", "deflate"}}
                if reduced == safe_kwargs:
                    raise
                safe_kwargs = reduced
        except Exception:
            raise


def save_page_range(
    src_doc: fitz.Document,
    out_path: Path,
    start_page_1based: int,
    end_page_1based: int,
    rule: RuleConfig,
    compressed: bool,
) -> None:
    dst = fitz.open()
    try:
        dst.insert_pdf(src_doc, from_page=start_page_1based - 1, to_page=end_page_1based - 1)
        try:
            dst.set_metadata(src_doc.metadata or {})
        except Exception:
            pass
        if rule.keep_bookmarks:
            _copy_relevant_toc(src_doc, dst, start_page_1based, end_page_1based)
        kwargs = _save_kwargs(rule, compressed=compressed)
        _save_document_safely(dst, out_path, kwargs)
    finally:
        dst.close()


def _save_kwargs(rule: RuleConfig, compressed: bool) -> Dict[str, object]:
    if not compressed or rule.compression_level == "none":
        return {"garbage": 0, "deflate": False}

    if rule.compression_level == "light":
        return {"garbage": 2, "deflate": True}
    if rule.compression_level == "medium":
        return {"garbage": 3, "deflate": True, "clean": True}
    # strong: PyMuPDF-level strong optimization. This does not rasterize pages,
    # so normal text and OCR text layers are preserved as far as MuPDF copying allows.
    return {
        "garbage": 4,
        "deflate": True,
        "deflate_images": True,
        "deflate_fonts": True,
        "clean": True,
    }


def _copy_relevant_toc(src_doc: fitz.Document, dst_doc: fitz.Document, start: int, end: int) -> None:
    try:
        src_toc = src_doc.get_toc(simple=True)
    except Exception:
        return
    if not src_toc:
        return
    selected = []
    for level, title, page in src_toc:
        if isinstance(page, int) and start <= page <= end:
            selected.append([int(level), str(title), int(page) - start + 1])
    if not selected:
        return

    # set_toc expects a valid hierarchy. If parent bookmarks were outside the
    # selected page range, flatten jumps to avoid invalid TOC levels.
    min_level = min(item[0] for item in selected)
    normalized = []
    prev_level = 0
    for level, title, page in selected:
        new_level = max(1, level - min_level + 1)
        if prev_level and new_level > prev_level + 1:
            new_level = prev_level + 1
        normalized.append([new_level, title, page])
        prev_level = new_level
    try:
        dst_doc.set_toc(normalized)
    except Exception:
        # Bookmark retention is best effort by requirement; processing must continue.
        pass


def compress_existing_pdf(input_path: Path, output_path: Path, rule: RuleConfig) -> bool:
    if rule.compression_level == "none":
        return False
    try:
        doc = fitz.open(safe_path_str(input_path))
        try:
            _save_document_safely(doc, output_path, _save_kwargs(rule, compressed=True))
        finally:
            doc.close()
        return True
    except Exception:
        return False


def try_ghostscript_compress(input_path: Path, output_path: Path, rule: RuleConfig) -> bool:
    """Optional Ghostscript compression.

    This is intentionally not used by default by the GUI. It is provided for
    integrators who want a stronger local compression path and have Ghostscript
    installed. PyMuPDF remains the only mandatory PDF dependency.
    """
    gs = find_ghostscript()
    if not gs:
        return False
    quality = {
        "light": "/printer",
        "medium": "/ebook",
        "strong": "/screen",
    }.get(rule.compression_level, "/ebook")
    dpi = max(72, int(rule.min_dpi))
    cmd = [
        gs,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.7",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        "-dDetectDuplicateImages=true",
        "-dCompressFonts=true",
        "-dSubsetFonts=true",
        f"-dPDFSETTINGS={quality}",
        "-dColorImageDownsampleType=/Bicubic",
        "-dGrayImageDownsampleType=/Bicubic",
        "-dMonoImageDownsampleType=/Subsample",
        f"-dColorImageResolution={dpi}",
        f"-dGrayImageResolution={dpi}",
        f"-dMonoImageResolution={dpi}",
        f"-sOutputFile={safe_path_str(output_path)}",
        safe_path_str(input_path),
    ]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return output_path.exists() and output_path.stat().st_size > 0
    except Exception:
        return False


def _check_stop(stop_event: Optional[Event]) -> None:
    if stop_event and stop_event.is_set():
        raise StopRequested("User stopped processing")


def _subranges_for_oversized_file(start: int, end: int, current_size: int, rule: RuleConfig) -> List[tuple[int, int]]:
    pages = end - start + 1
    if pages <= 1:
        return [(start, end)]
    ratio = rule.max_size_bytes / max(1, current_size)
    target_pages = int(pages * ratio * 0.85)
    target_pages = max(1, min(rule.max_pages, target_pages))
    if target_pages >= pages:
        target_pages = max(1, pages // 2)
    ranges = []
    cursor = start
    while cursor <= end:
        sub_end = min(end, cursor + target_pages - 1)
        ranges.append((cursor, sub_end))
        cursor = sub_end + 1
    return ranges


def _process_range_recursive(
    src_doc: fitz.Document,
    work_dir: Path,
    start: int,
    end: int,
    rule: RuleConfig,
    stop_event: Optional[Event],
    log: LogCallback,
    depth: int = 0,
) -> List[TempOutput]:
    _check_stop(stop_event)
    if depth > 20:
        temp_path = work_dir / f"not_compliant_{uuid.uuid4().hex}.pdf"
        save_page_range(src_doc, temp_path, start, end, rule, compressed=(rule.compression_level != "none"))
        ev = evaluate_pdf(temp_path, rule)
        reason = "maximum recursive split depth reached"
        if ev["reason_if_not_compliant"]:
            reason += f"; {ev['reason_if_not_compliant']}"
        return [
            TempOutput(start, end, temp_path, int(ev["pages"]), int(ev["size_bytes"]), rule.compression_level != "none", False, reason)
        ]

    pages = end - start + 1
    if pages > rule.max_pages:
        outputs: List[TempOutput] = []
        for sub_start, sub_end in split_ranges_by_pages(pages, rule.max_pages):
            real_start = start + sub_start - 1
            real_end = start + sub_end - 1
            outputs.extend(_process_range_recursive(src_doc, work_dir, real_start, real_end, rule, stop_event, log, depth + 1))
        return outputs

    # First write a structurally correct range. Under page-first semantics, this
    # avoids compressing unless the size limit actually requires it.
    temp_path = work_dir / f"range_{start}_{end}_{uuid.uuid4().hex}.pdf"
    save_page_range(src_doc, temp_path, start, end, rule, compressed=False)
    ev = evaluate_pdf(temp_path, rule)

    if ev["compliant"]:
        return [TempOutput(start, end, temp_path, int(ev["pages"]), int(ev["size_bytes"]), False, True, "")]

    if int(ev["pages"]) > rule.max_pages:
        temp_path.unlink(missing_ok=True)
        outputs = []
        for real_start, real_end in split_ranges_by_pages(pages, rule.max_pages):
            outputs.extend(
                _process_range_recursive(src_doc, work_dir, start + real_start - 1, start + real_end - 1, rule, stop_event, log, depth + 1)
            )
        return outputs

    if int(ev["size_bytes"]) <= rule.max_size_bytes:
        return [TempOutput(start, end, temp_path, int(ev["pages"]), int(ev["size_bytes"]), False, bool(ev["compliant"]), str(ev["reason_if_not_compliant"]))]

    # Size is too large. Try compression if allowed.
    compressed_path = work_dir / f"range_{start}_{end}_{uuid.uuid4().hex}_compressed.pdf"
    compressed_ok = compress_existing_pdf(temp_path, compressed_path, rule)
    if compressed_ok:
        temp_path.unlink(missing_ok=True)
        ev2 = evaluate_pdf(compressed_path, rule)
        if ev2["compliant"]:
            return [TempOutput(start, end, compressed_path, int(ev2["pages"]), int(ev2["size_bytes"]), True, True, "")]
        temp_path = compressed_path
        ev = ev2

    # If still too large and more than one page, split more aggressively.
    if pages > 1:
        current_size = int(ev["size_bytes"])
        log(f"Range p{start}-{end} is still {bytes_to_mb(current_size)}MB; splitting into smaller ranges.")
        temp_path.unlink(missing_ok=True)
        outputs = []
        for sub_start, sub_end in _subranges_for_oversized_file(start, end, current_size, rule):
            outputs.extend(_process_range_recursive(src_doc, work_dir, sub_start, sub_end, rule, stop_event, log, depth + 1))
        return outputs

    # Single page remains too large. Keep the output and mark not compliant.
    reason = str(ev["reason_if_not_compliant"]) or "single-page output exceeds size limit and cannot be split further"
    if not compressed_ok and rule.compression_level != "none":
        reason += "; PyMuPDF compression failed"
    return [TempOutput(start, end, temp_path, int(ev["pages"]), int(ev["size_bytes"]), compressed_ok, False, reason)]


def process_one_pdf(
    info: PDFInfo,
    processed_dir: Path,
    rule: RuleConfig,
    stop_event: Optional[Event],
    log: LogCallback,
) -> Dict[str, object]:
    _check_stop(stop_event)
    entry: Dict[str, object] = {
        "original_path": str(info.path),
        "file_name": info.file_name,
        "original_pages": info.page_count,
        "original_size_bytes": info.size_bytes,
        "original_size_mb": bytes_to_mb(info.size_bytes),
        "exceeds_max_pages": bool(info.page_count > rule.max_pages) if not info.error else None,
        "exceeds_max_size": bool(info.size_bytes > rule.max_size_bytes) if not info.error else None,
        "estimated_parts": estimate_part_count(info, rule),
        "outputs": [],
        "error": info.error or "",
    }
    if info.error:
        return entry

    source_stem = Path(info.path).stem
    work_dir = processed_dir / f"_tmp_{sanitize_for_dir(source_stem)}_{uuid.uuid4().hex[:8]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_outputs: List[TempOutput] = []
    try:
        doc = fitz.open(safe_path_str(info.path))
        try:
            if doc.needs_pass:
                entry["error"] = "PDF is encrypted or requires a password"
                return entry
            ranges = initial_ranges(info, rule)
            for start, end in ranges:
                _check_stop(stop_event)
                temp_outputs.extend(_process_range_recursive(doc, work_dir, start, end, rule, stop_event, log))
        finally:
            doc.close()

        output_entries = []
        for idx, temp in enumerate(sorted(temp_outputs, key=lambda x: (x.original_start, x.original_end)), start=1):
            filename = format_output_filename(rule.name_template, source_stem, idx, temp.original_start, temp.original_end)
            final_path = ensure_unique_path(processed_dir / filename)
            shutil.move(str(temp.temp_path), str(final_path))
            ev = evaluate_pdf(final_path, rule)
            compliant = bool(ev["compliant"])
            reason = str(ev["reason_if_not_compliant"] or temp.reason_if_not_compliant)
            output_entries.append(
                {
                    "original_page_range": [temp.original_start, temp.original_end],
                    "output_path": str(final_path),
                    "output_pages": int(ev["pages"]),
                    "output_size_bytes": int(ev["size_bytes"]),
                    "output_size_mb": bytes_to_mb(int(ev["size_bytes"])),
                    "compressed": temp.compressed,
                    "output": {
                        "compliant": compliant,
                        "reason_if_not_compliant": "" if compliant else reason,
                    },
                    "mineru_limit": {
                        "max_pages": rule.max_pages,
                        "max_size_mb": rule.max_size_mb,
                    },
                }
            )
        entry["outputs"] = output_entries
        return entry
    except StopRequested:
        raise
    except Exception as exc:
        entry["error"] = str(exc)
        return entry
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def sanitize_for_dir(name: str) -> str:
    from .utils import sanitize_filename

    return sanitize_filename(name, max_len=80)


def setup_run_dirs(output_root: Path) -> Dict[str, Path]:
    output_root = Path(output_root)
    processed_dir = output_root / "processed_pdfs"
    logs_dir = output_root / "logs"
    processed_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    return {
        "root": output_root,
        "processed": processed_dir,
        "logs": logs_dir,
        "manifest": output_root / "manifest.json",
        "summary": output_root / "summary.txt",
        "log_file": logs_dir / f"run_{now_iso().replace(':', '-')}.log",
    }


def configure_logger(log_file: Path) -> logging.Logger:
    logger = logging.getLogger(f"mineru_pdf_preflight.{uuid.uuid4().hex}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger


def process_batch(
    infos: Iterable[PDFInfo],
    output_root: Path,
    rule: RuleConfig,
    stop_event: Optional[Event] = None,
    log_cb: Optional[LogCallback] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, object]:
    rule.validate()
    paths = setup_run_dirs(output_root)
    logger = configure_logger(paths["log_file"])

    def log(message: str) -> None:
        logger.info(message)
        if log_cb:
            log_cb(message)

    infos_list = list(infos)
    manifest: Dict[str, object] = {
        "app": {"name": APP_NAME, "version": APP_VERSION},
        "created_at": now_iso(),
        "rule": rule.to_manifest_dict(),
        "inputs": [],
    }

    total = len(infos_list)
    for idx, info in enumerate(infos_list, start=1):
        try:
            _check_stop(stop_event)
            log(f"Processing [{idx}/{total}]: {info.path}")
            item = process_one_pdf(info, paths["processed"], rule, stop_event, log)
            manifest["inputs"].append(item)
            if item.get("error"):
                log(f"Failed: {info.path} -> {item.get('error')}")
            else:
                log(f"Done: {info.path}")
        except StopRequested:
            log("Processing stopped by user.")
            break
        except Exception as exc:
            log(f"Failed: {info.path} -> {exc}")
            manifest["inputs"].append(
                {
                    "original_path": str(info.path),
                    "file_name": info.file_name,
                    "original_pages": info.page_count,
                    "original_size_bytes": info.size_bytes,
                    "outputs": [],
                    "error": str(exc),
                }
            )
        finally:
            if progress_cb:
                progress_cb(idx, total)

    write_json(paths["manifest"], manifest)
    summary_text = build_summary_text(manifest)
    write_text(paths["summary"], summary_text)
    log(f"Manifest written: {paths['manifest']}")
    log(f"Summary written: {paths['summary']}")
    return {"manifest": manifest, "paths": {k: str(v) for k, v in paths.items()}, "summary": summary_text}


def build_summary_text(manifest: Dict[str, object]) -> str:
    inputs = manifest.get("inputs", [])
    if not isinstance(inputs, list):
        inputs = []

    success_inputs = 0
    failed_inputs = 0
    non_compliant: List[str] = []
    uploadable: List[str] = []

    for item in inputs:
        if not isinstance(item, dict):
            continue
        error = item.get("error")
        outputs = item.get("outputs", [])
        if error:
            failed_inputs += 1
            continue
        if isinstance(outputs, list) and outputs:
            any_bad = False
            for out in outputs:
                if not isinstance(out, dict):
                    continue
                output_info = out.get("output", {})
                compliant = isinstance(output_info, dict) and bool(output_info.get("compliant"))
                path = str(out.get("output_path", ""))
                if compliant:
                    uploadable.append(path)
                else:
                    any_bad = True
                    reason = ""
                    if isinstance(output_info, dict):
                        reason = str(output_info.get("reason_if_not_compliant", ""))
                    non_compliant.append(f"- {path} | {reason}")
            if any_bad:
                failed_inputs += 1
            else:
                success_inputs += 1
        else:
            failed_inputs += 1

    lines: List[str] = []
    lines.append("MinerU PDF Preflight Summary")
    lines.append("=" * 32)
    lines.append(f"生成时间: {now_iso()}")
    lines.append(f"成功处理数量: {success_inputs}")
    lines.append(f"失败数量: {failed_inputs}")
    lines.append("")
    lines.append("仍不合规的文件:")
    if non_compliant:
        lines.extend(non_compliant)
    else:
        lines.append("- 无")
    lines.append("")
    lines.append("可直接上传 MinerU 的文件清单:")
    if uploadable:
        for p in uploadable:
            lines.append(f"- {p}")
    else:
        lines.append("- 无")
    lines.append("")
    return "\n".join(lines)
