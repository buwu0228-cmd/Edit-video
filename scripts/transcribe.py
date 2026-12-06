#!/usr/bin/env python3
"""用 Whisper（faster-whisper）把影片或音訊聽寫成 SRT 字幕。

例：
    python3 scripts/transcribe.py input/a.mp4
    python3 scripts/transcribe.py input/a.mp4 --model medium --out subtitles/a.srt
    python3 scripts/transcribe.py input/a.mp4 --language en --no-traditional
"""
import argparse
import sys
from pathlib import Path


def fmt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_text(text: str, max_chars: int) -> list[str]:
    """把過長的字幕切成多行，每行最多 max_chars 字。"""
    if max_chars <= 0 or len(text) <= max_chars:
        return [text]
    return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]


def main() -> int:
    p = argparse.ArgumentParser(description="Whisper 自動產生 SRT 字幕")
    p.add_argument("input", help="影片或音訊檔")
    p.add_argument("--out", help="輸出 SRT 路徑（預設 subtitles/<檔名>.srt）")
    p.add_argument("--model", default="small",
                   help="模型：tiny / base / small / medium / large-v3（預設 small）")
    p.add_argument("--language", default="zh", help="語言代碼，預設 zh；auto 為自動偵測")
    p.add_argument("--device", default="auto", help="cpu / cuda / auto")
    p.add_argument("--max-chars", type=int, default=18, help="每行最多字數，0 為不換行（預設 18）")
    p.add_argument("--no-traditional", action="store_true", help="不要轉成繁體中文")
    p.add_argument("--no-vad", action="store_true", help="關閉靜音偵測（VAD）")
    args = p.parse_args()

    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("缺少 faster-whisper，請先執行：scripts/setup.sh（或 pip install -r requirements.txt）", file=sys.stderr)
        return 1

    src = Path(args.input)
    if not src.exists():
        print(f"找不到檔案：{src}", file=sys.stderr)
        return 1
    out = Path(args.out) if args.out else Path("subtitles") / f"{src.stem}.srt"
    out.parent.mkdir(parents=True, exist_ok=True)

    lang = None if args.language == "auto" else args.language
    is_zh = lang in (None, "zh")

    converter = None
    if is_zh and not args.no_traditional:
        try:
            from opencc import OpenCC
            converter = OpenCC("s2twp")  # 簡體 → 台灣繁體（含常用詞彙）
        except ImportError:
            print("提示：未安裝 opencc，字幕可能是簡體中文。", file=sys.stderr)

    compute_type = "int8" if args.device in ("cpu", "auto") else "float16"
    print(f"載入模型 {args.model}（第一次會自動下載）…", file=sys.stderr)
    model = WhisperModel(args.model, device=args.device, compute_type=compute_type)

    segments, info = model.transcribe(
        str(src),
        language=lang,
        vad_filter=not args.no_vad,
        initial_prompt="以下是繁體中文的句子。" if is_zh and not args.no_traditional else None,
    )
    if lang is None:
        print(f"偵測語言：{info.language}（{info.language_probability:.0%}）", file=sys.stderr)
        if info.language != "zh":
            converter = None

    count = 0
    with out.open("w", encoding="utf-8") as f:
        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue
            if converter:
                text = converter.convert(text)
            count += 1
            lines = "\n".join(split_text(text, args.max_chars))
            f.write(f"{count}\n{fmt_time(seg.start)} --> {fmt_time(seg.end)}\n{lines}\n\n")
            print(f"[{fmt_time(seg.start)}] {text}", file=sys.stderr)

    print(f"已輸出：{out}（共 {count} 段）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
