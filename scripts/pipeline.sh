#!/usr/bin/env bash
# 一鍵完整流程：降噪 → 簡報子母畫面 → 剪靜音 → 自動字幕 → 人名條 → 片頭／片尾 → 各平台輸出與規格檢查
#
# 用法：pipeline.sh <影片> [選項]
#
# 降噪（ffmpeg-skill）
#   --denoise [強度]         去除聲音雜音，強度 light / medium（預設）/ strong
# 簡報子母畫面（有給 --slides 才做）
#   --slides 簡報.pdf        要搭配的簡報
#   --slide-times 時間表.txt 手動換頁時間表，格式見 scripts/slides.py --help；
#                            不給（或寫 auto）就比對講稿與投影片文字自動判斷，
#                            結果存成 <輸出資料夾>/slide-times.txt，可修改後再用這個選項重跑
#   --pip-pos tr|tl|br|bl    講者位置，預設 tr（右上，不擋字幕）
#   --pip-size 比例          講者畫面寬度比例，預設 0.28
# 剪靜音（Auto-Editor）
#   --no-cut                 不剪靜音
#   --threshold 門檻         多小聲算靜音，例如 4%（預設）
#   --margin 秒數            說話前後保留的時間，例如 0.2s（預設）
# 字幕（Whisper）
#   --no-subs                不加字幕
#   --model 模型             tiny / base / small（預設）/ medium / large-v3
#   --language 代碼          語音語言，預設 zh
#   --srt 檔案               不聽寫，直接使用這個（校對過的）字幕檔
# 人名條（HyperFrames，有給 --name 才加）
#   --name 姓名  --role 職稱  --name-at 秒數（預設 2）
# 片頭／片尾（HyperFrames）
#   --title 主標題  --subtitle 副標題       有給 --title 才加片頭
#   --end-card                               加片尾
#   --headline 文字  --cta 文字              片尾文字（預設「感謝收看」）
#   --accent 色碼                            人名條、片頭、片尾的主色，例如 "#ff5a36"
# 輸出（ffmpeg-skill）
#   --platforms 平台,平台    預設 youtube；可用 youtube,shorts,reels,tiktok,x,linkedin,facebook,prores
#   --fit pad|crop / --blur   比例不同時的處理方式（預設 pad 加黑邊）
#   --no-deliver             只輸出 final.mp4，不做平台輸出
#   -o 資料夾                輸出資料夾（預設 output/<檔名>/）
#
# 例：
#   scripts/pipeline.sh input/talk.mp4
#   scripts/pipeline.sh input/talk.mp4 --title "三分鐘學會剪片" --name "林小美" --role "主持人" \
#       --end-card --platforms youtube,shorts,reels --blur
#
# 校對字幕：第一次跑完後修改 <輸出資料夾>/subtitles.srt，再加上
#   --srt <輸出資料夾>/subtitles.srt 重新執行即可（剪靜音的結果每次都相同）。
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
# 優先使用 setup.sh 建立的 .venv
VENV="$(cd "$(dirname "$0")/.." && pwd)/.venv"
if [ -x "$VENV/bin/python" ]; then PY="${PYTHON:-$VENV/bin/python}"; else PY="${PYTHON:-python3}"; fi

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }
step() { echo; echo "━━ $* ━━" >&2; }

[ $# -ge 1 ] || usage
case "$1" in -h|--help) usage ;; esac
in="$1"; shift
[ -f "$in" ] || die "找不到檔案：$in"

denoise=""
slides="" slide_times="" pip_pos="" pip_size=""
cut=1 threshold="4%" margin="0.2s"
subs=1 model="small" language="zh" srt=""
name="" role="" name_at=2
title="" subtitle="" end_card=0 headline="" cta="" accent=""
platforms="youtube" fit="pad" blur=0 deliver=1 outdir=""
while [ $# -gt 0 ]; do
  case "$1" in
    --denoise)
      if [ $# -ge 2 ] && [[ "$2" =~ ^(light|medium|strong)$ ]]; then denoise="$2"; shift 2; else denoise="medium"; shift; fi ;;
    --slides) slides="$2"; shift 2 ;;
    --slide-times) slide_times="$2"; shift 2 ;;
    --pip-pos) pip_pos="$2"; shift 2 ;;
    --pip-size) pip_size="$2"; shift 2 ;;
    --no-cut) cut=0; shift ;;
    --threshold) threshold="$2"; shift 2 ;;
    --margin) margin="$2"; shift 2 ;;
    --no-subs) subs=0; shift ;;
    --model) model="$2"; shift 2 ;;
    --language) language="$2"; shift 2 ;;
    --srt) srt="$2"; shift 2 ;;
    --name) name="$2"; shift 2 ;;
    --role) role="$2"; shift 2 ;;
    --name-at) name_at="$2"; shift 2 ;;
    --title) title="$2"; shift 2 ;;
    --subtitle) subtitle="$2"; shift 2 ;;
    --end-card) end_card=1; shift ;;
    --headline) headline="$2"; end_card=1; shift 2 ;;
    --cta) cta="$2"; end_card=1; shift 2 ;;
    --accent) accent="$2"; shift 2 ;;
    --platforms) platforms="$2"; shift 2 ;;
    --fit) fit="$2"; shift 2 ;;
    --blur) blur=1; shift ;;
    --no-deliver) deliver=0; shift ;;
    -o) outdir="$2"; shift 2 ;;
    *) echo "不認得的選項：$1" >&2; usage ;;
  esac
