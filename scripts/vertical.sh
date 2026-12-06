#!/usr/bin/env bash
# 轉直式 9:16（1080x1920），模糊背景填滿：vertical.sh <輸入> [輸出]
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
in="$1"
out="${2:-output/$(basename "${in%.*}")_vertical.mp4}"
ffmpeg -y -i "$in" -filter_complex \
  "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[bg]; \
   [0:v]scale=1080:1920:force_original_aspect_ratio=decrease[fg]; \
   [bg][fg]overlay=(W-w)/2:(H-h)/2" \
  -c:v libx264 -crf 20 -preset medium -c:a aac -b:a 192k "$out"
echo "已輸出：$out"
exit
}
