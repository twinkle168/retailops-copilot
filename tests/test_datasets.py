from __future__ import annotations

import io
import json
from datetime import datetime, timedelta

import pandas as pd
from fastapi.testclient import TestClient

from mcp_server.server import handle_message
from retailops.api import app
from retailops.tools import TOOL_DEFINITIONS


client = TestClient(app)


def _synthetic_sales() -> pd.DataFrame:
    rows: list[dict] = []
    start = datetime(2024, 1, 5, 10, 0, 0)
    countries = ["United Kingdom", "France", "Germany"]
    for index in range(20):
        customer_id = 9000 + index
        country = countries[index % len(countries)]
        order_count = 1 + (index % 5)
        for order_index in range(order_count):
            day_offset = (index * 4 + order_index * 12) % 78
            quantity = 2 + order_index + (index % 4)
            unit_price = round(12.5 + index * 1.25 + order_index * 3.0, 2)
            rows.append(
                {
                    "InvoiceNo": f"NEW-{index:02d}-{order_index}",
                    "StockCode": f"SKU{index % 7:02d}",
                    "Description": f"Demo product {index % 7}",
                    "Quantity": quantity,
                    "InvoiceDate": start + timedelta(days=day_offset),
                    "UnitPrice": unit_price,
                    "CustomerID": customer_id,
                    "Country": country,
                }
            )
    # Guarantee coverage in the final month and provide cancellation/refund rows.
    rows.append(
        {
            "InvoiceNo": "NEW-LATE",
            "StockCode": "SKU99",
            "Description": "Late March item",
            "Quantity": 8,
            "InvoiceDate": datetime(2024, 3, 25, 16, 0, 0),
            "UnitPrice": 20.0,
            "CustomerID": 9000,
            "Country": "United Kingdom",
        }
    )
    for index, quantity in enumerate((-2, -1, -3)):
        rows.append(
            {
                "InvoiceNo": f"C-NEW-{index}",
                "StockCode": f"SKU{index:02d}",
                "Description": f"Demo product {index}",
                "Quantity": quantity,
                "InvoiceDate": datetime(2024, 2, 10 + index, 9, 0, 0),
                "UnitPrice": 15.0 + index,
                "CustomerID": 9000 + index,
                "Country": countries[index],
            }
        )
    return pd.DataFrame(rows)


def _expected_net_sales(frame: pd.DataFrame, country: str | None = None) -> float:
    work = frame.copy()
    work["InvoiceNo"] = work["InvoiceNo"].astype(str).str.strip()
    work["is_duplicate_surplus"] = work.duplicated(
        subset=[
            "InvoiceNo", "StockCode", "Description", "Quantity", "InvoiceDate",
            "UnitPrice", "CustomerID", "Country",
        ],
        keep="first",
    )
    is_cancel = work["InvoiceNo"].str.upper().str.startswith("C")
    valid = (~is_cancel) & (~work["is_duplicate_surplus"]) & (work["Quantity"] > 0) & (work["UnitPrice"] > 0)
    filtered = work[valid]
    if country:
        filtered = filtered[filtered["Country"] == country]
    return round(float((filtered["Quantity"] * filtered["UnitPrice"]).sum()), 2)


