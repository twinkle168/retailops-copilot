from __future__ import annotations

import json
import os
import re
import shutil
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .config import database_path, max_upload_mb, uploads_dir
from .db import database_status, use_database_path


BUILTIN_DATASET_ID = "builtin_uci"
_DATASET_ID_PATTERN = re.compile(r"^(?:builtin_uci|ds_[0-9a-f]{16})$")
_ALLOWED_SUFFIXES = {".xlsx", ".xlsm", ".csv"}
_INGEST_LOCK = threading.Lock()


class DatasetError(ValueError):
    """Base error for dataset selection and upload."""


class DatasetValidationError(DatasetError):
    """The uploaded document is unsupported or fails schema validation."""


class DatasetNotFoundError(DatasetError):
    """The requested dataset does not exist."""


@dataclass(frozen=True)
class DatasetRecord:
    dataset_id: str
    dataset_kind: str
    label: str
    path: Path
    source_filename: str | None = None
    source_sha256: str | None = None
    created_at: str | None = None
    rfm_model: str = "rules"
    frozen_clustering_supported: bool = False


def normalize_dataset_id(dataset_id: str | None) -> str:
    value = (dataset_id or "").strip()
    if not value:
        return BUILTIN_DATASET_ID
    if not _DATASET_ID_PATTERN.fullmatch(value):
        raise DatasetValidationError(
            "dataset_id 格式不合法：内置数据为 builtin_uci，上传数据为 ds_ 加 16 位十六进制"
        )
    return value


def resolve_dataset(dataset_id: str | None = None) -> DatasetRecord:
    normalized = normalize_dataset_id(dataset_id)
    if normalized == BUILTIN_DATASET_ID:
        path = database_path()
        if not path.exists():
            raise DatasetNotFoundError("内置数据库尚未构建，请先在服务端完成数据导入")
        return DatasetRecord(
            dataset_id=BUILTIN_DATASET_ID,
            dataset_kind="builtin",
            label="内置 UCI Online Retail",
            path=path,
            rfm_model="rules",
            frozen_clustering_supported=True,
        )
    directory = uploads_dir() / normalized
    manifest_path = directory / "manifest.json"
    database_file = directory / "retail.db"
    if not manifest_path.exists() or not database_file.exists():
        raise DatasetNotFoundError(f"找不到数据集：{normalized}，请重新上传或切回内置数据")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return DatasetRecord(
        dataset_id=normalized,
        dataset_kind="uploaded",
        label=str(manifest.get("label") or normalized),
        path=database_file,
        source_filename=manifest.get("source_filename"),
        source_sha256=manifest.get("source_sha256"),
        created_at=manifest.get("created_at"),
        rfm_model="rules",
        frozen_clustering_supported=False,
    )


@contextmanager
def dataset_context(dataset_id: str | None) -> Iterator[DatasetRecord]:
    """Resolve a dataset and bind all analytics calls in this context to it."""
    record = resolve_dataset(dataset_id)
    with use_database_path(record.dataset_id, record.path):
        yield record


def _summary_from_record(record: DatasetRecord, *, include_quality: bool = False) -> dict[str, Any]:
    status = database_status(record.path)
    meta = status["meta"]
    summary: dict[str, Any] = {
        "dataset_id": record.dataset_id,
        "dataset_kind": record.dataset_kind,
        "label": record.label,
        "ready": True,
        "row_count": int(meta.get("row_count") or 0),
        "date_min": (meta.get("date_min") or "")[:10],
        "date_max": (meta.get("date_max") or "")[:10],
        "country_count": int(meta.get("country_count") or 0),
        "customer_count": int(meta.get("customer_count") or 0),
        "rfm_reference_date": meta.get("rfm_reference_date") or "",
        "rfm_model": record.rfm_model,
        "frozen_clustering_supported": record.frozen_clustering_supported,
        "size_mb": status["size_mb"],
        "source_filename": record.source_filename,
        "source_sha256": record.source_sha256,
        "created_at": record.created_at,
    }
    checks = status["quality_checks"]
    summary["quality_passed"] = sum(1 for check in checks if check["passed"])
    summary["quality_total"] = len(checks)
    if include_quality:
        summary["quality_checks"] = checks
        summary["net_sales_gbp"] = float(meta.get("net_sales_gbp") or 0)
        summary["cancellation_value_gbp"] = float(meta.get("cancellation_value_gbp") or 0)
        summary["cancellation_rate"] = float(meta.get("cancellation_rate") or 0)
    return summary


