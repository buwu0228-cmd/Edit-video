#!/usr/bin/env bash
# 調整音量：volume.sh <輸入> <倍率> [輸出]
# 例：scripts/volume.sh input/a.mp4 1.5   （放大 1.5 倍；0.5 為減半）
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）
in="$1"; vol="$2"
out="${3:-output/$(basename "${in%.*}")_vol.mp4}"
ffmpeg -y -i "$in" -c:v copy -af "volume=${vol}" -c:a aac -b:a 192k "$out"
echo "已輸出：$out"
exit
}
