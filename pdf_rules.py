from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import List

from .config import RuleConfig


@dataclass
class PDFInfo:
    path: Path
    file_name: str
    page_count: int
    size_bytes: int
    error: str = ""

    @property
    def size_mb(self) -> float:
        return round(self.size_bytes / 1024 / 1024, 2)


def split_ranges_by_pages(total_pages: int, pages_per_part: int) -> List[tuple[int, int]]:
    pages_per_part = max(1, pages_per_part)
    ranges: List[tuple[int, int]] = []
    start = 1
    while start <= total_pages:
        end = min(total_pages, start + pages_per_part - 1)
        ranges.append((start, end))
        start = end + 1
    return ranges


def estimate_part_count(info: PDFInfo, rule: RuleConfig) -> int:
    if info.error or info.page_count <= 0:
        return 0
    max_pages = max(1, rule.max_pages)
    max_size = max(1, rule.max_size_bytes)
    page_parts = ceil(info.page_count / max_pages)
    size_parts = ceil(info.size_bytes / max_size) if info.size_bytes > 0 else 1

    if rule.strategy == "page_first":
        return max(1, page_parts)
    if rule.strategy == "size_first":
        return max(1, size_parts, page_parts if page_parts > 1 and size_parts == 1 else size_parts)
    return max(1, page_parts, size_parts)


def initial_ranges(info: PDFInfo, rule: RuleConfig) -> List[tuple[int, int]]:
    total_pages = info.page_count
    if total_pages <= 0:
        return []
    max_pages = max(1, rule.max_pages)

    if rule.strategy == "page_first":
        return split_ranges_by_pages(total_pages, max_pages)

    avg_page_size = info.size_bytes / max(1, total_pages)
    if avg_page_size <= 0:
        pages_by_size = max_pages
    else:
        # Conservative estimate to reduce the chance of oversized chunks.
        pages_by_size = int((rule.max_size_bytes / avg_page_size) * 0.90)
        pages_by_size = max(1, pages_by_size)

    if rule.strategy == "size_first":
        return split_ranges_by_pages(total_pages, pages_by_size)

    # strict: both page and size estimates are enforced at the first pass.
    return split_ranges_by_pages(total_pages, min(max_pages, pages_by_size))
