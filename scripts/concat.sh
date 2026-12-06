#!/usr/bin/env bash
# 拼接多支影片：concat.sh <輸出> <影片1> <影片2> ...
# 例：scripts/concat.sh output/merged.mp4 input/a.mp4 input/b.mp4
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
out="$1"; shift
list="$(mktemp)"
trap 'rm -f "$list"' EXIT
for f in "$@"; do printf "file '%s'\n" "$(cd "$(dirname "$f")" && pwd)/$(basename "$f")" >> "$list"; done
# 重新編碼以容許不同來源的影片拼接
ffmpeg -y -f concat -safe 0 -i "$list" -c:v libx264 -crf 20 -preset medium -c:a aac -b:a 192k "$out"
echo "已輸出：$out"
exit
}
