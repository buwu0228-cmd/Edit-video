#!/usr/bin/env python3
"""依「講到哪句話換哪頁」產生換頁時間表（自動判斷換頁不準時用）。

用法：python3 scripts/slide_anchor.py 講稿.srt 關鍵句.txt -o slide-times.txt

關鍵句.txt 每行「頁碼 講者換到這頁時說的話」，照頁面順序寫；# 之後是註解：
    1                                # 沒有關鍵句＝從 0 秒開始
    2   我先自我介紹
    3   今天要做一些很簡單的智慧財產介紹
    -   那我們休息十分鐘               # 「-」＝講者全螢幕
    8   再來是商標保護跟常見的誤區

規則：
  - 每一頁從「上一頁之後」第一次出現關鍵句的字幕開始（標點、空白不計，跨兩句字幕也找得到）。
  - 關鍵句寫講者實際說的字（看講稿 transcript.srt 抄幾個字就好），不用寫整句。
  - 找不到會停下來，告訴你是哪一頁，改一下關鍵句再跑。
  - 兩頁落在同一句時，後一頁往後延 --gap 秒（預設 1 秒），連續翻過的頁面也看得到。
輸出的時間表格式與 slides.py、pipeline.sh --slide-times 相同，每行附上對到的那句話。
"""
import argparse
import re
import sys
from pathlib import Path

PUNCT = re.compile(r"[\s，。、？！；：,.?!;:「」『』（）()…—-]")
TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def norm(s):
    return PUNCT.sub("", s)


def read_srt(path):
    cues = []
    text = Path(path).read_text(encoding="utf-8").replace("\r\n", "\n").strip()
    for block in re.split(r"\n\s*\n", text):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = TIME_RE.search(line)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                cues.append((a, "".join(x.strip() for x in lines[i + 1:])))
                break
    return cues


def read_anchors(path):
    out = []
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 1)
        page = parts[0]
        if page != "-" and not page.isdigit():
            sys.exit(f"錯誤：{path} 第 {n} 行要以頁碼（或 -）開頭：{raw}")
        out.append((page, parts[1].strip() if len(parts) > 1 else ""))
    if not out:
        sys.exit(f"錯誤：{path} 沒有內容")
    return out


def find(cues, key, after):
    """從 after 秒之後找關鍵句 → (開始秒, 字幕)；關鍵句可以跨兩句字幕。"""
    k = norm(key)
    for i, (a, t) in enumerate(cues):
        if a < after:
            continue
        cur = norm(t)
        if k in cur:
            return a, t
        if i + 1 < len(cues):
            nxt = norm(cues[i + 1][1])
            if k in cur + nxt and k not in nxt:   # 跨兩句：從這句開始
                return a, t
    return None


def fmt(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("srt", help="講稿（原始影片時間，例如 transcript.srt）")
    p.add_argument("anchors", help="關鍵句檔")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--gap", type=float, default=1.0, help="兩頁落在同一句時，後一頁延後幾秒（預設 1）")
    a = p.parse_args()

    cues = read_srt(a.srt)
    if not cues:
        sys.exit(f"錯誤：{a.srt} 沒有字幕")
    rows, prev = [], None
    for page, key in read_anchors(a.anchors):
        if not key:
            if prev is not None:
                sys.exit(f"錯誤：第 {page} 頁沒有關鍵句（只有第一頁可以省略）")
            t, said = 0.0, ""
        else:
            hit = find(cues, key, prev if prev is not None else 0.0)
            if hit is None:
                where = f"{fmt(prev)} 之後" if prev else ""
                sys.exit(f"錯誤：第 {page} 頁的關鍵句「{key}」在講稿{where}找不到；"
                         f"確認字是不是跟 {a.srt} 一樣，或順序是否正確")
            t, said = hit
            if prev is not None and t < prev + a.gap:
                t = prev + a.gap
        rows.append((t, page, said))
        prev = t

    with open(a.output, "w", encoding="utf-8") as f:
        f.write(f"# 依關鍵句對齊的換頁時間（{Path(a.anchors).name}），原始影片時間\n")
        for t, page, said in rows:
            f.write(f"{fmt(t):<9}{page:<5}# {said[:30]}\n")
    print(f"換頁 {len(rows)} 處 → {a.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
