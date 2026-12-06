#!/usr/bin/env python3
"""自動判斷換頁時間：比對講者說的話（Whisper 聽寫）和每頁投影片上的文字。

用法：
    python3 scripts/slide_sync.py <影片> <簡報.pdf> [-o 時間表.txt]

做法：
  1. 用 pdftotext 取出每頁文字，用 Whisper 聽寫影片（或用 --srt 提供現成字幕）。
  2. 把文字切成中文雙字詞與英文單字，越少頁面出現的詞越有鑑別力。
  3. 假設簡報只會往後翻（可以跳頁），用動態規劃找出整體最吻合的換頁時間。
輸出的時間表和 slides.py 的格式相同，每行附上判斷依據（吻合的關鍵詞），
請先檢查、修改後再交給 slides.py。投影片文字太少（例如只有圖片）的頁面會不準。

例：
    python3 scripts/slide_sync.py input/talk.mp4 slides.pdf -o times.txt
    python3 scripts/slide_sync.py input/talk.mp4 slides.pdf --srt talk.srt      # 用現成字幕（時間要對應原始影片）
    python3 scripts/slide_sync.py input/talk.mp4 slides.pdf --switch-penalty 2  # 換頁更保守
"""
import argparse
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CJK = r"㐀-䶿一-鿿豈-﫿"


def die(msg: str) -> None:
    print(f"錯誤：{msg}", file=sys.stderr)
    sys.exit(1)


def fmt_time(t: float) -> str:
    m, s = divmod(max(t, 0.0), 60)
    return f"{int(m)}:{s:04.1f}"


# ── 文字處理 ──
def make_normalizer():
    try:
        from opencc import OpenCC
        cc = OpenCC("s2twp")  # 簡體、繁體統一成台灣繁體
        return lambda s: cc.convert(s).lower()
    except ImportError:
        return lambda s: s.lower()


def tokens(text: str) -> set:
    """中文取相鄰兩字（雙字詞），英文與數字取整個單字。"""
    out = set()
    for run in re.findall(f"[{CJK}]+", text):
        if len(run) == 1:
            out.add(run)
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    out.update(w for w in re.findall(r"[a-z0-9]+", text) if len(w) >= 2)
    return out


# ── 讀取輸入 ──
def pdf_texts(pdf: Path) -> list:
    info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True)
    m = re.search(r"^Pages:\s+(\d+)", info.stdout, re.M)
    if info.returncode != 0 or not m:
        die(f"無法讀取 PDF：{pdf}")
    texts = []
    for p in range(1, int(m.group(1)) + 1):
        r = subprocess.run(["pdftotext", "-f", str(p), "-l", str(p), "-enc", "UTF-8", str(pdf), "-"],
                           capture_output=True, text=True)
        texts.append(r.stdout)
    return texts


def parse_srt(path: Path) -> list:
    segs = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", line)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                text = " ".join(lines[i + 1:])
                if text.strip():
                    segs.append((a, b, text))
                break
    return segs


def transcribe(video: Path, model: str, language: str, python: str) -> list:
    with tempfile.TemporaryDirectory() as td:
        srt = Path(td) / "sync.srt"
        cmd = [python, str(HERE / "transcribe.py"), str(video), "--out", str(srt),
               "--model", model, "--language", language, "--max-chars", "0"]
        if subprocess.run(cmd, stdout=sys.stderr).returncode != 0:
            die("聽寫失敗")
        return parse_srt(srt)


# ── 對齊 ──
def align(seg_tokens, page_tokens, switch_penalty: float, skip_penalty: float):
    """動態規劃：每段話對應一頁，頁碼只能不變或往後，換頁與跳頁要付出代價。"""
    P = len(page_tokens)
    df = {}
    for toks in page_tokens:
        for t in toks:
            df[t] = df.get(t, 0) + 1
    idf = {t: math.log((P + 1) / (c + 0.5)) for t, c in df.items()}
    scores, hits = [], []
    for st in seg_tokens:
        row, hrow = [], []
        for pt in page_tokens:
            common = st & pt
            row.append(sum(idf[t] for t in common))
            hrow.append(sorted(common, key=lambda t: -idf[t]))
        scores.append(row)
        hits.append(hrow)

    NEG = float("-inf")
    n = len(seg_tokens)
    best = [[NEG] * P for _ in range(n)]
    back = [[0] * P for _ in range(n)]
    for p in range(P):
        best[0][p] = scores[0][p] - skip_penalty * p
    for i in range(1, n):
        for q in range(P):
            cand, arg = best[i - 1][q], q  # 留在同一頁
            for p in range(q):
                v = best[i - 1][p] - switch_penalty - skip_penalty * (q - p - 1)
                if v > cand:
                    cand, arg = v, p
            # 極小的偏好：沒有證據時晚一點換頁（換在第一次提到新頁內容之前）
            best[i][q] = cand + scores[i][q] - 1e-3 * q
            back[i][q] = arg
    q = max(range(P), key=lambda p: best[n - 1][p])
    path = [0] * n
    for i in range(n - 1, -1, -1):
        path[i] = q
        q = back[i][q]
    return path, scores, hits


