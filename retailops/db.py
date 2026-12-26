from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Iterator

from .config import database_path


class DatabaseNotReadyError(RuntimeError):
    pass


_ACTIVE_DATASET_ID: ContextVar[str | None] = ContextVar("retailops_active_dataset_id", default=None)
_ACTIVE_DATABASE_PATH: ContextVar[Path | None] = ContextVar("retailops_active_database_path", default=None)


@contextmanager
def use_database_path(dataset_id: str, path: Path) -> Iterator[None]:
    """Bind one request/tool call to an isolated read-only SQLite database."""
    id_token = _ACTIVE_DATASET_ID.set(dataset_id)
    path_token = _ACTIVE_DATABASE_PATH.set(path)
    try:
        yield
    finally:
        _ACTIVE_DATABASE_PATH.reset(path_token)
        _ACTIVE_DATASET_ID.reset(id_token)


def current_dataset_id() -> str:
    return _ACTIVE_DATASET_ID.get() or "builtin_uci"


def _resolve_path(path: str | Path | None = None) -> Path:
    active = _ACTIVE_DATABASE_PATH.get()
    target = Path(path).resolve() if path else (active or database_path())
    if not target.exists():
        raise DatabaseNotReadyError(
            f"数据库不存在：{target}。请先运行 python scripts/build_db.py --source <原始文件>"
        )
    return target


@contextmanager
def read_connection(path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open SQLite in read-only mode and reject any accidental write."""
    target = _resolve_path(path)
    conn = sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        yield conn
    finally:
        conn.close()


def rows_as_dict(cursor: sqlite3.Cursor) -> list[dict]:
    return [dict(row) for row in cursor.fetchall()]


def database_status(path: str | Path | None = None) -> dict:
    target = _resolve_path(path)
    with read_connection(target) as conn:
        meta = {
            row["key"]: row["value"]
            for row in conn.execute("SELECT key, value FROM dataset_meta ORDER BY key")
        }
        checks = rows_as_dict(
            conn.execute(
                "SELECT name, passed, details FROM data_quality_checks ORDER BY check_order"
            )
        )
    return {
        "ready": True,
        "path": str(target),
        "size_mb": round(target.stat().st_size / 1024 / 1024, 2),
        "meta": meta,
        "quality_checks": [{**item, "passed": bool(item["passed"])} for item in checks],
    }

