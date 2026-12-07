#!/usr/bin/env python3
"""用 Whisper 把影片或音訊聽寫成 SRT 字幕。

兩種聽寫引擎（--backend）：
  faster-whisper  Python 套件（scripts/setup.sh 會安裝），macOS / Linux 預設使用
  ffmpeg          ffmpeg 8.0 以上內建的 whisper 濾鏡（whisper.cpp），不需要額外的 Python 套件；
                  適合 Windows（智慧型應用程式控制會封鎖 faster-whisper 的 DLL）。
                  模型第一次使用時自動下載到 models/
  auto（預設）    能載入 faster-whisper 就用它，否則改用 ffmpeg

例：
    python3 scripts/transcribe.py input/a.mp4
    python3 scripts/transcribe.py input/a.mp4 --model medium --out subtitles/a.srt
    python3 scripts/transcribe.py input/a.mp4 --language en --no-traditional
    python3 scripts/transcribe.py input/a.mp4 --backend ffmpeg
"""
import argparse
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = ROOT / "models"
GGML_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin"
VAD_NAME = "ggml-silero-v5.1.2.bin"
VAD_URL = f"https://huggingface.co/ggml-org/whisper-vad/resolve/main/{VAD_NAME}"
GGML_MODELS = ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]
TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")
CJK = r"[㐀-鿿豈-﫿]"
PUNCT = "，。、！？；：,.!?;:…」』）)"


def fmt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_text(text: str, max_chars: int) -> list[str]:
    """把過長的字幕平均切成多行，每行最多 max_chars 字；標點不會單獨落在行首。"""
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]
    n = math.ceil(len(text) / max_chars)
    size = math.ceil(len(text) / n)
    lines, i = [], 0
    while i < len(text):
        j = min(i + size, len(text))
        # 下一行若以標點開頭，把標點挪到這一行（仍不超過上限）
        while j < len(text) and text[j] in PUNCT and j - i < max_chars:
            j += 1
        lines.append(text[i:j])
        i = j
    return lines


def fullwidth_punct(text: str) -> str:
    """中文句子裡的半形標點改成全形（whisper.cpp 常輸出半形逗號）。"""
    table = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
    return re.sub(rf"(?<={CJK})([,?!:;])", lambda m: table[m.group(1)], text)


# ── faster-whisper ──
def load_faster_whisper():
    """回傳 (WhisperModel 類別, None)；無法載入時回傳 (None, 例外)。"""
    try:
        from faster_whisper import WhisperModel
        return WhisperModel, None
    except (ImportError, OSError) as e:  # OSError：DLL 被 Windows 應用程式控制封鎖
        return None, e


def run_faster_whisper(WhisperModel, src: Path, args, lang, prompt):
    compute_type = "int8" if args.device in ("cpu", "auto") else "float16"
    print(f"載入模型 {args.model}（第一次會自動下載）…", file=sys.stderr)
    model = WhisperModel(args.model, device=args.device, compute_type=compute_type)
    segments, info = model.transcribe(
        str(src), language=lang, vad_filter=not args.no_vad, initial_prompt=prompt)
    if lang is None:
        print(f"偵測語言：{info.language}（{info.language_probability:.0%}）", file=sys.stderr)
    return ((s.start, s.end, s.text) for s in segments), getattr(info, "language", lang)


# ── ffmpeg 內建 whisper ──
def ffmpeg_has_whisper() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return re.search(r"^\s*\S+\s+whisper\s", r.stdout, re.M) is not None


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"下載 {dest.name} …", file=sys.stderr)
    with urllib.request.urlopen(url) as r, tmp.open("wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done / total:6.1%}  {done >> 20} / {total >> 20} MB",
                      end="", file=sys.stderr)
    print(file=sys.stderr)
    tmp.replace(dest)


def ggml_model(model: str) -> Path:
    path = Path(model)
    if path.suffix == ".bin":  # 直接指定 whisper.cpp 模型檔
        if not path.exists():
            sys.exit(f"找不到模型檔：{path}")
        return path
    if model not in GGML_MODELS:
        sys.exit(f"ffmpeg 引擎不認識模型 {model}（可用：{', '.join(GGML_MODELS)}，或 .bin 檔路徑）")
    path = MODELS_DIR / f"ggml-{model}.bin"
    if not path.exists():
        download(GGML_URL.format(name=model), path)
    return path


def esc(value: str) -> str:
    """跳脫濾鏡參數值（兩層：選項值、filtergraph）。"""
    value = value.replace("\\", "/")
    for chars in ("\\':", "\\'[],;"):
        for c in chars:
            value = value.replace(c, "\\" + c)
    return value


def parse_srt(text: str):
    def sec(h, m, s, frac):
        return (int(h) * 60 + int(m)) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = TIME_RE.search(line)
            if m:
                g = m.groups()
                yield sec(*g[:4]), sec(*g[4:]), " ".join(l.strip() for l in lines[i + 1:])
                break


