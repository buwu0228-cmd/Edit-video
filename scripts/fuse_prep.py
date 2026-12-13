#!/usr/bin/env python3
"""雙模型校正（一）：把兩份聽寫結果依時間切成小份，方便 AI 對照校正。

主稿（通常是 large-v3）每段字幕一行、有編號；參考稿（通常是 Breeze）列出同一段時間說的話。
AI 只要回覆「編號<TAB>正確文字」，再用 fuse_apply.py 寫回，時間碼完全不動。

用法：
    python3 scripts/fuse_prep.py 主稿.srt 參考稿.srt [參考稿2.srt …] -o 資料夾 [--glossary 專有名詞.txt] [--size 100] [--from 秒]

參考稿可以有好幾份（例如外部錄音用兩個模型各聽一次，見 docs/外部錄音與字幕校正.md）；
--from 只切影片第幾秒以後（錄音晚開始時用），編號仍是整份主稿的編號。

輸出：資料夾/chunk_01.txt …，每份前面附上專有名詞與校正規則。
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from transcribe import TIME_RE, read_glossary  # noqa: E402


def srt_cues(path):
    """讀 SRT；多行字幕直接接起來（換行是依字數切的，不是斷句），字幕本身的空白保留。"""
    def sec(h, m, s, frac):
        return (int(h) * 60 + int(m)) * 60 + int(s) + int(frac.ljust(3, "0")[:3]) / 1000
    cues = []
    for block in re.split(r"\n\s*\n", Path(path).read_text(encoding="utf-8").replace("\r\n", "\n").strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = TIME_RE.search(line)
            if m:
                g = m.groups()
                cues.append((sec(*g[:4]), sec(*g[4:]), "".join(x.strip() for x in lines[i + 1:])))
                break
    return cues


RULES = """校正規則：
1. 下面「主稿」每行是一段字幕（編號 時間 文字），「參考」是另一個模型聽同一段時間的結果。
2. 兩份不一樣時，依上下文、專有名詞判斷哪個對；兩份都錯而上下文看得出來的，直接改對。
3. 只改聽錯的字（同音字、專有名詞、數字、英文），不要潤飾、不要改口語、不要刪「那、啊、嘛」。
4. 不要把字搬到別的編號（時間會對不上）；一行的內容整行都是幻覺（跟說話無關）就回覆空白。
5. 只回覆有改的行，格式：編號 改好的整行文字；改了但不確定的，在文字前加「?」。
6. 主稿漏掉、參考有的話，用「+開始-結束 文字」補上（時間用參考的）。
"""


def mmss(t: float) -> str:
    return f"{int(t) // 60:02d}:{t % 60:04.1f}"


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("main_srt")
    p.add_argument("ref_srt", nargs="+", help="參考稿，可以給多份（例如外部錄音的 large-v3 與 Breeze）")
    p.add_argument("-o", "--outdir", required=True)
    p.add_argument("--glossary")
    p.add_argument("--size", type=int, default=100, help="每份幾段主稿（預設 100）")
    p.add_argument("--from", dest="start", type=float, default=0, help="只處理這個秒數之後的主稿（例如外部錄音開始的時間）")
    args = p.parse_args()

    all_cues = srt_cues(args.main_srt)
    first = next((i for i, c in enumerate(all_cues) if c[1] > args.start), len(all_cues))
    refs = [srt_cues(r) for r in args.ref_srt]  # Breeze 用空白斷句，保留
    terms = read_glossary(args.glossary) if args.glossary else []
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    head = RULES + ("\n專有名詞（投影片與講者用語）：" + "、".join(terms) + "\n" if terms else "")

    n = 0
    for k in range(first, len(all_cues), args.size):
        part = all_cues[k:k + args.size]
        t0, t1 = part[0][0], part[-1][1]
        lines = [head]
        for j, ref_cues in enumerate(refs):
            tag = "參考" if len(refs) == 1 else f"參考{'ABCDEFG'[j]}（{Path(args.ref_srt[j]).stem}）"
            lines.append(f"── {tag}（{mmss(t0)}–{mmss(t1)}）──")
            lines += [f"{mmss(a)} {t}" for a, b, t in ref_cues if b > t0 - 1 and a < t1 + 1]
        lines.append("── 主稿 ──")
        lines += [f"{k + i + 1} {mmss(a)} {t}" for i, (a, b, t) in enumerate(part)]
        n += 1
        (out / f"chunk_{n:02d}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"主稿 {len(all_cues)} 段，從第 {first + 1} 段起 → {n} 份，在 {out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