def test_upload_new_document_builds_isolated_dataset_and_tools_use_it(tmp_path, monkeypatch):
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("RETAILOPS_UPLOADS_DIR", str(uploads))

    frame = _synthetic_sales()
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False, engine="openpyxl")
    content = buffer.getvalue()

    response = client.post(
        "/datasets/upload",
        files={
            "file": (
                "new_sales_2024.xlsx",
                content,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        data={"label": "2024 测试账本"},
    )
    assert response.status_code == 200, response.text
    upload = response.json()
    dataset_id = upload["dataset_id"]
    assert dataset_id.startswith("ds_") and len(dataset_id) == 19
    assert upload["label"] == "2024 测试账本"
    assert upload["dataset_kind"] == "uploaded"
    assert upload["row_count"] == len(frame)
    assert upload["date_min"].startswith("2024-01-")
    assert upload["date_max"].startswith("2024-03-")
    assert upload["rfm_model"] == "rules"
    assert upload["frozen_clustering_supported"] is False
    assert upload["quality_passed"] == upload["quality_total"] == 7
    assert upload["reused"] is False

    expected = _expected_net_sales(frame, "United Kingdom")
    query_payload = {
        "start_date": "2024-01-01",
        "end_date": "2024-03-31",
        "group_by": "country",
        "country": "United Kingdom",
        "top_k": 1,
    }
    uploaded_query = client.post(
        "/tools/query-sales-trend",
        json={**query_payload, "dataset_id": dataset_id},
    )
    assert uploaded_query.status_code == 200, uploaded_query.text
    assert uploaded_query.json()["rows"][0]["value"] == expected

    # Without dataset_id the request still hits the built-in dataset and rejects the 2024 range.
    builtin_miss = client.post("/tools/query-sales-trend", json=query_payload)
    assert builtin_miss.status_code == 422
    assert "不在数据覆盖期" in builtin_miss.json()["detail"]

    builtin_ok = client.post(
        "/tools/query-sales-trend",
        json={
            "start_date": "2011-10-01",
            "end_date": "2011-10-31",
            "group_by": "country",
            "country": "United Kingdom",
            "top_k": 1,
        },
    )
    assert builtin_ok.status_code == 200
    assert builtin_ok.json()["rows"][0]["value"] == 935404.14

    info = client.get(f"/datasets/{dataset_id}")
    assert info.status_code == 200
    assert info.json()["source_filename"] == "new_sales_2024.xlsx"
    assert info.json()["quality_total"] == 7

    rules = client.post(
        "/tools/run-rfm",
        json={"dataset_id": dataset_id, "model": "rules"},
    )
    assert rules.status_code == 200, rules.text
    assert rules.json()["segmentation_model"] == "rules"
    kmeans = client.post(
        "/tools/run-rfm",
        json={"dataset_id": dataset_id, "model": "kmeans"},
    )
    assert kmeans.status_code == 422
    assert "只属于内置原始数据" in kmeans.json()["detail"]

    # Re-uploading identical content is idempotent.
    repeated = client.post(
        "/datasets/upload",
        files={"file": ("copy.xlsx", content, "application/octet-stream")},
    )
    assert repeated.status_code == 200
    assert repeated.json()["dataset_id"] == dataset_id
    assert repeated.json()["reused"] is True


def test_upload_rejects_invalid_schema_without_registering_dataset(tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILOPS_UPLOADS_DIR", str(tmp_path / "uploads"))
    bad = pd.DataFrame(
        [{"InvoiceNo": "A1", "Quantity": 1, "InvoiceDate": "2024-01-01", "UnitPrice": 9.9}]
    )
    content = bad.to_csv(index=False).encode("utf-8-sig")
    response = client.post(
        "/datasets/upload",
        files={"file": ("broken.csv", content, "text/csv")},
    )
    assert response.status_code == 422
    assert "缺少字段" in response.json()["detail"]
    assert client.get("/datasets").json()["count"] == 1


def test_mcp_and_tool_schemas_accept_dataset_id(tmp_path, monkeypatch):
    monkeypatch.setenv("RETAILOPS_UPLOADS_DIR", str(tmp_path / "uploads"))
    frame = _synthetic_sales()
    content = frame.to_csv(index=False).encode("utf-8-sig")
    upload = client.post(
        "/datasets/upload",
        files={"file": ("new_sales_2024.csv", content, "text/csv")},
    ).json()
    dataset_id = upload["dataset_id"]

    for tool in TOOL_DEFINITIONS:
        assert "dataset_id" in tool["inputSchema"]["properties"]

    called = handle_message(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {
                "name": "query_sales_trend",
                "arguments": {
                    "dataset_id": dataset_id,
                    "start_date": "2024-01-01",
                    "end_date": "2024-03-31",
                    "group_by": "country",
                    "country": "United Kingdom",
                    "top_k": 1,
                },
            },
        }
    )
    payload = json.loads(called["result"]["content"][0]["text"])
    assert called["result"]["isError"] is False
    assert payload["rows"][0]["value"] == _expected_net_sales(frame, "United Kingdom")
