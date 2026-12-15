#!/usr/bin/env bash
# 一鍵完整流程：降噪 → 聽寫 → 簡報子母畫面 → 剪靜音 → 字幕 → 人名條 → 片頭／片尾 → 各平台輸出
#
# 用法：pipeline.sh <影片> [選項]
#
# 降噪（ffmpeg-skill）
#   --denoise [強度]         去除聲音雜音，強度 light / medium（預設）/ strong
# 聽寫（Whisper，只聽一次，字幕和自動換頁共用）
#   --model 模型             tiny / base / small / medium / large-v3-turbo（預設）/ large-v3
#   --beam-size 數字         辨識精細度：1 最快、5 標準（預設）、8 較不易選錯字但較慢
#   --language 代碼          語音語言，預設 zh
#   --glossary 詞彙表.txt    專有名詞（每行一個或用空白、頓號分隔），提示模型認得這些詞；
#                            常聽錯的寫成「錯 => 對」，聽寫後直接取代（格式見 scripts/subtitle_fix.py）
#                            有給 --slides 時會自動加上投影片裡的用語
#   --ai-fix                 聽寫完用本機 AI（Ollama）校正同音錯字（模型同 --ai-model），投影片文字當參考
#   --transcript 檔案        不聽寫，沿用這個講稿（原始影片時間的 SRT，例如上次的 transcript.srt）
#   聽寫一律用降噪前的聲音（降噪對人耳好聽，但會讓辨識變差），降噪只用在成品
# 外部錄音（手機、錄音筆，比攝影機收音清楚時用來校正字幕；詳見 docs/外部錄音與字幕校正.md）
#   --audio 錄音檔           自動對齊影片（時間差、時鐘漂移），聽寫錄音，換算成影片時間存成
#                            <輸出資料夾>/rec_<模型>.srt，並把講稿與錄音稿切成 <輸出資料夾>/fuse/chunk_*.txt
#                            給 AI 對照校正；校正後用 scripts/fuse_apply.py 寫回講稿，再加 --transcript 重跑
#   --audio-models 模型,模型 聽寫錄音用的模型，預設跟 --model 相同；例如 large-v3,breeze（兩份參考更準）
# 簡報子母畫面（有給 --slides 才做）
#   --slides 簡報.pdf        要搭配的簡報
#   --slide-times 時間表.txt 手動換頁時間表，格式見 scripts/slides.py --help；
#                            不給（或寫 auto）就比對講稿與投影片文字自動判斷，
#                            結果存成 <輸出資料夾>/slide-times.txt，可修改後再用這個選項重跑
#   --slide-anchors 檔案     自動判斷不準時：每行「頁碼 講者換頁時說的話」，依講稿找出換頁時間
#                            （格式見 scripts/slide_anchor.py --help）
#   --pip-pos tr|tl|br|bl    講者位置，預設 tr（右上，不擋字幕）
#   --pip-size 比例          講者畫面寬度比例，預設 0.28
#   --speaker-track 檔案     講者追蹤結果（scripts/speaker_track.py），子母畫面只顯示講者、跟著他移動
# 剪靜音（Auto-Editor）
#   --no-cut                 不剪靜音
#   --threshold 門檻         多小聲算靜音，例如 4%（預設）
#   --margin 秒數            說話前後保留的時間，例如 0.2s（預設）
#   --cut-map 檔案           沿用之前的剪輯時間軸（<輸出資料夾>/work/cut.json）：
#                            搭配 --no-cut：輸入已經剪過，只用它換算字幕時間
#                            不加 --no-cut：照這份時間軸剪（逐格相同，不重新判斷靜音），
#                            例如修改換頁時間後重做，字幕和章節時間都不會變
# 字幕
#   --no-subs                不加字幕
#   --srt 檔案               直接使用這個字幕檔（時間要對應剪完靜音後的影片）
# 人名條（HyperFrames，有給 --name 才加）
#   --name 姓名  --role 職稱  --name-at 秒數（預設 2）
# 音效（音效庫見 scripts/sfx.py；檔案會先掃毒）
#   --sfx-slide 音效檔       每次換頁時播放（要搭配 --slides；時間會換算成剪輯後）
#   --sfx-intro 音效檔       片頭開始時播放（要搭配 --title）
#   --sfx-vol 倍數           音效音量，預設 0.5
# 片頭／片尾（HyperFrames）
#   --title 主標題  --subtitle 副標題       有給 --title 才加片頭
#   --end-card                               加片尾
#   --headline 文字  --cta 文字              片尾文字（預設「感謝收看」）
#   --accent 色碼                            人名條、片頭、片尾的主色，例如 "#ff5a36"
# 輸出（ffmpeg-skill）
#   --platforms 平台,平台    預設 youtube；可用 youtube,shorts,reels,tiktok,x,linkedin,facebook,prores
#                            超過平台長度上限的會略過並提醒（例如 Shorts 3 分鐘）
#   --fit pad|crop / --blur   比例不同時的處理方式（預設 pad 加黑邊）
#                            畫面已符合平台規格（例如 1080p 輸出 YouTube）時只校正音量、不重新編碼畫面
#   --no-deliver             只輸出 final.mp4，不做平台輸出
#   -o 資料夾                輸出資料夾（預設 output/<檔名>/）
# 標題與章節（本機 AI：Ollama，講稿不出這台電腦）
#   --ai-meta                最後用講稿產生 YouTube 標題候選、說明與章節（metadata.json、youtube-description.txt）
#                            沒有 Ollama 時，有簡報就依換頁產生章節；失敗不影響成品
#   --ai-model 模型          Ollama 模型，例如 qwen2.5:7b（預設自動挑選已安裝的）
#
# 例：
#   scripts/pipeline.sh input/talk.mp4
#   scripts/pipeline.sh input/talk.mp4 --title "三分鐘學會剪片" --name "林小美" --role "主持人" \
#       --end-card --platforms youtube,shorts,reels --blur
#
# 校對字幕：第一次跑完後修改 <輸出資料夾>/transcript.srt（原始影片的時間），再加上
#   --transcript <輸出資料夾>/transcript.srt 重新執行；改了剪靜音的門檻也不用重新校對。
#
# 安全：開始前先用 ClamAV 掃描影片、簡報、音效（scripts/scan.py；掃過沒改的檔案不會重掃）。
#   沒有安裝 ClamAV 會停止；SCAN_MODE=auto 可略過（不建議）。
#
# 中間檔用較快的編碼設定（ENC_PRESET=veryfast、ENC_CRF=18，畫質不變、檔案較大），
# 可用環境變數改掉。長影片請預留約 原始檔 ×4 的硬碟空間給 <輸出資料夾>/work/。
set -euo pipefail
# 整支腳本包在 { } 裡：bash 會先讀完全部再執行，處理中更新程式（例如 git pull）不會讓這次處理出錯
{

DIR="$(cd "$(dirname "$0")" && pwd)"
# 優先使用 setup.sh 建立的 .venv
VENV="$(cd "$(dirname "$0")/.." && pwd)/.venv"
if [ -x "$VENV/bin/python" ]; then PY="${PYTHON:-$VENV/bin/python}"; else PY="${PYTHON:-python3}"; fi
if [ -x "$VENV/bin/auto-editor" ]; then AE="${AUTO_EDITOR:-$VENV/bin/auto-editor}"; else AE="${AUTO_EDITOR:-auto-editor}"; fi
export ENC_PRESET="${ENC_PRESET:-veryfast}" ENC_CRF="${ENC_CRF:-18}"

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
die() { echo "錯誤：$*" >&2; exit 1; }
step() { echo; echo "━━ $* ━━" >&2; }
# ffmpeg 的進度：PIPELINE_PROGRESS=1（網頁介面）時逐行輸出，否則只留最後一行
progress() {
  if [ -n "${PIPELINE_PROGRESS:-}" ]; then
    tr '\r' '\n' | grep --line-buffered -E 'time=|~[0-9.]+~[0-9.]+~|錯誤|[Ee]rror|已輸出' >&2 || true
  else
    tail -1 >&2
  fi
}
duration() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1"; }
# 各平台影片長度上限（秒），與 ffmpeg-skill 的平台規格一致
limit_for() {
  case "$1" in
    shorts) echo 180 ;; reels) echo 90 ;; tiktok|linkedin) echo 600 ;; x) echo 140 ;;
    facebook) echo 14400 ;; *) echo 43200 ;;
  esac
}