def get_dataset_info(dataset_id: str | None = None, *, include_quality: bool = True) -> dict[str, Any]:
    return _summary_from_record(resolve_dataset(dataset_id), include_quality=include_quality)


def list_datasets() -> dict[str, Any]:
    items = [get_dataset_info(BUILTIN_DATASET_ID, include_quality=False)]
    root = uploads_dir()
    if root.exists():
        for manifest_path in sorted(root.glob("ds_*/manifest.json")):
            try:
                record = resolve_dataset(manifest_path.parent.name)
                items.append(_summary_from_record(record, include_quality=False))
            except (DatasetError, OSError, ValueError):
                continue
    return {"builtin_dataset_id": BUILTIN_DATASET_ID, "count": len(items), "datasets": items}


def _cleanup_directory(path: Path) -> None:
    if path.exists() and path.parent == uploads_dir():
        shutil.rmtree(path, ignore_errors=True)


def ingest_source_file(
    source_path: Path,
    *,
    original_filename: str | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Validate an uploaded retail file and atomically build an isolated SQLite DB.

    The uploaded dataset only supports the rule-based five-quintile RFM model.
    Legacy frozen K-Means/Ward labels remain exclusive to the built-in dataset.
    """
    from scripts.build_db import (  # Imported lazily to keep API startup light.
        build_rfm,
        load_source,
        prepare_sales,
        sha256_file,
        write_database,
    )

    display_name = Path(original_filename or source_path.name).name or "upload.xlsx"
    suffix = Path(display_name).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise DatasetValidationError("仅支持上传 .xlsx、.xlsm 或 .csv 格式的交易数据")
    if not source_path.exists() or source_path.stat().st_size == 0:
        raise DatasetValidationError("上传文件为空")
    max_bytes = max_upload_mb() * 1024 * 1024
    if source_path.stat().st_size > max_bytes:
        raise DatasetValidationError(f"上传文件超过限制：最大 {max_upload_mb()} MB")

    digest = sha256_file(source_path)
    dataset_id = "ds_" + digest[:16]
    root = uploads_dir()
    root.mkdir(parents=True, exist_ok=True)
    final_directory = root / dataset_id

    with _INGEST_LOCK:
        if (final_directory / "manifest.json").exists() and (final_directory / "retail.db").exists():
            result = get_dataset_info(dataset_id)
            result["reused"] = True
            return result

        temp_directory = root / f".building-{dataset_id}-{uuid.uuid4().hex[:8]}"
        temp_directory.mkdir(parents=True, exist_ok=False)
        try:
            stored_source = temp_directory / ("source" + suffix)
            shutil.copyfile(source_path, stored_source)
            try:
                raw = load_source(stored_source)
                if raw.empty:
                    raise DatasetValidationError("文件中没有交易记录")
                frame = prepare_sales(raw)
                rfm, _ = build_rfm(frame)
            except SystemExit as exc:
                raise DatasetValidationError(str(exc)) from exc
            except DatasetValidationError:
                raise
            except Exception as exc:
                raise DatasetValidationError(
                    f"文件解析失败：{type(exc).__name__}: {exc}"
                ) from exc

            clean_label = (label or Path(display_name).stem or dataset_id).strip()[:80]
            database_file = temp_directory / "retail.db"
            try:
                write_database(
                    frame,
                    rfm,
                    stored_source,
                    database_file,
                    digest,
                    dataset_id=dataset_id,
                    dataset_label=clean_label,
                    dataset_kind="uploaded",
                )
            except SystemExit as exc:
                raise DatasetValidationError(str(exc)) from exc
            status = database_status(database_file)
            manifest = {
                "dataset_id": dataset_id,
                "label": clean_label,
                "dataset_kind": "uploaded",
                "source_filename": display_name,
                "source_sha256": digest,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "rfm_model": "rules",
                "frozen_clustering_supported": False,
                "row_count": status["meta"]["row_count"],
                "date_min": status["meta"]["date_min"],
                "date_max": status["meta"]["date_max"],
            }
            (temp_directory / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if final_directory.exists():
                shutil.rmtree(temp_directory, ignore_errors=True)
                reused = True
            else:
                os.replace(temp_directory, final_directory)
                reused = False
        except Exception:
            _cleanup_directory(temp_directory)
            raise

        result = get_dataset_info(dataset_id)
        result["reused"] = reused
        return result