def main() -> int:
    ap = argparse.ArgumentParser(description="自動判斷換頁時間（比對聽寫內容與投影片文字）",
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("用法：")[1])
    ap.add_argument("video", type=Path)
    ap.add_argument("pdf", type=Path)
    ap.add_argument("-o", "--output", type=Path, help="時間表（預設 <影片檔名>_slide-times.txt，放在 output/）")
    ap.add_argument("--srt", type=Path, help="改用現成的字幕檔，不再聽寫（時間要對應原始影片）")
    ap.add_argument("--model", default="small", help="Whisper 模型（預設 small）")
    ap.add_argument("--language", default="zh", help="語音語言（預設 zh）")
    ap.add_argument("--switch-penalty", type=float, default=1.0,
                    help="換頁的門檻，越大越不容易換頁（預設 1.0）")
    ap.add_argument("--skip-penalty", type=float, default=1.5,
                    help="跳過頁面的門檻，越大越不容易跳頁（預設 1.5）")
    args = ap.parse_args()

    for tool in ("pdftotext", "pdfinfo"):
        if not shutil.which(tool):
            die(f"找不到 {tool}，請先執行 scripts/setup.sh（會安裝 poppler）")
    for f in (args.video, args.pdf) + ((args.srt,) if args.srt else ()):
        if not f.exists():
            die(f"找不到檔案：{f}")

    norm = make_normalizer()
    pages = pdf_texts(args.pdf)
    page_tokens = [tokens(norm(t)) for t in pages]
    empty = [i + 1 for i, t in enumerate(page_tokens) if not t]
    if len(empty) == len(pages):
        die("簡報裡讀不到任何文字（可能是掃描或圖片 PDF），無法自動判斷，請手動填寫時間表")

    venv_py = HERE.parent / ".venv" / "bin" / "python"
    python = str(venv_py) if venv_py.exists() else sys.executable
    segs = parse_srt(args.srt) if args.srt else transcribe(args.video, args.model, args.language, python)
    if not segs:
        die("沒有聽寫到任何內容")
    seg_tokens = [tokens(norm(t)) for _, _, t in segs]

    path, scores, hits = align(seg_tokens, page_tokens, args.switch_penalty, args.skip_penalty)

    # 換頁時間：上一段話結束與這段話開始的中間（最多提前 0.5 秒）
    cues = []
    for i, p in enumerate(path):
        if i == 0 or p != path[i - 1]:
            if i == 0:
                t = 0.0
            else:
                t = max(segs[i][0] - 0.5, (segs[i - 1][1] + segs[i][0]) / 2)
            cues.append([t, p, i, i])
        else:
            cues[-1][3] = i

    lines = [
        "# 自動判斷的換頁時間（scripts/slide_sync.py），請檢查後再使用",
        "# 格式：時間 頁碼；「-」＝講者全螢幕。修改後交給 slides.py 或 pipeline.sh --slide-times",
        "",
    ]
    report = []
    for t, p, i0, i1 in cues:
        kw = []
        for i in range(i0, i1 + 1):
            for w in hits[i][p]:
                if w not in kw:
                    kw.append(w)
        score = sum(scores[i][p] for i in range(i0, i1 + 1))
        quote = segs[i0][2].strip()
        quote = quote[:16] + ("…" if len(quote) > 16 else "")
        note = f"「{quote}」"
        note += f" 吻合：{'、'.join(kw[:5])}" if kw else ""
        weak = score < args.switch_penalty * 1.5
        if weak:
            note += "（信心低，請確認）"
        lines.append(f"{fmt_time(t):<8} {p + 1:<4} # {note}")
        report.append((t, p + 1, weak))
    used = {p for _, p, _ in report}
    skipped = [p for p in range(1, len(pages) + 1) if p not in used]

    out = args.output or Path("output") / f"{args.video.stem}_slide-times.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"簡報 {len(pages)} 頁、聽寫 {len(segs)} 段，判斷出 {len(report)} 次換頁：", file=sys.stderr)
    for t, p, weak in report:
        print(f"  {fmt_time(t):>7}  第 {p} 頁" + ("  ← 信心低" if weak else ""), file=sys.stderr)
    if skipped:
        print(f"  沒有出現的頁面：{'、'.join(map(str, skipped))}（可能被跳過，或內容太少無法判斷）", file=sys.stderr)
    if empty:
        print(f"  讀不到文字的頁面：{'、'.join(map(str, empty))}（只有圖片的頁面無法自動判斷）", file=sys.stderr)
    print(f"已輸出：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
