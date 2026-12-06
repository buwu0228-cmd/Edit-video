#!/usr/bin/env bash
# MakeMyClip Editor：用非破壞式時間軸整理口說影片（剪靜音、剪重複句、字幕、轉直式、音量、匯出）
#
# 用法：
#   clip.sh clean <影片> [選項]    一鍵整理口說影片
#   clip.sh ui                     開啟瀏覽器時間軸編輯器（http://127.0.0.1:5573）
#   clip.sh doctor                 檢查 FFmpeg、字型、whisper.cpp 等設定
#   clip.sh <其他參數…>            直接轉給 clip 指令，例如：
#                                    clip.sh timeline show
#                                    clip.sh timeline undo
#                                    clip.sh timeline export output/a.fcpxml
#
# clean 的選項：
#   --captions          燒錄字幕（需要 whisper.cpp 與模型，見 README）
#   --retakes           剪掉重複講的句子，只留最後一次（同樣需要 whisper.cpp）
#   --language 代碼     語音語言，預設 zh；auto 為自動偵測
#   --sensitivity 0..1  剪靜音的敏感度，越高剪越多（預設 0.5）
#   --no-silence        不剪靜音
#   --vertical [比例]   轉成直式，預設 9:16，也可用 1:1、4:5
#   --x 0..1            轉直式時畫面取景的水平位置（0 左、0.5 中、1 右）
#   --loudness LUFS     音量標準化，例如 -14（YouTube／短影音）、-16（Podcast）
#   --format 格式       mp4（預設）、fcpxml（Final Cut Pro／DaVinci Resolve）、xmeml（Premiere Pro）
#   -o 輸出             輸出路徑（預設 output/<檔名>_clean.<副檔名>）
#
# 例：
#   scripts/clip.sh clean input/talk.mp4
#   scripts/clip.sh clean input/talk.mp4 --captions --retakes --vertical --loudness -14
#   scripts/clip.sh clean input/talk.mp4 --format fcpxml
#
# 時間軸與工作檔存在專案的 .makemyclip/ 資料夾；clean 之後可以用
# `clip.sh timeline undo`、`clip.sh ui` 繼續手動調整，再重新匯出。
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="0.6.2"
export MAKEMYCLIP_WORKSPACE="${MAKEMYCLIP_WORKSPACE:-$ROOT/.makemyclip}"
# 沒有指定 whisper.cpp 模型時，使用 setup.sh 下載到 models/ 的模型
if [ -z "${MAKEMYCLIP_WHISPER_MODEL:-}" ]; then
  for m in "$ROOT"/models/ggml-*.bin; do [ -f "$m" ] && export MAKEMYCLIP_WHISPER_MODEL="$m" && break; done
fi

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }

command -v node >/dev/null || die "需要 Node.js（MakeMyClip 需要 Node 24 以上）"
# MakeMyClip 需要 Node 24 以上；版本不夠時，由 npx 暫時下載 Node 24 來執行
if [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 24 ]; then
  CLIP=(npx -y "@makemyclip/editor@${VERSION}")
else
  CLIP=(npx -y -p node@24 -p "@makemyclip/editor@${VERSION}" clip)
fi
clip() { "${CLIP[@]}" "$@" 2> >(grep -v -E 'npm warn|^\s*(package|required|current):|^\s*\}?$' >&2); }

# 從 JSON 輸出取出欄位
json_get() { node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{const v=JSON.parse(s);console.log(eval("v."+process.argv[1]))})' "$1"; }
# 列出主軌上所有影片片段的 id（剪過之後片段會被分成好幾段）
media_clips() { clip timeline show | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>{for(const t of JSON.parse(s).tracks)for(const c of t.clips)if(c.kind==="media")console.log(c.id)})'; }

cmd="${1:-}"; [ -n "$cmd" ] || usage

