#!/usr/bin/env bash
# ffmpeg-skill：41 個附驗證的 FFmpeg 工具（檢查規格、平台輸出、截圖檢視、各種剪輯）
#
# 用法：
#   ff.sh install                       安裝／更新 ffmpeg-skill 到本專案（.claude/skills/ffmpeg-skill）
#   ff.sh doctor                        檢查這台電腦的 FFmpeg 能力
#   ff.sh list                          列出所有工具與說明
#   ff.sh probe <影片>                  一行看懂影片規格（長度、解析度、fps、音訊）
#   ff.sh deliver <影片> <平台…> [選項]  輸出成各平台規格並自動檢查
#   ff.sh check <影片> <平台>           檢查影片是否符合平台規格（PASS/WARN/FAIL）
#   ff.sh look <影片> [-o 圖片]         產生縮圖總覽（contact sheet）
#   ff.sh <工具> [參數…]                直接執行任一工具，例如：
#                                         ff.sh silence input/a.mp4 --threshold -40
#                                         ff.sh fit input/a.mp4 --aspect 9:16 --fit blur
#                                         ff.sh loudness input/a.mp4 -I -16
#                                       各工具說明：ff.sh <工具> --help
#
# 平台：youtube、shorts、reels、tiktok、x、linkedin、facebook、prores（剪輯母帶）
# deliver 的選項：
#   --fit pad|crop      比例不同時：pad 加黑邊（預設）、crop 裁切填滿
#   --blur              比例不同時用模糊畫面當背景（代替黑邊）
#   -d 資料夾           輸出資料夾（預設 output/）
#   --reencode          一律重新編碼畫面（預設：影片已符合平台規格時，畫面直接複製、只校正音量）
#
# 例：
#   scripts/ff.sh deliver input/a.mp4 youtube shorts reels
#   scripts/ff.sh deliver input/a.mp4 tiktok --fit crop
set -euo pipefail
{ # 先讀完整支腳本再執行（處理中更新程式也不會出錯）

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="4.40.8"
SKILL="$ROOT/.claude/skills/ffmpeg-skill"
TOOLS="$SKILL/scripts"

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }

install_skill() {
  command -v node >/dev/null || die "安裝需要 Node.js 16 以上"
  (cd "$ROOT" && npx -y "ffmpeg-skill@${VERSION}" --project)
}

ensure() {
  command -v python3 >/dev/null || die "需要 Python 3.10 以上"
  if [ ! -f "$TOOLS/probe.py" ]; then
    echo "第一次使用，安裝 ffmpeg-skill $VERSION 到 .claude/skills/ffmpeg-skill …" >&2
    install_skill >&2
  fi
}

tool() { local t="$1"; shift; [ -f "$TOOLS/$t.py" ] || die "沒有這個工具：${t}（用 ff.sh list 查看）"; python3 "$TOOLS/$t.py" "$@"; }

# 影片的畫面已經符合平台規格（不看音量），而且尺寸就是平台輸出的尺寸嗎？是的話不用重新編碼畫面
video_ok_for() { # 影片 平台
  python3 "$TOOLS/check.py" "$1" --platform "$2" --no-loudness --json 2>/dev/null | python3 -c '
import json, sys
sys.path.insert(0, sys.argv[1])
from _platforms import PLATFORMS  # system-python: ok（ffmpeg-skill 的模組，只用內建模組）
fr = PLATFORMS[sys.argv[2]]["frame"]
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(1)
rows = {c["check"]: c for c in d.get("checks", [])}
fails = [k for k, c in rows.items() if c.get("status") == "FAIL"]
size = (rows.get("resolution") or {}).get("value")
sys.exit(0 if d.get("status") == "completed" and not fails and "audio" in rows and "video codec" in rows
         and size == "%dx%d" % (fr["w"], fr["h"]) else 1)' "$TOOLS" "$2"
}
# 平台的音量規格（LUFS、true peak）
loudness_spec() {
  python3 -c "import sys; sys.path.insert(0, sys.argv[1]); from _platforms import PLATFORMS; s = PLATFORMS[sys.argv[2]]['spec']; print(s['lufs'], s['tp'])" "$TOOLS" "$1"  # system-python: ok（_platforms 是 ffmpeg-skill 的模組，只用內建模組）
}

# 平台名稱 → export.py preset 與 check.py platform
preset_for() {
  case "$1" in
    youtube|yt) echo youtube ;;
    shorts|youtube-shorts|yt-shorts) echo shorts ;;
    reels|instagram|ig) echo reels ;;
    tiktok) echo tiktok ;;
    x|twitter) echo x ;;
    linkedin) echo linkedin ;;
    facebook|fb) echo facebook ;;
    prores) echo prores ;;
    *) return 1 ;;
  esac
}

