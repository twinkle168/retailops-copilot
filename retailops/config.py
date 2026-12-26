from __future__ import annotations

import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
KNOWLEDGE_DIR = ROOT_DIR / "knowledge_base"
EVAL_DIR = ROOT_DIR / "eval"
REPORTS_DIR = ROOT_DIR / "reports"
WEB_DIR = ROOT_DIR / "web"


def database_path() -> Path:
    configured = os.getenv("RETAILOPS_DB")
    return Path(configured).expanduser().resolve() if configured else ROOT_DIR / "data" / "retail.db"


def dataset_year() -> int:
    """Default year for month-only follow-ups such as “再看 11 月”."""
    return int(os.getenv("RETAILOPS_DEFAULT_YEAR", "2011"))

