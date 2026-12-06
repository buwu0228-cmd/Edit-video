#!/usr/bin/env python3
"""把「原始影片時間」的字幕換算成「剪掉靜音後」的時間。

用法：
    python3 scripts/srt_remap.py <原始時間字幕.srt> <剪輯時間軸.json> -o <剪輯後字幕.srt>

剪輯時間軸是 Auto-Editor 的 v1 格式（auto-editor 影片 --export v1 -o cut.json），
記錄每一段保留（速度 1）或剪掉（速度 99999）。這樣字幕只要聽寫、校對一次，
之後改了剪靜音的門檻也不用重新聽寫或重新校對。
"""
import argparse
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

CUT_SPEED = 99999


def load_chunks(path: Path) -> list:
    """回傳 [(開始秒, 結束秒, 速度)]，速度 0 或 ≥99999 表示剪掉。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    tb = Fraction(str(data.get("timebase", "30/1")))
    out = []
    for a, b, speed in data["chunks"]:
        out.append((float(a / tb), float(b / tb), float(speed)))
    return out


def make_mapper(chunks):
    """回傳 f(t)：原始時間 → 剪輯後時間。落在剪掉的地方時，對應到下一段保留的開頭。"""
    starts, acc = [], 0.0
    for a, b, speed in chunks:
        starts.append(acc)
        if 0 < speed < CUT_SPEED:
            acc += (b - a) / speed
    total = acc

    def f(t: float) -> float:
        for (a, b, speed), base in zip(chunks, starts):
            if t < b:
                if not (0 < speed < CUT_SPEED):
                    return base
                return base + (max(t, a) - a) / speed
        return total
    return f, total


def parse_srt(path: Path) -> list:
    cues = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", line)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                text = "\n".join(lines[i + 1:]).strip()
                if text:
                    cues.append((a, b, text))
                break
    return cues


def srt_time(t: float) -> str:
    ms = int(round(max(t, 0) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def remap(cues, chunks, min_len=0.3):
    f, total = make_mapper(chunks)
    out, dropped = [], 0
    for a, b, text in cues:
        na, nb = f(a), f(b)
        if out and na < out[-1][1]:  # 前一句被壓到一起時不要重疊
            na = out[-1][1]
        if nb - na < min_len:
            dropped += 1
            continue
        out.append((na, min(nb, total), text))
    return out, dropped


def main() -> int:
    ap = argparse.ArgumentParser(description="字幕時間換算：原始影片 → 剪掉靜音後")
    ap.add_argument("srt", type=Path)
    ap.add_argument("timeline", type=Path, help="Auto-Editor --export v1 的 JSON")
    ap.add_argument("-o", "--output", type=Path, required=True)
    args = ap.parse_args()
    try:
        chunks = load_chunks(args.timeline)
    except (OSError, ValueError, KeyError) as e:
        print(f"錯誤：讀不到剪輯時間軸 {args.timeline}：{e}", file=sys.stderr)
        return 1
    cues = parse_srt(args.srt)
    out, dropped = remap(cues, chunks)
    args.output.write_text("".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(out, 1)),
                           encoding="utf-8")
    msg = f"字幕時間已換算：{len(out)} 句"
    if dropped:
        msg += f"（{dropped} 句整段落在剪掉的靜音裡，已略過）"
    print(msg, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
