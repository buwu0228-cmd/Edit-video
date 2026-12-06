#!/usr/bin/env bash
# 端對端測試：用 ffmpeg 產生測試影片，實際執行每支腳本並檢查輸出
#
# 用法：tests/run.sh [群組…]
#   群組：basic denoise slides subtitles silence motion ff clip pipeline web（不指定則全部執行）
#   例：tests/run.sh basic subtitles
#
# 需要先執行 scripts/setup.sh。字幕測試使用 tests/mock 的假 Whisper，不會下載模型。
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
export PYTHONPATH="$ROOT/tests/mock${PYTHONPATH:+:$PYTHONPATH}"
export AE_PROGRESS=none
LOG="$T/log.txt"

pass=0; fail=0; failed=()

# ── 小工具 ──
dur() { ffprobe -v error -show_entries format=duration -of csv=p=0 "$1"; }
size() { ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=p=0:s=x "$1"; }
has_audio() { [ -n "$(ffprobe -v error -select_streams a -show_entries stream=index -of csv=p=0 "$1")" ]; }
video_md5() { ffmpeg -v error -i "$1" -map 0:v -c copy -f md5 - 2>/dev/null; }
frame_md5() { ffmpeg -v error -ss "$2" -i "$1" -frames:v 1 -f md5 - 2>/dev/null; }
fail_with() { echo "    $*" >&2; return 1; }
expect_file() { [ -s "$1" ] || fail_with "找不到輸出檔：$1"; }
expect_eq() { [ "$1" = "$2" ] || fail_with "預期 $2，實際 $1${3:+（$3）}"; }
expect_near() { # 實際值 預期值 容許誤差 說明
  awk -v a="$1" -v b="$2" -v t="$3" 'BEGIN{d=a-b;if(d<0)d=-d;exit !(d<=t)}' \
    || fail_with "預期 $2 ± $3，實際 $1${4:+（$4）}"
}
expect_contains() { grep -q -- "$2" "$1" || fail_with "$1 裡沒有「$2」"; }
rms() { # 檔案 開始秒 長度 → 音量 RMS（dB）
  ffmpeg -v error -ss "$2" -t "$3" -i "$1" \
    -af astats=metadata=1:reset=0,ametadata=print:key=lavfi.astats.Overall.RMS_level:file=- -f null - \
    | tail -1 | cut -d= -f2
}
expect_quieter() { # 原檔 新檔 至少降低的 dB（量 3.5～5.5 秒的純雜音段）
  awk -v a="$(rms "$1" 3.5 2)" -v b="$(rms "$2" 3.5 2)" -v n="$3" 'BEGIN{printf "雜音 %.1f → %.1f dB\n", a, b; exit !(a-b>=n)}' \
    || fail_with "雜音降低不到 $3 dB"
}
pixel() { ffmpeg -v error -ss "$2" -i "$1" -frames:v 1 -vf "format=rgb24,crop=1:1:$3:$4" -f rawvideo - | od -An -tu1 | xargs; }
expect_color() { # 檔案 秒 x y "R G B" 說明（每個顏色容許 ±40）
  local got; got="$(pixel "$1" "$2" "$3" "$4")"
  awk -v g="$got" -v w="$5" 'BEGIN{split(g,a," ");split(w,b," ");for(i=1;i<=3;i++){d=a[i]-b[i];if(d<0)d=-d;if(d>40)exit 1}}' \
    || fail_with "第 $2 秒 ($3,$4) 預期 $5（$6），實際 $got"
}
expect_differs() { [ "$(frame_md5 "$1" "$3")" != "$(frame_md5 "$2" "$3")" ] || fail_with "$1 和 $2 在第 $3 秒的畫面相同"; }

run() { # 名稱 函式
  if (set -e; "$2") >"$LOG" 2>&1; then
    printf '  \033[32mPASS\033[0m  %s\n' "$1"; pass=$((pass + 1))
  else
    printf '  \033[31mFAIL\033[0m  %s\n' "$1"; fail=$((fail + 1)); failed+=("$1")
    tail -n 25 "$LOG" | sed 's/^/      /'
  fi
}

