# Edit-video

用 [ffmpeg](https://ffmpeg.org/) 處理常見影片剪輯工作的腳本集合：裁剪、拼接、轉直式、調音量、燒錄中文字幕，並可用 Whisper 自動產生字幕、用 Auto-Editor 自動剪掉靜音。

## 專案結構

```
edit-video/
├── input/          # 放原始影片（不進版控）
├── output/         # 處理後的影片（不進版控）
├── subtitles/      # 字幕檔（.srt / .ass）
├── scripts/
│   ├── trim.sh         # 裁剪片段
│   ├── concat.sh       # 拼接多支影片
│   ├── vertical.sh     # 轉直式 9:16（模糊背景）
│   ├── volume.sh       # 調整音量
│   ├── cut-silence.sh  # Auto-Editor 自動剪掉靜音
│   ├── burn-subs.sh    # 燒錄字幕
│   ├── transcribe.py   # Whisper 自動聽寫 → SRT
│   └── auto-subtitle.sh # 一鍵：聽寫 + 燒錄
├── requirements.txt    # Python 套件（faster-whisper、opencc、auto-editor）
├── .gitignore
└── README.md
```

## 需求

- ffmpeg（建議 4.4 以上，需含 libx264、libass）
- 燒錄中文字幕需安裝中文字型，例如 Noto Sans CJK TC
- 自動字幕與剪靜音需 Python 3.9 以上，並安裝 `requirements.txt` 中的套件（Auto-Editor 也可用 `brew install auto-editor` 安裝）

安裝方式：

```bash
# macOS
brew install ffmpeg

# Ubuntu / Debian
sudo apt install ffmpeg fonts-noto-cjk
```

```bash
# 自動字幕與剪靜音用的 Python 套件（建議在虛擬環境中安裝）
pip install -r requirements.txt
```

## 使用方式

所有腳本都在專案根目錄執行。不指定輸出路徑時，結果會存到 `output/`。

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
| `--model` | `tiny` / `base` / `small` / `medium` / `large-v3`，越大越準但越慢 | `small` |
| `--language` | 語言代碼，`auto` 為自動偵測 | `zh` |
| `--max-chars` | 每行最多字數，`0` 為不換行 | `18` |
| `--no-traditional` | 不要轉成繁體中文 | 預設會轉繁體 |
| `--device` | `cpu` / `cuda` / `auto` | `auto` |
| `--out` | 輸出路徑 | `subtitles/<檔名>.srt` |

一鍵完成聽寫和燒錄：

```bash
scripts/auto-subtitle.sh input/a.mp4          # 預設 small 模型
scripts/auto-subtitle.sh input/a.mp4 medium   # 改用 medium 模型
```

第一次使用某個模型時會從 Hugging Face 自動下載（small 約 500 MB）。Whisper 的中文輸出常是簡體，腳本會用 OpenCC 自動轉成台灣繁體用語。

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

一次安裝到 Claude Code、Cursor、Codex：

```bash
npx ffmpeg-skill --all
```

### 3. HyperFrames：動態設計

```bash
npx skills add heygen-com/hyperframes
```

### 4. MakeMyClip Editor

```bash
npx skills add MakeMyClip/editor
```

## 備註

- 影片與音訊檔已在 `.gitignore` 中排除，避免倉庫變得過大。
- 預設以 H.264（CRF 20）＋ AAC 192k 輸出，可直接修改腳本內的參數調整畫質與檔案大小。