def run_ffmpeg_whisper(src: Path, args, lang):
    model = ggml_model(args.model)
    fd, raw = tempfile.mkstemp(suffix=".srt")
    os.close(fd)
    try:
        opts = [f"model={esc(str(model.resolve()))}", f"language={lang or 'auto'}",
                "format=srt", f"destination={esc(raw)}", "queue=10"]
        if args.device == "cpu":
            opts.append("use_gpu=0")
        if not args.no_vad:
            vad = MODELS_DIR / VAD_NAME
            if not vad.exists():
                download(VAD_URL, vad)
            opts.append(f"vad_model={esc(str(vad.resolve()))}")
        cmd = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error", "-i", str(src),
               "-vn", "-af", "aresample=16000,whisper=" + ":".join(opts), "-f", "null", "-"]
        print(f"聽寫中（ffmpeg whisper，模型 {model.name}）…", file=sys.stderr)
        if subprocess.run(cmd).returncode != 0:
            sys.exit("ffmpeg 聽寫失敗")
        segs = list(parse_srt(Path(raw).read_text(encoding="utf-8", errors="replace")))
    finally:
        os.remove(raw)
    return segs, lang


def main() -> int:
    p = argparse.ArgumentParser(description="Whisper 自動產生 SRT 字幕")
    p.add_argument("input", help="影片或音訊檔")
    p.add_argument("--out", help="輸出 SRT 路徑（預設 subtitles/<檔名>.srt）")
    p.add_argument("--model", default="small",
                   help="模型：tiny / base / small / medium / large-v3（預設 small）")
    p.add_argument("--language", default="zh", help="語言代碼，預設 zh；auto 為自動偵測")
    p.add_argument("--device", default="auto", help="cpu / cuda / auto")
    p.add_argument("--backend", choices=["auto", "faster-whisper", "ffmpeg"],
                   default=os.environ.get("WHISPER_BACKEND", "auto"),
                   help="聽寫引擎（預設 auto，也可用環境變數 WHISPER_BACKEND 指定）")
    p.add_argument("--max-chars", type=int, default=18, help="每行最多字數，0 為不換行（預設 18）")
    p.add_argument("--no-traditional", action="store_true", help="不要轉成繁體中文")
    p.add_argument("--no-vad", action="store_true", help="關閉靜音偵測（VAD）")
    args = p.parse_args()

    src = Path(args.input)
    if not src.exists():
        print(f"找不到檔案：{src}", file=sys.stderr)
        return 1
    out = Path(args.out) if args.out else Path("subtitles") / f"{src.stem}.srt"
    out.parent.mkdir(parents=True, exist_ok=True)

    lang = None if args.language == "auto" else args.language
    want_trad = lang in (None, "zh") and not args.no_traditional

    backend, WhisperModel = args.backend, None
    if backend in ("auto", "faster-whisper"):
        WhisperModel, err = load_faster_whisper()
        if WhisperModel:
            backend = "faster-whisper"
        elif backend == "faster-whisper":
            print(f"無法載入 faster-whisper：{err}\n請先執行 scripts/setup.sh"
                  "（或 pip install -r requirements.txt），或改用 --backend ffmpeg", file=sys.stderr)
            return 1
        elif ffmpeg_has_whisper():
            print(f"無法載入 faster-whisper（{type(err).__name__}），改用 ffmpeg 內建 whisper",
                  file=sys.stderr)
            backend = "ffmpeg"
        else:
            print(f"無法載入 faster-whisper：{err}\nffmpeg 也沒有 whisper 濾鏡（需要 8.0 以上的 full build）。"
                  "\n請執行 scripts/setup.sh 或 pip install -r requirements.txt", file=sys.stderr)
            return 1
    elif not ffmpeg_has_whisper():
        print("ffmpeg 沒有 whisper 濾鏡（需要 8.0 以上、有啟用 whisper 的版本）", file=sys.stderr)
        return 1

    if backend == "faster-whisper":
        segments, detected = run_faster_whisper(
            WhisperModel, src, args, lang, "以下是繁體中文的句子。" if want_trad else None)
    else:
        segments, detected = run_ffmpeg_whisper(src, args, lang)

    converter = None
    if want_trad and detected in (None, "zh"):
        try:
            from opencc import OpenCC
            converter = OpenCC("s2twp")  # 簡體 → 台灣繁體（含常用詞彙）
        except ImportError:
            print("提示：未安裝 opencc，字幕可能是簡體中文。", file=sys.stderr)

    count = 0
    with out.open("w", encoding="utf-8") as f:
        for start, end, text in segments:
            text = text.strip()
            if not text:
                continue
            if converter:
                text = converter.convert(text)
            if detected in (None, "zh"):
                text = fullwidth_punct(text)
            count += 1
            lines = "\n".join(split_text(text, args.max_chars))
            f.write(f"{count}\n{fmt_time(start)} --> {fmt_time(end)}\n{lines}\n\n")
            print(f"[{fmt_time(start)}] {text}", file=sys.stderr)

    print(f"已輸出：{out}（共 {count} 段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
