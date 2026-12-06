#!/usr/bin/env bash
# 去除聲音雜音（底噪、嘶聲、冷氣聲等），畫面不重新編碼
#
# 用法：denoise.sh [-l 強度] <輸入影片> [-o 輸出]
#   -l light    只做頻譜降噪，聲音本身不變（雜音較小時）
#   -l medium   人聲處理：濾低頻、去齒音、降噪、輕度壓縮（預設）
#   -l strong   medium 再加一次降噪（雜音很明顯時；可能有些悶）
#   -o 輸出     預設 output/<檔名>_denoise.mp4
#
# 例：
#   scripts/denoise.sh input/talk.mp4
#   scripts/denoise.sh -l strong input/talk.mp4 -o output/clean.mp4
#
# 底層使用 ffmpeg-skill 的 audio.py（FFmpeg afftdn 降噪）。
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

DIR="$(cd "$(dirname "$0")" && pwd)"
usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }

level="medium" in="" out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -l) level="$2"; shift 2 ;;
    -o) out="$2"; shift 2 ;;
    -h|--help) usage ;;
    -*) usage ;;
    *) [ -z "$in" ] || usage; in="$1"; shift ;;
  esac
done
[ -n "$in" ] || usage
[ -f "$in" ] || die "找不到檔案：${in}"
[ -n "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$in")" ] || die "影片沒有聲音軌：${in}"
out="${out:-output/$(basename "${in%.*}")_denoise.mp4}"
mkdir -p "$(dirname "$out")"

# 只顯示 audio.py 的重點訊息，不顯示完整 ffmpeg 指令
ffaudio() { "$DIR/ff.sh" audio "$@" --overwrite 2> >(grep -v '^\$ ' >&2) >/dev/null; }

case "$level" in
  light)  ffaudio "$in" --denoise -o "$out" ;;
  medium) ffaudio "$in" --voice medium -o "$out" ;;
  strong)
    tmp="$(dirname "$out")/.$(basename "${out%.*}").voice.mp4"
    trap 'rm -f "$tmp"' EXIT
    ffaudio "$in" --voice medium -o "$tmp"
    ffaudio "$tmp" --denoise -o "$out" ;;
  *) die "不認得的強度：${level}（可用 light、medium、strong）" ;;
esac
echo "已輸出：${out}"
exit
}
