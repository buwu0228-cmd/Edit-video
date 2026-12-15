#!/usr/bin/env bash
# 一鍵安裝本專案所有依賴，最後列出檢查結果
#
# 用法：scripts/setup.sh [選項]
#   --check              只檢查目前安裝狀態，不安裝任何東西
#   --no-system          不用 brew／apt 安裝系統套件（只建 Python 環境、準備 Node 工具）
#   --whisper-cpp [模型] 另外安裝 whisper.cpp 並下載模型（MakeMyClip 字幕用），模型預設 small
#                        可用 tiny / base / small / medium / large-v3
#   --prefetch [模型]    預先下載 faster-whisper 模型（Whisper 字幕用），預設 large-v3-turbo（約 1.6 GB）
#   --no-db              不建立本機 PostgreSQL 資料庫（沒有資料庫也能剪片，只是不留紀錄）
#   --no-freshclam       不下載 ClamAV 病毒碼（CI 預設不下載，測試用 tests/fixtures 的測試病毒碼）
#
# 會安裝：
#   系統   ffmpeg、Python 3、Noto Sans CJK 中文字型、poppler（PDF 簡報用；macOS 另含 Node.js）、
#          ClamAV（掃毒）、PostgreSQL（本機資料庫，不開網路連接埠）
#   Python 專案內的 .venv：faster-whisper、opencc、auto-editor、OpenCV（requirements.txt）
#   Node   HyperFrames 渲染用的 Chrome、ffmpeg-skill（裝到 .claude/skills/）
#
# 支援 macOS（Homebrew）與 Debian／Ubuntu（apt）；其他系統請依檢查結果手動安裝缺少的項目。
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VENV="$ROOT/.venv"
cd "$ROOT" || exit 1

usage() { awk 'NR>1 && /^#/ {sub(/^# ?/, ""); print; next} NR>1 {exit}' "$0"; exit 1; }
say()  { printf '\n\033[1m━━ %s ━━\033[0m\n' "$*"; }
info() { printf '  %s\n' "$*"; }
warn() { printf '  \033[33m! %s\033[0m\n' "$*"; }
has()  { command -v "$1" >/dev/null 2>&1; }

check_only=0 system=1 whispercpp="" prefetch="" with_db=1 freshclam=1
[ -n "${CI:-}" ] && freshclam=0
while [ $# -gt 0 ]; do
  case "$1" in
    --check) check_only=1; shift ;;
    --no-system) system=0; shift ;;
    --whisper-cpp)
      if [ $# -ge 2 ] && [[ "$2" != --* ]]; then whispercpp="$2"; shift 2; else whispercpp="small"; shift; fi ;;
    --prefetch)
      if [ $# -ge 2 ] && [[ "$2" != --* ]]; then prefetch="$2"; shift 2; else prefetch="large-v3-turbo"; shift; fi ;;
    --no-db) with_db=0; shift ;;
    --no-freshclam) freshclam=0; shift ;;
    -h|--help) usage ;;
    *) echo "不認得的選項：$1" >&2; usage ;;
  esac
done

OS="$(uname -s)"
SUDO=""; [ "$(id -u)" -ne 0 ] && has sudo && SUDO="sudo"

node_major() { has node && node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0; }
node_ok() { has node && node -e 'const [a,b]=process.versions.node.split(".").map(Number);process.exit(a>22||(a===22&&b>=19)?0:1)'; }
# ffmpeg 是否含燒錄字幕（libass）與 H.264 編碼（libx264）
ffmpeg_full() { "${1:-ffmpeg}" -hide_banner -buildconf 2>/dev/null | grep -q libass && "${1:-ffmpeg}" -hide_banner -buildconf 2>/dev/null | grep -q libx264; }
py_ok() { has python3 && python3 -c 'import sys;sys.exit(0 if sys.version_info>=(3,10) else 1)'; }

