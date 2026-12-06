#!/usr/bin/env bash
# 開啟網頁介面：在瀏覽器裡放影片、勾選要做的事、看進度、修改換頁時間與字幕
#
# 用法：web.sh [--port 埠號] [--no-open]
#   --port 埠號   預設 8765
#   --no-open     不要自動打開瀏覽器
#
# 例：
#   scripts/web.sh
#   scripts/web.sh --port 9000
#
# 只有這台電腦連得到（127.0.0.1），影片不會上傳到網路。按 Ctrl+C 結束。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }

port=8765 open=(--open)
while [ $# -gt 0 ]; do
  case "$1" in
    --port) port="$2"; shift 2 ;;
    --no-open) open=(); shift ;;
    -h|--help) usage ;;
    *) usage ;;
  esac
done
if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
cd "$ROOT"
exec "$PY" web/server.py --port "$port" ${open[@]+"${open[@]}"}
