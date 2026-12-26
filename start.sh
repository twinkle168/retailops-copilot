#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
if [ ! -f data/retail.db ]; then
  SOURCE="${RETAILOPS_SOURCE:-data/raw/Online Retail.xlsx}"
  if [ ! -f "$SOURCE" ]; then
    echo "Missing database. Put Online Retail.xlsx in data/raw/ or set RETAILOPS_SOURCE." >&2
    exit 1
  fi
  python scripts/build_db.py --source "$SOURCE"
fi
exec python -m uvicorn retailops.api:app --host 127.0.0.1 --port "${PORT:-8001}"

