# Edit-video

用 [ffmpeg](https://ffmpeg.org/) 處理常見影片剪輯工作的腳本集合：裁剪、拼接、轉直式、調音量、燒錄中文字幕。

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
│   └── burn-subs.sh    # 燒錄字幕
├── .gitignore
└── README.md
```

## 需求

- ffmpeg（建議 4.4 以上，需含 libx264、libass）
- 燒錄中文字幕需安裝中文字型，例如 Noto Sans CJK TC

安裝方式：

```bash
# macOS
brew install ffmpeg

# Ubuntu / Debian
sudo apt install ffmpeg fonts-noto-cjk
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

### 燒錄字幕

```bash
scripts/burn-subs.sh input/a.mp4 subtitles/a.srt
FONT="PingFang TC" scripts/burn-subs.sh input/a.mp4 subtitles/a.srt   # 指定字型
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
