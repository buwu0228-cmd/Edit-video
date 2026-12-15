#!/usr/bin/env python3
"""沿用已經存好的剪輯時間軸（Auto-Editor 的 cut.json），把另一支「同長度」的影片剪成一模一樣。

用法：python3 scripts/apply_cut.py 影片 cut.json -o 輸出.mp4 [--audio-from 剪好的舊版.mp4]

用在：剪好之後才發現簡報換頁、講者框選等「畫面」要修改。重做原始長度的畫面後用這支套用同一份
cut.json，剪輯點完全相同（逐格），字幕時間、章節都不用重新校對。
  --audio-from  聲音直接拿舊的剪好版本（不重新處理聲音，最保險）；不給就照 cut.json 剪這支影片的聲音
cut.json 只用到 speed 1 的片段（被剪掉的段落 speed 是 99999）；有加速片段的時間軸不支援。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from fractions import Fraction


def keep_ranges(cut):
    j = json.load(open(cut, encoding="utf-8"))
    if j.get("version") != "1" or "chunks" not in j:
        sys.exit(f"錯誤：{cut} 不是 Auto-Editor v1 時間軸（--export v1）")
    fps = Fraction(j.get("timebase", "30/1"))
    keep = []
    for a, b, s in j["chunks"]:
        if b <= a:
            continue
        if s == 1:
            keep.append((a, b - 1))
        elif s < 99999:
            sys.exit("錯誤：時間軸有加速片段（--when-silent speed），這支工具只支援剪掉的片段")
    # 合併相鄰片段
    merged = []
    for a, b in keep:
        if merged and a == merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return fps, merged


def filter_file_opt(stream: str) -> str:
    """從檔案讀濾鏡的選項：ffmpeg 7.1 起是 -/filter:v（舊的 -filter_script 已停用），
    6.x～7.0 只有 -filter_script:v（例如 Ubuntu 24.04 內建的 6.1）。"""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-version"], capture_output=True, text=True).stdout
    m = re.search(r"ffmpeg version n?(\d+)\.(\d+)", out)
    new = (int(m.group(1)), int(m.group(2))) >= (7, 1) if m else True   # 開發版（N-xxxxx）當成新版
    return f"-/filter:{stream}" if new else f"-filter_script:{stream}"


def tree(seg, var, scale=None):
    """二分樹的 between() 運算式；一長串 + 會超過 ffmpeg 運算式的深度限制。"""
    def v(x):
        return f"{x}" if scale is None else f"{x * scale:.6f}"
    if len(seg) == 1:
        a, b = seg[0]
        hi = b if scale is None else b + 1   # 聲音用時間：這一格結束的時間
        return f"between({var}\\,{v(a)}\\,{v(hi) if scale else v(b)})"
    mid = len(seg) // 2
    return f"if(lt({var}\\,{v(seg[mid][0])})\\,{tree(seg[:mid], var, scale)}\\,{tree(seg[mid:], var, scale)})"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("video")
    p.add_argument("cut")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--audio-from", help="聲音直接用這個已經剪好的檔案")
    a = p.parse_args()

    fps, keep = keep_ranges(a.cut)
    frames = sum(b - a_ + 1 for a_, b in keep)
    print(f"保留 {len(keep)} 段、{frames} 格（{float(frames / fps):.1f} 秒）", file=sys.stderr)
    crf, preset = os.environ.get("ENC_CRF", "18"), os.environ.get("ENC_PRESET", "veryfast")
    with tempfile.TemporaryDirectory() as td:
        vf = os.path.join(td, "v.txt")
        with open(vf, "w") as f:
            f.write(f"fps={fps},select={tree(keep, 'n')},setpts=N/({fps})/TB")
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y", "-i", a.video]
        if a.audio_from:
            cmd += ["-i", a.audio_from, filter_file_opt("v"), vf, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "copy"]
        else:
            af = os.path.join(td, "a.txt")
            with open(af, "w") as f:
                f.write(f"aselect={tree(keep, 't', float(1 / fps))},asetpts=N/SR/TB")
            cmd += [filter_file_opt("v"), vf, filter_file_opt("a"), af, "-map", "0:v:0", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]
        # 舊版剪好的聲音（AAC）常比畫面短幾十毫秒，用 -shortest 會少掉最後幾格：改用格數決定長度
        cmd += ["-frames:v", str(frames)] if a.audio_from else ["-shortest"]
        cmd += ["-r", str(fps), "-c:v", "libx264", "-crf", crf, "-preset", preset, "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", a.output]
        if subprocess.run(cmd).returncode != 0:
            sys.exit("錯誤：ffmpeg 剪輯失敗")
    got = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                          "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", a.output],
                         capture_output=True, text=True).stdout.strip()
    if got.isdigit() and abs(int(got) - frames) > 2:
        sys.exit(f"錯誤：輸出 {got} 格，預期 {frames} 格（輸入影片跟時間軸的長度或影格率不一致？）")
    print(f"已輸出：{a.output}（{got} 格）", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
