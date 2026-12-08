#!/usr/bin/env bash
# 一鍵自動字幕：Whisper 聽寫 → 產生 SRT → 燒錄進影片
# auto-subtitle.sh <輸入影片> [模型] [輸出]
# 例：scripts/auto-subtitle.sh input/a.mp4 medium
# 詞彙表：GLOSSARY=詞彙表.txt scripts/auto-subtitle.sh input/a.mp4
# 想先校對字幕再燒錄，請分開執行 transcribe.py 與 burn-subs.sh
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
in="$1"
model="${2:-large-v3-turbo}"
name="$(basename "${in%.*}")"
srt="subtitles/${name}.srt"
out="${3:-output/${name}_sub.mp4}"
dir="$(cd "$(dirname "$0")" && pwd)"
# 優先使用 setup.sh 建立的 .venv
VENV="$(cd "$(dirname "$0")/.." && pwd)/.venv"
if [ -x "$VENV/bin/python" ]; then PY="${PYTHON:-$VENV/bin/python}"; else PY="${PYTHON:-python3}"; fi

"$PY" "$dir/transcribe.py" "$in" --model "$model" ${GLOSSARY:+--glossary "$GLOSSARY"} --out "$srt"
"$dir/burn-subs.sh" "$in" "$srt" "$out"
exit
}
