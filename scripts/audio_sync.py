#!/usr/bin/env python3
"""外部錄音（手機、錄音筆）對齊影片：量出時間差與時鐘漂移，並把錄音的字幕換算成影片時間。

用法：
    python3 scripts/audio_sync.py 影片 錄音 [-o sync.json]
    python3 scripts/audio_sync.py 影片 錄音 --shift-srt 錄音.srt -o 影片時間.srt   （同時對齊與換算）
    python3 scripts/audio_sync.py --sync sync.json --shift-srt 錄音.srt -o 影片時間.srt （沿用量好的結果）

做法：
  1. 整段比對兩邊聲音的「音量起伏」（不同麥克風音色不同，但說話的節奏一樣），找出大概的時間差；
     錄音可以比影片早開始或晚開始，差幾十分鐘也找得到。
  2. 在影片上平均取幾個點，各自在大概的位置附近細找，用直線擬合出時間差與漂移
     （兩台機器的時鐘不會完全一樣快，一個半小時可能差到半秒以上）。
  錄音時間 = offset + rate × 影片時間

輸出 JSON：offset、rate、錄音涵蓋的影片時間範圍（start、end）、每個取樣點的結果。
"""
import argparse
import json
import re
import subprocess
import sys

import numpy as np

SR = 4000        # 分析用取樣率
FPS = 100        # 音量包絡每秒幾點（10 ms）


def load(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
                          "-af", "highpass=f=200,lowpass=f=1800", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def env(x):
    """對數音量包絡，減掉平均。"""
    hop = SR // FPS
    n = len(x) // hop
    e = np.log(np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(1) + 1e-9))
    return e - e.mean()


def xcorr(a, b):
    """r[k] = Σ a[t]·b[t+k]（循環，長度補到 2 的次方）"""
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    return np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n), n


def coarse(ev, ea):
    """整段比對 → 大概的時間差（秒，錄音 = 影片 + 差）"""
    r, n = xcorr(ev, ea)
    k = int(np.argmax(r))
    lag = k if k < n // 2 else k - n
    return lag / FPS