case "$cmd" in
  -h|--help|help) usage ;;

  ui|doctor)
    shift
    mkdir -p "$MAKEMYCLIP_WORKSPACE"
    echo "工作資料夾：$MAKEMYCLIP_WORKSPACE" >&2
    exec "${CLIP[@]}" "$cmd" "$@"
    ;;

  clean)
    shift
    [ $# -ge 1 ] || usage
    in="$1"; shift
    [ -f "$in" ] || die "找不到檔案：$in"
    captions=0 retakes=0 silence=1 language="zh" sensitivity="" vertical="" x="" loudness="" format="mp4" out=""
    while [ $# -gt 0 ]; do
      case "$1" in
        --captions) captions=1; shift ;;
        --retakes) retakes=1; shift ;;
        --no-silence) silence=0; shift ;;
        --language) language="$2"; shift 2 ;;
        --sensitivity) sensitivity="$2"; shift 2 ;;
        --vertical)
          if [ $# -ge 2 ] && [[ "$2" =~ ^[0-9]+:[0-9]+$ ]]; then vertical="$2"; shift 2; else vertical="9:16"; shift; fi ;;
        --x) x="$2"; shift 2 ;;
        --loudness) loudness="$2"; shift 2 ;;
        --format) format="$2"; shift 2 ;;
        -o) out="$2"; shift 2 ;;
        *) usage ;;
      esac
    done
    case "$format" in
      mp4) ext=mp4 ;;
      fcpxml) ext=fcpxml ;;
      xmeml) ext=xml ;;
      *) die "不支援的格式：${format}（可用 mp4、fcpxml、xmeml）" ;;
    esac
    [ -z "$vertical" ] || [ "$format" = mp4 ] || die "轉直式之後只能匯出 mp4"
    if [ $((captions + retakes)) -gt 0 ] && [ -z "${MAKEMYCLIP_WHISPER_MODEL:-}" ]; then
      die "字幕與剪重複句需要 whisper.cpp 模型：執行 scripts/setup.sh --whisper-cpp，或設定 MAKEMYCLIP_WHISPER_MODEL（見 README）"
    fi
    out="${out:-output/$(basename "${in%.*}")_clean.${ext}}"
    case "$out" in /*) ;; *) out="$PWD/$out" ;; esac
    mkdir -p "$(dirname "$out")" "$MAKEMYCLIP_WORKSPACE"

    echo "▶ 建立新時間軸" >&2
    clip timeline new >/dev/null
    id="$(clip timeline add-media "$(cd "$(dirname "$in")" && pwd)/$(basename "$in")" | json_get clipId)"

    if [ $((captions + retakes)) -gt 0 ]; then
      echo "▶ 聽寫（whisper.cpp，語言：${language}）" >&2
      clip timeline transcribe "$id" --language "$language" >/dev/null
    fi
    if [ "$retakes" -eq 1 ]; then
      echo "▶ 剪掉重複的句子" >&2
      clip timeline remove-retakes "$id" >/dev/null
    fi
    if [ "$silence" -eq 1 ]; then
      echo "▶ 剪掉靜音" >&2
      sens=(); [ -n "$sensitivity" ] && sens=(--sensitivity "$sensitivity")
      for c in $(media_clips); do
        removed="$(clip timeline silence "$c" ${sens[@]+"${sens[@]}"} | json_get 'removedSec ?? 0')"
        echo "  ${c}：剪掉 ${removed} 秒" >&2
      done
    fi
    if [ "$captions" -eq 1 ]; then
      echo "▶ 加上字幕" >&2
      clip timeline captions >/dev/null
    fi
    if [ -n "$vertical" ]; then
      echo "▶ 轉成 $vertical" >&2
      xo=(); [ -n "$x" ] && xo=(--x "$x")
      clip timeline reframe "$vertical" ${xo[@]+"${xo[@]}"} >/dev/null
    fi
    if [ -n "$loudness" ]; then
      echo "▶ 音量標準化到 $loudness LUFS" >&2
      clip timeline loudness "$loudness" >/dev/null
    fi

    echo "▶ 匯出" >&2
    clip timeline export "$out" --format "$format" >/dev/null
    echo "已輸出：$out"
    echo "（可用 scripts/clip.sh ui 打開時間軸繼續調整）" >&2
    ;;

  *)
    mkdir -p "$MAKEMYCLIP_WORKSPACE"
    exec "${CLIP[@]}" "$@"
    ;;
esac
exit
}
