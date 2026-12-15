"""測試用的假 faster_whisper：不下載模型，回傳固定的聽寫結果。

tests/run.sh 會把 tests/mock 加到 PYTHONPATH，讓 scripts/transcribe.py 匯入這個模組。
設定環境變數 FAKE_WHISPER_SEGMENTS 為 JSON 檔（[[開始秒, 結束秒, "文字"], …]）可以改用指定內容；
否則回傳一段預設的簡體中文。
設定 FAKE_WHISPER_KWARGS 為檔案路徑時，會把載入模型與聽寫的參數寫成 JSON（測試檢查提示詞、beam 等設定）。
"""
import json
import os
from types import SimpleNamespace as _N

_DEFAULT = [
    (0.5, 2.5, "大家好，欢迎收看今天的节目"),
    (3.0, 5.5, "我们要介绍如何用软件自动产生字幕，这句话比较长需要换行"),
    (5.6, 5.8, "  "),  # 空白段落應被略過
]


def _record(key, args, kwargs):
    path = os.environ.get("FAKE_WHISPER_KWARGS")
    if not path:
        return
    try:
        data = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[key] = {"args": [str(a) for a in args], **{k: v for k, v in kwargs.items()}}
    json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)


class WhisperModel:
    def __init__(self, *args, **kwargs):
        _record("model", args, kwargs)

    def transcribe(self, *args, **kwargs):
        _record("transcribe", args, kwargs)
        path = os.environ.get("FAKE_WHISPER_SEGMENTS")
        rows = json.load(open(path, encoding="utf-8")) if path else _DEFAULT
        segments = [_N(start=float(a), end=float(b), text=t) for a, b, t in rows]
        return iter(segments), _N(language="zh", language_probability=0.99)