[ $# -ge 1 ] || usage
case "$1" in -h|--help) usage ;; esac
in="$1"; shift
[ -f "$in" ] || die "找不到檔案：$in"

denoise="" audio="" audio_models=""
slides="" slide_times="" slide_anchors="" pip_pos="" pip_size="" speaker_track=""
cut=1 threshold="4%" margin="0.2s" cut_map=""
subs=1 model="large-v3-turbo" beam="5" language="zh" srt="" transcript="" glossary="" ai_fix=0
name="" role="" name_at=2 sfx_slide="" sfx_intro="" sfx_vol=0.5
title="" subtitle="" end_card=0 headline="" cta="" accent=""
platforms="youtube" fit="pad" blur=0 deliver=1 outdir=""
ai_meta=0 ai_model=""
while [ $# -gt 0 ]; do
  case "$1" in
    --denoise)
      if [ $# -ge 2 ] && [[ "$2" =~ ^(light|medium|strong)$ ]]; then denoise="$2"; shift 2; else denoise="medium"; shift; fi ;;
    --slides) slides="$2"; shift 2 ;;
    --slide-times) slide_times="$2"; shift 2 ;;
    --slide-anchors) slide_anchors="$2"; shift 2 ;;
    --audio) audio="$2"; shift 2 ;;
    --audio-models) audio_models="$2"; shift 2 ;;
    --pip-pos) pip_pos="$2"; shift 2 ;;
    --pip-size) pip_size="$2"; shift 2 ;;
    --speaker-track) speaker_track="$2"; shift 2 ;;
    --no-cut) cut=0; shift ;;
    --threshold) threshold="$2"; shift 2 ;;
    --margin) margin="$2"; shift 2 ;;
    --cut-map) cut_map="$2"; shift 2 ;;
    --no-subs) subs=0; shift ;;
    --model) model="$2"; shift 2 ;;
    --beam-size) beam="$2"; shift 2 ;;
    --ai-fix) ai_fix=1; shift ;;
    --language) language="$2"; shift 2 ;;
    --srt) srt="$2"; shift 2 ;;
    --transcript) transcript="$2"; shift 2 ;;
    --glossary) glossary="$2"; shift 2 ;;
    --name) name="$2"; shift 2 ;;
    --role) role="$2"; shift 2 ;;
    --name-at) name_at="$2"; shift 2 ;;
    --sfx-slide) sfx_slide="$2"; shift 2 ;;
    --sfx-intro) sfx_intro="$2"; shift 2 ;;
    --sfx-vol) sfx_vol="$2"; shift 2 ;;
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
    --ai-meta) ai_meta=1; shift ;;
    --ai-model) ai_model="$2"; shift 2 ;;
    -o) outdir="$2"; shift 2 ;;
    *) echo "不認得的選項：$1" >&2; usage ;;
  esac
