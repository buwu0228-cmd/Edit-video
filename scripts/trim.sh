#!/usr/bin/env bash
# 裁剪片段：trim.sh <輸入> <開始時間> <結束時間> [輸出]
# 例：scripts/trim.sh input/a.mp4 00:00:05 00:00:20 output/a_cut.mp4
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
in="$1"; start="$2"; end="$3"
out="${4:-output/$(basename "${in%.*}")_trim.mp4}"
ffmpeg -y -ss "$start" -to "$end" -i "$in" -c:v libx264 -crf 20 -preset medium -c:a aac -b:a 192k "$out"
echo "已輸出：$out"
exit
}
