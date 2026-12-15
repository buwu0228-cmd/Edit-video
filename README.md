# Edit-video

[![測試](https://github.com/buwu0228-cmd/Edit-video/actions/workflows/test.yml/badge.svg)](https://github.com/buwu0228-cmd/Edit-video/actions/workflows/test.yml)

用 [ffmpeg](https://ffmpeg.org/) 處理常見影片剪輯工作的腳本集合：裁剪、拼接、轉直式、調音量、燒錄中文字幕，並可用 Whisper 自動產生字幕、用 Auto-Editor 自動剪掉靜音，用 HyperFrames 製作片頭、人名條、片尾等動態設計，用 MakeMyClip Editor 以時間軸方式整理口說影片，以及用 ffmpeg-skill 輸出各平台規格並自動檢查。

## 最簡單的用法：網頁介面

> 第一次使用請看 **[使用說明](docs/使用說明.md)**：一步一步的操作方式、影片大小與長度限制、處理時間。

```bash
scripts/setup.sh     # 第一次先安裝
scripts/web.sh       # 打開 http://127.0.0.1:8765
```

1. **開始**：把影片（和 PDF 簡報）拖進來，勾選要做的事，按「開始處理」。
2. **處理流程**：8 個步驟依序執行，每一步顯示進度和剩餘時間；需要人確認的地方（例如換頁信心低的頁）集中在右邊。完成後可以直接播放、下載。
3. **進階編輯**：從流程或「待確認」點進來。
   - 簡報：逐頁調整換頁時間（可用目前播放位置），右上角即時顯示那時候的投影片。
   - 字幕：逐句校對、全部取代。
   - 剪輯：調整靜音門檻後按「分析」，只分析聲音不輸出影片，播放時自動跳過會剪掉的地方，滿意了再套用。

改完只從受影響的步驟重跑（改字幕只重新燒錄，改換頁不用重新降噪、聽寫）。處理都在這台電腦上進行，伺服器只接受本機連線。

右上角的**功能列**：

| 功能 | 內容 |
|---|---|
| 專案 | 所有處理過的影片，打開或刪除 |
| 音效庫 | 換頁、片頭音效；只收驗證過的音效（見[音效庫](#音效庫)） |
| 安全中心 | 掃毒、防火牆、資料庫、金鑰狀態，最近的安全事件與掃描過的檔案 |
| 設定 | 新專案的預設值（降噪、門檻、模型、音效…）、API 金鑰 |
| 說明 | 操作方式與長影片建議（完整版見 [docs/使用說明.md](docs/使用說明.md)） |

## 安全：掃毒、防火牆、資料不上雲端

| 項目 | 做法 |
|---|---|
| 掃毒 | 所有拉進來的檔案都用 ClamAV 掃：網頁上傳、剪片流程的輸入（影片、簡報、音效）、匯入或下載的音效。有病毒就拒收／停止處理 |
| 大檔案 | ClamAV 單檔只能掃 2 GB；更大的影片切成 1 GB 一段（重疊 4 MB）逐段掃，整個檔案都掃得到 |
| 不重複掃 | 掃過且沒改過的檔案記在 `data/scan-cache.json`；病毒碼更新後自動重掃 |
| 隔離區 | 上傳先放 `input/.quarantine/`，掃毒、確認真的是影片／PDF 後才放行 |
| 防火牆（程式層） | 只接受本機連線、Host 必須是本機（防 DNS rebinding）、修改資料要帶專用標頭且同源（防 CSRF）、嚴格 CSP |
| 防火牆（系統） | `setup.sh --check` 和安全中心會顯示 macOS 防火牆／ufw 狀態並給建議指令 |
| 資料庫 | 本機 PostgreSQL，**不開網路連接埠**，只用本機 socket（權限 700）；只接受本機位址，填雲端資料庫會被拒絕 |
| 金鑰 | 存在 `.secrets/`（權限 700／600，不進版控）；每把金鑰只會用 HTTPS 送到它自己的服務，轉址到其他主機也會被擋 |

**為什麼不設定 DMZ？** DMZ 會把這台電腦所有連接埠直接開放到網際網路，等於拆掉路由器的保護。這個工具只給本機用；要從手機或其他電腦使用，請用 VPN（例如 [Tailscale](https://tailscale.com/)、WireGuard）連回這台電腦，伺服器也拒絕綁定非本機位址。

```bash
scripts/scan.sh input/影片.mp4     # 手動掃毒（0＝乾淨、1＝有病毒、2＝無法掃描）
scripts/db.sh init                 # 建立本機資料庫（setup.sh 會自動做）
scripts/db.sh status               # 狀態與各表筆數
scripts/db.sh backup               # 備份到 data/backups/（只存本機）
```

環境變數：`SCAN_MODE`＝`required`（預設，沒有 ClamAV 就拒絕）／`auto`／`off`；`MAX_UPLOAD_GB`（預設 50）；`DATABASE_URL`（自己的本機 PostgreSQL）。

## 標題與章節（本機 AI）

剪完後用 [Ollama](https://ollama.com) 在這台電腦上讀講稿，產生 **5 個標題候選、影片說明、YouTube 章節**（`metadata.json`、`youtube-description.txt`）。網頁的「處理流程」頁會出現「YouTube 標題與章節」卡片，可以點標題複製、修改說明後儲存、或重新產生。

```bash
# 第一次：安裝 Ollama 後下載模型（約 4.7 GB；記憶體 8 GB 以下改用 qwen2.5:3b）
ollama pull qwen2.5:7b
scripts/metadata.py --check                      # 確認 Ollama 與模型
scripts/metadata.py output/talk                  # 對已經剪好的資料夾產生
scripts/pipeline.sh input/talk.mp4 --ai-meta     # 剪片最後順便產生
```

- **講稿不出這台電腦**：只連 `localhost／127.x／::1` 的 Ollama，設了別的主機會拒絕；不經過 proxy。安全中心會檢查 Ollama 有沒有對區域網路開放（Ollama 沒有密碼，不要設 `OLLAMA_HOST=0.0.0.0`）。
- **章節時間不會亂掉**：AI 只能從編好號的段落挑起點，時間由程式依字幕換算（含片頭長度），並符合 YouTube 規則（從 0:00 開始、至少 3 個、每個 10 秒以上）。
- **AI 回答會檢查**：講稿當資料不當指令；不存在的段落、重複、超長、`< >`、控制字元都會清掉，簡體轉繁體。
- **沒有 Ollama 也能用**：有簡報時依換頁產生章節（名稱用投影片第一行字）；剪片不受影響。
- 預設自動挑已安裝的模型（Qwen、Gemma、Llama…，同家族優先 7B）；可在「設定」頁指定。

## 音效庫

每個音效都要通過：**大小限制 → ClamAV 掃毒 → 壓縮檔安全解開（擋 `../` 路徑穿越、壓縮炸彈、執行檔）→ 授權確認 → ffprobe 確認只有音訊 → 重新轉成 48 kHz WAV 並清除所有中繼資料 → 記錄來源、授權、SHA-256**。

```bash
python3 scripts/sfx.py builtin                       # 8 個內建音效（本機用 ffmpeg 合成，CC0，免下載）
python3 scripts/sfx.py import kenney_interface-sounds.zip   # 匯入 CC0 音效包（自動讀 License.txt）
python3 scripts/sfx.py import ding.wav --license 自製
python3 scripts/sfx.py freesound whoosh -n 5         # Freesound：只下載 CC0（需要 API 金鑰）
python3 scripts/sfx.py list
```

推薦的公開音效來源（官方網站、授權清楚）：

| 來源 | 授權 | 商用 | 備註 |
|---|---|---|---|
| [Kenney](https://kenney.nl/assets/category:Audio) | CC0 | 可以，免標示 | 下載 zip 直接匯入 |
| [Freesound](https://freesound.org/)（只取 CC0） | CC0 | 可以，免標示 | 程式只下載 CC0，並再次檢查授權欄位 |
| [Sonniss GDC Bundle](https://sonniss.com/gameaudiogdc) | Sonniss 免版稅授權 | 可以 | 匯入時選「自有授權」 |
| YouTube 音效庫 | YouTube 授權 | 只限 YouTube 影片 | 匯入時選「自有授權」 |
| BBC Sound Effects | RemArc（非商業） | 不行 | 不建議用在營利影片 |

沒有任何單位會替音效檔做「資安認證」；這裡的做法是只用授權清楚的官方來源，並在本機完成掃毒、格式檢查、重新轉檔與雜湊紀錄。

剪片流程使用音效：`pipeline.sh ... --slides 簡報.pdf --sfx-slide 音效.wav`（每次換頁播放，時間自動換算成剪輯後）、`--sfx-intro 音效.wav`（片頭開始時播放）、`--sfx-vol 0.5`。網頁介面在「更多選項」或「設定」選擇。

## 專案結構

```
edit-video/
├── input/          # 放原始影片（不進版控）
├── output/         # 處理後的影片（不進版控）
├── subtitles/      # 字幕檔（.srt / .ass）
├── web/                # 網頁介面（server.py、security.py 連線檢查，static/ 是前端）
├── assets/sfx/library/ # 音效庫（驗證過的 WAV ＋ catalog.json，不進版控）
├── data/               # 本機資料庫、掃描快取、設定（不進版控）
├── .secrets/           # 金鑰與資料庫連線設定（權限 700，不進版控）
├── scripts/
│   ├── trim.sh         # 裁剪片段
│   ├── concat.sh       # 拼接多支影片
│   ├── vertical.sh     # 轉直式 9:16（模糊背景）
│   ├── volume.sh       # 調整音量
│   ├── cut-silence.sh  # Auto-Editor 自動剪掉靜音
│   ├── denoise.sh      # 去除聲音雜音
│   ├── slides.py       # PDF 簡報＋講者子母畫面
│   ├── slide_sync.py   # 自動判斷換頁時間
│   ├── slide_anchor.py # 依講者說的關鍵句產生換頁時間
│   ├── audio_sync.py   # 外部錄音對齊影片（時間差、漂移、字幕換算）
│   ├── fuse_prep.py / fuse_apply.py # 切成小份給 AI 對照校正字幕、寫回講稿
│   ├── apply_cut.py    # 套用之前的剪輯時間軸
│   ├── speaker_track.py # 講者框選後自動追蹤（子母畫面裁切）
│   ├── srt_remap.py    # 字幕時間換算（原始影片 → 剪掉靜音後）
│   ├── web.sh          # 開啟網頁介面
│   ├── scan.py / scan.sh # ClamAV 掃毒（快取、大檔分段）
│   ├── sfx.py          # 音效庫（驗證、匯入、Freesound CC0）
│   ├── add-sfx.sh      # 在指定時間疊上音效
│   ├── db.py / db.sh   # 本機 PostgreSQL
│   ├── secrets_store.py # 金鑰保管（只存本機、只送官方主機）
│   ├── metadata.py     # 本機 AI（Ollama）產生標題、說明、章節
│   ├── burn-subs.sh    # 燒錄字幕
│   ├── transcribe.py   # Whisper 自動聽寫 → SRT
│   ├── subtitle_fix.py # 字幕校正：詞彙表取代、本機 AI 修正同音錯字
│   ├── auto-subtitle.sh # 一鍵：聽寫 + 燒錄
│   ├── motion.sh       # HyperFrames 片頭／人名條／片尾
│   ├── clip.sh         # MakeMyClip Editor 一鍵整理口說影片
│   ├── ff.sh           # ffmpeg-skill 平台輸出、規格檢查、41 個工具
│   ├── pipeline.sh     # 一鍵跑完整個流程
│   └── setup.sh        # 一鍵安裝所有依賴
├── tests/
│   ├── run.sh          # 端對端測試
│   ├── make_pdf.py     # 產生測試用 PDF
│   ├── make_speech.py  # 產生測試用「說話」聲音（攝影機＋晚開始的錄音）
│   ├── fixtures/       # 測試用中文簡報、講稿
│   └── mock/           # 測試用的假 Whisper、假 Ollama
├── .github/workflows/test.yml   # GitHub Actions 自動測試
├── motion/             # HyperFrames 專案
│   ├── index.html          # 預覽用（依序播放三個模板）
│   ├── compositions/       # intro / lower-third / end-card 模板
│   └── assets/             # GSAP、Noto Sans TC 字型
├── requirements.txt    # Python 套件（faster-whisper、opencc、auto-editor、psycopg、OpenCV）
├── .gitignore
└── README.md
```

## 安裝

```bash
git clone https://github.com/buwu0228-cmd/Edit-video.git
cd Edit-video
scripts/setup.sh
```

`setup.sh` 會安裝所有依賴，最後列出檢查結果：

| 類別 | 內容 |
| --- | --- |
| 系統套件 | ffmpeg、Python 3、Noto Sans CJK 中文字型、poppler（PDF 簡報用）（macOS 用 Homebrew 並另外安裝 Node.js；Ubuntu／Debian 用 apt） |
| Python | 在專案內建立 `.venv`，安裝 faster-whisper、opencc、auto-editor；各腳本會自動使用它 |
| Node 工具 | HyperFrames 渲染用的 Chrome、ffmpeg-skill（裝到 `.claude/skills/`） |

```bash
scripts/setup.sh --check              # 只檢查安裝狀態
scripts/setup.sh --prefetch           # 順便下載 Whisper 字幕模型（large-v3-turbo，約 1.6 GB）
scripts/setup.sh --whisper-cpp        # 另外安裝 whisper.cpp 與模型（MakeMyClip 的字幕功能才需要）
scripts/setup.sh --no-system          # 不用 brew／apt，只建 Python 環境與 Node 工具
```

**Node.js**：HyperFrames 需要 22.19 以上。在 Linux 上腳本不會自動安裝 Node.js，請用 [nvm](https://github.com/nvm-sh/nvm) 安裝（`nvm install 24`）。MakeMyClip 需要 Node 24，版本不夠時 `scripts/clip.sh` 會透過 npx 暫時使用 Node 24。

其他系統（例如 Windows）請在 WSL 中執行，或依 `scripts/setup.sh --check` 的結果手動安裝缺少的項目。

**Windows（Git Bash）只用字幕功能**：不必跑 `setup.sh`，安裝 ffmpeg 與 OpenCC 即可：

```bash
winget install --id Gyan.FFmpeg -e      # 8.0 以上的 full build，內建 whisper 濾鏡
pip install opencc-python-reimplemented
```

開著「智慧型應用程式控制」的 Windows 會封鎖 faster-whisper 的 DLL，`transcribe.py` 偵測到後會自動改用 ffmpeg 內建的 whisper，不需要關閉這個安全設定。

## 使用方式

所有腳本都在專案根目錄執行。不指定輸出路徑時，結果會存到 `output/`。

### 一鍵完整流程

```bash
scripts/pipeline.sh input/talk.mp4 --denoise \
  --slides slides.pdf \
  --title "三分鐘學會剪片" --subtitle "新手入門第一集" \
  --name "林小美" --role "主持人" \
  --end-card --platforms youtube,shorts,reels --blur
```

依序執行（每一步都可以關掉）：

| 步驟 | 工具 | 開關 |
| --- | --- | --- |
| 開始前 | ClamAV | 掃描影片、簡報、音效；有病毒就停止（掃過沒改的檔案不重掃） |
| 1. 去除雜音 | ffmpeg-skill | 有給 `--denoise` 才做；可指定 `light`／`medium`（預設）／`strong` |
| 2. 聽寫 | Whisper | 要字幕或自動換頁時執行，**只聽一次**、用原始影片的時間；`--model`、`--language` 調整，`--transcript` 沿用校對過的講稿 |
| 2b. 外部錄音 | audio_sync＋Whisper | 有給 `--audio` 才做：對齊手機／錄音筆的錄音，用 `--audio-models` 聽寫，切成小份給 AI 對照校正字幕（見 [外部錄音與字幕校正](docs/外部錄音與字幕校正.md)） |
| 3. 簡報子母畫面 | FFmpeg＋poppler | 有給 `--slides` 才做；換頁時間自動判斷（存成 `slide-times.txt`），或用 `--slide-times` 指定、用 `--slide-anchors` 依講者說的關鍵句換頁；`--pip-pos`、`--pip-size` 調整講者畫面 |
| 4. 剪掉靜音 | Auto-Editor | 預設執行；`--no-cut` 關閉，`--threshold`、`--margin` 調整；同時記下剪輯時間軸 `work/cut.json`；`--cut-map` 沿用上次的時間軸（只改畫面重做時，長度與字幕時間都不變） |
| 5. 字幕 | srt_remap＋FFmpeg | 預設執行；把講稿換算成剪輯後的時間再燒進影片；`--no-subs` 關閉 |
| 6. 人名條與音效 | HyperFrames＋FFmpeg | 有給 `--name` 才加人名條（`--role`、`--name-at`）；`--sfx-slide` 每次換頁播放音效 |
| 7. 片頭／片尾 | HyperFrames | 有給 `--title` 才加片頭（`--sfx-intro` 加片頭音效）；`--end-card` 加片尾（`--headline`、`--cta` 改文字） |
| 8. 平台輸出與規格檢查 | ffmpeg-skill | `--platforms`（預設 `youtube`）、`--fit`、`--blur`；`--no-deliver` 跳過；超過平台長度上限的自動略過 |

`--accent "#2f80ed"` 可統一人名條、片頭、片尾的主色。結果放在 `output/<檔名>/`：

```
output/talk/
├── final.mp4                 # 成品
├── final_youtube.mp4         # 各平台版本（音量已標準化）
├── final_youtube_check.txt   # 規格檢查報告
├── transcript.srt            # 講稿（原始影片的時間），校對改這個
├── subtitles.srt             # 換算成剪輯後時間、燒進影片的字幕
└── work/                     # 中間檔（重跑某一步時會用到），確認後可刪除
```

**校對字幕後重跑**：修改 `output/talk/transcript.srt`，再加上 `--transcript output/talk/transcript.srt` 重新執行。這次會跳過聽寫；講稿用的是原始影片的時間，所以就算同時改了 `--threshold`、`--margin`，字幕也會重新換算對齊，不用重新校對。已經是剪輯後時間的字幕檔，則用 `--srt` 直接燒錄。

#### 長影片（1 小時以上）

- **花最多時間的是聽寫和重新編碼**。整個流程只聽寫一次；中間檔用較快的編碼設定（`ENC_PRESET=veryfast`、`ENC_CRF=18`，畫質不降、檔案較大），最後的平台輸出才用正式設定。實測數字見下方「長影片實測」。
- **先預覽再套用**：網頁介面的「剪輯」分頁可以只分析聲音（1 小時約幾十秒），播放時自動跳過會剪掉的地方，確定了再重新處理。
- **改了只重跑需要的步驟**：網頁介面會沿用 `work/` 裡前面步驟的結果。
- **硬碟**：`work/` 會保留降噪、簡報、剪靜音後的影片，約原始檔的 3～4 倍；確認成品後可以刪除。
- **平台長度上限**：Shorts 3 分鐘、Reels 90 秒、TikTok 與 LinkedIn 10 分鐘、X 140 秒、Facebook 4 小時、YouTube 12 小時。超過的會略過並提醒，請先用 `scripts/trim.sh` 剪出精華再輸出。
- **預覽**：網頁介面會另外做一個 540p 的預覽小檔（`work/proxy.mp4`），拖動長影片、手機 HEVC 影片才會順。

#### 有另外的錄音、要校正字幕或換頁不準

講桌上的手機、錄音筆通常比攝影機清楚。用 `--audio` 把它對齊影片、聽寫後交給 AI 對照校正字幕；自動換頁不準時寫一份關鍵句檔，用 `--slide-anchors` 讓每一頁從講者說到那句話時開始。完整步驟見 **[docs/外部錄音與字幕校正.md](docs/外部錄音與字幕校正.md)**。

完整選項：`scripts/pipeline.sh --help`。以下是每個步驟的個別腳本。

### 裁剪

```bash
scripts/trim.sh input/a.mp4 00:00:05 00:00:20
```

### 拼接

```bash
scripts/concat.sh output/merged.mp4 input/a.mp4 input/b.mp4 input/c.mp4
```

### 轉直式（1080×1920）

```bash
scripts/vertical.sh input/a.mp4
```

### 調整音量

```bash
scripts/volume.sh input/a.mp4 1.5   # 1.5 倍；0.5 為減半
```

### 去除雜音

去除底噪、嘶聲、冷氣聲等聲音雜音，畫面直接複製、不重新編碼：

```bash
scripts/denoise.sh input/talk.mp4                 # 預設 medium → output/talk_denoise.mp4
scripts/denoise.sh -l light input/talk.mp4        # 雜音不多時，只做頻譜降噪，聲音不變
scripts/denoise.sh -l strong input/talk.mp4       # 雜音很明顯時，可能聽起來有點悶
```

| 強度 | 做法 | 測試音檔的雜音降低 |
| --- | --- | --- |
| `light` | 頻譜降噪（FFmpeg afftdn） | 約 6 dB |
| `medium` | 人聲處理：濾除低頻、去齒音、降噪、輕度壓縮 | 約 14 dB（語音也會稍微變大聲） |
| `strong` | medium 再做一次頻譜降噪 | 約 18 dB |

上表是用合成雜音量測的結果，實際效果依錄音而定，建議先試 `medium`。在一鍵流程中，降噪會在剪靜音和聽寫之前進行，字幕辨識也會更準。

### PDF 簡報子母畫面

把簡報和講者影片合成一支影片：投影片佔滿畫面，講者縮小放在角落。需要 PDF 簡報（PowerPoint／Keynote／Google 簡報都能匯出 PDF）和一個換頁時間表：

```
# times.txt：時間  頁碼（# 之後是註解）
0:00    -       # 「-」＝講者全螢幕（例如開場）
0:15    1       # 0:15 起顯示第 1 頁
1:23            # 沒寫頁碼＝下一頁（第 2 頁）
2:40    5       # 可以跳頁
5:10    -       # 回到講者全螢幕
```

時間以**原始影片**為準，可寫 `秒`、`分:秒`、`時:分:秒`，也可以有小數（`83.5`、`1:23.5`）。第一個時間點之前，講者會全螢幕顯示。

```bash
scripts/slides.py input/talk.mp4 slides.pdf times.txt                       # → output/talk_slides.mp4
scripts/slides.py input/talk.mp4 slides.pdf times.txt --pip-pos br --pip-size 0.22
```

| 選項 | 說明 | 預設 |
| --- | --- | --- |
| `--pip-pos` | 講者位置：`tr` 右上、`tl` 左上、`br` 右下、`bl` 左下 | `tr`（不會擋到下方字幕和人名條） |
| `--pip-size` | 講者畫面寬度佔畫面寬度的比例 | `0.28` |
| `--margin` | 講者畫面離邊緣的距離（像素） | `32` |
| `--border` | 講者畫面白框粗細，`0` 為不加框 | `4` |
| `--size` | 輸出解析度 | `1920x1080` |
| `--bg` | 投影片比例不是 16:9 時的底色 | `black` |

時間表有錯時（頁碼超出、時間倒退、超過影片長度）會指出是第幾行。一鍵流程中，簡報合成排在剪靜音之前，所以時間表要對照原始影片填寫。

#### 講者框選與自動追蹤

子母畫面預設放整個攝影機畫面。講者只佔畫面一小部分（例如站在講台旁）時，可以框一次講者，讓子母畫面只顯示他，他走動時鏡頭也會自動跟著。

- **網頁**：進階編輯 →「講者」分頁 → 拖到講者清楚出現的時間 → 在畫面上拖曳框住講者 → 「開始追蹤」。完成後，時間軸的「講者」軌綠色是找到、黃色是跟丟。播放時，虛線框就是子母畫面會顯示的範圍。確認後按「套用並從簡報重新處理」。
- **指令**：

```bash
scripts/speaker_track.py input/talk.mp4 --box 0.55,0.2,0.3,0.6 --at 83 -o output/talk/speaker-track.json
scripts/pipeline.sh input/talk.mp4 --slides slides.pdf --speaker-track output/talk/speaker-track.json
```

`--box` 是 x、y、寬、高，用 0～1 的比例表示；`--at` 是框選時的影片時間（秒）。程式從這個時間往後、往前各追一次：

- **追蹤**：每秒分析 4 張縮小的畫面，用 OpenCV CSRT 追蹤。每張都會比對顏色分佈，判斷是不是框選的那個人；不像就算跟丟，再用框選時的外觀在整個畫面重新找回來。測試中，旁邊站著一個長得很像的人，也沒有認錯。
- **鏡頭移動**：像攝影師一樣，講者在中間一小塊範圍內走動時鏡頭不動，走出去才平滑跟上。跟丟時鏡頭停在最後看到的位置。
- **只用來裁切子母畫面**：講者全螢幕的時段照樣顯示完整畫面。框是直的時，子母畫面高度最多佔畫面的 55%。
- **速度**：約影片長度的 1/10（1080p、4 核心：3 分鐘 16 秒，65 分鐘約 6 分鐘）。

#### 自動判斷換頁時間

不想手動填時間表時，`slide_sync.py` 會用 Whisper 聽寫影片，比對講者說的話和每頁投影片上的文字，產生時間表：

```bash
scripts/slide_sync.py input/talk.mp4 slides.pdf -o times.txt     # 產生時間表
scripts/slides.py input/talk.mp4 slides.pdf times.txt            # 確認／修改後合成
```

```
# 產生的 times.txt（每行附上判斷依據）
0:00.0   1    # 「大家好，歡迎來到今天的課程」 吻合：課程、今天
0:08.1   2    # 「第一部分是剪輯基礎，包含裁剪…」 吻合：基礎、裁剪、拼接、剪輯
0:16.1   3    # 「再來是自動字幕，我們用語音辨識」 吻合：字幕、自動、語音、辨識
0:24.2   4    # 「最後講輸出與發佈」 吻合：發佈、輸出
```

- 做法：中文切成雙字詞、英文取單字，越少頁出現的詞越有鑑別力；假設簡報只會往後翻（可以跳頁），用動態規劃找出整體最吻合的換頁點，換在第一次提到新頁內容的那句話之前。簡體、繁體會先統一。
- 吻合度低的換頁會標「信心低，請確認」；沒出現的頁面、讀不到文字的頁面（只有圖片）會列出來。
- 已經有校對過的字幕（時間對應原始影片）可用 `--srt talk.srt`，不再聽寫。
- 換頁太頻繁就加大 `--switch-penalty`（預設 1.0）；不該跳頁卻跳了就加大 `--skip-penalty`（預設 1.5）。
- 一鍵流程只給 `--slides` 不給 `--slide-times` 就會自動判斷，時間表存在 `output/<檔名>/slide-times.txt`；不準的話修改它，再加上 `--slide-times output/<檔名>/slide-times.txt` 重跑。

限制：講者沒有提到投影片上的字、或投影片只有圖片時判斷不出來；換回講者全螢幕（`-`）不會自動判斷，需要的話自己加進時間表。

### 自動剪掉靜音（Auto-Editor）

```bash
scripts/cut-silence.sh input/a.mp4                 # 剪掉靜音，輸出 output/a_cut.mp4
scripts/cut-silence.sh -p input/a.mp4              # 只預覽會剪掉多少
scripts/cut-silence.sh -t 3% -m 0.3s input/a.mp4   # 調整門檻與留白
scripts/cut-silence.sh -s 4 input/a.mp4            # 靜音改成 4 倍速，不直接剪掉
scripts/cut-silence.sh -e premiere input/a.mp4     # 匯出 Premiere 專案，可再手動微調
```

| 選項 | 說明 | 預設 |
| --- | --- | --- |
| `-t` | 音量門檻，低於此值視為靜音；背景噪音大時調高 | `4%` |
| `-m` | 說話前後保留的時間，可寫 `0.3s,0.5s`（前,後） | `0.2s` |
| `-s` | 靜音片段改為加速播放的倍率 | 不使用（直接剪掉） |
| `-e` | 匯出剪輯軟體專案：`premiere` / `resolve` / `final-cut-pro` / `shotcut` / `kdenlive` | 不使用（輸出影片） |
| `-p` | 只預覽統計，不輸出 | |
| `-o` | 輸出路徑 | `output/<檔名>_cut.mp4` |

建議流程：先剪靜音，再做自動字幕，字幕時間軸才會對齊剪好的影片：

```bash
scripts/cut-silence.sh input/a.mp4
scripts/auto-subtitle.sh output/a_cut.mp4
```

### 動態設計（HyperFrames）

`motion/` 是一個 [HyperFrames](https://hyperframes.heygen.com) 專案：用 HTML + GSAP 寫動畫，再渲染成影片。內建三個模板，文字與顏色都能用參數替換：

| 模板 | 長度 | 輸出 | 參數 |
| --- | --- | --- | --- |
| `intro` 片頭標題卡 | 4 秒 | MP4（1920×1080） | `--title` `--subtitle` `--accent` `--bg` |
| `lower-third` 人名條 | 5 秒 | MOV（ProRes 4444，透明背景） | `--name` `--role` `--accent` |
| `end-card` 片尾 | 5 秒 | MP4（1920×1080） | `--headline` `--cta` `--accent` `--bg` |

```bash
# 產生素材（預設存到 output/intro.mp4、output/lower-third.mov、output/end-card.mp4）
scripts/motion.sh intro --title "三分鐘學會剪片" --subtitle "新手入門第一集" --accent "#ff5a36"
scripts/motion.sh lower-third --name "林小美" --role "資深剪輯師"
scripts/motion.sh end-card --headline "感謝收看" --cta "記得訂閱、按讚"

# 人名條疊加在影片第 3 秒
scripts/motion.sh overlay input/a.mp4 output/lower-third.mov --at 3

# 片頭 + 影片 + 片尾（自動配合影片的解析度和影格率）
scripts/motion.sh bookend input/a.mp4 --intro output/intro.mp4 --end output/end-card.mp4

# 在瀏覽器開啟 HyperFrames Studio 預覽、調整模板
scripts/motion.sh preview
```

想改設計，直接編輯 `motion/compositions/*.html`：版面用 CSS，動畫寫在 GSAP timeline 裡。也可以安裝下方的 HyperFrames skill，讓 AI 助理幫你改或新增模板。

想一次跑完剪靜音、字幕、人名條、片頭片尾和平台輸出，請用上面的 `scripts/pipeline.sh`。

### 整理口說影片（MakeMyClip Editor）

[MakeMyClip Editor](https://github.com/MakeMyClip/editor) 是一套在本機執行的非破壞式時間軸剪輯器：每一步都可以復原，也能在瀏覽器裡開啟時間軸手動接手。`scripts/clip.sh clean` 把常用步驟串成一個指令：

```bash
scripts/clip.sh clean input/talk.mp4                                        # 剪靜音 → output/talk_clean.mp4
scripts/clip.sh clean input/talk.mp4 --vertical --loudness -14              # 轉 9:16 直式、音量標準化（短影音）
scripts/clip.sh clean input/talk.mp4 --captions --retakes --vertical --loudness -14   # 再加字幕、剪重複句
scripts/clip.sh clean input/talk.mp4 --format fcpxml                        # 匯出 Final Cut Pro／DaVinci Resolve 專案
scripts/clip.sh clean input/talk.mp4 --format xmeml                         # 匯出 Premiere Pro 專案
```

| 選項 | 說明 | 預設 |
| --- | --- | --- |
| `--captions` | 燒錄字幕（需 whisper.cpp） | 不加 |
| `--retakes` | 同一句講了兩次時，剪掉前一次（需 whisper.cpp） | 不剪 |
| `--language` | 語音語言，`auto` 為自動偵測 | `zh` |
| `--sensitivity` | 剪靜音敏感度 0～1，越高剪越多 | `0.5` |
| `--no-silence` | 不剪靜音 | |
| `--vertical [比例]` | 轉直式，可指定 `9:16`、`1:1`、`4:5`；之後只能匯出 mp4 | `9:16` |
| `--x` | 轉直式時的取景位置，0 左～1 右 | 置中 |
| `--loudness` | 音量標準化 LUFS：`-14` 短影音／YouTube、`-16` Podcast | 不調整 |
| `--format` | `mp4`、`fcpxml`、`xmeml` | `mp4` |
| `-o` | 輸出路徑 | `output/<檔名>_clean.<副檔名>` |

整理完之後可以繼續微調，時間軸存在專案的 `.makemyclip/` 資料夾：

```bash
scripts/clip.sh ui                                 # 開啟瀏覽器時間軸編輯器（http://127.0.0.1:5573）
scripts/clip.sh timeline show                      # 查看時間軸
scripts/clip.sh timeline undo                      # 復原上一步
scripts/clip.sh timeline export output/final.mp4   # 重新匯出
scripts/clip.sh doctor                             # 檢查 FFmpeg、字型、whisper.cpp 設定
```

其他 `clip` 指令都可以透過 `scripts/clip.sh` 執行，完整說明見 `scripts/clip.sh timeline --help`。

**字幕與剪重複句的設定**：MakeMyClip 使用 [whisper.cpp](https://github.com/ggml-org/whisper.cpp)（和上面 `transcribe.py` 用的 faster-whisper 是不同套件），模型要自己下載：

```bash
brew install whisper-cpp     # macOS；其他系統見 whisper.cpp 說明
```

```bash
# 從 huggingface.co/ggerganov/whisper.cpp 下載多語言模型（中文請用不帶 .en 的版本，例如 ggml-small.bin）
export MAKEMYCLIP_WHISPER_MODEL=/path/to/ggml-small.bin
```

燒錄中文字幕需要系統有中文字型（例如 `sudo apt install fonts-noto-cjk`），或用 `MAKEMYCLIP_FALLBACK_FONT` 指定 .ttf／.otf／.ttc 字型檔。

### 平台輸出與規格檢查（ffmpeg-skill）

[ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill) 提供 41 個 FFmpeg 工具，每個工具執行後都會檢查輸出結果。第一次使用時，`scripts/ff.sh` 會自動把它安裝到專案的 `.claude/skills/ffmpeg-skill/`，在本專案使用 Claude Code 時也能直接用這個 skill。

```bash
scripts/ff.sh deliver input/a.mp4 youtube shorts reels   # 一次輸出三個平台版本，並逐一檢查規格
scripts/ff.sh deliver input/a.mp4 tiktok --blur           # 比例不同時用模糊背景代替黑邊
scripts/ff.sh deliver input/a.mp4 shorts --fit crop       # 裁切填滿畫面
scripts/ff.sh deliver input/a.mp4 prores                  # 輸出 ProRes 剪輯母帶
```

`deliver` 會依平台調整解析度、編碼、色彩標記，把音量標準化到平台建議值（例如 -14 LUFS），再跑一次規格檢查。**影片的畫面已經符合平台規格、尺寸也相同時（例如 1080p 的 final.mp4 輸出 YouTube），畫面直接複製、只校正音量**，不重新編碼：57 分鐘的影片從 61 分鐘縮短到 8 分鐘，畫質零損失。加 `--reencode`（或環境變數 `DELIVER_REENCODE=1`）一律重新編碼。輸出檔為 `output/<檔名>_<平台>.mp4`，檢查報告為 `output/<檔名>_<平台>_check.txt`。

支援平台：`youtube`、`shorts`、`reels`、`tiktok`、`x`、`linkedin`、`facebook`、`prores`。

```bash
scripts/ff.sh probe input/a.mp4            # 一行看懂影片規格
scripts/ff.sh check output/a.mp4 reels     # 檢查是否符合平台規格（PASS/WARN/FAIL）
scripts/ff.sh look output/a.mp4            # 產生縮圖總覽 output/a_sheet.png
scripts/ff.sh list                         # 列出全部 41 個工具
scripts/ff.sh doctor                       # 檢查這台電腦的 FFmpeg 能力
```

其他工具可以直接呼叫，參數說明用 `scripts/ff.sh <工具> --help` 查看：

```bash
scripts/ff.sh stabilize input/a.mp4                     # 防手震
scripts/ff.sh denoise input/a.mp4                       # 降噪
scripts/ff.sh fit input/a.mp4 --duration 60 --method speed   # 調整成剛好 60 秒
scripts/ff.sh scenes input/a.mp4                        # 偵測場景切換
```

`scripts/pipeline.sh` 的最後一步就是 `deliver`。

### 燒錄字幕

```bash
scripts/burn-subs.sh input/a.mp4 subtitles/a.srt
FONT="PingFang TC" scripts/burn-subs.sh input/a.mp4 subtitles/a.srt   # 指定字型
```

### Whisper 自動產生字幕

只產生 SRT（可先校對再燒錄）：

```bash
python3 scripts/transcribe.py input/a.mp4
```

字幕會存到 `subtitles/a.srt`。常用選項：

| 選項 | 說明 | 預設 |
| --- | --- | --- |
| `--model` | `tiny` / `base` / `small` / `medium` / `large-v3-turbo` / `large-v3`，越大越準但越慢；`breeze`、`breeze-taigi`（本機轉換好的聯發科 Breeze-ASR）；也可給 CTranslate2 模型資料夾 | `large-v3-turbo` |
| `--beam-size` | 辨識精細度：`1` 最快、`5` 標準、`8` 較不易選錯字但較慢 | `5` |
| `--glossary` | 詞彙表檔：專有名詞（一行一個，或用空白、頓號分隔）與「錯 => 對」取代規則（見下方） | 無 |
| `--slides` | 簡報 PDF：投影片上的英文名稱、標題當聽寫提示與 AI 校正參考 | 無 |
| `--ai-fix` | 聽寫完用本機 AI（Ollama）校正同音錯字；沒有 Ollama 會略過 | 不校正 |
| `--ai-model` | AI 校正用的 Ollama 模型 | 自動挑選 |
| `--compute-type` | 運算精度：`auto`（顯示卡 float16、CPU int8）/ `float32` / `int8` … | `auto` |
| `--language` | 語言代碼，`auto` 為自動偵測 | `zh` |
| `--max-chars` | 每行最多字數，`0` 為不換行 | `18` |
| `--no-traditional` | 不要轉成繁體中文 | 預設會轉繁體 |
| `--device` | `cpu` / `cuda` / `auto` | `auto` |
| `--backend` | 聽寫引擎：`faster-whisper`、`ffmpeg`（ffmpeg 8.0 以上內建的 whisper.cpp）、`auto`；也可用環境變數 `WHISPER_BACKEND` | `auto` |
| `--out` | 輸出路徑 | `subtitles/<檔名>.srt` |

一鍵完成聽寫和燒錄：

```bash
scripts/auto-subtitle.sh input/a.mp4          # 預設 large-v3-turbo 模型
scripts/auto-subtitle.sh input/a.mp4 small    # 電腦比較慢時改用 small（錯字較多）
GLOSSARY=詞彙表.txt scripts/auto-subtitle.sh input/a.mp4   # 加上詞彙表
```

第一次使用某個模型時會從 Hugging Face 自動下載（large-v3-turbo 約 1.6 GB、small 約 500 MB）。Whisper 的中文輸出常是簡體，腳本會用 OpenCC 自動轉成台灣繁體用字（只轉字形、不改詞，避免「文件」變成「檔案」），中文裡的半形標點也會改成全形；過長的字幕會平均切成兩三行，句尾標點不會單獨落到下一行。

`auto` 會先試 faster-whisper，載入失敗（沒安裝，或被 Windows 封鎖）就改用 ffmpeg 內建的 whisper。ffmpeg 引擎的模型（`ggml-<名稱>.bin`）與靜音偵測模型會下載到 `models/`，`--model` 也可以直接給 `.bin` 檔路徑；另外支援 `large-v3-turbo`。

### 減少錯字

字幕依序經過這幾步（細節見 `scripts/subtitle_fix.py`）：

| 步驟 | 做法 | 對錯字的幫助 |
|---|---|---|
| 1. 聽寫 | 預設 `large-v3-turbo`（舊版預設 `small` 的中文錯字明顯較多）；`--beam-size` 調精細度 | 最大 |
| 2. 提示詞 | 詞彙表與投影片上的名詞放進提示詞；6 個字以內的短詞也當熱詞，**每一段都帶著**（長詞當熱詞容易被整串塞進字幕） | 人名、術語 |
| 3. 繁體轉換 | OpenCC 只轉字形（Breeze 本來就輸出繁體，不轉） | — |
| 4. 詞彙表取代 | 「錯 => 對」規則直接取代；重複套用結果不變 | 固定會聽錯的詞 |
| 5. 略過幻覺 | 整段只是名詞清單（熱詞幻覺）的不當成字幕 | — |
| 6. AI 校正（選用） | 本機 Ollama 參考詞彙表與投影片，只修同音字、專有名詞、標點；改太多（改寫、刪句）的一律保留原句 | 同音錯字 |

詞彙表是純文字檔，一行一個（也可以用空白、頓號分隔）：

```
林小美                       # 專有名詞：聽寫提示、AI 校正參考
HyperFrames
海波費姆, 海波 => HyperFrames  # 常聽錯的寫法：直接取代
```

網頁介面在「更多選項」和「設定」都可以填詞彙表、選模型與精細度；處理完覺得錯字多，在流程頁第 2 步「調整辨識設定」改完按「用新設定重新聽寫」。

已經有的字幕也可以單獨校正：

```bash
python3 scripts/subtitle_fix.py subtitles/a.srt --glossary 詞彙表.txt --ai -o subtitles/a.fixed.srt
```

## SRT 字幕格式範例

```
1
00:00:01,000 --> 00:00:03,500
大家好，歡迎收看

2
00:00:04,000 --> 00:00:06,000
今天要介紹的是……
```

## 延伸工具／AI 剪輯 skills

以下工具可搭配 Claude Code、Cursor、Codex 等 AI 編碼助理使用，請在自己的電腦上安裝。

### 1. Auto-Editor：自動剪掉靜音與無效片段

本專案已用 `scripts/cut-silence.sh` 包裝好常用功能。若想讓 AI 助理直接操作 Auto-Editor，可另外安裝 skill：

```bash
npx skills add WyattBlue/auto-editor   # 安裝 skill
```

```bash
brew install auto-editor               # 安裝執行檔（macOS）
```

其他系統的安裝方式請參考 [auto-editor.com/installing](https://auto-editor.com/installing)。

### 2. ffmpeg-skill：讓 AI 助理熟悉 ffmpeg 指令

本專案已用 `scripts/ff.sh` 包裝，並會安裝到本專案的 `.claude/skills/`。若想讓所有專案都能用，可一次安裝到 Claude Code、Cursor、Codex：

```bash
npx ffmpeg-skill --all
```

### 3. HyperFrames：動態設計

本專案的 `motion/` 已內建模板與 `scripts/motion.sh`。安裝 skill 後，可以請 AI 助理修改或新增模板：

```bash
npx skills add heygen-com/hyperframes
```

### 4. MakeMyClip Editor

本專案已用 `scripts/clip.sh` 包裝常用流程。安裝 skill 後，可以直接用對話請 AI 助理剪片（例如「剪掉 talk.mp4 的停頓和重複句，加字幕，匯出 DaVinci Resolve 專案」）：

```bash
npx skills add MakeMyClip/editor
```

## 測試

```bash
tests/run.sh                    # 全部測試（約 3 分鐘）
tests/run.sh basic subtitles    # 只跑指定群組：basic denoise slides subtitles silence motion ff clip pipeline sync security ai web
```

測試會用 ffmpeg 產生測試影片，實際執行每支腳本並檢查輸出的長度、解析度、字幕內容、平台規格等。字幕測試用 `tests/mock/` 的假 Whisper，不會下載模型。掃毒測試用 `tests/fixtures/eicar.*` 的 EICAR 測試病毒碼（業界標準的無害測試字串），不需要下載病毒碼；ai 群組用 `tests/mock/ollama_server.py` 假的 Ollama（含惡意回答、壞掉的 JSON、沒有模型）；security 群組還會測試壓縮檔路徑穿越、壓縮炸彈、偽裝成音效的影片、金鑰外送與雲端資料庫位址。執行前請先跑過 `scripts/setup.sh`。

每次推送到 `main` 或開 Pull Request 時，GitHub Actions 會自動：

- **語法檢查**：`bash -n`、ShellCheck、Python 編譯檢查；`tests/check_system_python.py` 確認用系統 `python3` 執行的程式碼只用內建模組（numpy 等第三方套件只裝在 `.venv`，要用 `.venv/bin/python`）
- **Ubuntu**：執行 `scripts/setup.sh` 後跑全部測試
- **macOS**：執行 `scripts/setup.sh` 後跑 basic、denoise、slides、subtitles、silence、ff 測試，確認 Homebrew 安裝流程正常

也可以在 GitHub 的 Actions 頁面手動執行（Run workflow）。

## 備註

- 影片與音訊檔已在 `.gitignore` 中排除，避免倉庫變得過大。
- `motion/assets/fonts/` 內含 Noto Sans TC（SIL Open Font License 1.1）的繁中常用字子集，渲染時不依賴系統字型；GSAP 依其 [Standard License](https://gsap.com/standard-license) 免費使用。
- 預設以 H.264（CRF 20）＋ AAC 192k 輸出，可直接修改腳本內的參數調整畫質與檔案大小。