pg_bin() {
  if has pg_ctl; then dirname "$(command -v pg_ctl)"; return 0; fi
  for d in /usr/lib/postgresql/*/bin /opt/homebrew/opt/postgresql@*/bin /usr/local/opt/postgresql@*/bin; do
    [ -x "$d/pg_ctl" ] && { echo "$d"; return 0; }
  done
  return 1
}

# ───────────────────────── 安裝 ─────────────────────────
install_security() {
  say "5. 掃毒與本機資料庫"
  if has clamscan; then
    if [ "$freshclam" -eq 1 ]; then
      info "更新 ClamAV 病毒碼（freshclam，第一次約 200 MB）"
      if [ "$OS" = Linux ] && pgrep -x freshclam >/dev/null 2>&1; then
        info "系統的 freshclam 服務已在自動更新病毒碼"
      else
        $SUDO freshclam --quiet && info "病毒碼已更新" || warn "病毒碼更新失敗（網路或下載次數限制），請稍後再執行：freshclam"
      fi
    else
      info "略過下載病毒碼（--no-freshclam）"
    fi
  else
    warn "沒有 ClamAV：網頁會拒絕上傳、剪片流程會停止（掃毒是必要的）"
  fi
  if [ "$with_db" -eq 1 ]; then
    if pg_bin >/dev/null; then
      scripts/db.sh init || warn "本機資料庫建立失敗（不影響剪片），可稍後執行 scripts/db.sh init"
    else
      warn "沒有 PostgreSQL，略過本機資料庫（不影響剪片）"
    fi
  fi
}