done
[ -z "$srt" ] || [ -f "$srt" ] || die "找不到字幕檔：$srt"
[ -z "$transcript" ] || [ -f "$transcript" ] || die "找不到講稿：$transcript"
[ -z "$glossary" ] || [ -f "$glossary" ] || die "找不到專有名詞表：$glossary"
[ -z "$cut_map" ] || [ -f "$cut_map" ] || die "找不到剪輯時間軸：$cut_map"
[[ "$beam" =~ ^[1-9][0-9]?$ ]] || die "--beam-size 要是 1～99 的整數"
[ -z "$sfx_slide" ] || [ -f "$sfx_slide" ] || die "找不到音效：$sfx_slide"
[ -z "$sfx_intro" ] || [ -f "$sfx_intro" ] || die "找不到音效：$sfx_intro"
[[ "$sfx_vol" =~ ^[0-9]+(\.[0-9]+)?$ ]] || die "--sfx-vol 要是數字，例如 0.5"
if [ -n "$slides$slide_times$slide_anchors" ]; then
  [ -n "$slides" ] || die "--slide-times、--slide-anchors 要搭配 --slides 使用"
  [ -f "$slides" ] || die "找不到簡報：$slides"
  [ "${slide_times:-auto}" = auto ] || [ -f "$slide_times" ] || die "找不到時間表：$slide_times"
  [ -z "$slide_anchors" ] || [ -f "$slide_anchors" ] || die "找不到關鍵句檔：$slide_anchors"
  { [ -z "$slide_anchors" ] || [ "${slide_times:-auto}" = auto ]; } || die "--slide-times 和 --slide-anchors 只能選一個"