def local(ev, ea, t, win, guess, search):
    """影片第 t 秒起 win 秒，在錄音 guess±search 秒內找最像的位置 → (差, 相關, 次高相關)"""
    i0, i1 = int(t * FPS), int((t + win) * FPS)
    seg = ev[i0:i1]
    if len(seg) < win * FPS * 0.9 or seg.std() < 1e-6:
        return None
    s0 = max(0, int((t + guess - search) * FPS))
    s1 = min(len(ea), int((t + win + guess + search) * FPS))
    ref = ea[s0:s1]
    if len(ref) <= len(seg):
        return None
    seg = (seg - seg.mean()) / (seg.std() + 1e-9)
    r, _ = xcorr(seg, ref)
    r = r[: len(ref) - len(seg) + 1]
    c = np.cumsum(np.r_[0, ref.astype(np.float64) ** 2])
    m = len(seg)
    win_e = c[m:m + len(r)] - c[:len(r)]
    mean_sq = (np.cumsum(np.r_[0, ref.astype(np.float64)])[m:m + len(r)] - np.cumsum(np.r_[0, ref.astype(np.float64)])[:len(r)]) ** 2 / m
    rr = r / (np.sqrt(np.maximum(win_e - mean_sq, 1e-9)) * np.sqrt(m))
    k = int(np.argmax(rr))
    # 次高：排除最高點前後 0.5 秒
    mask = np.ones_like(rr, bool); mask[max(0, k - FPS // 2):k + FPS // 2] = False
    second = float(rr[mask].max()) if mask.any() else 0.0
    return (s0 + k) / FPS - t, float(rr[k]), second


def measure(video, audio, points=10, win=30.0, search=8.0):
    ev, ea = env(load(video)), env(load(audio))
    vdur, adur = len(ev) / FPS, len(ea) / FPS
    guess = coarse(ev, ea)
    print(f"影片 {fmt(vdur)}、錄音 {fmt(adur)}；整段比對：錄音 {'晚' if guess < 0 else '早'} {fmt(abs(guess))} 開始", file=sys.stderr)
    # 只在兩邊都有的範圍取點
    lo, hi = max(0.0, -guess), min(vdur, adur - guess)
    win = min(win, (hi - lo) / 4)  # 重疊不長（短片）就縮小每個比對點
    if win < 8:
        sys.exit("錯誤：錄音跟影片重疊的部分太短，無法對齊（確認是不是同一場）")
    res = []
    for t in np.linspace(lo + 1, hi - win - 1, points):
        got = local(ev, ea, float(t), win, guess, search)
        if got is None:
            continue
        off, peak, second = got
        ok = peak >= 0.5 and peak >= second + 0.15
        res.append({"t": round(float(t), 2), "offset": round(off, 3), "corr": round(peak, 3), "second": round(second, 3), "ok": ok})
        print(f"  影片 {fmt(t)}  差 {off:+9.3f} 秒  相關 {peak:.2f}（次高 {second:.2f}）{'' if ok else '  ← 不採用'}", file=sys.stderr)
    good = [(p["t"], p["offset"]) for p in res if p["ok"]]
    if not good:
        sys.exit("錯誤：找不到可信的對齊點（錄音和影片可能不是同一場，或錄音幾乎聽不到講者）")
    T, O = np.array(good).T
    if len(good) >= 3:
        k, b = np.polyfit(T, O, 1)
    else:
        k, b = 0.0, float(np.median(O))
    resid = O - (k * T + b)
    rate = 1 + k
    # 錄音涵蓋的影片時間：錄音 0 ～ 錄音結尾
    start = max(0.0, -b / rate)
    end = min(vdur, (adur - b) / rate)
    print(f"結果：錄音時間 = {b:+.3f} + {rate:.7f} × 影片時間（漂移 {k * 3600:+.2f} 秒/小時，"
          f"誤差最大 {abs(resid).max() * 1000:.0f} ms，{len(good)}/{len(res)} 點可信）", file=sys.stderr)
    print(f"錄音涵蓋影片 {fmt(start)} ～ {fmt(end)}", file=sys.stderr)
    return {"offset": round(float(b), 4), "rate": float(rate), "start": round(start, 3), "end": round(end, 3),
            "video_duration": round(vdur, 3), "audio_duration": round(adur, 3), "points": res}


def fmt(t):
    t = float(t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}" if t >= 3600 else f"{int(t // 60)}:{t % 60:04.1f}"


TIME_RE = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)")


def srt_time(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def shift_srt(src, dst, sync, audio_start=0.0):
    """錄音時間的 SRT → 影片時間；落在影片外面的字幕丟掉。
    audio_start：SRT 是從錄音第幾秒開始截出來的片段聽寫的（時間要加回去）。"""
    b, rate = sync["offset"] - audio_start, sync["rate"]
    vdur = sync.get("video_duration", float("inf"))
    out, kept, dropped = [], 0, 0
    text = open(src, encoding="utf-8").read().replace("\r\n", "\n").strip()
    for block in re.split(r"\n\s*\n", text):
        lines = block.split("\n")
        idx = next((i for i, l in enumerate(lines) if TIME_RE.search(l)), None)
        if idx is None:
            continue
        g = [int(x) for x in TIME_RE.search(lines[idx]).groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        va, ve = (a - b) / rate, (e - b) / rate
        if ve <= 0 or va >= vdur:
            dropped += 1
            continue
        kept += 1
        out.append(f"{kept}\n{srt_time(max(0.0, va))} --> {srt_time(min(vdur, ve))}\n" + "\n".join(lines[idx + 1:]))
    open(dst, "w", encoding="utf-8").write("\n\n".join(out) + "\n")
    print(f"字幕換算成影片時間：{kept} 句（{dropped} 句在影片範圍外，略過）→ {dst}", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("video", nargs="?")
    p.add_argument("audio", nargs="?")
    p.add_argument("--sync", help="沿用之前量好的 sync.json，不重新比對")
    p.add_argument("--shift-srt", help="把這個錄音時間的 SRT 換算成影片時間（輸出到 -o）")
    p.add_argument("-o", "--output", help="輸出：沒有 --shift-srt 時是 sync.json，有的話是換算後的 SRT")
    p.add_argument("--json", help="另外把對齊結果存到這個 JSON（搭配 --shift-srt）")
    p.add_argument("--audio-start", type=float, default=0.0,
                   help="--shift-srt 的字幕是從錄音第幾秒截出來的片段聽寫的（預設 0：整段錄音）")
    p.add_argument("--points", type=int, default=10, help="取幾個點細找（預設 10）")
    p.add_argument("--win", type=float, default=30, help="每個點比對幾秒（預設 30）")
    a = p.parse_args()

    if a.sync:
        sync = json.load(open(a.sync, encoding="utf-8"))
    else:
        if not (a.video and a.audio):
            p.error("要給影片和錄音（或用 --sync 沿用結果）")
        sync = measure(a.video, a.audio, a.points, a.win)
        dest = a.json or (None if a.shift_srt else a.output)
        if dest:
            json.dump(sync, open(dest, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        elif not a.shift_srt:
            print(json.dumps({k: v for k, v in sync.items() if k != "points"}, ensure_ascii=False))
    if a.shift_srt:
        if not a.output:
            p.error("--shift-srt 要搭配 -o 輸出檔")
        shift_srt(a.shift_srt, a.output, sync, a.audio_start)
    return 0


if __name__ == "__main__":
    sys.exit(main())
