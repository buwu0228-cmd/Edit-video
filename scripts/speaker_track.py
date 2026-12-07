#!/usr/bin/env python3
"""講者追蹤：在某一個時間點框一次講者，自動在整支影片找到並跟著他，給子母畫面裁切用。

用法：
  speaker_track.py <影片> --box x,y,寬,高 --at 秒 [-o speaker-track.json]

  --box 用 0～1 的比例（相對於畫面寬高），例如 0.55,0.2,0.3,0.6 ＝ 從畫面 55%、20% 開始，框寬 30%、高 60%
  --at  框選時的影片時間（秒）；從這裡往後、往前各追一次

做法：
  1. 每秒取 4 張、縮小到 512 寬來分析（快很多，位置換算回原始解析度）
  2. CSRT 追蹤器跟著講者；每一張都用「顏色分佈」和框選時的講者比對，像別人就判定跟丟
  3. 跟丟時在整個畫面用「外觀」重新找（框選時的樣子），找到就繼續追
  4. 裁切框像攝影師一樣移動：講者在中間一塊範圍內走動時鏡頭不動，走出去才平滑跟上；
     跟丟時鏡頭停在最後看到的位置。框的大小固定是你框的大小
輸出 JSON：裁切大小、鏡頭路徑（每 0.1 秒）、每張分析圖有沒有找到講者、跟丟超過 2 秒的時段。
slides.py --speaker-track 用它裁切子母畫面。需要 opencv-contrib-python-headless（setup.sh 會安裝）。
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

SAMPLE_FPS = 4.0
ANALYSIS_W = 512
CHUNK_S = 60.0
HIST_MIN = 0.45        # 顏色分佈相似度：低於這個就算跟丟（追到別人或背景）
REFIND_HIST = 0.6      # 重新找到時要求更像，避免認錯人
REFIND_TM = 0.40       # 外觀比對分數
DEAD_ZONE = 0.15       # 講者離裁切中心不到框寬（高）的 15% 時，鏡頭不動
FOLLOW_TAU = 0.35      # 鏡頭跟上的速度（秒，越小越快）
PATH_FPS = 10.0
LOST_MIN_S = 2.0


def die(msg: str):
    print(f"錯誤：{msg}", file=sys.stderr)
    sys.exit(1)


def cv():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
    except ImportError:
        die("沒有安裝 OpenCV，請執行 scripts/setup.sh，或 .venv/bin/pip install opencv-contrib-python-headless")
    import cv2
    if not hasattr(cv2, "TrackerCSRT_create"):
        die("OpenCV 缺少 CSRT 追蹤器，請改裝 opencv-contrib-python-headless")
    return cv2


def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height:stream_side_data=rotation:format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
        s = d["streams"][0]
        w, h = int(s["width"]), int(s["height"])
        rot = next((abs(int(x.get("rotation", 0))) for x in s.get("side_data_list", []) if "rotation" in x), 0)
        if rot in (90, 270):
            w, h = h, w
        return {"w": w, "h": h, "duration": float(d["format"]["duration"])}
    except (ValueError, KeyError, IndexError):
        die(f"讀不到影片資訊：{path}")


def frames(video: Path, start: float, dur: float, aw: int, ah: int):
    """[start, start+dur) 之間每秒 4 張、縮小過的畫面，回傳 [(時間, 畫面)]。"""
    import numpy as np
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-i", str(video), "-t", f"{dur:.3f}", "-an",
           "-vf", f"fps={SAMPLE_FPS},scale={aw}:{ah}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    size, out, k = aw * ah * 3, [], 0
    while True:
        buf = p.stdout.read(size)
        if len(buf) < size:
            break
        out.append((start + k / SAMPLE_FPS, np.frombuffer(buf, np.uint8).reshape(ah, aw, 3).copy()))
        k += 1
    p.wait()
    return out


class Finder:
    """記住框選時講者的樣子，判斷「這是不是他」以及「他在哪裡」。"""

    def __init__(self, cv2, frame, box):
        self.cv2 = cv2
        x, y, w, h = box
        self.size = (w, h)
        self.hist = self._hist(frame, box)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        self.tpl = gray[y:y + h, x:x + w]

    def _hist(self, frame, box):
        cv2 = self.cv2
        x, y, w, h = [int(round(v)) for v in box]
        H, W = frame.shape[:2]
        x, y = max(0, x), max(0, y)
        w, h = min(w, W - x), min(h, H - y)
        if w < 4 or h < 4:
            return None
        hsv = cv2.cvtColor(frame[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [30, 32], [0, 180, 0, 256])
        return cv2.normalize(hist, hist).flatten()

    def similar(self, frame, box) -> float:
        h = self._hist(frame, box)
        return -1.0 if h is None else float(self.cv2.compareHist(self.hist, h, self.cv2.HISTCMP_CORREL))

    def search(self, frame):
        """在整個畫面找最像的位置 → (框, 外觀分數, 顏色分數)。"""
        cv2 = self.cv2
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        best = (None, -1.0, -1.0)
        for s in (0.85, 1.0, 1.18):
            tw, th = int(self.tpl.shape[1] * s), int(self.tpl.shape[0] * s)
            if tw < 8 or th < 8 or tw >= gray.shape[1] or th >= gray.shape[0]:
                continue
            tpl = cv2.resize(self.tpl, (tw, th))
            res = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED)
            _, score, _, loc = cv2.minMaxLoc(res)
            if score > best[1]:
                box = (loc[0], loc[1], tw, th)
                best = (box, float(score), self.similar(frame, box))
        return best


def track(video: Path, info: dict, box_n, at: float, progress=None) -> list:
    """回傳 [(時間, 中心x, 中心y, 有沒有找到, 相似度)]，座標是 0～1 的比例。"""
    cv2 = cv()
    aw = min(ANALYSIS_W, info["w"]) // 2 * 2
    ah = int(round(info["h"] * aw / info["w"] / 2)) * 2
    bx = (int(box_n[0] * aw), int(box_n[1] * ah), max(8, int(box_n[2] * aw)), max(8, int(box_n[3] * ah)))
    first = frames(video, at, 1.0 / SAMPLE_FPS * 1.5, aw, ah)
    if not first:
        die(f"讀不到 {at:.1f} 秒的畫面")
    finder = Finder(cv2, first[0][1], bx)
    total = max(info["duration"], 1.0)
    done = [0.0]
    samples = {}

    def run(chunks):
        tr, cur, lost = None, bx, False

        def init(frame, b):
            t = cv2.TrackerCSRT_create()
            t.init(frame, tuple(int(v) for v in b))
            return t

        for start, dur, reverse in chunks:
            fs = frames(video, start, dur, aw, ah)
            if reverse:
                fs.reverse()
            for t, f in fs:
                if tr is None:
                    tr = init(f, cur)
                    ok, b = True, cur
                elif not lost:
                    ok, b = tr.update(f)
                else:
                    ok, b = False, cur
                sim = finder.similar(f, b) if ok else -1.0
                if ok and sim >= HIST_MIN:
                    cur, lost = tuple(b), False
                else:
                    lost = True
                    cand, tm, hs = finder.search(f)
                    if cand and tm >= REFIND_TM and hs >= REFIND_HIST:
                        cur, lost, sim = cand, False, hs
                        tr = init(f, cand)
                x, y, w, h = cur
                samples[round(t, 3)] = ((x + w / 2) / aw, (y + h / 2) / ah, not lost, round(sim, 3))
            done[0] += dur
            if progress:
                progress(min(done[0] / total, 0.999))

    fwd, s = [], at
    while s < info["duration"] - 0.01:
        d = min(CHUNK_S, info["duration"] - s)
        fwd.append((s, d, False))
        s += d
    back, e = [], at
    while e > 0.01:
        s = max(0.0, e - CHUNK_S)
        back.append((s, e - s, True))
        e = s
    run(fwd)
    run(back)
    return sorted((t, *v) for t, v in samples.items())


def camera_path(samples: list, info: dict, box_n) -> dict:
    """鏡頭路徑（原始解析度的像素）：講者在中間範圍內不動，走出去才平滑跟上；跟丟時停住。"""
    W, H = info["w"], info["h"]
    cw = max(16, int(box_n[2] * W) // 2 * 2)
    ch = max(16, int(box_n[3] * H) // 2 * 2)
    cw, ch = min(cw, W // 2 * 2), min(ch, H // 2 * 2)
    found = [(t, cx * W, cy * H) for t, cx, cy, ok, _ in samples if ok]
    if not found:
        found = [(0.0, (box_n[0] + box_n[2] / 2) * W, (box_n[1] + box_n[3] / 2) * H)]
    camx, camy = found[0][1], found[0][2]
    last_t, target = None, (camx, camy)
    pts = []
    for t, cx, cy, ok, _ in samples:
        if ok:
            target = (cx * W, cy * H)
        dt = 0.0 if last_t is None else t - last_t
        last_t = t
        k = min(1.0, dt / FOLLOW_TAU) if dt else 1.0

        def follow(cam, tg, half):
            err = tg - cam
            dz = DEAD_ZONE * half * 2
            if abs(err) <= dz:
                return cam
            return cam + (abs(err) - dz) * (1 if err > 0 else -1) * k

        camx, camy = follow(camx, target[0], cw / 2), follow(camy, target[1], ch / 2)
        pts.append((t, camx, camy))

    def clamp(cx, cy):
        return (int(min(max(cx - cw / 2, 0), W - cw)) // 2 * 2, int(min(max(cy - ch / 2, 0), H - ch)) // 2 * 2)

    path, last = [], None
    if pts:
        t, i = 0.0, 0
        end = info["duration"]
        while t <= end + 1e-6:
            while i + 1 < len(pts) and pts[i + 1][0] <= t:
                i += 1
            a = pts[i]
            b = pts[i + 1] if i + 1 < len(pts) else a
            f = 0.0 if b[0] == a[0] or t <= a[0] else min(1.0, (t - a[0]) / (b[0] - a[0]))
            xy = clamp(a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f)
            if xy != last:
                path.append([round(t, 2), *xy])
                last = xy
            t += 1.0 / PATH_FPS
    return {"w": cw, "h": ch, "path": path or [[0.0, *clamp(camx, camy)]]}


def lost_segments(samples: list) -> list:
    segs, a = [], None
    for t, _, _, ok, _ in samples:
        if not ok and a is None:
            a = t
        elif ok and a is not None:
            if t - a >= LOST_MIN_S:
                segs.append([round(a, 2), round(t, 2)])
            a = None
    if a is not None and samples and samples[-1][0] + 1 / SAMPLE_FPS - a >= LOST_MIN_S:
        segs.append([round(a, 2), round(samples[-1][0] + 1 / SAMPLE_FPS, 2)])
    return segs


def parse_box(s: str):
    try:
        v = [float(x) for x in s.split(",")]
    except ValueError:
        v = []
    if len(v) != 4 or not (0 <= v[0] < 1 and 0 <= v[1] < 1 and 0.02 <= v[2] <= 1 and 0.02 <= v[3] <= 1
                           and v[0] + v[2] <= 1.001 and v[1] + v[3] <= 1.001):
        die("--box 要是 4 個 0～1 的比例：x,y,寬,高（框不能超出畫面，寬高至少 0.02）")
    return v


def main() -> int:
    ap = argparse.ArgumentParser(description="講者追蹤（子母畫面裁切用）",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("video", type=Path)
    ap.add_argument("--box", required=True, help="x,y,寬,高（0～1 的比例）")
    ap.add_argument("--at", type=float, default=0.0, help="框選時的影片時間（秒）")
    ap.add_argument("-o", "--output", type=Path, help="輸出 JSON（預設 output/<檔名>_speaker-track.json）")
    args = ap.parse_args()
    if not args.video.exists():
        die(f"找不到影片：{args.video}")
    box = parse_box(args.box)
    info = probe(args.video)
    if not 0 <= args.at < info["duration"]:
        die(f"--at 要在 0～{info['duration']:.1f} 秒之間")
    out = args.output or Path("output") / f"{args.video.stem}_speaker-track.json"
    t0, last = time.time(), [-1]

    def progress(f):
        p = int(f * 100)
        if p != last[0]:
            last[0] = p
            print(f"追蹤講者 {p}%", file=sys.stderr, flush=True)

    samples = track(args.video, info, box, args.at, progress)
    cam = camera_path(samples, info, box)
    lost = lost_segments(samples)
    ratio = sum(1 for s in samples if s[3]) / max(1, len(samples))
    data = {"version": 1, "video": info, "box": box, "at": args.at, "crop": {"w": cam["w"], "h": cam["h"]},
            "found_ratio": round(ratio, 4), "lost": lost, "elapsed": round(time.time() - t0, 1),
            "samples": [[round(t, 2), round(x, 4), round(y, 4), int(ok)] for t, x, y, ok, _ in samples],
            "path": cam["path"]}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"追蹤完成：{ratio:.0%} 的時間找到講者，跟丟 {len(lost)} 段（超過 {LOST_MIN_S:g} 秒），"
          f"花了 {data['elapsed']:.0f} 秒", file=sys.stderr)
    for a, b in lost[:20]:
        print(f"  跟丟：{int(a // 60)}:{a % 60:04.1f} – {int(b // 60)}:{b % 60:04.1f}（鏡頭停在最後看到的位置）", file=sys.stderr)
    print(f"已輸出：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