fi
[ -z "$audio" ] || [ -f "$audio" ] || die "找不到錄音檔：$audio"
[ -z "$audio_models" ] || [ -n "$audio" ] || die "--audio-models 要搭配 --audio 使用"
[ -z "$speaker_track" ] || [ -f "$speaker_track" ] || die "找不到講者追蹤結果：$speaker_track"

base="$(basename "${in%.*}")"
outdir="${outdir:-output/$base}"
work="$outdir/work"
mkdir -p "$work"
# 字幕、講稿先複製一份，避免之後被覆寫
abs() { echo "$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"; }
copy_in() { [ "$(abs "$1")" = "$(abs "$2")" ] || cp "$1" "$2"; }
[ -z "$srt" ] || copy_in "$srt" "$outdir/subtitles.srt"
[ -z "$transcript" ] || copy_in "$transcript" "$outdir/transcript.srt"

cur="$in"
start=$(date +%s)
echo "輸入：$in" >&2
echo "輸出資料夾：$outdir" >&2

# 安全檢查：所有拉進來的檔案先掃毒
scan_list=("$in")
[ -z "$slides" ] || scan_list+=("$slides")
[ -z "$audio" ] || scan_list+=("$audio")
[ -z "$sfx_slide" ] || scan_list+=("$sfx_slide")
[ -z "$sfx_intro" ] || scan_list+=("$sfx_intro")
"$PY" "$DIR/scan.py" "${scan_list[@]}" >&2 || die "檔案沒有通過掃毒，停止處理（詳見上方訊息）"

# 聲音時間軸檢查：拼接過的影片（手機分段錄影、OBS 分段、重新匯出）聲音樣本可能比時間軸多，
# 播放沒問題，但剪靜音會依樣本數分析，越後面剪的位置越偏（會剪到句子開頭）。差超過 0.2 秒就先對齊。
audio_drift() { # 影片 → 樣本長度與時間軸的差（秒），無法判斷時輸出 0
  ffprobe -v error -select_streams a:0 -show_entries stream=codec_name,sample_rate,nb_frames,duration \
    -of default=nw=1 "$1" 2>/dev/null | awk -F= '{v[$1]=$2} END{
      if (v["codec_name"]!="aac" || v["nb_frames"]+0==0 || v["sample_rate"]+0==0 || v["duration"]+0==0) {print 0; exit}
      printf "%.3f", v["nb_frames"]*1024/v["sample_rate"] - v["duration"]}'
}
drift="$(audio_drift "$cur")"
if awk -v d="$drift" 'BEGIN{exit !(d > 0.2 || d < -0.2)}'; then
  echo "聲音時間軸差 ${drift} 秒（影片可能是拼接的），先對齊再處理…" >&2
  ffmpeg -hide_banner -y -i "$cur" -map 0:v:0 -map 0:a:0 -c:v copy \
    -af "aresample=async=1:min_hard_comp=0.01:first_pts=0" -c:a aac -b:a 192k -movflags +faststart "$work/00_audiofix.mp4" 2>&1 | progress
  [ -f "$work/00_audiofix.mp4" ] || die "聲音對齊失敗"
  cur="$work/00_audiofix.mp4"
fi

# 1. 降噪：只用在成品；聽寫用降噪前的聲音（實測降噪後 Whisper 錯字較多）
asr_src="$cur"
if [ -n "$denoise" ]; then
  step "1. 降噪（${denoise}）"
  "$DIR/denoise.sh" -l "$denoise" -o "$work/00_denoise.mp4" "$cur" >&2
  cur="$work/00_denoise.mp4"
fi

