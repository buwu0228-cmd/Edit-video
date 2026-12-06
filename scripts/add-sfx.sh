#!/usr/bin/env bash
# 在指定的時間點疊上音效（影像不重新編碼）
#
# 用法：add-sfx.sh <影片> <音效> <輸出> [-v 音量] 秒數 [秒數…]
#   -v 音量   音效音量倍數，預設 0.5（約 -6 dB，不蓋過人聲）
#
# 例：add-sfx.sh in.mp4 assets/sfx/library/builtin-whoosh.wav out.mp4 12.3 45.0 80.2
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
[ $# -ge 4 ] || usage
in="$1" sfx="$2" out="$3"; shift 3
vol=0.5
if [ "$1" = "-v" ]; then vol="$2"; shift 2; fi
[ -f "$in" ] || { echo "錯誤：找不到影片 $in" >&2; exit 1; }
[ -f "$sfx" ] || { echo "錯誤：找不到音效 $sfx" >&2; exit 1; }
[ $# -ge 1 ] || { echo "錯誤：沒有時間點" >&2; exit 1; }

n=$#
graph="[1:a]aformat=sample_rates=48000:channel_layouts=stereo,volume=${vol},asplit=${n}"
for i in $(seq 0 $((n - 1))); do graph+="[s$i]"; done
graph+=";"
mix="[0:a]aformat=sample_rates=48000:channel_layouts=stereo[main];[main]"
i=0
for t in "$@"; do
  [[ "$t" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "錯誤：時間格式不正確：$t" >&2; exit 1; }
  ms="$(awk -v t="$t" 'BEGIN{printf "%d", t*1000}')"
  graph+="[s$i]adelay=${ms}:all=1[d$i];"
  mix+="[d$i]"
  i=$((i + 1))
done
graph+="${mix}amix=inputs=$((n + 1)):duration=first:normalize=0:dropout_transition=0,alimiter=limit=0.97[a]"

ffmpeg -hide_banner -y -i "$in" -i "$sfx" -filter_complex "$graph" \
  -map 0:v -map "[a]" -c:v copy -c:a aac -b:a 192k -movflags +faststart "$out"
echo "已輸出：${out}（$n 個音效）" >&2
exit
}
