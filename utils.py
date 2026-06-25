from __future__ import annotations

import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

INVALID_WIN_CHARS = r'<>:"/\\|?*'
INVALID_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def bytes_to_mb(size_bytes: int) -> float:
    return round(size_bytes / 1024 / 1024, 2)


def mb_to_bytes(size_mb: float) -> int:
    return int(size_mb * 1024 * 1024)


def safe_path_str(path: Path | str) -> str:
    """Return a path string suitable for PyMuPDF and subprocess use.

    Python 3 handles Unicode paths well. For very long Windows paths, this adds
    a long-path prefix as a best effort. The original source path is never
    changed; only the string passed to lower-level APIs is normalized.
    """
    p = Path(path)
    s = str(p.resolve() if p.exists() else p)
    if os.name == "nt":
        s = os.path.abspath(s)
        if s.startswith("\\\\?\\"):
            return s
        if s.startswith("\\\\"):
            # UNC path: \\server\share -> \\?\UNC\server\share
            return "\\\\?\\UNC" + s[1:]
        if len(s) >= 240:
            return "\\\\?\\" + s
    return s


def sanitize_filename(name: str, max_len: int = 180) -> str:
    cleaned = INVALID_RE.sub("_", name).strip().rstrip(".")
    if not cleaned:
        cleaned = "file"
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" ._")
    return cleaned


def ensure_unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    parent = path.parent
    i = 2
    while True:
        candidate = parent / f"{stem}__dup{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def format_output_filename(template: str, source_name: str, part: int, start: int, end: int) -> str:
    safe_name = sanitize_filename(source_name)
    try:
        filename = template.format(name=safe_name, part=part, start=start, end=end)
    except Exception:
        filename = f"{safe_name}__part{part:03d}_p{start:03d}-{end:03d}.pdf"
    filename = sanitize_filename(filename, max_len=220)
    if not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    return filename


def collect_pdf_files(paths: Iterable[str | Path]) -> List[Path]:
    found: List[Path] = []
    seen = set()
    for raw in paths:
        path = Path(raw)
        if path.is_file() and path.suffix.lower() == ".pdf":
            resolved = str(path.resolve())
            if resolved not in seen:
                found.append(path)
                seen.add(resolved)
        elif path.is_dir():
            for root, _, files in os.walk(path):
                for file in files:
                    if file.lower().endswith(".pdf"):
                        p = Path(root) / file
                        resolved = str(p.resolve())
                        if resolved not in seen:
                            found.append(p)
                            seen.add(resolved)
    return found


def write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        f.write(text)


def find_ghostscript() -> Optional[str]:
    for exe in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def open_folder(path: Path) -> None:
    path = Path(path)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        import subprocess
        subprocess.Popen(["open", str(path)])
    else:
        import subprocess
        subprocess.Popen(["xdg-open", str(path)])