# 2. 聽寫：用原始影片的時間，只聽一次。字幕、自動換頁都用這份講稿
auto_slides=0
[ -n "$slides" ] && [ "${slide_times:-auto}" = auto ] && [ -z "$slide_anchors" ] && auto_slides=1
need_transcript=0
{ [ "$subs" -eq 1 ] && [ -z "$srt" ]; } && need_transcript=1
[ "$auto_slides" -eq 1 ] && need_transcript=1
[ -n "$slide_anchors" ] && need_transcript=1
[ -n "$audio" ] && need_transcript=1
# 專有名詞：使用者的名詞表在前，投影片用語在後（影片和外部錄音的聽寫共用）
gopts=()
make_glossary() {
  [ -n "$glossary$slides" ] || return 0
  if [ ! -s "$work/glossary.txt" ]; then
    : > "$work/glossary.txt"
    [ -z "$glossary" ] || { cat "$glossary"; echo; } >> "$work/glossary.txt"   # echo：最後一行沒換行時不跟投影片的詞黏在一起
    [ -z "$slides" ] || "$PY" "$DIR/transcribe.py" --slide-terms "$slides" >> "$work/glossary.txt" || true
  fi
  gopts=(--glossary "$work/glossary.txt")
}
if [ "$need_transcript" -eq 1 ]; then
  if [ -n "$transcript" ]; then
    echo "沿用講稿：$outdir/transcript.srt" >&2
  else
    step "2. 聽寫（Whisper）"
    : > "$work/glossary.txt"; make_glossary
    topts=(--model "$model" --beam-size "$beam" --language "$language")
    # AI 校正：投影片文字當參考（投影片的名詞 make_glossary 已經加進詞彙表）
    if [ "$ai_fix" -eq 1 ]; then
      topts+=(--ai-fix); [ -n "$ai_model" ] && topts+=(--ai-model "$ai_model"); [ -n "$slides" ] && topts+=(--slides "$slides")
    fi
    "$PY" "$DIR/transcribe.py" "$asr_src" "${topts[@]}" --out "$outdir/transcript.srt" ${gopts[@]+"${gopts[@]}"}
  fi
fi

# 2b. 外部錄音：對齊影片 → 聽寫錄音 → 換算成影片時間 → 切成小份給 AI 對照校正
if [ -n "$audio" ]; then
  step "2b. 外部錄音：對齊與聽寫"
  if [ -s "$work/audio_sync.json" ] && [ "$work/audio_sync.json" -nt "$audio" ]; then
    echo "沿用對齊結果：$work/audio_sync.json（換了錄音會重新對齊）" >&2
  else
    "$PY" "$DIR/audio_sync.py" "$asr_src" "$audio" -o "$work/audio_sync.json" >&2 || die "錄音對不上影片（詳見上方訊息）"
  fi
  # 只聽跟影片重疊的部分；rec_start＝這段從錄音第幾秒開始
  read -r rec_start rec_len rec_from <<< "$("$PY" - "$work/audio_sync.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1], encoding="utf-8"))
a = max(0.0, s["offset"] + s["rate"] * s["start"] - 1)
b = min(s["audio_duration"], s["offset"] + s["rate"] * s["end"] + 1)
print(f"{a:.3f} {b - a:.3f} {s['start']:.3f}")
PY
)"
  make_glossary
  refs=()
  IFS=',' read -r -a amodels <<< "${audio_models:-$model}"
  for m in "${amodels[@]}"; do
    if [ -s "$outdir/rec_$m.srt" ] && [ "$outdir/rec_$m.srt" -nt "$work/audio_sync.json" ]; then
      echo "沿用錄音逐字稿：$outdir/rec_$m.srt" >&2
    else
      [ -s "$work/rec.wav" ] || ffmpeg -v error -y -ss "$rec_start" -t "$rec_len" -i "$audio" -vn -ac 1 -ar 16000 "$work/rec.wav" \
        || die "讀不到錄音：$audio"
      echo "聽寫錄音（$m）…" >&2
      "$PY" "$DIR/transcribe.py" "$work/rec.wav" --model "$m" --language "$language" --out "$work/rec_$m.srt" ${gopts[@]+"${gopts[@]}"}
      "$PY" "$DIR/audio_sync.py" --sync "$work/audio_sync.json" --audio-start "$rec_start" \
        --shift-srt "$work/rec_$m.srt" -o "$outdir/rec_$m.srt"
    fi
    refs+=("$outdir/rec_$m.srt")
  done
  rm -f "$work/rec.wav"
  if compgen -G "$outdir/fuse/fix_*.txt" >/dev/null; then
    echo "已有校正結果（$outdir/fuse/fix_*.txt），不重新切；要重新校正先刪掉 $outdir/fuse/" >&2
  else
    fopts=(); [ -s "$work/glossary.txt" ] && fopts=(--glossary "$work/glossary.txt")
    rm -rf "$outdir/fuse"
    "$PY" "$DIR/fuse_prep.py" "$outdir/transcript.srt" "${refs[@]}" -o "$outdir/fuse" --from "$rec_from" ${fopts[@]+"${fopts[@]}"} >&2
    cat >&2 <<EOF