# ── 測試素材 ──
# a.mp4：1280x720、9 秒；聲音為 3 秒 440Hz → 3 秒靜音 → 3 秒 660Hz
ffmpeg -v error -y -f lavfi -i testsrc2=s=1280x720:r=30:d=9 \
  -f lavfi -i "sine=f=440:d=3,apad=pad_dur=3[a];sine=f=660:d=3[b];[a][b]concat=n=2:v=0:a=1" \
  -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac "$T/a.mp4"
# b.mp4：640x360、4 秒、有聲音
ffmpeg -v error -y -f lavfi -i testsrc=s=640x360:r=30:d=4 -f lavfi -i "sine=f=330:d=4" \
  -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac "$T/b.mp4"
# noisy.mp4：a.mp4 的聲音（音量減半）加上粉紅雜音；3～6 秒只有雜音
ffmpeg -v error -y -i "$T/a.mp4" -f lavfi -i "anoisesrc=c=pink:a=0.05:d=9" \
  -filter_complex "[0:a]volume=0.5[s];[s][1:a]amix=inputs=2:normalize=0[a]" \
  -map 0:v -map "[a]" -c:v copy -c:a aac "$T/noisy.mp4"
# gray.mp4：灰色畫面的「講者」、12 秒；slides.pdf：紅、綠、藍三頁
ffmpeg -v error -y -f lavfi -i color=c=0x808080:s=1280x720:r=30:d=12 -f lavfi -i "sine=f=440:d=12" \
  -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac "$T/gray.mp4"
python3 tests/make_pdf.py "$T/slides.pdf" 3
cat > "$T/times.txt" <<'EOF'
# 測試時間表
0:02   1      # 0～2 秒講者全螢幕
0:05          # 下一頁＝第 2 頁
7.5    3
0:10   -      # 回到講者
EOF
cat > "$T/a.srt" <<'EOF'
1
00:00:01,000 --> 00:00:04,000
測試字幕，繁體中文

EOF

# ── basic：基本 ffmpeg 腳本 ──
t_trim() {
  scripts/trim.sh "$T/a.mp4" 00:00:02 00:00:05 "$T/trim.mp4"
  expect_near "$(dur "$T/trim.mp4")" 3 0.1
}
t_concat() {
  scripts/concat.sh "$T/concat.mp4" "$T/a.mp4" "$T/a.mp4"
  expect_near "$(dur "$T/concat.mp4")" 18 0.2
}
t_vertical() {
  scripts/vertical.sh "$T/a.mp4" "$T/vertical.mp4"
  expect_eq "$(size "$T/vertical.mp4")" 1080x1920
}
t_volume() {
  scripts/volume.sh "$T/a.mp4" 0.5 "$T/vol.mp4"
  has_audio "$T/vol.mp4"
  expect_near "$(dur "$T/vol.mp4")" 9 0.1
}
t_burn() {
  scripts/burn-subs.sh "$T/a.mp4" "$T/a.srt" "$T/sub.mp4"
  expect_differs "$T/a.mp4" "$T/sub.mp4" 2
}

# ── denoise：降噪 ──
t_denoise() { # 強度 至少降低的 dB
  scripts/denoise.sh -l "$1" -o "$T/dn_$1.mp4" "$T/noisy.mp4"
  expect_quieter "$T/noisy.mp4" "$T/dn_$1.mp4" "$2"
  expect_near "$(dur "$T/dn_$1.mp4")" 9 0.05
  [ "$(video_md5 "$T/noisy.mp4")" = "$(video_md5 "$T/dn_$1.mp4")" ] || fail_with "影像串流應直接複製、不重新編碼"
}
t_denoise_light() { t_denoise light 4; }
t_denoise_medium() { t_denoise medium 6; }
t_denoise_strong() { t_denoise strong 10; }

