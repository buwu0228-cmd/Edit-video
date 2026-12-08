#!/usr/bin/env python3
"""用 Whisper 把影片或音訊聽寫成 SRT 字幕。

兩種聽寫引擎（--backend）：
  faster-whisper  Python 套件（scripts/setup.sh 會安裝），macOS / Linux 預設使用
  ffmpeg          ffmpeg 8.0 以上內建的 whisper 濾鏡（whisper.cpp），不需要額外的 Python 套件；
                  適合 Windows（智慧型應用程式控制會封鎖 faster-whisper 的 DLL）。
                  模型第一次使用時自動下載到 models/
  auto（預設）    能載入 faster-whisper 就用它，否則改用 ffmpeg

處理流程（每一步都可以單獨開關）：
  聽寫（Whisper，可用詞彙表與投影片文字當提示）→ 繁體轉換 → 詞彙表取代 → AI 校正（選用）→ 斷行
  校正的細節見 scripts/subtitle_fix.py。

模型（--model，第一次使用時自動下載）：
  tiny / base / small  快，但中文錯字多
  medium               較準、較慢
  large-v3-turbo       預設：準確度接近 large-v3，速度快很多
  large-v3             最準、最慢（建議有 NVIDIA 顯示卡）
  也可以給 Hugging Face 上的 CTranslate2 模型名稱或本機資料夾（只限 faster-whisper 引擎）

例：
    python3 scripts/transcribe.py input/a.mp4
    python3 scripts/transcribe.py input/a.mp4 --model medium --out subtitles/a.srt
    python3 scripts/transcribe.py input/a.mp4 --glossary 詞彙表.txt --slides 簡報.pdf --ai-fix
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
# 模型目錄：名稱 → (說明, 大約下載大小 MB)。網頁的選單也用這份
MODELS = {
    "tiny": ("最快，錯字很多，只適合測試", 75),
    "base": ("很快，錯字多", 145),
    "small": ("快，中文常有錯字", 480),
    "medium": ("較準、較慢", 1500),
    "large-v3-turbo": ("建議：接近 large-v3 的準確度，速度快很多", 1600),
    "large-v3": ("最準、最慢，建議有顯示卡", 3100),
}
DEFAULT_MODEL = "large-v3-turbo"
GGML_MODELS = list(MODELS)
# 辨識精細度（beam search 寬度）：越大越不容易選錯字，但越慢
BEAM = {"fast": 1, "normal": 5, "careful": 8}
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


def compute_type_for(args) -> str:
    """運算精度：auto 時顯示卡用 float16；CPU 用 int8（快、省記憶體，準確度略低），
    想要 CPU 也最準可指定 --compute-type float32。"""
    if args.compute_type != "auto":
        return args.compute_type
    return "float16" if args.device == "cuda" else "int8"


def run_faster_whisper(WhisperModel, src: Path, args, lang, prompt, hotwords):
    compute_type = compute_type_for(args)
    print(f"載入模型 {args.model}（精度 {compute_type}，第一次會自動下載）…", file=sys.stderr)
    model = WhisperModel(args.model, device=args.device, compute_type=compute_type)
    print(f"聽寫中（beam {args.beam_size}{'，提示詞：' + hotwords[:40] + '…' if hotwords else ''}）…", file=sys.stderr)
    segments, info = model.transcribe(
        str(src), language=lang, vad_filter=not args.no_vad, initial_prompt=prompt,
        beam_size=args.beam_size, best_of=max(args.beam_size, 1),
        hotwords=hotwords or None,                 # 每個 30 秒區段都帶著專有名詞提示（initial_prompt 只影響開頭）
        vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 300} if not args.no_vad else None,
    )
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


def write_srt(out: Path, cues, max_chars: int) -> int:
    count = 0
    with out.open("w", encoding="utf-8") as f:
        for start, end, text in cues:
            count += 1
            lines = "\n".join(split_text(text, max_chars))
            f.write(f"{count}\n{fmt_time(start)} --> {fmt_time(end)}\n{lines}\n\n")
    return count


def main() -> int:
    p = argparse.ArgumentParser(description="Whisper 自動產生 SRT 字幕")
    p.add_argument("input", help="影片或音訊檔")
    p.add_argument("--out", help="輸出 SRT 路徑（預設 subtitles/<檔名>.srt）")
    p.add_argument("--model", default=os.environ.get("WHISPER_MODEL", DEFAULT_MODEL),
                   help=f"模型：{' / '.join(MODELS)}（預設 {DEFAULT_MODEL}）")
    p.add_argument("--beam-size", type=int, default=5,
                   help="辨識精細度：1 最快、5 標準（預設）、8 較不易選錯字但較慢")
    p.add_argument("--compute-type", default="auto",
                   help="運算精度：auto（預設）/ int8 / float16 / float32 / int8_float16")
    p.add_argument("--glossary", help="詞彙表檔：專有名詞與「錯 => 對」取代規則（格式見 subtitle_fix.py）")
    p.add_argument("--slides", help="簡報 PDF：從投影片文字找專有名詞當提示")
    p.add_argument("--ai-fix", action="store_true", help="聽寫完用本機 AI（Ollama）校正錯字")
    p.add_argument("--ai-model", default="", help="AI 校正用的 Ollama 模型（預設自動挑選）")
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

    if args.beam_size < 1:
        print("--beam-size 至少是 1", file=sys.stderr)
        return 1

    # 詞彙：使用者的詞彙表優先，再加上投影片裡的專有名詞
    import subtitle_fix
    glossary = subtitle_fix.Glossary.load(args.glossary)
    slide_text = subtitle_fix.pdf_text(args.slides) if args.slides else ""
    if slide_text:
        glossary.merge(subtitle_fix.Glossary(subtitle_fix.slide_terms(slide_text)))
    hotwords = glossary.hotwords()
    if glossary.terms or glossary.rules:
        print(f"詞彙表：{len(glossary.terms)} 個專有名詞、{len(glossary.rules)} 條取代規則", file=sys.stderr)

    # ① 聽寫
    if backend == "faster-whisper":
        prompt = None
        if want_trad:
            prompt = "以下是繁體中文的句子。"
            if glossary.terms:
                prompt = f"以下是繁體中文的句子，會提到{'、'.join(glossary.terms[:12])}。"
        segments, detected = run_faster_whisper(WhisperModel, src, args, lang, prompt, hotwords)
    else:
        if hotwords:
            print("提示：ffmpeg 引擎不支援提示詞，詞彙表只用在聽寫後的取代與 AI 校正", file=sys.stderr)
        segments, detected = run_ffmpeg_whisper(src, args, lang)

    converter = None
    if want_trad and detected in (None, "zh"):
        try:
            from opencc import OpenCC
            converter = OpenCC("s2twp")  # 簡體 → 台灣繁體（含常用詞彙）
        except ImportError:
            print("提示：未安裝 opencc，字幕可能是簡體中文。", file=sys.stderr)

    # ② 繁體轉換 ③ 詞彙表取代
    cues = []
    for start, end, text in segments:
        text = text.strip()
        if not text:
            continue
        if converter:
            text = converter.convert(text)
        text = glossary.apply(text)
        cues.append([start, end, text])
        print(f"[{fmt_time(start)}] {text}", file=sys.stderr)

    # ④ AI 校正（再做一次取代：AI 偶爾會把專有名詞改回去）
    if args.ai_fix and cues:
        fixed, _ = subtitle_fix.ai_correct([c[2] for c in cues], glossary, slide_text, args.ai_model,
                                           detected or "zh", log=lambda m: print(m, file=sys.stderr))
        for c, t in zip(cues, fixed):
            c[2] = glossary.apply(t)

    # ⑤ 標點、斷行
    if detected in (None, "zh"):
        for c in cues:
            c[2] = fullwidth_punct(c[2])
    count = write_srt(out, cues, args.max_chars)

    print(f"已輸出：{out}（共 {count} 段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