外部錄音已對好、聽寫完成。下一步（字幕校正）：
  1. 把 $outdir/fuse/chunk_*.txt 逐份交給 AI（例如 Claude）對照校正，回覆存成同資料夾的 fix_*.txt
  2. scripts/fuse_apply.py $outdir/transcript.srt $outdir/fuse/fix_*.txt -o $outdir/transcript_fixed.srt --review $outdir/待確認.txt
  3. 再執行一次這個指令，加上 --transcript $outdir/transcript_fixed.srt（不會重新聽寫）
EOF
  fi
fi

# 3. 簡報子母畫面（用原始影片的時間，所以要在剪靜音之前）
if [ -n "$slides" ]; then
  step "3. 簡報子母畫面"
  if [ -n "$slide_anchors" ]; then
    echo "依關鍵句找換頁時間：$slide_anchors" >&2
    slide_times="$outdir/slide-times.txt"
    "$PY" "$DIR/slide_anchor.py" "$outdir/transcript.srt" "$slide_anchors" -o "$slide_times" >&2 \
      || die "關鍵句對不上講稿（詳見上方訊息），修改 $slide_anchors 後重跑"
  elif [ "$auto_slides" -eq 1 ]; then
    echo "自動判斷換頁時間（比對講稿與投影片文字）…" >&2
    slide_times="$outdir/slide-times.txt"
    "$PY" "$DIR/slide_sync.py" "$cur" "$slides" --srt "$outdir/transcript.srt" -o "$slide_times" >&2
    echo "換頁時間表：${slide_times}（不準的話修改後加上 --slide-times ${slide_times} 重跑，" >&2
    echo "  或寫一份關鍵句檔用 --slide-anchors，見 scripts/slide_anchor.py --help）" >&2
  fi
  popts=(); [ -n "$pip_pos" ] && popts+=(--pip-pos "$pip_pos"); [ -n "$pip_size" ] && popts+=(--pip-size "$pip_size")
  [ -n "$speaker_track" ] && popts+=(--speaker-track "$speaker_track")
  "$PY" "$DIR/slides.py" "$cur" "$slides" "$slide_times" -o "$work/00_slides.mp4" ${popts[@]+"${popts[@]}"} >&2
  cur="$work/00_slides.mp4"
fi

# 4. 剪靜音：同時記下剪輯時間軸，字幕時間用它換算
if [ "$cut" -eq 1 ] && [ -n "$cut_map" ]; then
  step "4. 剪掉靜音（沿用剪輯時間軸 $(basename "$cut_map")）"
  [ "$(abs "$cut_map")" = "$(abs "$work/cut.json")" ] || cp "$cut_map" "$work/cut.json"
  "$PY" "$DIR/apply_cut.py" "$cur" "$work/cut.json" -o "$work/01_cut.mp4" 2>&1 | progress
  [ -f "$work/01_cut.mp4" ] || die "套用剪輯時間軸失敗（影片長度跟時間軸不一致？）"
  cur="$work/01_cut.mp4"
  cut_map="$work/cut.json"
