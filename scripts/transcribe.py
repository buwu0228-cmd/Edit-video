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
    python3 scripts/transcribe.py input/a.mp4 --model large-v3 --glossary terms.txt
    python3 scripts/transcribe.py input/a.mp4 --model breeze      # 台灣華語＋中英夾雜（聯發科 Breeze-ASR-25）
    python3 scripts/transcribe.py --slide-terms 簡報.pdf > terms.txt  # 從投影片取出專有名詞

    python3 scripts/transcribe.py input/a.mp4 --glossary 詞彙表.txt --slides 簡報.pdf --ai-fix

處理流程：聽寫 → 繁體轉換 → 詞彙表取代 → 略過「只有名詞清單」的幻覺段落 → AI 校正（選用）→ 標點與斷行
（校正的細節見 scripts/subtitle_fix.py）

模型（--model，預設 large-v3-turbo，第一次使用時自動下載）：
  tiny / base / small  快，但中文錯字多
  medium               較準、較慢
  large-v3-turbo       預設：準確度接近 large-v3，速度快很多
  large-v3             最準、最慢（建議有 NVIDIA 顯示卡）
  breeze / breeze-taigi  本機轉換好的聯發科 Breeze-ASR（台灣華語／台語），見 README
  也可以給 CTranslate2 模型資料夾（只限 faster-whisper 引擎）

詞彙表（--glossary）：一行一個專有名詞（也可用空白、頓號分隔），會當成提示詞與熱詞（每一段），
讓模型認得人名、校名、法律用語等不常見的詞；常聽錯的寫法寫成「錯 => 對」，聽寫後直接取代。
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
# 本機轉換好的 CTranslate2 模型（別名 → 資料夾）
LOCAL_MODELS = {
    "breeze": Path.home() / ".local/share/whisper-models/breeze-asr-25-ct2",        # 聯發科 Breeze-ASR-25：台灣華語、中英夾雜
    "breeze-taigi": Path.home() / ".local/share/whisper-models/breeze-asr-26-ct2",  # 聯發科 Breeze-ASR-26：台語
}
GGML_MODELS = ["tiny", "base", "small", "medium", "large-v3", "large-v3-turbo"]
DEFAULT_MODEL = "large-v3-turbo"   # 舊版預設 small 的中文錯字明顯較多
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


WORD = re.compile(r"[A-Za-z0-9.%'_-]")   # 英文字、數字：中間不能斷行（paperwo／rk、1／0分鐘）


def width(s: str) -> float:
    """畫面上的寬度：中文、全形字算 1，英文字母、數字、半形符號算 0.5。"""
    return sum(0.5 if ord(c) < 128 else 1 for c in s)


def split_text(text: str, max_chars: int) -> list[str]:
    """把過長的字幕平均切成多行，每行最寬 max_chars 個中文字（英文字母、數字算半個）。
    先求行數最少，再求每行一樣長；不在英文字、數字中間斷行；標點、空白不落在行首；
    附近有標點就在標點後面斷。"""
    if max_chars <= 0 or width(text) <= max_chars:
        return [text]
    n = len(text)

    def ok(j):  # 可以在第 j 個字之前斷行嗎
        return not (text[j] in PUNCT or text[j].isspace()            # 下一行不能以標點、空白開頭
                    or (WORD.match(text[j - 1]) and WORD.match(text[j])))   # 英文字、數字中間

    def line_cost(i, j):  # text[i:j] 當一行：越接近平均越好，在標點、空白後面斷更好
        c = (width(text[i:j].strip()) - avg) ** 2
        if j < n and (text[j - 1] in PUNCT or text[j - 1].isspace()):
            c -= 4
        return c

    cuts = [j for j in range(1, n) if ok(j)]
    for lines_n in range(math.ceil(width(text) / max_chars), n + 1):   # 先求行數最少，再求平均
        avg = width(text) / lines_n
        best = {0: (0.0, [])}   # 斷點 → (成本, 之前的斷點)
        for _ in range(lines_n - 1):
            nxt = {}
            for i, (c, path) in best.items():
                for j in cuts:
                    if i < j and width(text[i:j].strip()) <= max_chars:
                        cj = c + line_cost(i, j)
                        if j not in nxt or cj < nxt[j][0]:
                            nxt[j] = (cj, path + [j])
            best = nxt
        done = [(c + line_cost(i, n), path) for i, (c, path) in best.items() if width(text[i:].strip()) <= max_chars]
        if done:
            path = min(done)[1]
            return [text[a:b].strip() for a, b in zip([0] + path, path + [n])]
    # 整段是很長的英文（網址等）找不到地方斷：硬切
    return [text[i:i + max_chars] for i in range(0, n, max_chars)]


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


