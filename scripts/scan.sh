#!/usr/bin/env bash
# 掃毒：scripts/scan.sh <檔案>...（說明見 scripts/scan.py）
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
exec "$PY" "$ROOT/scripts/scan.py" "$@"