done
[ -z "$srt" ] || [ -f "$srt" ] || die "找不到字幕檔：$srt"
if [ -n "$slides$slide_times" ]; then
  [ -n "$slides" ] || die "--slide-times 要搭配 --slides 使用"
  [ -f "$slides" ] || die "找不到簡報：$slides"
  [ "${slide_times:-auto}" = auto ] || [ -f "$slide_times" ] || die "找不到時間表：$slide_times"
fi

base="$(basename "${in%.*}")"
outdir="${outdir:-output/$base}"
work="$outdir/work"
mkdir -p "$work"
# 字幕檔先複製一份，避免之後被覆寫
abs() { echo "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"; }
if [ -n "$srt" ] && [ "$(abs "$srt")" != "$(abs "$outdir/subtitles.srt")" ]; then
  cp "$srt" "$outdir/subtitles.srt"
fi

cur="$in"
start=$(date +%s)
echo "輸入：$in" >&2
echo "輸出資料夾：$outdir" >&2

# 1. 降噪（放在聽寫之前，字幕辨識會更準）
if [ -n "$denoise" ]; then
  step "1. 降噪（${denoise}）"
  "$DIR/denoise.sh" -l "$denoise" -o "$work/00_denoise.mp4" "$cur" >&2
  cur="$work/00_denoise.mp4"
fi

# 2. 簡報子母畫面（用原始影片的時間，所以要在剪靜音之前）
if [ -n "$slides" ]; then
  step "2. 簡報子母畫面"
  if [ "${slide_times:-auto}" = auto ]; then
    echo "自動判斷換頁時間（比對講稿與投影片文字）…" >&2
    slide_times="$outdir/slide-times.txt"
    "$PY" "$DIR/slide_sync.py" "$cur" "$slides" -o "$slide_times" --model "$model" --language "$language" >&2
    echo "換頁時間表：${slide_times}（不準的話修改後加上 --slide-times ${slide_times} 重跑）" >&2
  fi
  popts=(); [ -n "$pip_pos" ] && popts+=(--pip-pos "$pip_pos"); [ -n "$pip_size" ] && popts+=(--pip-size "$pip_size")
  "$PY" "$DIR/slides.py" "$cur" "$slides" "$slide_times" -o "$work/00_slides.mp4" ${popts[@]+"${popts[@]}"} >&2
  cur="$work/00_slides.mp4"
fi

# 3. 剪靜音
if [ "$cut" -eq 1 ]; then
  step "3. 剪掉靜音（Auto-Editor）"
  AE_PROGRESS=none "$DIR/cut-silence.sh" -t "$threshold" -m "$margin" -o "$work/01_cut.mp4" "$cur" >&2
  cur="$work/01_cut.mp4"
fi

# 4. 字幕
if [ "$subs" -eq 1 ]; then
  step "4. 字幕（Whisper）"
  if [ -n "$srt" ]; then
    echo "使用現有字幕：$outdir/subtitles.srt" >&2
  else
    "$PY" "$DIR/transcribe.py" "$cur" --model "$model" --language "$language" --out "$outdir/subtitles.srt"
  fi
  "$DIR/burn-subs.sh" "$cur" "$outdir/subtitles.srt" "$work/02_sub.mp4" 2>&1 | tail -1 >&2
  cur="$work/02_sub.mp4"
fi

# 5. 人名條
if [ -n "$name" ]; then
  step "5. 人名條（HyperFrames）"
  "$DIR/motion.sh" lower-third --name "$name" --role "$role" --accent "$accent" -o "$work/lower-third.mov" >&2
  "$DIR/motion.sh" overlay "$cur" "$work/lower-third.mov" --at "$name_at" -o "$work/03_name.mp4" 2>&1 | tail -1 >&2
  cur="$work/03_name.mp4"
fi

# 6. 片頭／片尾
if [ -n "$title" ] || [ "$end_card" -eq 1 ]; then
  step "6. 片頭／片尾（HyperFrames）"
  bookend=()
  if [ -n "$title" ]; then
    "$DIR/motion.sh" intro --title "$title" --subtitle "$subtitle" --accent "$accent" -o "$work/intro.mp4" >&2
    bookend+=(--intro "$work/intro.mp4")
  fi
  if [ "$end_card" -eq 1 ]; then
    "$DIR/motion.sh" end-card --headline "$headline" --cta "$cta" --accent "$accent" -o "$work/end-card.mp4" >&2
    bookend+=(--end "$work/end-card.mp4")
  fi
  "$DIR/motion.sh" bookend "$cur" "${bookend[@]}" -o "$work/04_bookend.mp4" 2>&1 | tail -1 >&2
  cur="$work/04_bookend.mp4"
fi

# 成品
if [ "$cur" = "$in" ]; then
  cp "$in" "$outdir/final.mp4"
else
  mv "$cur" "$outdir/final.mp4"
fi
echo >&2
echo "成品：$outdir/final.mp4" >&2

# 7. 平台輸出
status=0
if [ "$deliver" -eq 1 ]; then
  step "7. 平台輸出與規格檢查（ffmpeg-skill）"
  fitopts=(--fit "$fit"); [ "$blur" -eq 1 ] && fitopts=(--blur)
  IFS=',' read -r -a plats <<< "$platforms"
  "$DIR/ff.sh" deliver "$outdir/final.mp4" "${plats[@]}" "${fitopts[@]}" -d "$outdir" || status=$?
fi

step "完成（$(( $(date +%s) - start )) 秒）"
for f in "$outdir"/*; do [ "$(basename "$f")" = work ] || echo "  $f" >&2; done
echo "（中間檔在 $work/，確認沒問題後可以刪除）" >&2
exit "$status"