install_system() {
  say "1. 系統套件"
  if [ "$OS" = Darwin ]; then
    if ! has brew; then
      warn "找不到 Homebrew，請先到 https://brew.sh 安裝，再重新執行本腳本"
      return
    fi
    pkgs=()
    has ffmpeg || pkgs+=(ffmpeg)
    py_ok || pkgs+=(python@3.12)
    node_ok || pkgs+=(node)
    has pdftoppm || pkgs+=(poppler)
    has clamscan || pkgs+=(clamav)
    [ "$with_db" -eq 1 ] && ! pg_bin >/dev/null && pkgs+=(postgresql@16)
    if [ ${#pkgs[@]} -gt 0 ]; then info "brew install ${pkgs[*]}"; brew install "${pkgs[@]}"; else info "ffmpeg、Python、Node.js、poppler、ClamAV 都已安裝"; fi
    # Homebrew 的 ClamAV 需要先有 freshclam.conf 才能更新病毒碼
    etc="$(brew --prefix 2>/dev/null)/etc/clamav"
    if [ -f "$etc/freshclam.conf.sample" ] && [ ! -f "$etc/freshclam.conf" ]; then
      sed '/^Example/d' "$etc/freshclam.conf.sample" > "$etc/freshclam.conf"
    fi
    # Homebrew 的 ffmpeg 已不含 libass（燒錄字幕需要），改用完整版 ffmpeg-full
    if ! ffmpeg_full; then
      info "目前的 ffmpeg 缺少 libass／libx264，改裝 ffmpeg-full"
      brew install ffmpeg-full || warn "ffmpeg-full 安裝失敗"
      full="$(brew --prefix ffmpeg-full 2>/dev/null)/bin/ffmpeg"
      if [ -x "$full" ] && ffmpeg_full "$full" && ! ffmpeg_full; then
        brew unlink ffmpeg >/dev/null 2>&1 || true
        brew link --force --overwrite ffmpeg-full >/dev/null 2>&1 || true
        hash -r
        if ! ffmpeg_full; then
          warn "請把 ffmpeg-full 加到 PATH 最前面（加進 ~/.zshrc）："
          warn "  export PATH=\"$(dirname "$full"):\$PATH\""
          PATH="$(dirname "$full"):$PATH"; export PATH
        fi
      fi
    fi
    if ! ls ~/Library/Fonts/NotoSansCJK* /Library/Fonts/NotoSansCJK* >/dev/null 2>&1; then
      info "brew install --cask font-noto-sans-cjk-tc"
      brew install --cask font-noto-sans-cjk-tc || warn "中文字型安裝失敗；字幕可改用系統的 PingFang TC（FONT=\"PingFang TC\"）"
    fi
  elif has apt-get; then
    pkgs=()
    has ffmpeg || pkgs+=(ffmpeg)
    py_ok || pkgs+=(python3)
    python3 -m venv --help >/dev/null 2>&1 && python3 -c 'import ensurepip' 2>/dev/null || pkgs+=(python3-venv)
    has fc-list && fc-list :lang=zh-tw family 2>/dev/null | grep -qi "noto sans cjk" || pkgs+=(fonts-noto-cjk)
    has curl || pkgs+=(curl)
    has pdftoppm || pkgs+=(poppler-utils)
    has clamscan || pkgs+=(clamav clamav-freshclam)
    [ "$with_db" -eq 1 ] && ! pg_bin >/dev/null && pkgs+=(postgresql)
    if [ ${#pkgs[@]} -gt 0 ]; then
      info "apt-get install ${pkgs[*]}"
      $SUDO apt-get update -qq && $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq -o Dpkg::Use-Pty=0 "${pkgs[@]}" >/dev/null || warn "apt 安裝失敗，請手動安裝：${pkgs[*]}"
    else
      info "ffmpeg、Python、中文字型、poppler 都已安裝"
    fi
    if ! node_ok; then
      warn "Node.js 需要 22.19 以上（目前：$(has node && node --version || echo 未安裝)）"
      warn "建議用 nvm 安裝：https://github.com/nvm-sh/nvm ，再執行 nvm install 24"
    fi
  else
    warn "無法自動安裝系統套件（不是 macOS 也沒有 apt），請依最後的檢查結果手動安裝"
  fi
}

install_python() {
  say "2. Python 環境（.venv）"
  if ! py_ok; then warn "需要 Python 3.10 以上，略過"; return; fi
  if [ ! -x "$VENV/bin/python" ]; then
    info "建立 .venv"
    python3 -m venv "$VENV" || { warn "建立 .venv 失敗（Debian／Ubuntu 需要 python3-venv）"; return; }
  fi
  "$VENV/bin/python" -m pip install -q --upgrade pip
  info "pip install -r requirements.txt"
  "$VENV/bin/python" -m pip install -q -r requirements.txt || warn "Python 套件安裝失敗"
  if [ -n "$prefetch" ]; then
    info "預先下載 faster-whisper 模型 ${prefetch}（從 Hugging Face）"
    "$VENV/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('$prefetch', device='cpu', compute_type='int8')" \
      && info "模型已下載" || warn "模型下載失敗，第一次產生字幕時會再自動下載"
  fi
}

install_node_tools() {
  say "3. Node 工具（HyperFrames、ffmpeg-skill）"
  if ! has node; then warn "沒有 Node.js，略過"; return; fi
  if node_ok; then
    info "HyperFrames：準備渲染用的 Chrome"
    (cd motion && npx --yes hyperframes@0.10.15 browser ensure >/dev/null 2>&1) && info "Chrome 已就緒" || warn "Chrome 準備失敗，第一次渲染時會再試"
  else
    warn "HyperFrames 需要 Node.js 22.19 以上，略過"
  fi
  if py_ok; then
    info "ffmpeg-skill：安裝到 .claude/skills/ffmpeg-skill"
    scripts/ff.sh install >/dev/null 2>&1 && info "已安裝" || warn "ffmpeg-skill 安裝失敗"
  fi
  if [ "$(node_major)" -lt 24 ]; then
    info "MakeMyClip 需要 Node 24：目前是 $(node --version)，scripts/clip.sh 會透過 npx 暫時使用 Node 24"
  fi
}

install_whispercpp() {
  [ -n "$whispercpp" ] || return 0
  say "4. whisper.cpp（MakeMyClip 字幕用）"
  if ! has whisper-cli; then
    if [ "$OS" = Darwin ] && has brew; then
      info "brew install whisper-cpp"; brew install whisper-cpp || warn "whisper-cpp 安裝失敗"
    else
      warn "請依 https://github.com/ggml-org/whisper.cpp 自行編譯，並把 whisper-cli 放進 PATH"
      warn "（或設定 MAKEMYCLIP_WHISPER_PATH 指向 whisper-cli）"
    fi
  fi
  model="ggml-${whispercpp}.bin"
  mkdir -p models
  if [ -f "models/$model" ]; then
    info "模型已存在：models/$model"
  else
    info "下載 models/${model}（從 Hugging Face）"
    curl -fL --progress-bar -o "models/$model.part" \
      "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$model" \
      && mv "models/$model.part" "models/$model" && info "已下載" \
      || { rm -f "models/$model.part"; warn "模型下載失敗"; }
  fi
}

# ───────────────────────── 檢查 ─────────────────────────
ok=0; bad=0; opt=0
row() { # 狀態 名稱 說明
  case "$1" in
    ok)  printf '  \033[32m✓\033[0m %-22s %s\n' "$2" "$3"; ok=$((ok + 1)) ;;
    bad) printf '  \033[31m✗\033[0m %-22s %s\n' "$2" "$3"; bad=$((bad + 1)) ;;
    opt) printf '  \033[90m-\033[0m %-22s %s\n' "$2" "$3"; opt=$((opt + 1)) ;;
  esac
}

check() {
  say "檢查結果"
  if has ffmpeg; then
    v="$(ffmpeg -version | head -1 | awk '{print $3}')"
    cfg="$(ffmpeg -hide_banner -buildconf 2>/dev/null)"
    hint=""; [ "$OS" = Darwin ] && hint="；請執行 brew install ffmpeg-full"
    miss=""; grep -q libass <<<"$cfg" || miss+=" libass"; grep -q libx264 <<<"$cfg" || miss+=" libx264"
    [ -z "$miss" ] && row ok ffmpeg "$v" || row bad ffmpeg "${v}，缺少${miss}（字幕或編碼會失敗${hint}）"
  else row bad ffmpeg "未安裝（所有功能都需要）"; fi

  py_ok && row ok Python "$(python3 --version | awk '{print $2}')" || row bad Python "需要 3.10 以上"

  if [ -x "$VENV/bin/python" ]; then
    for m in faster_whisper opencc; do
      "$VENV/bin/python" -c "import $m" 2>/dev/null && row ok "$m" "（.venv）" || row bad "$m" "未安裝（Whisper 字幕需要）"
    done
    "$VENV/bin/python" -c "import cv2; cv2.TrackerCSRT_create" 2>/dev/null && row ok OpenCV "$("$VENV/bin/python" -c 'import cv2; print(cv2.__version__)')（.venv，講者追蹤）" \
      || row bad OpenCV "未安裝（講者追蹤需要；pip install opencv-contrib-python-headless）"
    [ -x "$VENV/bin/auto-editor" ] && row ok auto-editor "$("$VENV/bin/auto-editor" --version 2>/dev/null)（.venv）" || row bad auto-editor "未安裝（剪靜音需要）"
  else
    row bad ".venv" "未建立（Whisper 字幕、剪靜音需要）"
  fi

  if [ "$OS" = Darwin ]; then
    row ok "CJK font" "macOS 內建 PingFang TC"
  elif has fc-list; then
    fams="$(fc-list :lang=zh-tw family 2>/dev/null)"
    if grep -qi "noto sans cjk" <<<"$fams"; then
      row ok "CJK font" "Noto Sans CJK"
    elif f="$(grep -i -m1 -E "wenquanyi|source han|droid sans fallback|ar pl" <<<"$fams" | cut -d, -f1)" && [ -n "$f" ]; then
      row ok "CJK font" "${f}（建議安裝 Noto Sans CJK，或用 FONT=\"$f\" 燒錄字幕）"
    else
      row bad "CJK font" "沒有合適的繁體中文字型（燒錄字幕會變成方塊或很難看）"
    fi
  else
    row bad "CJK font" "無法檢查（沒有 fc-list）"
  fi

  has pdftoppm && has pdfinfo && row ok poppler "$(pdftoppm -v 2>&1 | head -1 | awk '{print $3}')" \
    || row bad poppler "未安裝（PDF 簡報需要：brew install poppler／apt install poppler-utils）"

  if has node; then
    node_ok && row ok "Node.js" "$(node --version)" || row bad "Node.js" "$(node --version)，HyperFrames 需要 22.19 以上"
  else row bad "Node.js" "未安裝（HyperFrames、MakeMyClip、ffmpeg-skill 需要）"; fi

  [ -f .claude/skills/ffmpeg-skill/scripts/probe.py ] && row ok ffmpeg-skill "已安裝（.claude/skills）" || row bad ffmpeg-skill "未安裝（scripts/ff.sh install）"

  if has whisper-cli || [ -n "${MAKEMYCLIP_WHISPER_PATH:-}" ]; then row ok whisper.cpp "已安裝"
  else row opt whisper.cpp "未安裝（選用：MakeMyClip 字幕，setup.sh --whisper-cpp）"; fi
  m="$(ls models/ggml-*.bin 2>/dev/null | head -1)"
  [ -n "$m" ] && row ok "whisper model" "$m" || row opt "whisper model" "未下載（選用，同上）"

  # 安全
  if has clamscan; then
    v="$(clamscan --version 2>/dev/null)"
    case "$v" in
      */*/*) row ok ClamAV "${v%%/*}，病毒碼 $(echo "$v" | cut -d/ -f3)" ;;
      *) if [ -n "${CI:-}" ]; then row ok ClamAV "${v}（CI 使用測試病毒碼）"; else row bad ClamAV "${v}，還沒有病毒碼（執行 freshclam）"; fi ;;
    esac
  else row bad ClamAV "未安裝（上傳與剪片前的掃毒需要：brew install clamav／apt install clamav）"; fi
  if [ -f data/postgres/data/PG_VERSION ]; then
    if scripts/db.sh status >/dev/null 2>&1; then row ok PostgreSQL "本機資料庫執行中（不開網路連接埠）"
    else row opt PostgreSQL "已建立但沒有在執行（scripts/db.sh start）"; fi
  elif pg_bin >/dev/null; then row opt PostgreSQL "已安裝，尚未建立（scripts/db.sh init）"
  else row opt PostgreSQL "未安裝（選用：記錄專案、掃毒結果、安全事件）"; fi
  if [ -d .secrets ]; then
    perm="$(stat -c %a .secrets 2>/dev/null || stat -f %Lp .secrets)"
    [ "$perm" = 700 ] && row ok "金鑰資料夾" ".secrets/ 權限 700，不進版控" || row bad "金鑰資料夾" ".secrets/ 權限是 ${perm}，請執行 chmod 700 .secrets"
  fi
  if [ "$OS" = Darwin ]; then
    fw="$(/usr/libexec/ApplicationFirewall/socketfilterfw --getglobalstate 2>/dev/null)"
    case "$fw" in *enabled*|*"State = 1"*) row ok "防火牆" "macOS 防火牆已開啟" ;;
      *) row opt "防火牆" "macOS 防火牆沒有開啟（建議：系統設定 → 網路 → 防火牆）" ;; esac
  elif has ufw && $SUDO -n ufw status 2>/dev/null | grep -q "Status: active"; then row ok "防火牆" "ufw 已開啟"
  else row opt "防火牆" "無法確認（Linux 建議：sudo ufw default deny incoming && sudo ufw enable）"; fi

  echo
  if [ "$bad" -eq 0 ]; then
    printf '  \033[32m全部就緒！\033[0m試試：scripts/pipeline.sh input/你的影片.mp4\n'
  else
    printf '  \033[31m%d 項需要處理\033[0m，請依上方說明安裝後再執行 scripts/setup.sh --check\n' "$bad"
  fi
  [ "$bad" -eq 0 ]
}

if [ "$check_only" -eq 0 ]; then
  [ "$system" -eq 1 ] && install_system
  install_python
  install_node_tools
  install_whispercpp
  install_security
fi
check