elif [ "$cut" -eq 1 ]; then
  step "4. 剪掉靜音（Auto-Editor）"
  "$AE" "$cur" --edit "audio:threshold=${threshold}" --margin "$margin" --export v1 -o "$work/cut.json" \
    --no-open --progress none >/dev/null
  if [ -n "${PIPELINE_PROGRESS:-}" ]; then aep=machine; else aep=none; fi
  AE_PROGRESS=$aep "$DIR/cut-silence.sh" -t "$threshold" -m "$margin" -o "$work/01_cut.mp4" "$cur" 2>&1 | progress
  [ -f "$work/01_cut.mp4" ] || die "剪靜音失敗"
  cur="$work/01_cut.mp4"
  cut_map="$work/cut.json"
fi

# 5. 字幕：講稿換算成剪輯後的時間再燒進影片
if [ "$subs" -eq 1 ]; then
  step "5. 字幕"
  if [ -n "$srt" ]; then
    echo "使用現有字幕：$outdir/subtitles.srt" >&2
  elif [ -n "$cut_map" ]; then
    "$PY" "$DIR/srt_remap.py" "$outdir/transcript.srt" "$cut_map" -o "$outdir/subtitles.srt"
  else
    cp "$outdir/transcript.srt" "$outdir/subtitles.srt"
  fi
  "$DIR/burn-subs.sh" "$cur" "$outdir/subtitles.srt" "$work/02_sub.mp4" 2>&1 | progress
  cur="$work/02_sub.mp4"
fi

# 6. 人名條與換頁音效
st_file="${slide_times:-}"
{ [ -z "$st_file" ] || [ "$st_file" = auto ]; } && st_file="$outdir/slide-times.txt"
sfx_times=()
if [ -n "$sfx_slide" ]; then
  if [ -f "$st_file" ]; then
    copts=(); [ -n "$cut_map" ] && copts=(--cut-map "$cut_map")
    read -r -a sfx_times <<< "$("$PY" "$DIR/sfx.py" times "$st_file" ${copts[@]+"${copts[@]}"})"
  else
    echo "略過換頁音效：沒有換頁時間表（要搭配 --slides）" >&2
  fi
