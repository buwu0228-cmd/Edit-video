#!/usr/bin/env bash
# 用 Auto-Editor 自動剪掉靜音片段
#
# 用法：cut-silence.sh [選項] <輸入影片>
#   -t 門檻     音量低於多少算靜音，例如 4%、0.04（預設 4%）
#   -m 留白     保留在說話前後的秒數，例如 0.2s、0.3s,0.5s（前,後）（預設 0.2s）
#   -e 匯出     匯出剪輯軟體專案而不是影片：
#               premiere / resolve / final-cut-pro / shotcut / kdenlive
#   -s 倍速     靜音片段改為加速播放而不是剪掉，例如 4（4 倍速）
#   -p          只預覽會剪掉多少，不輸出檔案
#   -o 輸出     輸出路徑（預設 output/<檔名>_cut.mp4，匯出專案時副檔名自動決定）
#
# 例：
#   scripts/cut-silence.sh input/a.mp4
#   scripts/cut-silence.sh -t 3% -m 0.3s input/a.mp4
#   scripts/cut-silence.sh -e premiere input/a.mp4
#   scripts/cut-silence.sh -p input/a.mp4
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }

threshold="4%"; margin="0.2s"; export_to=""; speed=""; preview=0; out=""
while getopts "t:m:e:s:po:h" opt; do
  case "$opt" in
    t) threshold="$OPTARG" ;;
    m) margin="$OPTARG" ;;
    e) export_to="$OPTARG" ;;
    s) speed="$OPTARG" ;;
    p) preview=1 ;;
    o) out="$OPTARG" ;;
    *) usage ;;
  esac
done
shift $((OPTIND - 1))
[ $# -eq 1 ] || usage
in="$1"

# 優先使用 setup.sh 建立的 .venv
VENV="$(cd "$(dirname "$0")/.." && pwd)/.venv"
if [ -x "$VENV/bin/auto-editor" ]; then AE="${AUTO_EDITOR:-$VENV/bin/auto-editor}"; else AE="${AUTO_EDITOR:-auto-editor}"; fi
if ! command -v "$AE" >/dev/null 2>&1; then
  echo "找不到 auto-editor，請先執行：scripts/setup.sh（或 pip install auto-editor）" >&2
  exit 1
fi

args=("$in" --edit "audio:threshold=${threshold}" --margin "$margin" --no-open --progress "${AE_PROGRESS:-modern}")
[ -n "$speed" ] && args+=(--when-silent "speed:${speed}")

if [ "$preview" -eq 1 ]; then
  exec "$AE" "${args[@]}" --preview
fi

name="$(basename "${in%.*}")"
mkdir -p output
if [ -n "$export_to" ]; then
  args+=(--export "$export_to")
  out="${out:-output/${name}_cut}"
else
  out="${out:-output/${name}_cut.mp4}"
fi

"$AE" "${args[@]}" -o "$out"
echo "已輸出：$(ls -1t "$out"* 2>/dev/null | head -1)"
exit
}
