from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def agent():
    from retailops.agent import RetailOpsAgent

    return RetailOpsAgent()


@pytest.fixture(scope="session")
def gold():
    path = ROOT / "eval" / "gold.json"
    return json.loads(path.read_text(encoding="utf-8"))