# ── slides：PDF 簡報子母畫面 ──
GRAY="128 128 128" RED="255 0 0" GREEN="0 204 0" BLUE="0 0 255"
t_slides() {
  .venv/bin/python scripts/slides.py "$T/gray.mp4" "$T/slides.pdf" "$T/times.txt" -o "$T/sl.mp4"
  expect_eq "$(size "$T/sl.mp4")" 1920x1080
  expect_near "$(dur "$T/sl.mp4")" 12 0.1
  has_audio "$T/sl.mp4" || fail_with "應保留聲音"
  expect_color "$T/sl.mp4" 1   960 250 "$GRAY"  "講者全螢幕"
  expect_color "$T/sl.mp4" 2.3 960 250 "$RED"   "第 1 頁"
  expect_color "$T/sl.mp4" 4.8 960 250 "$RED"   "第 1 頁到 5 秒"
  expect_color "$T/sl.mp4" 5.2 960 250 "$GREEN" "沒寫頁碼＝第 2 頁"
  expect_color "$T/sl.mp4" 8   960 250 "$BLUE"  "第 3 頁"
  expect_color "$T/sl.mp4" 11  960 250 "$GRAY"  "回到講者"
  expect_color "$T/sl.mp4" 3   1700 120 "$GRAY" "右上角講者"
  expect_color "$T/sl.mp4" 3   200 900 "$RED"   "左下角是投影片"
}
t_slides_pip_pos() {
  .venv/bin/python scripts/slides.py "$T/gray.mp4" "$T/slides.pdf" "$T/times.txt" -o "$T/sl_bl.mp4" --pip-pos bl --pip-size 0.2
  expect_color "$T/sl_bl.mp4" 3 150 1000 "$GRAY" "左下角講者"
  expect_color "$T/sl_bl.mp4" 3 1700 120 "$RED"  "右上角是投影片"
}
# 換頁時間表的「時間 頁碼」轉成「頁碼@秒」，例如 1@0.0 2@3.0
cues() { python3 - "$1" <<'PY'
import sys
out = []
for line in open(sys.argv[1], encoding="utf-8"):
    f = line.split("#")[0].split()
    if f:
        m, s = f[0].split(":")
        out.append(f"{f[1]}@{int(m) * 60 + float(s):.1f}")
print(" ".join(out))
PY
}
expect_cues() { # 時間表 "頁碼@秒 …"（每個時間容許 ±0.5 秒）
  local got; got="$(cues "$1")"
  python3 -c '
import sys
g, w = sys.argv[1].split(), sys.argv[2].split()
ok = len(g) == len(w) and all(a.split("@")[0] == b.split("@")[0] and abs(float(a.split("@")[1]) - float(b.split("@")[1])) <= 0.5 for a, b in zip(g, w))
sys.exit(0 if ok else 1)' "$got" "$2" || fail_with "換頁預期 $2，實際 $got"
}
t_slide_sync() {
  FAKE_WHISPER_SEGMENTS=tests/fixtures/lecture-segments.json \
    .venv/bin/python scripts/slide_sync.py "$T/gray.mp4" tests/fixtures/slides-zh.pdf -o "$T/auto.txt"
  expect_cues "$T/auto.txt" "1@0.0 2@3.0 3@6.0 4@8.9"
  expect_contains "$T/auto.txt" "吻合"
  .venv/bin/python scripts/slides.py "$T/gray.mp4" tests/fixtures/slides-zh.pdf "$T/auto.txt" -o "$T/auto_sl.mp4"
  expect_near "$(dur "$T/auto_sl.mp4")" 12 0.1
}
t_slide_sync_srt() { # 閒聊多、關鍵字少：要在提到新主題時才換頁，不能太早
  .venv/bin/python scripts/slide_sync.py "$T/gray.mp4" tests/fixtures/slides-zh.pdf --srt tests/fixtures/lecture-sparse.srt -o "$T/sparse.txt"
  expect_cues "$T/sparse.txt" "1@0.0 2@3.5 3@6.5 4@9.5"
}
t_slides_errors() {
  printf '0:05 9\n' > "$T/bad1.txt"
  if .venv/bin/python scripts/slides.py "$T/gray.mp4" "$T/slides.pdf" "$T/bad1.txt" -o "$T/x.mp4" 2>"$T/err.txt"; then fail_with "頁碼超出應該失敗"; fi
  expect_contains "$T/err.txt" "第 9 頁不存在"
  printf '0:05 1\n0:03 2\n' > "$T/bad2.txt"
  if .venv/bin/python scripts/slides.py "$T/gray.mp4" "$T/slides.pdf" "$T/bad2.txt" -o "$T/x.mp4" 2>"$T/err.txt"; then fail_with "時間倒退應該失敗"; fi
  expect_contains "$T/err.txt" "必須比上一行晚"
}

