#!/usr/bin/env python3
"""產生測試用的「說話」聲音：隨機長短的音節（帶噪音的嗡嗡聲）與停頓，模擬講者的節奏。

用法：python3 tests/make_speech.py 影片聲音.wav 錄音.wav [--delay 秒] [--len 秒] [--rate 倍數]
  影片聲音：攝影機收到的（小聲、悶）；錄音：同一段話從 --delay 秒開始錄（大聲、亮、雜音不同），
  錄音長度比影片多 5 秒；--rate 模擬錄音機的時鐘快一點（例如 1.0005）。
"""
import argparse
import wave

import numpy as np

SR = 16000


def speech(total, seed=7):
    rng = np.random.default_rng(seed)
    env = np.zeros(int(total * SR))
    t = 0.3
    while t < total:
        syl = rng.uniform(0.12, 0.35)
        a, b = int(t * SR), int(min(total, t + syl) * SR)
        env[a:b] = rng.uniform(0.4, 1.0) * np.hanning(b - a)
        t += syl + (rng.uniform(0.4, 1.2) if rng.random() < 0.2 else rng.uniform(0.03, 0.12))
    carrier = np.sin(2 * np.pi * 180 * np.arange(len(env)) / SR) + 0.5 * rng.standard_normal(len(env))
    return env * carrier


def save(path, x):
    x = np.clip(x, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("video_wav"); p.add_argument("rec_wav")
    p.add_argument("--delay", type=float, default=7.3)
    p.add_argument("--len", type=float, default=60)
    p.add_argument("--rate", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=7, help="換一個數字＝另一段不同的「說話」")
    a = p.parse_args()
    rng = np.random.default_rng(1)
    s = speech(a.len + 10, a.seed)
    cam = 0.15 * s[: int(a.len * SR)] + 0.01 * rng.standard_normal(int(a.len * SR))
    # 錄音：從 delay 秒開始；時鐘快 rate 倍＝錄音的 1 秒對到影片的 1/rate 秒
    n = int((a.len - a.delay + 5) * SR)
    src_t = a.delay + np.arange(n) / SR / a.rate
    rec = 0.6 * np.interp(src_t, np.arange(len(s)) / SR, s) + 0.03 * rng.standard_normal(n)
    save(a.video_wav, cam)
    save(a.rec_wav, rec)


if __name__ == "__main__":
    main()