def cuda_usable() -> bool:
    """有 NVIDIA GPU 而且 CUDA 函式庫（cuBLAS、cuDNN）載得進來才算可用。
    WSL／Linux 常見情況：看得到 GPU 但沒裝 CUDA 12 函式庫，聽寫到一半才報錯。"""
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
    except Exception:
        return False
    import ctypes
    import glob
    # pip 裝的 nvidia-cublas-cu12／nvidia-cudnn-cu12 放在 site-packages/nvidia/*/lib，
    # 系統預設找不到，先以 RTLD_GLOBAL 載入，ctranslate2 之後用同名 soname 就會沿用
    libdirs = []
    for sp in sys.path:
        libdirs += glob.glob(os.path.join(sp, "nvidia", "*", "lib"))
    for name in ("libcublasLt.so.12", "libcublas.so.12", "libcudnn.so.9", "libcudnn_ops.so.9",
                 "libcudnn_cnn.so.9", "libcudnn_adv.so.9", "libcudnn_graph.so.9",
                 "libcudnn_engines_precompiled.so.9", "libcudnn_engines_runtime_compiled.so.9",
                 "libcudnn_heuristic.so.9"):
        path = next((os.path.join(d, name) for d in libdirs if os.path.exists(os.path.join(d, name))), name)
        try:
            ctypes.CDLL(path, mode=ctypes.RTLD_GLOBAL)
        except OSError:
            if name in ("libcublas.so.12", "libcudnn_ops.so.9"):
                return False
    return True