# ── web：網頁介面（後端 API） ──
t_web() {
  local port=$(( 20000 + RANDOM % 20000 )) B id st
  B="http://127.0.0.1:$port"
  FAKE_WHISPER_SEGMENTS=tests/fixtures/lecture-segments.json .venv/bin/python web/server.py --port "$port" >"$T/web.log" 2>&1 &
  local pid=$!
  trap 'kill $pid 2>/dev/null' RETURN
  for _ in $(seq 50); do curl -sf "$B/api/info" >/dev/null && break; sleep 0.2; done
  curl -sf "$B/" | grep -q "一鍵剪片" || fail_with "首頁打不開" || return 1
  jq_() { python3 -c "import json,sys;d=json.load(sys.stdin);print($1)"; }
  local v p
  v="$(curl -s -T "$T/gray.mp4" "$B/api/upload?name=web-test.mp4" | jq_ 'd["path"]')"
  p="$(curl -s -T tests/fixtures/slides-zh.pdf "$B/api/upload?name=%E7%B0%A1%E5%A0%B1.pdf" | jq_ 'd["path"]')"
  expect_contains <(curl -s -T tests/make_pdf.py "$B/api/upload?name=x.py") "只能上傳"
  id="$(curl -s -X POST "$B/api/jobs" -d "{\"video\":\"$v\",\"pdf\":\"$p\",\"options\":{\"denoise\":null,\"cut\":false,\"platforms\":[]}}" | jq_ 'd["id"]')"
  wait_job() { for _ in $(seq 120); do st="$(curl -s "$B/api/jobs/$id" | jq_ 'd["status"]')"; [ "$st" = running ] || break; sleep 1; done; }
  wait_job
  expect_eq "$st" "done" "第一次處理"
  expect_cues <(curl -s "$B/api/jobs/$id/slides" | python3 -c '
import json,sys
for r in json.load(sys.stdin)["rows"]: print("%d:%04.1f %s" % (r["time"] // 60, r["time"] % 60, r["page"]))') "1@0.0 2@3.0 3@6.0 4@8.9"
  expect_eq "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/jobs/$id/page/2.png")" 200
  expect_eq "$(curl -s -o /dev/null -w '%{http_code}' -H 'Range: bytes=0-99' "$B/api/jobs/$id/files/final.mp4")" 206
  expect_eq "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/jobs/$id/files/..%2F..%2Fweb.log")" 403
  # 校對講稿 → 從第 5 步重跑：不重新聽寫
  curl -s "$B/api/jobs/$id/subs" | python3 -c '
import json,sys
d=json.load(sys.stdin); d["cues"][0]["text"]="網頁校對"; print(json.dumps(d))' > "$T/cues.json"
  curl -s -X PUT "$B/api/jobs/$id/subs" --data-binary @"$T/cues.json" >/dev/null
  curl -s -X POST "$B/api/jobs/$id/rerun" -d '{"from":5}' >/dev/null
  wait_job
  expect_eq "$st" "done" "改字幕後重跑"
  expect_contains "output/web/$id/subtitles.srt" "網頁校對"
  curl -s "$B/api/jobs/$id" | jq_ '" ".join(d["steps"])' > "$T/steps.txt"
  expect_contains "$T/steps.txt" "reused reused reused"
  # 修改換頁 → 從第 3 步重跑
  curl -s -X PUT "$B/api/jobs/$id/slides" -d '{"rows":[{"time":0,"page":"1"},{"time":5,"page":"3"}]}' >/dev/null
  curl -s -X POST "$B/api/jobs/$id/rerun" -d '{"from":3}' >/dev/null
  wait_job
  expect_eq "$st" "done" "改換頁後重跑"
  expect_contains "output/web/$id/slide-times.txt" "0:05.0   3"
  expect_contains <(curl -s -X PUT "$B/api/jobs/$id/slides" -d '{"rows":[{"time":1,"page":"9"}]}') "第 9 頁不存在"
  rm -rf "output/web/${id:?}" "${ROOT:?}/${v:?}" "${ROOT:?}/${p:?}"
}

# ── subtitles：Whisper 字幕（假模型） ──
t_transcribe() {
  .venv/bin/python scripts/transcribe.py "$T/a.mp4" --out "$T/t.srt" --max-chars 18
  expect_contains "$T/t.srt" "00:00:00,500 --> 00:00:02,500"
  expect_contains "$T/t.srt" "歡迎收看今天的節目"            # 簡體已轉繁體
  expect_contains "$T/t.srt" "軟體"                         # 台灣用語（软件 → 軟體）
  expect_eq "$(grep -c -- '-->' "$T/t.srt")" 2 "空白段落應被略過"
  python3 -c 'import sys;sys.exit(any(len(l.rstrip("\n"))>18 and "-->" not in l for l in open(sys.argv[1],encoding="utf-8")))' "$T/t.srt" \
    || fail_with "有超過 18 字的行"
}
t_auto_subtitle() {
  mkdir -p subtitles
  scripts/auto-subtitle.sh "$T/a.mp4" tiny "$T/auto.mp4"
  expect_differs "$T/a.mp4" "$T/auto.mp4" 1
  rm -f subtitles/a.srt
}

# ── silence：Auto-Editor 剪靜音 ──
t_cut_silence() {
  scripts/cut-silence.sh -o "$T/cut.mp4" "$T/a.mp4"
  expect_near "$(dur "$T/cut.mp4")" 6.4 0.3 "9 秒剪掉約 2.6 秒靜音"
}
t_cut_silence_speed() {
  scripts/cut-silence.sh -s 4 -o "$T/fast.mp4" "$T/a.mp4"
  expect_near "$(dur "$T/fast.mp4")" 7.1 0.3 "靜音改 4 倍速"
}
t_cut_silence_export() {
  scripts/cut-silence.sh -e premiere -o "$T/cut_pr" "$T/a.mp4"
  expect_file "$T/cut_pr.xml"
  expect_contains "$T/cut_pr.xml" "<xmeml"
}

# ── motion：HyperFrames ──
t_motion_lint() {
  (cd motion && npx --yes hyperframes@0.10.15 lint ./ ) | tee "$T/lint.txt"
  expect_contains "$T/lint.txt" "0 errors"
}
t_motion_intro() {
  scripts/motion.sh intro --title '測試 "標題"' --subtitle "副標" -o "$T/intro.mp4"
  expect_eq "$(size "$T/intro.mp4")" 1920x1080
  expect_near "$(dur "$T/intro.mp4")" 4 0.1
  has_audio "$T/intro.mp4" || fail_with "片頭應有靜音音軌"
}
t_motion_lower_third() {
  scripts/motion.sh lower-third --name "林小美" --role "主持人" --accent "#2f80ed" -o "$T/lt.mov"
  pf="$(ffprobe -v error -select_streams v:0 -show_entries stream=pix_fmt -of csv=p=0 "$T/lt.mov")"
  [[ "$pf" == yuva* ]] || fail_with "人名條應有透明通道，實際 $pf"
  scripts/motion.sh overlay "$T/a.mp4" "$T/lt.mov" --at 1 -o "$T/ov.mp4"
  expect_eq "$(size "$T/ov.mp4")" 1280x720
  expect_differs "$T/a.mp4" "$T/ov.mp4" 3
}
t_motion_bookend() {
  scripts/motion.sh end-card --cta "下集見" -o "$T/end.mp4"
  scripts/motion.sh bookend "$T/b.mp4" --intro "$T/intro.mp4" --end "$T/end.mp4" -o "$T/be.mp4"
  expect_eq "$(size "$T/be.mp4")" 640x360 "配合主影片解析度"
  expect_near "$(dur "$T/be.mp4")" 13 0.3 "4 + 4 + 5 秒"
}

# ── ff：ffmpeg-skill ──
t_ff_probe() {
  scripts/ff.sh probe "$T/a.mp4" | tee "$T/probe.txt"
  expect_contains "$T/probe.txt" "1280x720"
}
t_ff_deliver() {
  scripts/ff.sh deliver "$T/a.mp4" youtube shorts --blur -d "$T/deliver"
  expect_eq "$(size "$T/deliver/a_youtube.mp4")" 1920x1080
  expect_eq "$(size "$T/deliver/a_shorts.mp4")" 1080x1920
  expect_contains "$T/deliver/a_shorts_check.txt" "0 failed"
}
t_ff_check_fail() {
  # 9:16 平台檢查 16:9 影片應該失敗
  if scripts/ff.sh check "$T/a.mp4" shorts >"$T/chk.txt"; then fail_with "應該檢查不通過"; fi
  expect_contains "$T/chk.txt" "FAIL"
}

# ── clip：MakeMyClip Editor ──
t_clip_clean() {
  MAKEMYCLIP_WORKSPACE="$T/mmc" scripts/clip.sh clean "$T/a.mp4" --vertical --loudness -14 -o "$T/clean.mp4"
  expect_eq "$(size "$T/clean.mp4")" 1080x1920
  expect_near "$(dur "$T/clean.mp4")" 6.2 0.3
}
t_clip_fcpxml() {
  MAKEMYCLIP_WORKSPACE="$T/mmc" scripts/clip.sh clean "$T/a.mp4" --format fcpxml -o "$T/clean.fcpxml"
  expect_contains "$T/clean.fcpxml" "<fcpxml"
}

# ── pipeline：一鍵完整流程 ──
t_pipeline() {
  scripts/pipeline.sh "$T/a.mp4" -o "$T/pipe" --model tiny \
    --title "標題" --name "林小美" --role "主持人" --end-card --platforms shorts --blur
  expect_file "$T/pipe/subtitles.srt"
  expect_contains "$T/pipe/subtitles.srt" "歡迎收看"
  expect_near "$(dur "$T/pipe/final.mp4")" 15.4 0.5 "4 秒片頭 + 約 6.4 秒 + 5 秒片尾"
  expect_eq "$(size "$T/pipe/final_shorts.mp4")" 1080x1920
  expect_contains "$T/pipe/final_shorts_check.txt" "0 failed"
}
t_pipeline_slides() {
  scripts/pipeline.sh "$T/gray.mp4" -o "$T/pipe3" --slides "$T/slides.pdf" --slide-times "$T/times.txt" --no-cut --no-subs --no-deliver
  expect_color "$T/pipe3/final.mp4" 5.2 960 250 "$GREEN" "第 2 頁"
}
t_pipeline_slides_auto() {
  FAKE_WHISPER_SEGMENTS=tests/fixtures/lecture-segments.json \
    scripts/pipeline.sh "$T/gray.mp4" -o "$T/pipe4" --slides tests/fixtures/slides-zh.pdf --no-cut --no-subs --no-deliver
  expect_cues "$T/pipe4/slide-times.txt" "1@0.0 2@3.0 3@6.0 4@8.9"
  expect_near "$(dur "$T/pipe4/final.mp4")" 12 0.1
}
t_srt_remap() { # 剪掉 2～3 秒、5～6 秒（timebase 10）
  printf '{"version":"1","source":"x","timebase":"10/1","chunks":[[0,20,1.0],[20,30,99999.0],[30,50,1.0],[50,60,99999.0],[60,90,1.0]]}' > "$T/cut.json"
  printf '1\n00:00:01,000 --> 00:00:01,800\n第一句\n\n2\n00:00:02,200 --> 00:00:02,800\n整句被剪掉\n\n3\n00:00:03,500 --> 00:00:05,500\n跨過剪掉的地方\n\n4\n00:00:07,000 --> 00:00:08,000\n最後一句\n' > "$T/orig.srt"
  .venv/bin/python scripts/srt_remap.py "$T/orig.srt" "$T/cut.json" -o "$T/remap.srt" 2>"$T/err.txt"
  expect_contains "$T/remap.srt" "00:00:01,000 --> 00:00:01,800"
  expect_contains "$T/remap.srt" "00:00:02,500 --> 00:00:04,000"   # 3.5→2.5，5.5 落在剪掉處→4.0
  expect_contains "$T/remap.srt" "00:00:05,000 --> 00:00:06,000"   # 7→5、8→6
  if grep -q "整句被剪掉" "$T/remap.srt"; then fail_with "整句在靜音裡應該略過"; fi
  expect_contains "$T/err.txt" "1 句整段落在剪掉的靜音裡"
}
t_pipeline_transcript() { # 校對講稿後改剪輯門檻：不重新聽寫，校對保留，時間重新換算
  sed 's/歡迎收看/校對過的/' "$T/pipe/transcript.srt" > "$T/fixed_tr.srt"
  scripts/pipeline.sh "$T/a.mp4" -o "$T/pipe5" --transcript "$T/fixed_tr.srt" --margin 0.5s --no-deliver 2>"$T/log5.txt"
  if grep -q "聽寫（Whisper）" "$T/log5.txt"; then fail_with "有講稿時不應該重新聽寫"; fi
  expect_contains "$T/pipe5/subtitles.srt" "校對過的"
  expect_file "$T/pipe5/work/cut.json"
  expect_near "$(dur "$T/pipe5/final.mp4")" 7 0.4 "保留 0.5 秒：3+0.5+0.5+3"
}
t_pipeline_platform_limit() { # 超過平台長度上限的略過，不算失敗
  ffmpeg -v error -y -f lavfi -i color=c=gray:s=320x240:r=15:d=100 -f lavfi -i "sine=d=100" -shortest \
    -c:v libx264 -pix_fmt yuv420p -c:a aac "$T/long100.mp4"
  scripts/pipeline.sh "$T/long100.mp4" -o "$T/pipe6" --no-cut --no-subs --platforms reels 2>"$T/log6.txt"
  expect_contains "$T/log6.txt" "略過 reels"
  [ ! -e "$T/pipe6/final_reels.mp4" ] || fail_with "不應該輸出 Reels"
}
t_pipeline_srt() {
  sed 's/歡迎收看/校對過的/' "$T/pipe/subtitles.srt" > "$T/fixed.srt"
  scripts/pipeline.sh "$T/noisy.mp4" -o "$T/pipe2" --denoise --srt "$T/fixed.srt" --no-deliver
  expect_file "$T/pipe2/work/00_denoise.mp4"
  expect_contains "$T/pipe2/subtitles.srt" "校對過的"
  expect_near "$(dur "$T/pipe2/final.mp4")" 6.4 0.3
}

# ── 執行 ──
groups=("$@"); [ ${#groups[@]} -gt 0 ] || groups=(basic denoise slides subtitles silence motion ff clip pipeline web)
for g in "${groups[@]}"; do
  echo; echo "[$g]"
  case "$g" in
    basic) run "trim.sh 裁剪" t_trim; run "concat.sh 拼接" t_concat; run "vertical.sh 轉直式" t_vertical
           run "volume.sh 調音量" t_volume; run "burn-subs.sh 燒錄字幕" t_burn ;;
    denoise) run "denoise.sh light" t_denoise_light; run "denoise.sh medium" t_denoise_medium
             run "denoise.sh strong" t_denoise_strong ;;
    slides) run "slides.py 子母畫面與換頁時間" t_slides; run "slides.py 講者位置與大小" t_slides_pip_pos
            run "slides.py 時間表錯誤檢查" t_slides_errors
            run "slide_sync.py 自動判斷換頁" t_slide_sync; run "slide_sync.py 用字幕、關鍵字少" t_slide_sync_srt ;;
    subtitles) run "transcribe.py 產生 SRT、轉繁體、換行" t_transcribe; run "auto-subtitle.sh 聽寫並燒錄" t_auto_subtitle ;;
    silence) run "cut-silence.sh 剪靜音" t_cut_silence; run "cut-silence.sh 靜音加速" t_cut_silence_speed
             run "cut-silence.sh 匯出 Premiere" t_cut_silence_export ;;
    motion) run "HyperFrames lint" t_motion_lint; run "motion.sh 片頭" t_motion_intro
            run "motion.sh 人名條（透明）＋疊加" t_motion_lower_third; run "motion.sh 片尾＋片頭片尾拼接" t_motion_bookend ;;
    ff) run "ff.sh probe" t_ff_probe; run "ff.sh deliver youtube＋shorts" t_ff_deliver; run "ff.sh check 偵測不合規格" t_ff_check_fail ;;
    clip) run "clip.sh clean 直式＋音量" t_clip_clean; run "clip.sh clean 匯出 FCPXML" t_clip_fcpxml ;;
    pipeline) run "pipeline.sh 完整流程" t_pipeline; run "pipeline.sh 降噪＋校對過的字幕" t_pipeline_srt
              run "pipeline.sh 簡報" t_pipeline_slides; run "pipeline.sh 簡報自動換頁" t_pipeline_slides_auto
              run "srt_remap.py 字幕時間換算" t_srt_remap; run "pipeline.sh 校對講稿後改剪輯" t_pipeline_transcript
              run "pipeline.sh 超過平台長度上限" t_pipeline_platform_limit ;;
    web) run "網頁介面：上傳、處理、修改、局部重跑" t_web ;;
    *) echo "不認得的群組：$g" >&2; exit 2 ;;
  esac
done

echo
echo "通過 ${pass}，失敗 $fail"
if [ "$fail" -gt 0 ]; then printf '  - %s\n' "${failed[@]}"; exit 1; fi
