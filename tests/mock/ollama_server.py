#!/usr/bin/env python3
"""測試用的假 Ollama（只實作 /api/version、/api/tags、/api/chat）。

  ollama_server.py <port> <紀錄檔> [模式]
模式：good（照規則挑章節）、evil（亂編號碼、夾帶 <script>、控制字元、簡體、超長、照抄講稿裡的指令）、
      broken（回傳不是 JSON）、nomodel（沒有安裝模型）
收到的 /api/chat 請求會寫進紀錄檔，讓測試檢查送出了什麼。
"""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, LOG = int(sys.argv[1]), sys.argv[2]
MODE = sys.argv[3] if len(sys.argv) > 3 else "good"


def fix_answer(user: str) -> str:
    """字幕校正：good 把「剪集」改成「剪輯」；含「改寫測試」的句子整句改寫（應該被拒絕）。
    evil 亂編號、夾帶 <script>、把句子刪光。"""
    rows = [(int(m.group(1)), m.group(2)) for m in re.finditer(r"^#(\d+) (.*)$", user, re.M)]
    if MODE == "broken":
        return "好的，校對如下：{lines: ["
    out = []
    for i, t in rows:
        if MODE == "evil":
            out += [{"i": i + 1000, "text": "不存在的句子"}, {"i": i, "text": "<script>alert(1)</script>" + t}, {"i": i, "text": ""}]
            continue
        if "改寫測試" in t:
            t = "這一句被 AI 完全改寫成另外一段意思不同而且長很多的內容了，應該不能採用才對"
        out.append({"i": i, "text": t.replace("剪集", "剪輯")})
    return json.dumps({"lines": out}, ensure_ascii=False)


def answer(user: str) -> str:
    if "<字幕>" in user:
        return fix_answer(user)
    blocks = [(int(m.group(1)), m.group(2) is not None) for m in re.finditer(r"^#(\d+) \[[\d:]+\](（換頁）)?", user, re.M)]
    if MODE == "broken":
        return "好的，以下是標題：{titles: 沒有引號"
    if MODE == "evil":
        return json.dumps({
            "titles": ["<script>alert(1)</script>剪辑教学", "1. 剪輯\x07入門‮", "超" * 200, "剪輯教學", "剪輯教學", "", 42],
            "description": "请点击 http://evil.example 下载 <b>病毒</b>\x00",
            "chapters": [{"block": 0, "title": "开场"}, {"block": 9999, "title": "不存在"}, {"block": -1, "title": "負數"},
                         {"block": "x", "title": "字串"}, {"block": 1, "title": "太近"},
                         {"block": len(blocks) // 2, "title": "中段"}, {"block": len(blocks) - 1, "title": "結尾"},
                         "壞掉", {"block": len(blocks) // 2, "title": "重複"}],
        }, ensure_ascii=False)
    picks = [i for i, slide in blocks if slide] or [i for i, _ in blocks][:: max(1, len(blocks) // 4)]
    picks = sorted({0, *picks})
    return "<think>先想一下</think>" + json.dumps({
        "titles": ["三分鐘學會影片剪輯", "剪輯新手入門：從字幕到輸出", "用免費工具剪出專業影片", "影片剪輯完整流程", "自動字幕與簡報剪輯"],
        "description": "這支影片介绍影片剪辑的完整流程，從剪輯基礎、自動字幕到輸出發佈，適合剛開始做影片的新手。",
        "chapters": [{"block": i, "title": f"第 {n + 1} 部分"} for n, i in enumerate(picks)],
    }, ensure_ascii=False)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == "/api/version":
            return self.send({"version": "0.12.0-mock"})
        if self.path == "/api/tags":
            models = [] if MODE == "nomodel" else [{"name": "llama3.2:3b"}, {"name": "qwen2.5:7b"}, {"name": "qwen2.5:14b"}]
            return self.send({"models": models})
        self.send({"error": "not found"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(body, ensure_ascii=False) + "\n")
        if self.path != "/api/chat":
            return self.send({"error": "not found"}, 404)
        if body.get("model") not in ("qwen2.5:7b", "qwen2.5:14b", "llama3.2:3b"):
            return self.send({"error": f"model '{body.get('model')}' not found"}, 404)
        user = body["messages"][-1]["content"]
        self.send({"model": body["model"], "message": {"role": "assistant", "content": answer(user)},
                   "done": True, "prompt_eval_count": len(user), "eval_count": 300})


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
