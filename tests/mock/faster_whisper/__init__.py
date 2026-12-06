"""測試用的假 faster_whisper：不下載模型，回傳固定的簡體中文聽寫結果。

tests/run.sh 會把 tests/mock 加到 PYTHONPATH，讓 scripts/transcribe.py 匯入這個模組。
"""
from types import SimpleNamespace as _N


class WhisperModel:
    def __init__(self, *args, **kwargs):
        pass

    def transcribe(self, *args, **kwargs):
        segments = [
            _N(start=0.5, end=2.5, text="大家好，欢迎收看今天的节目"),
            _N(start=3.0, end=5.5, text="我们要介绍如何用软件自动产生字幕，这句话比较长需要换行"),
            _N(start=5.6, end=5.8, text="  "),  # 空白段落應被略過
        ]
        return iter(segments), _N(language="zh", language_probability=0.99)