fi
if [ -n "$name" ] || [ ${#sfx_times[@]} -gt 0 ]; then
  step "6. 人名條與音效"
  if [ -n "$name" ]; then
    "$DIR/motion.sh" lower-third --name "$name" --role "$role" --accent "$accent" -o "$work/lower-third.mov" >&2
    "$DIR/motion.sh" overlay "$cur" "$work/lower-third.mov" --at "$name_at" -o "$work/03_name.mp4" 2>&1 | progress
    cur="$work/03_name.mp4"
  fi
  if [ ${#sfx_times[@]} -gt 0 ]; then
    echo "換頁音效：${#sfx_times[@]} 處" >&2
    "$DIR/add-sfx.sh" "$cur" "$sfx_slide" "$work/03_sfx.mp4" -v "$sfx_vol" "${sfx_times[@]}" 2>&1 | progress
    [ -f "$work/03_sfx.mp4" ] || die "加音效失敗"
    [ "$cur" = "$work/03_name.mp4" ] && rm -f "$cur"
    mv "$work/03_sfx.mp4" "$work/03_name.mp4"
    cur="$work/03_name.mp4"
  fi
fi

# 7. 片頭／片尾
if [ -n "$title" ] || [ "$end_card" -eq 1 ]; then
  step "7. 片頭／片尾（HyperFrames）"
  bookend=()
  if [ -n "$title" ]; then
    "$DIR/motion.sh" intro --title "$title" --subtitle "$subtitle" --accent "$accent" -o "$work/intro.mp4" >&2
    bookend+=(--intro "$work/intro.mp4")
  fi
  if [ "$end_card" -eq 1 ]; then
    "$DIR/motion.sh" end-card --headline "$headline" --cta "$cta" --accent "$accent" -o "$work/end-card.mp4" >&2
    bookend+=(--end "$work/end-card.mp4")
  fi
  "$DIR/motion.sh" bookend "$cur" "${bookend[@]}" -o "$work/04_bookend.mp4" 2>&1 | progress
  cur="$work/04_bookend.mp4"
  if [ -n "$title" ] && [ -n "$sfx_intro" ]; then
    "$DIR/add-sfx.sh" "$cur" "$sfx_intro" "$work/04_sfx.mp4" -v "$sfx_vol" 0 2>&1 | progress
    mv "$work/04_sfx.mp4" "$cur"
  fi
fi

# 成品（輸入本身不動，其餘中間檔：重跑時需要的 00_*、01_cut 留著）
case "$cur" in
  "$in"|"$work/00_audiofix.mp4"|"$work/00_denoise.mp4"|"$work/00_slides.mp4"|"$work/01_cut.mp4") copy_in "$cur" "$outdir/final.mp4" ;;
  *) mv "$cur" "$outdir/final.mp4" ;;
esac
rm -f "$work/02_sub.mp4" "$work/03_name.mp4" "$work/04_bookend.mp4"
echo >&2
final_dur="$(duration "$outdir/final.mp4")"
# 時間軸資訊（章節時間要加上片頭長度）；只重做平台輸出時輸入就是成品，不覆寫
if [ "$(abs "$in")" != "$(abs "$outdir/final.mp4")" ]; then
  intro_dur=0
  [ -n "$title" ] && [ -f "$work/intro.mp4" ] && intro_dur="$(duration "$work/intro.mp4")"
  printf '{"intro": %s, "final": %s}\n' "${intro_dur:-0}" "${final_dur:-0}" > "$work/timeline.json"
fi
echo "成品：$outdir/final.mp4（$(awk -v d="$final_dur" 'BEGIN{printf "%d:%02d", d/60, d%60}')）" >&2

# 8. 平台輸出
status=0
if [ "$deliver" -eq 1 ]; then
  step "8. 平台輸出與規格檢查（ffmpeg-skill）"
  fitopts=(--fit "$fit"); [ "$blur" -eq 1 ] && fitopts=(--blur)
  IFS=',' read -r -a want <<< "$platforms"
  plats=()
  for p in "${want[@]}"; do
    lim="$(limit_for "$p")"
    if awk -v d="$final_dur" -v l="$lim" 'BEGIN{exit !(d > l)}'; then
      echo "略過 ${p}：影片 $(awk -v d="$final_dur" 'BEGIN{printf "%.0f", d/60}') 分鐘，超過這個平台的上限 $(awk -v l="$lim" 'BEGIN{printf "%g", l/60}') 分鐘（可以先用 scripts/trim.sh 剪出精華）" >&2
    else
      plats+=("$p")
    fi
  done
  # ffmpeg-skill 預設每次 ffmpeg 最多 30 分鐘；長片的平台輸出（約 0.3～0.5 倍速）會超過，依長度放寬
  if [ -z "${FFMPEG_SKILL_TIMEOUT:-}" ]; then
    FFMPEG_SKILL_TIMEOUT="$(awk -v d="$final_dur" 'BEGIN{t=d*2+900; if(t<1800)t=1800; printf "%d", t}')"
    export FFMPEG_SKILL_TIMEOUT
  fi
  if [ ${#plats[@]} -gt 0 ]; then
    "$DIR/ff.sh" deliver "$outdir/final.mp4" "${plats[@]}" "${fitopts[@]}" -d "$outdir" || status=$?
  fi
fi

# 標題與章節（本機 AI）：失敗只提醒，不影響成品
if [ "$ai_meta" -eq 1 ]; then
  step "標題與章節（本機 AI）"
  mopts=(--language "$language"); [ -n "$ai_model" ] && mopts+=(--model "$ai_model")
  [ -n "$title" ] && mopts+=(--hint "$title")
  [ -n "$slides" ] && mopts+=(--slides "$slides")
  "$PY" "$DIR/metadata.py" "$outdir" "${mopts[@]}" >&2 || echo "略過標題與章節：沒有產生（詳見上方訊息）" >&2
fi

step "完成（$(( $(date +%s) - start )) 秒）"
for f in "$outdir"/*; do [ "$(basename "$f")" = work ] || echo "  $f" >&2; done
echo "（中間檔在 $work/：$(du -sh "$work" | cut -f1)，重跑某一步時會用到，確認成品沒問題後可以刪除）" >&2
exit "$status"
}
