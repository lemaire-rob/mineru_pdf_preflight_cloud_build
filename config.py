from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

APP_NAME = "MinerU PDF Preflight"
APP_VERSION = "0.1.0"
CONFIG_FILE_NAME = "mineru_pdf_preflight_config.json"


@dataclass
class RuleConfig:
    max_pages: int = 200
    max_size_mb: int = 200
    strategy: str = "page_first"  # page_first | size_first | strict
    compression_level: str = "light"  # none | light | medium | strong
    min_dpi: int = 150
    keep_bookmarks: bool = True
    keep_ocr_text: bool = True
    name_template: str = "{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf"

    @property
    def max_size_bytes(self) -> int:
        return int(self.max_size_mb * 1024 * 1024)

    def validate(self) -> "RuleConfig":
        self.max_pages = max(1, int(self.max_pages))
        self.max_size_mb = max(1, int(self.max_size_mb))
        self.min_dpi = max(72, int(self.min_dpi))
        if self.strategy not in {"page_first", "size_first", "strict"}:
            self.strategy = "page_first"
        if self.compression_level not in {"none", "light", "medium", "strong"}:
            self.compression_level = "light"
        if not self.name_template.strip():
            self.name_template = "{name}__part{part:03d}_p{start:03d}-{end:03d}.pdf"
        return self

    def to_manifest_dict(self) -> Dict[str, Any]:
        return {
            "max_pages": self.max_pages,
            "max_size_mb": self.max_size_mb,
            "strategy": self.strategy,
            "compression_level": self.compression_level,
            "min_dpi": self.min_dpi,
            "keep_bookmarks": self.keep_bookmarks,
            "keep_ocr_text": self.keep_ocr_text,
            "name_template": self.name_template,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RuleConfig":
        if not isinstance(data, dict):
            return cls()
        known = {field: data.get(field) for field in cls.__dataclass_fields__.keys() if field in data}
        return cls(**known).validate()


def app_config_path() -> Path:
    base = Path.home() / ".mineru_pdf_preflight"
    base.mkdir(parents=True, exist_ok=True)
    return base / CONFIG_FILE_NAME


def load_last_config() -> RuleConfig:
    path = app_config_path()
    if not path.exists():
        return RuleConfig()
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return RuleConfig.from_dict(data)
    except Exception:
        return RuleConfig()


def save_last_config(rule: RuleConfig) -> Path:
    path = app_config_path()
    with path.open("w", encoding="utf-8") as f:
        json.dump(asdict(rule.validate()), f, ensure_ascii=False, indent=2)
    return path


def save_config_to(rule: RuleConfig, path: Path) -> None:
    with Path(path).open("w", encoding="utf-8") as f:
        json.dump(asdict(rule.validate()), f, ensure_ascii=False, indent=2)


def load_config_from(path: Path) -> RuleConfig:
    with Path(path).open("r", encoding="utf-8") as f:
        data = json.load(f)
    return RuleConfig.from_dict(data)
