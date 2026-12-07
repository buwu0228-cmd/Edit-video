#!/usr/bin/env python3
"""把 PDF 簡報和講者影片合成子母畫面：投影片佔滿畫面，講者縮小放在角落。

用法：
    python3 scripts/slides.py <影片> <簡報.pdf> <時間表.txt> [選項]

時間表（每行一個切換點，# 之後是註解）：
    0:00    -       # 「-」＝講者全螢幕（例如開場）
    0:15    1       # 0:15 起顯示第 1 頁
    1:23            # 沒寫頁碼＝下一頁（第 2 頁）
    2:40    5       # 可以跳頁
    5:10    -       # 回到講者全螢幕
時間可寫 秒、分:秒、時:分:秒，也可以有小數（例如 83.5、1:23.5）。
第一個切換點之前、以及寫「-」的時段，講者會全螢幕。

例：
    python3 scripts/slides.py input/talk.mp4 slides.pdf times.txt
    python3 scripts/slides.py input/talk.mp4 slides.pdf times.txt --pip-pos br --pip-size 0.25
    python3 scripts/slides.py input/talk.mp4 slides.pdf times.txt --speaker-track speaker-track.json
      （子母畫面只顯示追蹤到的講者，見 scripts/speaker_track.py；講者全螢幕的時段不裁切）

需要 poppler（pdftoppm、pdfinfo）：scripts/setup.sh 會安裝。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def die(msg: str) -> None:
    print(f"錯誤：{msg}", file=sys.stderr)
    sys.exit(1)


def parse_time(s: str) -> float:
    parts = s.split(":")
    if not 1 <= len(parts) <= 3 or not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in parts):
        raise ValueError(s)
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


def fmt_time(t: float) -> str:
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:05.2f}"


def parse_times(path: Path, pages: int, duration: float):
    """回傳 [(開始, 結束, 頁碼或 None)]，涵蓋 0～duration。"""
    cues = []
    last_page = 0
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        if len(fields) > 2:
            die(f"{path}:{n}：格式應為「時間 頁碼」：{raw.strip()}")
        try:
            t = parse_time(fields[0])
        except ValueError:
            die(f"{path}:{n}：看不懂的時間「{fields[0]}」")
        if len(fields) == 1:
            page = last_page + 1
        elif fields[1] == "-":
            page = None
        elif fields[1].isdigit():
            page = int(fields[1])
        else:
            die(f"{path}:{n}：頁碼應為數字或「-」：{fields[1]}")
        if page is not None:
            if not 1 <= page <= pages:
                die(f"{path}:{n}：第 {page} 頁不存在（簡報共 {pages} 頁）")
            last_page = page
        if cues and t <= cues[-1][0]:
            die(f"{path}:{n}：時間 {fields[0]} 必須比上一行晚")
        if t >= duration:
            die(f"{path}:{n}：時間 {fields[0]} 超過影片長度 {fmt_time(duration)}")
        cues.append((t, page))
    if not cues:
        die(f"{path} 裡沒有任何時間")
    if cues[0][0] > 0:
        cues.insert(0, (0.0, None))
    segs = []
    for i, (t, page) in enumerate(cues):
        end = cues[i + 1][0] if i + 1 < len(cues) else duration
        if segs and segs[-1][2] == page:  # 合併相同內容的連續時段
            segs[-1] = (segs[-1][0], end, page)
        else:
            segs.append((t, end, page))
    return segs


def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height,r_frame_rate:stream_side_data=rotation", "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    info = json.loads(out)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        die(f"{path} 沒有影像")
    num, den = (int(x) for x in v["r_frame_rate"].split("/"))
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    if any(abs(int(x.get("rotation", 0))) in (90, 270) for x in v.get("side_data_list", [])):
        w, h = h, w
    return {
        "w": w, "h": h,
        "duration": float(info["format"]["duration"]),
        "fps": v["r_frame_rate"] if den else "30",
        "fps_float": num / den if den else 30.0,
        "audio": any(s["codec_type"] == "audio" for s in info["streams"]),
    }


def pdf_pages(pdf: Path) -> int:
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True)
    if out.returncode != 0:
        die(f"無法讀取 PDF：{pdf}\n{out.stderr.strip()}")
    m = re.search(r"^Pages:\s+(\d+)", out.stdout, re.M)
    if not m:
        die(f"讀不到 PDF 頁數：{pdf}")
    return int(m.group(1))


def render_pages(pdf: Path, pages: set, size: int, tmp: Path) -> dict:
    files = {}
    for p in sorted(pages):
        prefix = tmp / f"page{p}"
        subprocess.run(["pdftoppm", "-png", "-singlefile", "-f", str(p), "-l", str(p),
                        "-scale-to", str(size), str(pdf), str(prefix)], check=True)
        files[p] = prefix.with_suffix(".png")
    return files


def enable_expr(segs, want) -> str:
    parts = [f"between(t,{a:.3f},{b - 0.0005:.4f})" for a, b, p in segs if want(p)]
    return "+".join(parts) if parts else "0"


def speaker_crop(track: Path, info: dict, tmp: Path) -> str:
    """追蹤結果 → 會跟著講者移動的裁切濾鏡（sendcmd 依時間改 crop 的位置）。"""
    if not track.exists():
        die(f"找不到講者追蹤結果：{track}")
    try:
        d = json.loads(track.read_text(encoding="utf-8"))
        tw, th = d["video"]["w"], d["video"]["h"]
        cw, ch, path = d["crop"]["w"], d["crop"]["h"], d["path"]
    except (ValueError, KeyError, TypeError):
        die(f"講者追蹤結果格式不對：{track}")
    if abs(d["video"].get("duration", 0) - info["duration"]) > 2.0:
        die("講者追蹤結果和這支影片長度不同（可能是別支影片的），請重新框選講者")
    sx, sy = info["w"] / tw, info["h"] / th   # 降噪、對齊後解析度相同；不同時按比例換算
    cw2, ch2 = int(cw * sx) // 2 * 2, int(ch * sy) // 2 * 2
    pts = [(t, min(int(x * sx) // 2 * 2, info["w"] - cw2), min(int(y * sy) // 2 * 2, info["h"] - ch2)) for t, x, y in path]
    cmds = tmp / "speaker.cmd"
    cmds.write_text("".join(f"{t:.2f} crop@spk x {x}, crop@spk y {y};\n" for t, x, y in pts[1:]), encoding="utf-8")
    found = d.get("found_ratio")
    print(f"子母畫面只顯示講者（裁切 {cw2}x{ch2}，追蹤到 {found:.0%} 的時間）", file=sys.stderr)
    first = f"sendcmd=f='{cmds}'," if len(pts) > 1 else ""
    return f"{first}crop@spk=w={cw2}:h={ch2}:x={pts[0][1]}:y={pts[0][2]},"


def main() -> int:
    ap = argparse.ArgumentParser(
        description="PDF 簡報＋講者影片 → 子母畫面",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("例：")[0].split("用法：")[1])
    ap.add_argument("video", type=Path, help="講者影片")
    ap.add_argument("pdf", type=Path, help="PDF 簡報")
    ap.add_argument("times", type=Path, help="換頁時間表")
    ap.add_argument("-o", "--output", type=Path, help="輸出（預設 output/<檔名>_slides.mp4）")
    ap.add_argument("--size", default="1920x1080", help="輸出解析度（預設 1920x1080）")
    ap.add_argument("--pip-pos", choices=["tr", "tl", "br", "bl"], default="tr",
                    help="講者位置：tr 右上（預設，不擋到字幕）、tl 左上、br 右下、bl 左下")
    ap.add_argument("--pip-size", type=float, default=0.28, help="講者畫面寬度佔畫面寬度的比例（預設 0.28）")
    ap.add_argument("--margin", type=int, default=32, help="講者畫面離邊緣的距離，像素（預設 32）")
    ap.add_argument("--border", type=int, default=4, help="講者畫面的白框粗細，0 為不加框（預設 4）")
    ap.add_argument("--bg", default="black", help="投影片比例不同時的底色（預設 black）")
    ap.add_argument("--speaker-track", type=Path, help="講者追蹤結果（speaker_track.py），子母畫面只顯示講者")
    args = ap.parse_args()

    for tool in ("ffmpeg", "ffprobe", "pdftoppm", "pdfinfo"):
        if not shutil.which(tool):
            die(f"找不到 {tool}，請先執行 scripts/setup.sh" + ("（會安裝 poppler）" if tool.startswith("pdf") else ""))
    for f in (args.video, args.pdf, args.times):
        if not f.exists():
            die(f"找不到檔案：{f}")
    m = re.fullmatch(r"(\d+)x(\d+)", args.size)
    if not m:
        die("--size 格式應為 寬x高，例如 1920x1080")
    W, H = (int(x) // 2 * 2 for x in m.groups())
    if not 0.05 <= args.pip_size <= 0.6:
        die("--pip-size 應介於 0.05 與 0.6")

    info = probe(args.video)
    pages = pdf_pages(args.pdf)
    segs = parse_times(args.times, pages, info["duration"])
    out = args.output or Path("output") / f"{args.video.stem}_slides.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)

    print(f"簡報 {pages} 頁，影片 {fmt_time(info['duration'])}，共 {len(segs)} 個時段：", file=sys.stderr)
    for a, b, p in segs:
        print(f"  {fmt_time(a)} – {fmt_time(b)}  {'講者全螢幕' if p is None else f'第 {p} 頁'}", file=sys.stderr)

    fps = info["fps"]
    pw = int(W * args.pip_size) // 2 * 2
    b = max(args.border, 0)
    mg = args.margin
    x = {"tr": f"W-w-{mg}", "br": f"W-w-{mg}", "tl": str(mg), "bl": str(mg)}[args.pip_pos]
    y = {"tr": str(mg), "tl": str(mg), "br": f"H-h-{mg}", "bl": f"H-h-{mg}"}[args.pip_pos]

    with tempfile.TemporaryDirectory() as td:
        imgs = render_pages(args.pdf, {p for _, _, p in segs if p is not None}, max(W, H), Path(td))
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", str(args.video)]
        chains, labels, n = [], [], 1
        for i, (a, e, p) in enumerate(segs):
            d = e - a
            if p is None:
                chains.append(f"color=c={args.bg}:s={W}x{H}:r={fps}:d={d:.4f},format=yuv420p[s{i}]")
            else:
                cmd += ["-loop", "1", "-framerate", fps, "-t", f"{d:.4f}", "-i", str(imgs[p])]
                chains.append(
                    f"[{n}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                    f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={args.bg},setsar=1,fps={fps},format=yuv420p[s{i}]")
                n += 1
            labels.append(f"[s{i}]")
        full_on = enable_expr(segs, lambda p: p is None)
        pip_on = enable_expr(segs, lambda p: p is not None)
        border = f",pad=iw+{2 * b}:ih+{2 * b}:{b}:{b}:color=white" if b else ""
        spk = speaker_crop(args.speaker_track, info, Path(td)) if args.speaker_track else ""
        chains += [
            f"{''.join(labels)}concat=n={len(segs)}:v=1:a=0,settb=AVTB,setpts=PTS-STARTPTS[slides]",
            f"[0:v]fps={fps},setpts=PTS-STARTPTS,split=2[v1][v2]",
            f"[v1]scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[full]",
            # 框選講者時常是直的：寬度照 --pip-size，但高度最多畫面的 55%，避免超出畫面
            (f"[v2]{spk}scale={pw}:{int(H * 0.55) // 2 * 2}:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1{border}[pip]"
             if spk else f"[v2]scale={pw}:-2,setsar=1{border}[pip]"),
            f"[slides][full]overlay=0:0:enable='{full_on}'[base]",
            f"[base][pip]overlay=x={x}:y={y}:enable='{pip_on}',format=yuv420p[out]",
        ]
        cmd += ["-filter_complex", ";".join(chains), "-map", "[out]"]
        if info["audio"]:
            cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "192k"]
        crf, preset = os.environ.get("ENC_CRF", "20"), os.environ.get("ENC_PRESET", "medium")
        cmd += ["-c:v", "libx264", "-crf", crf, "-preset", preset, "-movflags", "+faststart",
                "-t", f"{info['duration']:.4f}", str(out)]
        print("合成中…", file=sys.stderr)
        if subprocess.run(cmd).returncode != 0:
            die("ffmpeg 合成失敗")
    print(f"已輸出：{out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