def slide_terms(pdf: str, limit: int = 60) -> list:
    """從投影片取出可能的專有名詞：短的標題、條列項目，出現越多次越前面。"""
    r = subprocess.run(["pdftotext", "-enc", "UTF-8", pdf, "-"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return []
    count, order = {}, []
    for line in r.stdout.splitlines():
        if re.search(r"來源|http|www\.|©|著作權人|轉載|商業用途|公開傳輸", line):  # 出處、版權聲明
            continue
        for part in re.split(r"[\s、，。,:：;；/／()（）「」\-•●▪■◆]+", line):
            part = re.sub(r"^[一二三四五六七八九十\d]+[、.．]?", "", part).strip()
            n_cjk = len(re.findall(CJK, part))
            ok = (2 <= n_cjk and len(part) <= 14) or re.fullmatch(r"[A-Z][A-Za-z0-9]{1,9}", part)
            if re.search(r"[的了你我他是不要還就都說嗎呢吧？?！!]", part):  # 句子不是名詞
                ok = False
            if not ok:
                continue
            if part not in count:
                order.append(part)
            count[part] = count.get(part, 0) + 1
    # 依出現順序：封面、講者介紹、大綱在前，正好是最需要認得的人名、校名與主題
    return order[:limit]


def read_glossary(path: str) -> list:
    """詞彙表裡的專有名詞（「錯 => 對」只取正確的寫法）。格式見 subtitle_fix.Glossary。"""
    return load_glossary(path).terms


def load_glossary(path):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import subtitle_fix
    return subtitle_fix.Glossary.load(path) if path else subtitle_fix.Glossary()


def join_terms(terms: list, max_chars: int) -> str:
    out = ""
    for t in terms:
        if len(out) + len(t) + 1 > max_chars:
            break
        out += ("、" if out else "") + t
    return out


def is_term_dump(text: str, terms: list) -> bool:
    """熱詞幻覺：模型把專有名詞清單整串當成字幕（例：中山大學、紫邊、執業、理工科）。"""
    if len(terms) < 3:
        return False
    rest, hits = text, 0
    for t in sorted(terms, key=len, reverse=True):
        if t in rest:
            hits += rest.count(t)
            rest = rest.replace(t, "")
    rest = re.sub(r"[\s、，。,.!?！？]", "", rest)
    return hits >= 3 and len(rest) <= len(text) * 0.2


def split_segment(seg, max_len: int):
    """一段話太長（超過兩行字幕）就用逐字時間切成幾段，優先切在標點。"""
    text = seg.text.strip()
    words = getattr(seg, "words", None)
    if max_len <= 0 or len(text) <= max_len or not words:
        yield seg.start, seg.end, seg.text
        return
    def boundary(i):  # 第 i 個字之後可以切：標點，或下一個字前面有空白（Breeze 用空白斷句）
        return words[i].word.strip()[-1:] in PUNCT or (i + 1 < len(words) and words[i + 1].word[:1] == " ")

    def length(a, b):
        return len("".join(w.word for w in words[a:b]).strip())

    i0 = 0
    while i0 < len(words):
        if length(i0, len(words)) <= max_len:
            cut = len(words) - 1
        else:
            cut, best = None, None
            for i in range(i0, len(words)):
                n = length(i0, i + 1)
                if n > max_len:
                    break
                if boundary(i) and n >= 4 and length(i + 1, len(words)) >= 4:
                    best = i  # 上限內最後一個可以切的地方
                    if n >= max_len * 0.5 and words[i].word.strip()[-1:] in PUNCT:
                        cut = i  # 夠長又是標點就直接切
                        break
            if cut is None:
                cut = best if best is not None else max(i - 1, i0)
        yield words[i0].start, words[cut].end, "".join(w.word for w in words[i0:cut + 1])
        i0 = cut + 1


def run_faster_whisper(WhisperModel, src: Path, args, lang, prompt, hotwords=None):
    device = args.device
    if device in ("auto", "cuda") and sys.platform.startswith("linux"):
        if cuda_usable():
            device = "cuda"
            print("使用 GPU（CUDA）聽寫", file=sys.stderr)
        elif device == "auto":
            print("找不到可用的 CUDA 函式庫，改用 CPU 聽寫", file=sys.stderr)
            device = "cpu"
    # 運算精度：顯示卡 float16；CPU int8（快、省記憶體，準確度略低），--compute-type float32 可改
    compute_type = args.compute_type if args.compute_type != "auto" else ("int8" if device in ("cpu", "auto") else "float16")
    print(f"載入模型 {args.model}（精度 {compute_type}，第一次會自動下載）…", file=sys.stderr)
    name = str(LOCAL_MODELS.get(args.model, args.model))
    if args.model in LOCAL_MODELS and not Path(name).is_dir():
        sys.exit(f"找不到模型 {args.model}：{name}（要先轉換，見 README）")
    model = WhisperModel(name, device=device, compute_type=compute_type)
    segments, info = model.transcribe(
        str(src), language=lang, vad_filter=not args.no_vad, initial_prompt=prompt, hotwords=hotwords,
        beam_size=args.beam_size, best_of=args.beam_size,
        # 逐字時間讓字幕對齊實際說話；不沿用前文，避免 large-v3 在長影片上時間塌成固定 1 秒、越切越碎
        word_timestamps=True, condition_on_previous_text=False)
    if lang is None:
        print(f"偵測語言：{info.language}（{info.language_probability:.0%}）", file=sys.stderr)
    max_len = args.max_chars * 2  # 每段字幕最多兩行
    return ((a, b, t) for s in segments for a, b, t in split_segment(s, max_len)), getattr(info, "language", lang)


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
    p.add_argument("input", nargs="?", help="影片或音訊檔")
    p.add_argument("--out", help="輸出 SRT 路徑（預設 subtitles/<檔名>.srt）")
    p.add_argument("--model", default=os.environ.get("WHISPER_MODEL", DEFAULT_MODEL),
                   help="模型：tiny / base / small / medium / large-v3-turbo / large-v3 / breeze（台灣華語）/ "
                        f"breeze-taigi（台語），或 CTranslate2 模型資料夾（預設 {DEFAULT_MODEL}）")
    p.add_argument("--beam-size", type=int, default=5,
                   help="辨識精細度：1 最快、5 標準（預設）、8 較不易選錯字但較慢")
    p.add_argument("--compute-type", default="auto",
                   help="運算精度：auto（預設：顯示卡 float16、CPU int8）/ int8 / float16 / float32")
    p.add_argument("--glossary", help="詞彙表：專有名詞（每行一個，或用空白、頓號分隔）與「錯 => 對」取代規則")
    p.add_argument("--slides", help="簡報 PDF：投影片上的名詞加進詞彙表，投影片文字也給 AI 校正參考")
    p.add_argument("--ai-fix", action="store_true", help="聽寫完用本機 AI（Ollama）校正同音錯字")
    p.add_argument("--ai-model", default="", help="AI 校正用的 Ollama 模型（預設自動挑選）")
    p.add_argument("--no-hotwords", action="store_true", help="專有名詞只當提示詞，不當熱詞（熱詞偶爾會被整串塞進字幕）")
    p.add_argument("--slide-terms", metavar="PDF", help="只列出投影片裡的專有名詞（給 --glossary 用）後結束")
    p.add_argument("--language", default="zh", help="語言代碼，預設 zh；auto 為自動偵測")
    p.add_argument("--device", default="auto", help="cpu / cuda / auto")
    p.add_argument("--backend", choices=["auto", "faster-whisper", "ffmpeg"],
                   default=os.environ.get("WHISPER_BACKEND", "auto"),
                   help="聽寫引擎（預設 auto，也可用環境變數 WHISPER_BACKEND 指定）")
    p.add_argument("--max-chars", type=int, default=18, help="每行最多字數，0 為不換行（預設 18）")
    p.add_argument("--no-traditional", action="store_true", help="不要轉成繁體中文")
    p.add_argument("--no-vad", action="store_true", help="關閉靜音偵測（VAD）")
    args = p.parse_args()

    if args.slide_terms:
        print("\n".join(slide_terms(args.slide_terms)))
        return 0
    if not args.input:
        p.error("需要影片或音訊檔")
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

    # 詞彙：使用者的詞彙表優先，再加上投影片裡的名詞
    import subtitle_fix
    glossary = load_glossary(args.glossary)
    slide_text = ""
    if args.slides:
        slide_text = subtitle_fix.pdf_text(args.slides)
        glossary.merge(subtitle_fix.Glossary(slide_terms(args.slides)))
    terms = glossary.terms
    if terms or glossary.rules:
        print(f"詞彙表：{len(terms)} 個專有名詞、{len(glossary.rules)} 條取代規則", file=sys.stderr)

    # ① 聽寫
    if backend == "faster-whisper":
        prompt, hotwords = ("以下是繁體中文的句子。" if want_trad else None), None
        if terms:
            # 熱詞每一段都會用到，太長會讓模型硬塞這些詞，所以只放最重要的前面幾個
            # 熱詞只放短詞（長句子當熱詞會被硬塞進字幕）；完整清單放在提示詞
            hotwords = None if args.no_hotwords else (join_terms([t for t in terms if len(t) <= 6], 60) or None)
            prompt = (prompt or "") + "用語：" + join_terms(terms, 150) + "。"
            print(f"專有名詞 {len(terms)} 個，熱詞：{hotwords}", file=sys.stderr)
        print(f"聽寫中（beam {args.beam_size}）…", file=sys.stderr)
        segments, detected = run_faster_whisper(WhisperModel, src, args, lang, prompt, hotwords)
    else:
        if terms:
            print("提示：ffmpeg 引擎不支援提示詞，詞彙表只用在聽寫後的取代與 AI 校正", file=sys.stderr)
        segments, detected = run_ffmpeg_whisper(src, args, lang)

    converter = None
    # Breeze 直接輸出台灣繁體；再做 s2twp 反而會把詞換錯（例：循環 → 迴圈）
    if want_trad and detected in (None, "zh") and args.model not in LOCAL_MODELS:
        try:
            from opencc import OpenCC
            converter = OpenCC("s2tw")  # 簡體 → 台灣用字；不用 s2twp：它會改詞（文件→檔案、類型→型別、程序→程式）
        except ImportError:
            print("提示：未安裝 opencc，字幕可能是簡體中文。", file=sys.stderr)

    # ② 繁體轉換 ③ 詞彙表取代 ④ 略過熱詞幻覺
    cues = []
    for start, end, text in segments:
        text = text.strip()
        if not text:
            continue
        if converter:
            text = converter.convert(text)
        text = glossary.apply(text)
        if is_term_dump(text, terms):
            print(f"[{fmt_time(start)}] 略過（只是專有名詞清單，不是說話內容）：{text}", file=sys.stderr)
            continue
        cues.append([start, end, text])
        print(f"[{fmt_time(start)}] {text}", file=sys.stderr)

    # ⑤ AI 校正（再取代一次：AI 偶爾會把專有名詞改回去）
    if args.ai_fix and cues:
        fixed, _ = subtitle_fix.ai_correct([c[2] for c in cues], glossary, slide_text, args.ai_model,
                                           detected or "zh", log=lambda m: print(m, file=sys.stderr))
        for c, t in zip(cues, fixed):
            c[2] = glossary.apply(t)

    # ⑥ 標點、斷行
    if detected in (None, "zh"):
        for c in cues:
            c[2] = fullwidth_punct(c[2])
    count = write_srt(out, cues, args.max_chars)

    print(f"已輸出：{out}（共 {count} 段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
