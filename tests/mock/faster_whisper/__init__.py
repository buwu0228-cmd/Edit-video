"""測試用的假 faster_whisper：不下載模型，回傳固定的聽寫結果。

tests/run.sh 會把 tests/mock 加到 PYTHONPATH，讓 scripts/transcribe.py 匯入這個模組。
設定環境變數 FAKE_WHISPER_SEGMENTS 為 JSON 檔（[[開始秒, 結束秒, "文字"], …]）可以改用指定內容；
否則回傳一段預設的簡體中文。
"""
import json
import os
from types import SimpleNamespace as _N

_DEFAULT = [
    (0.5, 2.5, "大家好，欢迎收看今天的节目"),
    (3.0, 5.5, "我们要介绍如何用软件自动产生字幕，这句话比较长需要换行"),
    (5.6, 5.8, "  "),  # 空白段落應被略過
]


class WhisperModel:
    def __init__(self, *args, **kwargs):
        pass

    def transcribe(self, *args, **kwargs):
        path = os.environ.get("FAKE_WHISPER_SEGMENTS")
        rows = json.load(open(path, encoding="utf-8")) if path else _DEFAULT
        segments = [_N(start=float(a), end=float(b), text=t) for a, b, t in rows]
        return iter(segments), _N(language="zh", language_probability=0.99)
