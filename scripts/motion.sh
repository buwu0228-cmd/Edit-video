#!/usr/bin/env bash
# HyperFrames 動態設計：渲染片頭、人名條、片尾，並合成到影片上
#
# 用法：
#   motion.sh intro       [--title 文字] [--subtitle 文字] [--accent 色碼] [--bg 色碼] [-o 輸出.mp4]
#   motion.sh lower-third [--name 文字] [--role 文字] [--accent 色碼] [-o 輸出.mov]
#   motion.sh end-card    [--headline 文字] [--cta 文字] [--accent 色碼] [--bg 色碼] [-o 輸出.mp4]
#   motion.sh overlay     <影片> <人名條.mov> [--at 秒數] [-o 輸出.mp4]
#   motion.sh bookend     <影片> [--intro 片頭.mp4] [--end 片尾.mp4] [-o 輸出.mp4]
#   motion.sh preview     # 開啟 HyperFrames Studio 預覽、調整模板
#
# 例：
#   scripts/motion.sh intro --title "三分鐘學會剪片" --subtitle "新手入門第一集"
#   scripts/motion.sh lower-third --name "林小美" --role "資深剪輯師"
#   scripts/motion.sh overlay input/a.mp4 output/lower-third.mov --at 3
#   scripts/motion.sh bookend input/a.mp4 --intro output/intro.mp4 --end output/end-card.mp4
#
# 色碼例如 "#ff5a36"。片頭、片尾為 1920x1080；bookend 會自動縮放成影片的解析度（加黑邊）。
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MOTION="$ROOT/motion"
HF=(npx --yes hyperframes@0.10.15)

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }
abspath() { case "$1" in /*) echo "$1" ;; *) echo "$PWD/$1" ;; esac; }

# 把 key value ... 組成 JSON（交給 node 處理跳脫字元）
to_json() { node -e 'const a=process.argv.slice(1),o={};for(let i=0;i<a.length;i+=2)if(a[i+1]!=="")o[a[i]]=a[i+1];console.log(JSON.stringify(o))' "$@"; }

# render <模板> <格式> <輸出> <變數 JSON>
render() {
  local comp="$1" fmt="$2" out="$3" vars="$4"
  command -v node >/dev/null || die "需要 Node.js 22 以上"
  mkdir -p "$(dirname "$out")"
  (cd "$MOTION" && "${HF[@]}" render -c "compositions/${comp}.html" --format "$fmt" -o "$out" --quiet --variables "$vars")
}

# 為沒有聲音的片頭／片尾加上靜音音軌，之後才能和影片拼接
add_silence() {
  local f="$1" tmp="${1%.*}.tmp.mp4"
  ffmpeg -loglevel error -y -i "$f" -f lavfi -i anullsrc=r=48000:cl=stereo -shortest \
    -c:v copy -c:a aac -b:a 192k "$tmp"
  mv "$tmp" "$f"
}

has_audio() { [ -n "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1")" ]; }

cmd="${1:-}"; [ -n "$cmd" ] || usage; shift

case "$cmd" in
  intro|end-card|lower-third)
    title="" subtitle="" name="" role="" headline="" cta="" accent="" bg="" out=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --title) title="$2"; shift 2 ;;
        --subtitle) subtitle="$2"; shift 2 ;;
        --name) name="$2"; shift 2 ;;
        --role) role="$2"; shift 2 ;;
        --headline) headline="$2"; shift 2 ;;
        --cta) cta="$2"; shift 2 ;;
        --accent) accent="$2"; shift 2 ;;
        --bg) bg="$2"; shift 2 ;;
        -o) out="$2"; shift 2 ;;
        *) usage ;;
      esac
    done
    case "$cmd" in
      intro)
        out="$(abspath "${out:-output/intro.mp4}")"
        render intro mp4 "$out" "$(to_json title "$title" subtitle "$subtitle" accent "$accent" background "$bg")"
        add_silence "$out" ;;
      end-card)
        out="$(abspath "${out:-output/end-card.mp4}")"
        render end-card mp4 "$out" "$(to_json headline "$headline" cta "$cta" accent "$accent" background "$bg")"
        add_silence "$out" ;;
      lower-third)
        # MOV（ProRes 4444）保留透明背景，可直接疊加或匯入剪輯軟體
        out="$(abspath "${out:-output/lower-third.mov}")"
        render lower-third mov "$out" "$(to_json name "$name" role "$role" accent "$accent")" ;;
    esac
    echo "已輸出：$out"
    ;;

  overlay)
    [ $# -ge 2 ] || usage
    video="$1"; ov="$2"; shift 2
    at=0; out=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --at) at="$2"; shift 2 ;;
        -o) out="$2"; shift 2 ;;
        *) usage ;;
      esac
    done
    out="${out:-output/$(basename "${video%.*}")_overlay.mp4}"
    mkdir -p "$(dirname "$out")"
    # 疊加層縮放到影片寬度並貼齊底部，從第 --at 秒開始出現
    ffmpeg -y -i "$video" -itsoffset "$at" -i "$ov" -filter_complex \
      "[1:v][0:v]scale2ref=w=main_w:h=main_w*9/16[ov][base];[base][ov]overlay=x=0:y=main_h-overlay_h:eof_action=pass:format=auto,format=yuv420p" \
      -c:v libx264 -crf "${ENC_CRF:-20}" -preset "${ENC_PRESET:-medium}" -c:a copy "$out"
    echo "已輸出：$out"
    ;;

  bookend)
    [ $# -ge 1 ] || usage
    video="$1"; shift
    intro="" end="" out=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --intro) intro="$2"; shift 2 ;;
        --end) end="$2"; shift 2 ;;
        -o) out="$2"; shift 2 ;;
        *) usage ;;
      esac
    done
    [ -n "$intro$end" ] || die "請至少指定 --intro 或 --end"
    has_audio "$video" || die "主影片沒有音軌，請先用 volume.sh 或 ffmpeg 加上音軌"
    out="${out:-output/$(basename "${video%.*}")_bookend.mp4}"
    mkdir -p "$(dirname "$out")"

    IFS=x read -r W H < <(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0:s=x "$video")
    fps="$(ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate -of csv=p=0 "$video")"
    inputs=(); parts=(); filters=""; n=0
    for f in "$intro" "$video" "$end"; do
      [ -n "$f" ] || continue
      has_audio "$f" || die "$f 沒有音軌（片頭片尾請用本腳本重新產生）"
      inputs+=(-i "$f")
      filters+="[$n:v]scale=${W}:${H}:force_original_aspect_ratio=decrease,pad=${W}:${H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=${fps},format=yuv420p[v$n];"
      filters+="[$n:a]aresample=48000,aformat=channel_layouts=stereo[a$n];"
      parts+=("[v$n][a$n]")
      n=$((n + 1))
    done
    filters+="$(printf '%s' "${parts[@]}")concat=n=${n}:v=1:a=1[v][a]"
    ffmpeg -y "${inputs[@]}" -filter_complex "$filters" -map "[v]" -map "[a]" \
      -c:v libx264 -crf "${ENC_CRF:-20}" -preset "${ENC_PRESET:-medium}" -c:a aac -b:a 192k "$out"
    echo "已輸出：$out"
    ;;

  preview)
    cd "$MOTION" && exec "${HF[@]}" preview
    ;;

  *) usage ;;
esac
exit
}
