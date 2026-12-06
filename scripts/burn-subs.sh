#!/usr/bin/env bash
# 燒錄字幕（SRT/ASS）：burn-subs.sh <輸入> <字幕檔> [輸出]
# 例：scripts/burn-subs.sh input/a.mp4 subtitles/a.srt
# 中文字型可用環境變數 FONT 指定，預設 Noto Sans CJK TC
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
in="$1"; sub="$2"
out="${3:-output/$(basename "${in%.*}")_sub.mp4}"
font="${FONT:-Noto Sans CJK TC}"
case "$sub" in
  *.ass) vf="ass='${sub}'" ;;
  *)     vf="subtitles='${sub}':force_style='FontName=${font},FontSize=18,Outline=2,MarginV=40'" ;;
esac
ffmpeg -y -i "$in" -vf "$vf" -c:v libx264 -crf "${ENC_CRF:-20}" -preset "${ENC_PRESET:-medium}" -c:a copy "$out"
echo "已輸出：$out"
exit
}