cmd="${1:-}"; [ -n "$cmd" ] || usage; shift

case "$cmd" in
  -h|--help|help) usage ;;

  install|update) install_skill ;;

  doctor)
    command -v node >/dev/null || die "需要 Node.js"
    exec npx -y "ffmpeg-skill@${VERSION}" doctor "$@" ;;

  list)
    ensure
    for f in "$TOOLS"/[a-z]*.py; do
      t="$(basename "$f" .py)"
      desc="$(python3 "$f" --help 2>/dev/null | awk 'f&&NF{print;exit} /^usage:/{u=1} u&&/^$/{f=1}')"
      printf '  %-12s %s\n' "$t" "$desc"
    done ;;

  probe)
    ensure
    [ $# -ge 1 ] || usage
    tool probe "$@" --compact ;;

  check)
    ensure
    [ $# -ge 2 ] || usage
    video="$1"; p="$(preset_for "$2")" || die "不認得的平台：$2"; shift 2
    tool check "$video" --platform "$p" "$@" ;;

  look)
    ensure
    [ $# -ge 1 ] || usage
    video="$1"; shift
    out="output/$(basename "${video%.*}")_sheet.png"
    [ "${1:-}" = "-o" ] && { out="$2"; shift 2; }
    mkdir -p "$(dirname "$out")"
    tool look "$video" -o "$out" --overwrite "$@" 2> >(grep -v -E '^\$ |^wrote ' >&2) >/dev/null
    echo "已輸出：$out" ;;

  deliver)
    ensure
    [ $# -ge 2 ] || usage
    video="$1"; shift
    [ -f "$video" ] || die "找不到檔案：$video"
    platforms=() fit="pad" blur=0 dir="output" reencode="${DELIVER_REENCODE:-0}"
    while [ $# -gt 0 ]; do
      case "$1" in
        --fit) fit="$2"; shift 2 ;;
        --blur) blur=1; shift ;;
        -d) dir="$2"; shift 2 ;;
        --reencode) reencode=1; shift ;;
        -*) usage ;;
        *) platforms+=("$1"); shift ;;
      esac
    done
    [ ${#platforms[@]} -gt 0 ] || die "請指定至少一個平台"
    mkdir -p "$dir"
    name="$(basename "${video%.*}")"
    failed=0
    for plat in "${platforms[@]}"; do
      p="$(preset_for "$plat")" || die "不認得的平台：$plat"
      ext=mp4; [ "$p" = prores ] && ext=mov
      out="$dir/${name}_${p}.${ext}"
      opts=(--preset "$p" -o "$out" --overwrite)
      if [ "$p" != prores ]; then
        opts+=(--fit "$fit")
        [ "$blur" -eq 1 ] && opts+=(--fit pad --pad-fill blur)
      fi
      echo "▶ $p → $out" >&2
      copied=0
      # 只編碼一次：畫面已符合規格（例如剪片流程的 final.mp4 給 YouTube）時，畫面直接複製，只重做聲音
      if [ "$p" != prores ] && [ "$reencode" != 1 ] && video_ok_for "$video" "$p"; then
        read -r lufs tp < <(loudness_spec "$p")
        echo "  畫面已符合 $p 規格：直接複製畫面（不重新編碼），只校正音量到 ${lufs} LUFS" >&2
        rm -f "$out"
        if tool loudness "$video" -I "$lufs" --tp "$tp" -o "$out" 2> >(grep -v '^\$ ' | sed 's/^/  /' >&2) >/dev/null && [ -s "$out" ]; then
          copied=1
        else
          echo "  音量校正沒有成功，改成完整重新編碼" >&2
          rm -f "$out"
        fi
      fi
      [ "$copied" -eq 1 ] || tool export "$video" "${opts[@]}" 2> >(grep -v '^\$ ' | sed 's/^/  /' >&2) >/dev/null
      if [ "$p" != prores ]; then
        if tool check "$out" --platform "$p" >"$dir/${name}_${p}_check.txt" 2>&1; then
          echo "  規格檢查：通過" >&2
        else
          echo "  規格檢查：有問題，詳見 $dir/${name}_${p}_check.txt" >&2
          failed=1
        fi
        grep -E "FAIL|WARN" "$dir/${name}_${p}_check.txt" | sed 's/^/    /' >&2 || true
      fi
    done
    exit "$failed" ;;

  *)
    ensure
    tool "$cmd" "$@" ;;
esac
exit
}
