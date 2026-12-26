from __future__ import annotations

import os
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]


def database_path() -> Path:
    configured = os.getenv("RETAILOPS_DB")
    return Path(configured).expanduser().resolve() if configured else ROOT_DIR / "data" / "retail.db"


def uploads_dir() -> Path:
    configured = os.getenv("RETAILOPS_UPLOADS_DIR")
    return Path(configured).expanduser().resolve() if configured else ROOT_DIR / "data" / "uploads"


def max_upload_mb() -> int:
    return int(os.getenv("RETAILOPS_MAX_UPLOAD_MB", "100"))


def dataset_year() -> int:
    """Default year for month-only follow-ups such as “再看 11 月”."""
    return int(os.getenv("RETAILOPS_DEFAULT_YEAR", "2011"))

