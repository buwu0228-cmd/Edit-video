#!/usr/bin/env python3
"""雙模型校正（二）：把 AI 校正結果寫回主稿，時間碼不動。

校正檔每行一筆：
  編號 文字          把主稿這一段改成「文字」（空白或 TAB 分隔）；只有編號表示刪除（幻覺）
  +開始-結束 文字    主稿漏聽的話，用參考稿的時間補一段，例：+11:47.0-11:51.8 去年的事情
                     會自動避開前後字幕的時間，不會重疊
文字開頭的「?」表示不確定：照改，但另外列進待確認清單。

用法：
    python3 scripts/fuse_apply.py 主稿.srt 校正.txt [校正2.txt …] -o 校正後.srt [--review 待確認.txt]
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fuse_prep import srt_cues  # noqa: E402
from transcribe import fmt_time, split_text  # noqa: E402


def parse_time(s: str) -> float:
    """mm:ss.s 或 h:mm:ss.s → 秒"""
    sec = 0.0
    for part in s.split(":"):
        sec = sec * 60 + float(part)
    return sec


def unsure_mark(text: str):
    text = text.strip()
    if text.startswith(("?", "？")):
        return text[1:].strip(), True
    return text, False


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("main_srt")
    p.add_argument("fixes", nargs="+")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--review", help="把標「?」的修改列成待確認清單")
    p.add_argument("--max-chars", type=int, default=18)
    args = p.parse_args()

    cues = srt_cues(args.main_srt)
    fixes, inserts, review = {}, [], []
    for fx in args.fixes:
        for line in Path(fx).read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*\+([\d:.]+)-([\d:.]+)[\t ]+(.+)$", line)
            if m:
                text, unsure = unsure_mark(m.group(3))
                a, b = parse_time(m.group(1)), parse_time(m.group(2))
                inserts.append((a, b, text))
                if unsure:
                    review.append((a, "（漏聽，補上）", text))
                continue
            m = re.match(r"^\s*(\d+)(?:[\t ]+(.*))?$", line)
            if not m:
                continue
            i = int(m.group(1)) - 1
            if not 0 <= i < len(cues):
                print(f"略過不存在的編號：{m.group(1)}", file=sys.stderr)
                continue
            text, unsure = unsure_mark(m.group(2) or "")
            if unsure:
                review.append((cues[i][0], cues[i][2], text))
            fixes[i] = text

    result, changed, dropped = [], 0, 0
    for i, (a, b, t) in enumerate(cues):
        if i in fixes:
            if not fixes[i]:
                dropped += 1
                continue
            changed += fixes[i] != t
            t = fixes[i]
        result.append([a, b, t])
    # 補上漏聽的話：夾在前後字幕之間，不重疊
    added = 0
    for a, b, t in sorted(inserts):
        # 前一段字幕拖得太長（主稿常把漏聽的時間併進前一段）：在補句開始處截斷它
        for x in result:
            if x[0] + 1.0 <= a < x[1]:
                x[1] = a
        prev_end = max([x[1] for x in result if x[0] <= a] or [0])
        next_start = min([x[0] for x in result if x[0] > a] or [b])
        a2, b2 = max(a, prev_end), min(b, next_start)
        if b2 - a2 < 0.5:
            print(f"略過補句（前後字幕已占滿這段時間）：{fmt_time(a)} {t}", file=sys.stderr)
            continue
        result.append([a2, b2, t])
        added += 1
    result.sort(key=lambda x: x[0])

    # 改完的句子超過兩行字幕：在標點切成幾段，時間依字數比例分配（不然會疊成三行擋住畫面）
    max_len = args.max_chars * 2
    split_result = []
    for a, b, t in result:
        if args.max_chars <= 0 or len(t) <= max_len:
            split_result.append((a, b, t))
            continue
        parts, buf = [], ""
        for piece in re.split(r"(?<=[，。、！？；：,!?;])", t):
            if buf and len(buf) + len(piece) > max_len:
                parts.append(buf)
                buf = ""
            buf += piece
        if buf:
            parts.append(buf)
        parts = [q for p in parts for q in ([p] if len(p) <= max_len else split_text(p, max_len))]
        total, pos = sum(len(p) for p in parts), a
        for p in parts:
            end = pos + (b - a) * len(p) / total
            split_result.append((pos, end, p))
            pos = end
    if len(split_result) > len(result):
        print(f"過長的句子切開：多出 {len(split_result) - len(result)} 段")
    result = split_result

    out = [f"{n}\n{fmt_time(a)} --> {fmt_time(b)}\n" + "\n".join(split_text(t, args.max_chars)) + "\n"
           for n, (a, b, t) in enumerate(result, 1)]
    Path(args.out).write_text("\n".join(out), encoding="utf-8")
    print(f"已輸出：{args.out}（原 {len(cues)} 段：改 {changed}、刪 {dropped}、補 {added}；待確認 {len(review)}）")

    if args.review:
        review.sort()
        with open(args.review, "w", encoding="utf-8") as f:
            f.write("待確認的修改（時間是原始影片的時間）：\n\n")
            for a, old, new in review:
                f.write(f"{fmt_time(a)[:8]}  原：{old}\n          改：{new}\n\n")
        print(f"待確認清單：{args.review}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
