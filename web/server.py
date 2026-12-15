#!/usr/bin/env python3
"""一鍵剪片的網頁介面：在瀏覽器裡上傳影片、勾選要做的事、看處理進度、修改換頁時間與字幕。

用法：
    scripts/web.sh                 # 開啟 http://127.0.0.1:8765
    python3 web/server.py --port 9000 --open

只聽本機（127.0.0.1），檔案存在 input/web/ 與 output/web/<工作>/。
實際處理都交給 scripts/pipeline.sh；修改換頁或字幕後只從受影響的步驟重跑。
"""
import argparse
import json
import mimetypes
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import security  # noqa: E402  （也把 scripts/ 加進 sys.path）
import db  # noqa: E402
import scan  # noqa: E402
import secrets_store  # noqa: E402
import sfx  # noqa: E402
import metadata  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
UPLOADS = ROOT / "input" / "web"
QUARANTINE = ROOT / "input" / ".quarantine"   # 掃毒前的暫存區
MAX_UPLOAD = int(float(os.environ.get("MAX_UPLOAD_GB", "50")) * 1e9)
JOBS_DIR = ROOT / "output" / "web"
VENV_PY = ROOT / ".venv" / "bin" / "python"
PY = str(VENV_PY) if VENV_PY.exists() else sys.executable

STEPS = ["去除雜音", "語音聽寫", "搭配簡報", "剪掉靜音", "字幕", "人名條與音效", "片頭／片尾", "輸出平台"]
LIMITS = {"shorts": 180, "reels": 90, "tiktok": 600, "linkedin": 600, "x": 140, "facebook": 14400, "youtube": 43200}
DEFAULTS = {
    "denoise": "medium",          # None＝不做
    "slides": True,               # 有 PDF 才會做
    "pip_pos": "tr", "pip_size": 0.28,
    "cut": True, "threshold": "4%", "margin": "0.2s",
    "subs": True, "model": "large-v3-turbo", "language": "zh",
    "beam": 5,                    # 辨識精細度：1 快速、5 標準、8 仔細
    "glossary": "",               # 詞彙表：專有名詞與「錯 => 對」規則（格式見 scripts/subtitle_fix.py）
    "ai_fix": True,               # 聽寫完用本機 AI（Ollama）校正錯字；沒有 Ollama 會自動略過
    "name": "", "role": "",
    "sfx_slide": "", "sfx_intro": "", "sfx_vol": 0.5,   # 音效庫的 id
    "title": "", "subtitle": "", "end_card": False, "headline": "", "cta": "",
    "platforms": ["youtube"], "blur": True,
    "ai_meta": True, "ai_model": "",   # 完成後用本機 AI（Ollama）產生標題與章節；模型空白＝自動挑選
}
WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3", "breeze", "breeze-taigi"]
WORK_FILES = {1: "00_denoise.mp4", 3: "00_slides.mp4", 4: "01_cut.mp4"}
SETTINGS = ROOT / "data" / "settings.json"     # 「設定」頁存的預設值（只在本機）


def user_defaults() -> dict:
    d = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        if "beam" not in saved and saved.get("model") == "small":
            saved.pop("model")   # 舊版「設定」存下的 small 是當時的預設值，不是刻意選的：改用新的預設模型
        d.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return d


# ── 小工具 ──
def safe_name(name: str) -> str:
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r"[^\w.\-一-鿿]+", "_", name).strip("._") or "file"
    return name[:120]


def probe_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def pdf_pages(path: Path) -> int:
    r = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True)
    m = re.search(r"^Pages:\s+(\d+)", r.stdout, re.M)
    return int(m.group(1)) if m else 0


def has_video(path: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return "video" in r.stdout


def sec_log(msg: str, kind: str = "info", ip: str = ""):
    """安全紀錄：寫檔（一定有）＋寫進本機資料庫（有設定時）。"""
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    with open(JOBS_DIR / "security.log", "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"[{kind}] " + msg + "\n")
    db.record_event(kind, ip, msg)


def log_tail(n=50) -> list:
    f = JOBS_DIR / "security.log"
    if not f.exists():
        return []
    out = []
    for line in f.read_text(encoding="utf-8").splitlines()[-n:][::-1]:
        m = re.match(r"(\S+ \S+) (?:\[(\w+)\] )?(.*)", line)
        if m:
            t = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
            out.append({"at": t, "kind": m.group(2) or "info", "ip": "", "detail": m.group(3)})
    return out


def parse_time(s: str) -> float:
    sec = 0.0
    for p in s.split(":"):
        sec = sec * 60 + float(p)
    return sec


def fmt_time(t: float) -> str:
    m, s = divmod(max(t, 0.0), 60)
    return f"{int(m)}:{s:04.1f}"


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def read_srt(path: Path) -> list:
    cues = []
    if not path.exists():
        return cues
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig").strip()):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"(\d+:\d+:\d+[,.]\d+)\s*-->\s*(\d+:\d+:\d+[,.]\d+)", line)
            if m:
                cues.append({"start": parse_time(m.group(1).replace(",", ".")),
                             "end": parse_time(m.group(2).replace(",", ".")),
                             "text": "\n".join(lines[i + 1:])})
                break
    return cues


def read_slide_times(path: Path) -> list:
    rows, last = [], 0
    if not path.exists():
        return rows
    for raw in path.read_text(encoding="utf-8").splitlines():
        body, _, note = raw.partition("#")
        f = body.split()
        if not f:
            continue
        try:
            t = parse_time(f[0])
        except ValueError:
            continue
        page = f[1] if len(f) > 1 else str(last + 1)
        if page != "-":
            last = int(page)
        note = note.strip()
        rows.append({"time": t, "page": page, "note": note, "weak": "信心低" in note})
    return rows


# ── 整體進度估計 ──
# 每一步處理 1 秒影片大約要幾秒（以原始影片長度計），沒有紀錄時用這些值；
# 每次處理完都會記下實際花費（job.json 的 timing），之後改用這台電腦的實際速度（取中位數）。
STEP_RATE = {"1": 0.10, "2:tiny": 0.03, "2:base": 0.05, "2:small": 0.08, "2:medium": 0.15, "2:large-v3": 0.25,
             "2:breeze": 0.25, "3": 0.17, "4": 0.20, "5": 0.15, "6": 0.15, "7": 0.30, "8": 0.25}
STEP_FLOOR = {"6": 20, "7": 30}   # 不管影片多短都要的時間（HyperFrames 渲染片頭片尾、人名條）


def step_key(n: int, model: str = "") -> str:
    return f"2:{model}" if n == 2 else str(n)


def learned_rates() -> dict:
    """過去完成的工作：每一步每秒影片實際花幾秒（中位數）。"""
    seen = {}
    for j in list(JOBS.values()):
        dur = j.d.get("duration") or 0
        if dur < 30:
            continue
        for k, secs in (j.d.get("timing") or {}).items():
            seen.setdefault(k, []).append(secs / dur)
    return {k: sorted(v)[len(v) // 2] for k, v in seen.items()}


# ── 工作 ──
class Job:
    lock = threading.Lock()

    def __init__(self, data: dict):
        self.d = data
        self.proc = None
        self.log = []

    @property
    def id(self):
        return self.d["id"]

    @property
    def outdir(self) -> Path:
        return JOBS_DIR / self.id

    def save(self):
        self.outdir.mkdir(parents=True, exist_ok=True)
        (self.outdir / "job.json").write_text(json.dumps(self.d, ensure_ascii=False, indent=2), encoding="utf-8")
        db.record_job(self.d)

    def enabled(self) -> list:
        o, d = self.d["options"], self.d
        slides = bool(o.get("slides") and d.get("pdf"))
        return [bool(o.get("denoise")), bool(o.get("subs") or slides), slides, bool(o.get("cut")),
                bool(o.get("subs")), bool(o.get("name") or (o.get("sfx_slide") and slides)),
                bool(o.get("title") or o.get("end_card")),
                bool(o.get("platforms"))]

    def input_for(self, step: int) -> Path:
        """從第 step 步重跑時的輸入：前面最後一個有執行的步驟的中間檔。"""
        src = ROOT / self.d["video"]
        fixed = self.outdir / "work" / "00_audiofix.mp4"   # 聲音時間軸已對齊的版本（拼接過的影片才有）
        if fixed.exists():
            src = fixed
        en = self.enabled()
        for s in range(step - 1, 0, -1):
            if s in WORK_FILES and en[s - 1]:
                f = self.outdir / "work" / WORK_FILES[s]
                return f if f.exists() else src
        return src

    def resume_step(self, step: int) -> int:
        """實際能從哪一步開始：第 5～7 步沒有中間檔，要從第 5 步重跑；第 8 步用 final.mp4。"""
        if 5 < step <= 7:
            return 5
        if step == 8 and not (self.outdir / "final.mp4").exists():
            return 5
        return step

    def command(self, start: int) -> list:
        o, en, out = self.d["options"], self.enabled(), self.outdir
        if start == 8:  # 只重做平台輸出：直接用成品
            cmd = [str(ROOT / "scripts" / "pipeline.sh"), str(out / "final.mp4"), "-o", str(out), "--no-cut", "--no-subs"]
            if en[7]:
                cmd += ["--platforms", ",".join(o["platforms"])] + (["--blur"] if o.get("blur") else [])
            return cmd
        cmd = [str(ROOT / "scripts" / "pipeline.sh"), str(self.input_for(start)), "-o", str(out)]
        if en[0] and start <= 1:
            cmd += ["--denoise", o["denoise"]]
        if en[1]:
            cmd += ["--model", o["model"], "--beam-size", str(o.get("beam") or 5), "--language", o["language"]]
            gloss = out / "glossary.txt"
            if (o.get("glossary") or "").strip():
                out.mkdir(parents=True, exist_ok=True)
                gloss.write_text(o["glossary"].strip() + "\n", encoding="utf-8")
                cmd += ["--glossary", str(gloss)]
            else:
                gloss.unlink(missing_ok=True)
            if o.get("ai_fix"):
                cmd += ["--ai-fix"] + (["--ai-model", o["ai_model"]] if o.get("ai_model") else [])
            if (out / "transcript.srt").exists() and (start > 2 or self.d.get("transcript_edited")):
                cmd += ["--transcript", str(out / "transcript.srt")]
        if en[2] and start <= 3:
            cmd += ["--slides", str(ROOT / self.d["pdf"]), "--pip-pos", o["pip_pos"], "--pip-size", str(o["pip_size"])]
            if (self.d.get("speaker") or {}).get("status") == "done" and (out / "speaker-track.json").exists():
                cmd += ["--speaker-track", str(out / "speaker-track.json")]
            if self.d.get("slide_times_edited"):
                cmd += ["--slide-times", str(out / "slide-times.txt")]
        if en[3] and start <= 4:
            cmd += ["--threshold", o["threshold"], "--margin", o["margin"]]
        else:
            cmd += ["--no-cut"]
            if en[3] and (out / "work" / "cut.json").exists():
                cmd += ["--cut-map", str(out / "work" / "cut.json")]
        if not en[4]:
            cmd += ["--no-subs"]
        if o.get("name"):
            cmd += ["--name", o["name"], "--role", o.get("role", "")]
        for opt, key in (("--sfx-slide", "sfx_slide"), ("--sfx-intro", "sfx_intro")):
            if o.get(key):
                f = sfx.path_of(o[key])
                if not f:
                    raise ValueError("找不到選擇的音效，可能已從音效庫刪除")
                cmd += [opt, str(f)]
        if o.get("sfx_slide") or o.get("sfx_intro"):
            cmd += ["--sfx-vol", str(float(o.get("sfx_vol") or 0.5))]
        if o.get("title"):
            cmd += ["--title", o["title"], "--subtitle", o.get("subtitle", "")]
        if o.get("end_card"):
            cmd += ["--end-card"]
            if o.get("headline"):
                cmd += ["--headline", o["headline"]]
            if o.get("cta"):
                cmd += ["--cta", o["cta"]]
        if en[7]:
            cmd += ["--platforms", ",".join(o["platforms"])]
            if o.get("blur"):
                cmd += ["--blur"]
        else:
            cmd += ["--no-deliver"]
        return cmd

    def step_duration(self, n: int) -> float:
        """第 n 步處理的影片長度，用來算進度。"""
        if n <= 4:
            return self.d.get("duration") or 0
        if n == 8 and (self.outdir / "final.mp4").exists():
            return probe_duration(self.outdir / "final.mp4")
        f = self.outdir / "work" / "01_cut.mp4"
        return probe_duration(f) if self.enabled()[3] and f.exists() else self.d.get("duration") or 0

    def start(self, step: int = 1):
        with Job.lock:
            if self.d["status"] == "running":
                raise ValueError("這個工作正在處理中")
            busy = [j for j in JOBS.values() if j is not self and j.d.get("status") == "running"]
            if busy:
                raise ValueError(f"「{busy[0].d['name']}」還在處理中，一次只處理一個工作，請等它完成")
            step = self.resume_step(step)
            en = self.enabled()
            prev = self.d.get("steps") or ["todo"] * 8
            steps = []
            for i in range(8):
                if not en[i]:
                    steps.append("off")
                elif i + 1 < step and (prev[i] in ("done", "reused") or step == 8
                                       or (i + 1 in WORK_FILES and (self.outdir / "work" / WORK_FILES[i + 1]).exists())):
                    steps.append("reused")
                else:
                    steps.append("todo")
            self.d.update(status="running", steps=steps, started=time.time(), ended=None, error="", start_step=step,
                          progress=None, warnings=[], current=0)
            self._step_t0 = None
            self.log = []
            self.save()
        threading.Thread(target=self._run, args=(step,), daemon=True).start()
        if not (self.outdir / "work" / "proxy.mp4").exists():
            threading.Thread(target=self.make_proxy, daemon=True).start()

    def make_proxy(self):
        """編輯頁預覽用的小檔（540p、可以快速拖動），長影片、手機 HEVC 影片也能在瀏覽器播放。"""
        work = self.outdir / "work"
        work.mkdir(parents=True, exist_ok=True)
        tmp, out = work / "proxy.part.mp4", work / "proxy.mp4"
        cmd = ["nice", "-n", "10", "ffmpeg", "-v", "error", "-y", "-i", str(ROOT / self.d["video"]),
               "-vf", "scale=-2:'min(540,ih)'", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-g", "60",
               "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp)]
        if not shutil.which("nice"):
            cmd = cmd[3:]
        if subprocess.run(cmd).returncode == 0:
            tmp.rename(out)
        else:
            tmp.unlink(missing_ok=True)

    def _record_step(self):
        """記下剛做完那一步實際花的時間，之後估計預計完成時間用。"""
        n, t0 = self.d.get("current"), getattr(self, "_step_t0", None)
        if n and t0 and (self.d.get("steps") or [""] * 8)[n - 1] == "run":
            self.d.setdefault("timing", {})[step_key(n, self.d["options"].get("model", ""))] = round(time.time() - t0, 1)

    def estimate(self, n: int, rates: dict) -> float:
        """第 n 步預計要幾秒。"""
        k = step_key(n, self.d["options"].get("model", ""))
        rate = rates.get(k) or STEP_RATE.get(k) or 0.15
        return max(rate * (self.d.get("duration") or 0), STEP_FLOOR.get(str(n), 5))

    def overall(self):
        """處理中：整體百分比、剩幾秒、預計幾點完成。"""
        if self.d.get("status") != "running" or not self.d.get("steps"):
            return None
        now, rates = time.time(), learned_rates()
        st, cur = self.d["steps"], self.d.get("current") or 0
        remain = 0.0
        for i, s in enumerate(st, 1):
            if s == "todo" and i != cur:
                remain += self.estimate(i, rates)
        if cur and st[cur - 1] == "run":
            el = now - (getattr(self, "_step_t0", None) or now)
            p = self.d.get("progress") or {}
            if p.get("eta") is not None:
                remain += p["eta"]
            else:  # 還沒有進度可看：用估計值；已經超過估計就再算一成
                est = self.estimate(cur, rates)
                remain += max(est - el, est * 0.1)
        spent = now - (self.d.get("started") or now)
        todo = [i for i, s in enumerate(st, 1) if s in ("done", "todo", "run")]   # 這一次要做的步驟（沿用的不算）
        return {"frac": spent / (spent + remain) if spent + remain > 0 else 0, "eta": remain, "finish": now + remain,
                "step": todo.index(cur) + 1 if cur in todo else 0, "steps": len(todo),
                "learned": any(step_key(i, self.d["options"].get("model", "")) in rates for i in todo)}

    def _set_step(self, n: int):
        self._record_step()
        st = self.d["steps"]
        for i in range(n - 1):
            if st[i] == "run":
                st[i] = "done"
        if st[n - 1] != "off":
            st[n - 1] = "run"
        self.d["current"] = n
        self.d["progress"] = None
        self._step_t0 = time.time()
        self._denom = None

    def _progress(self, line: str):
        n = self.d.get("current") or 0
        m = re.search(r"time=(\d+):(\d+):([\d.]+)", line) or re.match(r"\[(\d+):(\d+):(\d+)[,.]\d+\]", line)
        if m:
            if self._denom is None:
                self._denom = self.step_duration(n) or 0
            if not self._denom:
                return
            t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            frac = t / self._denom
        else:
            m = re.search(r"~([\d.]+)~([\d.]+)~", line)
            if not m or not float(m.group(2)):
                return
            frac = float(m.group(1)) / float(m.group(2))
        frac = max(0.0, min(frac, 0.99))
        el = time.time() - (getattr(self, "_step_t0", None) or time.time())
        self.d["progress"] = {"frac": frac, "eta": el * (1 - frac) / frac if frac > 0.02 else None}
    def _run(self, step: int):
        try:
            cmd = self.command(step)
        except ValueError as e:
            self.d.update(status="failed", error=str(e), ended=time.time())
            self.save()
            return
        self.log.append("$ " + " ".join(f"'{c}'" if " " in c else c for c in cmd))
        try:
            env = dict(os.environ, PIPELINE_PROGRESS="1")
            self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, bufsize=1, start_new_session=True)
            for line in self.proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                m = re.match(r"━━ (\d)\.", line)
                if m:
                    self._set_step(int(m.group(1)))
                elif "time=" in line or "~" in line or line.startswith("["):
                    self._progress(line)
                    if "time=" in line or "~" in line:
                        continue  # 進度行不放進紀錄
                if line.startswith("略過 ") or (self.d.get("current") == 8 and re.match(r"\s*error:", line)):
                    self.d.setdefault("warnings", []).append(line)
                self.log.append(line)
                del self.log[:-600]
            code = self.proc.wait()
        except OSError as e:
            code, self.log = 1, self.log + [str(e)]
        st = self.d["steps"]
        self.d["progress"] = None
        if code != 0 and not self.d.get("cancel") and self.d.get("current") == 8 and (self.outdir / "final.mp4").exists():
            # 成品已完成，只是平台規格檢查有項目沒通過
            if not any("error:" in w for w in self.d.get("warnings", [])):
                self.d.setdefault("warnings", []).append("平台輸出或規格檢查有項目沒通過，詳見處理紀錄")
            code = 0
        if code == 0:
            self._record_step()
            self.d["steps"] = ["done" if s in ("run", "todo") else s for s in st]
            self.d["status"] = "done"
        else:
            self.d["steps"] = ["failed" if s == "run" else s for s in st]
            self.d["status"] = "canceled" if self.d.get("cancel") else "failed"
            errs = [l for l in self.log if l.startswith("錯誤") or "Error" in l]
            self.d["error"] = (errs or self.log[-1:] or ["處理失敗"])[-1]
        self.d["ended"] = time.time()
        self.d["cancel"] = False
        self.proc = None
        self.save()
        (self.outdir / "log.txt").write_text("\n".join(self.log) + "\n", encoding="utf-8")
        if self.d["status"] == "done" and self.d["options"].get("ai_meta"):
            try:
                self.start_meta()
            except ValueError as e:   # 上一次還在產生、或沒有講稿：不影響剪片結果
                self.log.append(f"略過標題與章節：{e}")

    # 標題與章節（本機 AI）：跟剪片分開跑，失敗不影響成品，可以單獨重跑
    def start_meta(self):
        with Job.lock:
            if (self.d.get("meta") or {}).get("status") == "running":
                raise ValueError("標題與章節正在產生中")
            if self.d["status"] == "running":
                raise ValueError("影片還在處理中，完成後會自動產生")
            if not any((self.outdir / f).exists() for f in ("subtitles.srt", "transcript.srt", "slide-times.txt")):
                raise ValueError("沒有字幕、講稿或換頁時間，無法產生（要開啟字幕或搭配簡報）")
            self.d["meta"] = {"status": "running", "started": time.time()}
            self.save()
        threading.Thread(target=self._run_meta, daemon=True).start()

    def _run_meta(self):
        o = self.d["options"]
        cmd = [PY, str(ROOT / "scripts" / "metadata.py"), str(self.outdir), "--language", o.get("language") or "zh"]
        if o.get("ai_model"):
            cmd += ["--model", o["ai_model"]]
        if o.get("title"):
            cmd += ["--hint", o["title"]]
        if self.d.get("pdf"):
            cmd += ["--slides", str(ROOT / self.d["pdf"])]
        timeout = float(os.environ.get("OLLAMA_TIMEOUT") or 1800) + 60
        try:
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
            code, err = r.returncode, r.stderr
        except (OSError, subprocess.TimeoutExpired) as e:
            code, err = 1, f"錯誤：{e}"
        meta = self.d.get("meta") or {}
        meta["ended"] = time.time()
        if code == 0:
            meta.update(status="done", error="")
        elif code == 2:
            meta.update(status="skipped", error="沒有可用的 AI，也沒有簡報換頁可以當章節")
        else:
            lines = [l for l in err.splitlines() if l.strip()]
            meta.update(status="failed", error=next((l for l in reversed(lines) if l.startswith("錯誤")), lines[-1] if lines else "產生失敗"))
        self.d["meta"] = meta
        self.save()

    # 講者追蹤：在編輯頁框一次，追蹤整支影片，子母畫面只顯示講者
    def start_speaker(self, box, at: float):
        try:
            box = [float(x) for x in box]
            at = float(at)
        except (TypeError, ValueError):
            raise ValueError("框選資料格式錯誤")
        if len(box) != 4 or not (0 <= box[0] < 1 and 0 <= box[1] < 1 and box[2] >= 0.02 and box[3] >= 0.02
                                 and box[0] + box[2] <= 1.001 and box[1] + box[3] <= 1.001):
            raise ValueError("框太小或超出畫面")
        if not self.enabled()[2]:
            raise ValueError("要搭配簡報（子母畫面）才需要框選講者")
        with Job.lock:
            if self.d["status"] == "running":
                raise ValueError("影片處理中，完成後再框選講者")
            if (self.d.get("speaker") or {}).get("status") == "running":
                raise ValueError("講者追蹤正在進行中")
            self.d["speaker"] = {"box": [round(x, 4) for x in box], "at": round(at, 2), "status": "running",
                                 "progress": 0, "started": time.time(), "error": ""}
            self.save()
        threading.Thread(target=self._run_speaker, daemon=True).start()

    def _run_speaker(self):
        sp = self.d["speaker"]
        tmp = self.outdir / "speaker-track.part.json"
        cmd = [PY, str(ROOT / "scripts" / "speaker_track.py"), str(self.input_for(3)),
               "--box", ",".join(str(x) for x in sp["box"]), "--at", str(sp["at"]), "-o", str(tmp)]
        err = []
        try:
            p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            for line in p.stderr:
                m = re.match(r"追蹤講者 (\d+)%", line)
                if m:
                    sp["progress"] = int(m.group(1)) / 100
                elif line.strip():
                    err.append(line.strip())
            code = p.wait()
        except OSError as e:
            code, err = 1, [str(e)]
        if code == 0 and tmp.exists():
            tmp.replace(self.outdir / "speaker-track.json")
            sp.update(status="done", progress=1)
        else:
            tmp.unlink(missing_ok=True)
            sp.update(status="failed", error=next((l for l in reversed(err) if l.startswith("錯誤")), err[-1] if err else "追蹤失敗"))
        sp["ended"] = time.time()
        self.save()

    def speaker_view(self) -> dict:
        sp = dict(self.d.get("speaker") or {})
        f = self.outdir / "speaker-track.json"
        if sp.get("status") == "done" and f.exists():
            try:
                t = json.loads(f.read_text(encoding="utf-8"))
                step = max(1, len(t["samples"]) // 3000)
                pstep = max(1, len(t["path"]) // 6000)
                sp["track"] = {k: t[k] for k in ("video", "crop", "found_ratio", "lost", "elapsed")}
                sp["track"]["samples"] = t["samples"][::step]
                sp["track"]["path"] = t["path"][::pstep]
            except (OSError, ValueError, KeyError):
                pass
        return sp

    def metadata(self):
        try:
            m = json.loads((self.outdir / "metadata.json").read_text(encoding="utf-8"))
            m["text"] = (self.outdir / "youtube-description.txt").read_text(encoding="utf-8")
            return m
        except (OSError, ValueError):
            return None

    def cancel(self):
        if self.proc and self.proc.poll() is None:
            self.d["cancel"] = True
            os.killpg(self.proc.pid, signal.SIGTERM)

    def outputs(self) -> list:
        out = []
        if self.outdir.exists():
            for f in sorted(self.outdir.iterdir()):
                if f.is_file() and f.suffix.lower() in (".mp4", ".mov", ".srt", ".txt", ".json") and f.name not in ("log.txt", "job.json", "glossary.txt") and not f.name.startswith("speaker-track"):
                    out.append({"name": f.name, "size": f.stat().st_size})
        return out

    def confirms(self) -> list:
        if self.d.get("slide_times_edited"):
            return []
        return [{"page": r["page"], "time": r["time"]} for r in read_slide_times(self.outdir / "slide-times.txt") if r["weak"]]

    def view(self, full=True) -> dict:
        v = {k: self.d.get(k) for k in ("id", "name", "video", "pdf", "pages", "duration", "status", "steps", "current",
                                        "started", "ended", "error", "options", "created", "progress", "warnings")}
        v["proxy"] = (self.outdir / "work" / "proxy.mp4").exists()
        work = self.outdir / "work"
        v["work_bytes"] = sum(f.stat().st_size for f in work.glob("*") if f.is_file()) if work.exists() else 0
        v["free_bytes"] = shutil.disk_usage(JOBS_DIR if JOBS_DIR.exists() else ROOT).free
        v["enabled"] = self.enabled()
        v["overall"] = self.overall()
        v["outputs"] = self.outputs()
        v["confirms"] = self.confirms()
        v["meta"] = self.d.get("meta")
        v["speaker"] = {k: (self.d.get("speaker") or {}).get(k) for k in ("status", "progress", "error", "box", "at")}
        v["metadata"] = self.metadata()
        if full:
            v["log"] = self.log[-200:] if self.log else self._saved_log()
        return v

    def _saved_log(self):
        f = self.outdir / "log.txt"
        return f.read_text(encoding="utf-8").splitlines()[-200:] if f.exists() else []


JOBS = {}


def cut_chunks(path: Path) -> list:
    """Auto-Editor v1 時間軸 → [[開始秒, 結束秒, 保留?]]。"""
    if not path.exists():
        return []
    from fractions import Fraction
    data = json.loads(path.read_text(encoding="utf-8"))
    tb = Fraction(str(data.get("timebase", "30/1")))
    return [[float(a / tb), float(b / tb), 0 < sp < 99999] for a, b, sp in data["chunks"]]


def cut_preview(j: "Job", threshold: str, margin: str) -> dict:
    """只分析聲音、不輸出影片，算出這個門檻會剪掉哪些地方（長影片也只要幾十秒）。"""
    if not re.fullmatch(r"\d+(\.\d+)?%?", threshold) or not re.fullmatch(r"\d+(\.\d+)?s?", margin):
        raise ValueError("門檻或保留秒數格式不正確")
    ae = ROOT / ".venv" / "bin" / "auto-editor"
    ae = str(ae) if ae.exists() else "auto-editor"
    out = j.outdir / "work" / "cut-preview.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    src = j.input_for(4)
    r = subprocess.run([ae, str(src), "--edit", f"audio:threshold={threshold}", "--margin", margin,
                        "--export", "v1", "-o", str(out), "--no-open", "--progress", "none"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise ValueError("分析失敗：" + (r.stderr.strip().splitlines() or ["未知錯誤"])[-1])
    chunks = cut_chunks(out)
    kept = sum(b - a for a, b, k in chunks if k)
    total = sum(b - a for a, b, _ in chunks)
    return {"chunks": chunks, "kept": kept, "removed": total - kept}


def load_jobs():
    if JOBS_DIR.exists():
        for f in JOBS_DIR.glob("*/job.json"):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("status") == "running":  # 伺服器重新啟動前沒跑完
                d["status"] = "failed"
                d["error"] = "伺服器重新啟動，處理被中斷"
            if (d.get("speaker") or {}).get("status") == "running":
                d["speaker"].update(status="failed", error="伺服器重新啟動，追蹤被中斷")
            if (d.get("meta") or {}).get("status") == "running":
                d["meta"].update(status="failed", error="伺服器重新啟動，產生被中斷")
            JOBS[d["id"]] = Job(d)
            db.record_job(d)
    db.sync_sfx(sfx.load())


def check_options(opts: dict):
    if opts.get("model") not in WHISPER_MODELS:
        raise ValueError("辨識模型只能是 " + "、".join(WHISPER_MODELS))
    try:
        opts["beam"] = int(opts.get("beam") or 5)
    except (TypeError, ValueError):
        raise ValueError("辨識精細度要是數字")
    if not 1 <= opts["beam"] <= 10:
        raise ValueError("辨識精細度要在 1～10 之間")
    g = opts.get("glossary") or ""
    if not isinstance(g, str) or len(g) > 5000:
        raise ValueError("詞彙表要是文字，最多 5000 字")
    opts["glossary"] = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", g)
    opts["ai_fix"] = bool(opts.get("ai_fix"))
    for key in ("sfx_slide", "sfx_intro"):
        if opts.get(key) and not sfx.path_of(opts[key]):
            raise ValueError("找不到選擇的音效")
    try:
        v = float(opts.get("sfx_vol") or 0.5)
    except (TypeError, ValueError):
        raise ValueError("音效音量要是數字")
    if not 0 < v <= 2:
        raise ValueError("音效音量要在 0～2 之間")
    opts["sfx_vol"] = v


def new_job(video: str, pdf: str, options: dict) -> Job:
    vpath = (ROOT / video).resolve()
    if not vpath.is_relative_to(UPLOADS) or not vpath.exists():
        raise ValueError("找不到影片，請重新上傳")
    if pdf:
        ppath = (ROOT / pdf).resolve()
        if not ppath.is_relative_to(UPLOADS) or not ppath.exists():
            raise ValueError("找不到簡報，請重新上傳")
    opts = user_defaults()
    opts.update({k: v for k, v in options.items() if k in DEFAULTS})
    check_options(opts)
    if opts["denoise"] not in (None, "", "light", "medium", "strong"):
        raise ValueError("降噪強度只能是 light、medium、strong")
    if opts["pip_pos"] not in ("tr", "tl", "br", "bl"):
        raise ValueError("講者位置不正確")
    stem = Path(video).stem
    jid = time.strftime("%Y%m%d-%H%M%S") + "-" + safe_name(stem)[:40]
    while jid in JOBS:
        jid += "x"
    job = Job({"id": jid, "name": Path(video).name, "video": video, "pdf": pdf or "",
               "pages": pdf_pages(ROOT / pdf) if pdf else 0, "duration": probe_duration(vpath),
               "options": opts, "status": "new", "steps": None, "created": time.time()})
    JOBS[jid] = job
    job.save()
    return job


def security_report(addr) -> dict:
    dbs = db.status()
    events = db.recent_events(60) if dbs.get("connected") else log_tail(60)
    files = db.recent_files(30) if dbs.get("connected") else []
    cache = scan._cache_load()
    return {
        "scan": {"mode": security.scan_mode(), "engine": security.scanner_available(), "db": security.db_info(),
                 "cached": len(cache), "chunked_over_gb": scan.CLAM_MAX / 1e9},
        "firewall": {
            "listen": f"{addr[0]}:{addr[1]}",
            "rules": ["只接受本機（127.0.0.1／::1）連線，不開放給區域網路或網際網路",
                      "Host 標頭必須是本機名稱（防 DNS rebinding）",
                      "會修改資料的請求必須來自這個網頁（防 CSRF）",
                      "嚴格的內容安全政策（CSP），不載入任何外部腳本或字型",
                      "上傳檔案先進隔離區，掃毒與格式檢查通過才放行",
                      "不支援 DMZ／連接埠轉發；遠端使用請透過 VPN"],
            "os": security.os_firewall(),
        },
        "database": dbs,
        "secrets": {"keys": secrets_store.listing(), "perms_ok": secrets_store.perms_ok(),
                    "where": ".secrets/（權限 700／600，不進版控）"},
        "ai": ai_security(),
        "events": events, "files": files,
    }


def ai_security() -> dict:
    st = metadata.status()
    out = {"host": st["host"], "running": st["running"], "version": st["version"], "models": st["models"],
           "error": st["error"], "local": bool(st["host"]), "exposed": False, "lan_ip": ""}
    if st["running"]:
        out["lan_ip"], out["exposed"] = security.port_exposed(urlparse(st["host"]).port or 11434)
    return out


# ── HTTP ──
class Handler(BaseHTTPRequestHandler):
    server_version = "EditVideo/1.0"

    def end_headers(self):
        for k, v in security.SECURITY_HEADERS.items():
            self.send_header(k, v)
        super().end_headers()

    def guard(self, write: bool) -> bool:
        """程式層的防火牆：只接受本機、本機名稱、而且（改資料時）來自這個網頁的請求。"""
        port = self.server.server_address[1]
        why = ""
        if not security.is_local_ip(self.client_address[0]):
            why = "只接受本機連線"
        elif not security.host_ok(self.headers.get("Host", ""), port):
            why = "Host 不是本機"
        elif write and (self.headers.get("X-Edit-Video") != "1" or not security.origin_ok(self.headers.get("Origin", ""), port)):
            why = "請從一鍵剪片的網頁操作"
        if why:
            sec_log(f"拒絕 {self.command} {self.path[:200]}：{why}", "blocked", self.client_address[0])
            self.send_json({"error": why}, 403)
            return False
        return True

    def log_message(self, fmt, *args):
        if os.environ.get("WEB_VERBOSE"):
            super().log_message(fmt, *args)

    # 回應
    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def error(self, msg, status=400):
        self.send_json({"error": msg}, status)

    def send_file(self, path: Path, download=False):
        if not path.is_file():
            return self.error("找不到檔案", 404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                start = max(size - int(m.group(2) or 0), 0)
            end = min(end, size - 1)
            if start > end:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-cache")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{path.name}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def job(self, jid):
        j = JOBS.get(jid)
        if not j:
            self.error("找不到這個工作", 404)
        return j

    # 路由
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.guard(write=False):
            return
        url = urlparse(self.path)
        p = unquote(url.path)
        if p in ("/", "/index.html"):
            return self.send_file(STATIC / "index.html")
        if p.startswith("/static/"):
            f = (STATIC / p[len("/static/"):]).resolve()
            return self.send_file(f) if f.is_relative_to(STATIC) else self.error("不允許", 403)
        if p == "/api/info":
            return self.send_json({"steps": STEPS, "defaults": user_defaults(), "limits": LIMITS,
                                   "scan": {"mode": security.scan_mode(), "engine": security.scanner_available()},
                                   "platforms": ["youtube", "shorts", "reels", "tiktok", "x", "linkedin", "facebook"]})
        if p == "/api/jobs":
            jobs = sorted(JOBS.values(), key=lambda j: -(j.d.get("created") or 0))
            return self.send_json([j.view(full=False) for j in jobs])
        if p == "/api/sfx":
            return self.send_json({"items": sfx.load(), "licenses": list(sfx.LICENSES)})
        m = re.fullmatch(r"/api/sfx/([\w\-]+)/audio", p)
        if m:
            f = sfx.path_of(m.group(1))
            return self.send_file(f) if f else self.error("找不到這個音效", 404)
        if p == "/api/ai":
            return self.send_json(metadata.status())
        if p == "/api/security":
            return self.send_json(security_report(self.server.server_address))
        if p == "/api/settings":
            return self.send_json({"defaults": user_defaults(), "keys": secrets_store.listing(),
                                   "db": db.status()})
        m = re.fullmatch(r"/api/jobs/([^/]+)(/.*)?", p)
        if m:
            j = self.job(m.group(1))
            if not j:
                return
            sub = m.group(2) or ""
            if sub == "":
                return self.send_json(j.view())
            if sub == "/slides":
                return self.send_json({"rows": read_slide_times(j.outdir / "slide-times.txt"),
                                       "pages": j.d.get("pages", 0), "edited": bool(j.d.get("slide_times_edited"))})
            if sub == "/subs":
                return self.send_json({"cues": read_srt(j.outdir / "transcript.srt"),
                                       "edited": bool(j.d.get("transcript_edited"))})
            if sub == "/speaker":
                return self.send_json(j.speaker_view())
            if sub == "/cut":  # 目前的剪輯時間軸（原始影片時間）
                return self.send_json({"chunks": cut_chunks(j.outdir / "work" / "cut.json")})
            if sub == "/media/source":  # 編輯頁預覽：原始影片時間（有預覽小檔就用小檔）
                proxy = j.outdir / "work" / "proxy.mp4"
                return self.send_file(proxy if proxy.exists() else ROOT / j.d["video"])
            mm = re.fullmatch(r"/page/(\d+)\.png", sub)
            if mm:
                return self.page_png(j, int(mm.group(1)))
            mm = re.fullmatch(r"/files/([^/]+)", sub)
            if mm:
                f = (j.outdir / mm.group(1)).resolve()
                if not f.is_relative_to(j.outdir.resolve()) or f.name == "job.json":
                    return self.error("不允許", 403)
                return self.send_file(f, download="download" in parse_qs(url.query))
            if sub.startswith("/files/"):   # 解碼後含「/」（例如 ..%2F..%2F）：只開放輸出資料夾第一層的檔案
                return self.error("不允許", 403)
        self.error("找不到", 404)

    def page_png(self, j: Job, page: int):
        if not j.d.get("pdf") or not 1 <= page <= j.d.get("pages", 0):
            return self.error("沒有這一頁", 404)
        cache = j.outdir / "pages"
        cache.mkdir(parents=True, exist_ok=True)
        out = cache / f"p{page}.png"
        if not out.exists():
            subprocess.run(["pdftoppm", "-png", "-singlefile", "-f", str(page), "-l", str(page),
                            "-scale-to", "480", str(ROOT / j.d["pdf"]), str(out.with_suffix(""))], check=False)
        self.send_file(out)

    def do_PUT(self):
        if not self.guard(write=True):
            return
        url = urlparse(self.path)
        p = unquote(url.path)
        try:
            q = parse_qs(url.query)
            if p == "/api/upload":
                return self.upload(q.get("name", [""])[0])
            if p == "/api/sfx/upload":
                return self.upload_sfx(q.get("name", [""])[0], q.get("license", [""])[0],
                                       q.get("category", [""])[0])
            m = re.fullmatch(r"/api/jobs/([^/]+)/speaker", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                body = self.read_json()
                j.start_speaker(body.get("box"), body.get("at", 0))
                return self.send_json(j.speaker_view())
            m = re.fullmatch(r"/api/jobs/([^/]+)/metadata", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                body = self.read_json()
                text = metadata.clean_multiline(body.get("text", ""))
                (j.outdir / "youtube-description.txt").write_text(text, encoding="utf-8")
                return self.send_json(j.view())
            if p == "/api/settings":
                body = self.read_json()
                d = {k: v for k, v in (body.get("defaults") or {}).items() if k in DEFAULTS}
                merged = user_defaults()
                merged.update(d)
                check_options(merged)
                SETTINGS.parent.mkdir(parents=True, exist_ok=True)
                SETTINGS.write_text(json.dumps({k: merged[k] for k in DEFAULTS}, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
                return self.send_json({"ok": True, "defaults": user_defaults()})
            m = re.fullmatch(r"/api/keys/(\w+)", p)
            if m:
                secrets_store.set_key(m.group(1), str(self.read_json().get("value", "")))
                sec_log(f"設定金鑰 {m.group(1)}（只存在本機 .secrets/）", "secret", self.client_address[0])
                return self.send_json({"ok": True, "keys": secrets_store.listing()})
            m = re.fullmatch(r"/api/jobs/([^/]+)/(slides|subs)", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                if j.d["status"] == "running":
                    return self.error("處理中，請等這次處理完再存檔", 409)
                body = self.read_json()
                if m.group(2) == "slides":
                    self.save_slides(j, body.get("rows", []))
                else:
                    self.save_subs(j, body.get("cues", []))
                return self.send_json({"ok": True})
        except ValueError as e:
            return self.error(str(e))
        self.error("找不到", 404)

    def upload(self, name):
        name = safe_name(name)
        ext = Path(name).suffix.lower()
        if ext not in (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".pdf"):
            raise ValueError("只能上傳影片（mp4、mov、mkv、webm）或 PDF 簡報")
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            raise ValueError("檔案是空的")
        if n > MAX_UPLOAD:
            raise ValueError(f"檔案太大（上限 {MAX_UPLOAD / 1e9:g} GB，可用環境變數 MAX_UPLOAD_GB 調整）")
        QUARANTINE.mkdir(parents=True, exist_ok=True)
        UPLOADS.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(QUARANTINE).free
        if n > free - 2e9:
            raise ValueError(f"硬碟空間不夠（剩 {free / 1e9:.1f} GB）")
        mode = security.scan_mode()
        if mode == "required" and not security.scanner_available():
            raise ValueError("沒有安裝掃毒軟體 ClamAV，為了安全不接受上傳。請執行 scripts/setup.sh 安裝")
        tmp = QUARANTINE / f"{int(time.time() * 1000)}-{name}"
        try:
            with open(tmp, "wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                raise ValueError("上傳中斷，請再試一次")
            # 1. 掃毒
            res = security.scan_file(tmp, use_cache=False, source="upload", kind="pdf" if ext == ".pdf" else "video")
            sec_log(f"掃毒 {name}（{n} bytes）：{res.status} {res.detail} [{res.engine}]",
                    "virus" if res.status == "infected" else "scan", self.client_address[0])
            if res.status == "infected":
                raise ValueError(f"偵測到病毒（{res.detail}），檔案已刪除")
            if res.status == "error":
                raise ValueError(f"無法掃毒：{res.detail}")
            # 2. 確認真的是影片／PDF（副檔名可以亂取）
            if ext == ".pdf":
                info = {"kind": "pdf", "pages": pdf_pages(tmp)}
                if not info["pages"]:
                    raise ValueError("讀不到這個 PDF，可能不是正常的 PDF 檔")
            else:
                info = {"kind": "video", "duration": probe_duration(tmp)}
                if not info["duration"] or not has_video(tmp):
                    raise ValueError("讀不到這支影片，可能不是正常的影片檔")
            # 3. 放行
            dest = UPLOADS / name
            i = 1
            while dest.exists():
                dest = UPLOADS / f"{Path(name).stem}-{i}{ext}"
                i += 1
            shutil.move(str(tmp), dest)
            scan.remember(dest, res)   # 剪片流程開始時不用再掃一次
        finally:
            tmp.unlink(missing_ok=True)
        info.update(path=str(dest.relative_to(ROOT)), name=dest.name, scan=res.as_dict())
        self.send_json(info)

    def receive(self, name: str, limit: int) -> Path:
        """收檔到隔離區，回傳暫存路徑（呼叫端負責刪除）。"""
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            raise ValueError("檔案是空的")
        if n > limit:
            raise ValueError(f"檔案太大（上限 {limit / 1e6:g} MB）")
        QUARANTINE.mkdir(parents=True, exist_ok=True)
        tmp = QUARANTINE / f"{int(time.time() * 1000)}-{name}"
        with open(tmp, "wb") as f:
            left = n
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            tmp.unlink(missing_ok=True)
            raise ValueError("上傳中斷，請再試一次")
        return tmp

    def upload_sfx(self, name, license, category):
        name = safe_name(name)
        ext = Path(name).suffix.lower()
        if ext not in sfx.AUDIO_EXT | {".zip"}:
            raise ValueError("只能上傳音訊檔（wav、mp3、ogg、flac、m4a）或音效包 zip")
        if security.scan_mode() == "required" and not security.scanner_available():
            raise ValueError("沒有安裝掃毒軟體 ClamAV，為了安全不接受上傳")
        tmp = self.receive(name, sfx.MAX_ZIP_TOTAL if ext == ".zip" else sfx.MAX_FILE)
        try:
            added = sfx.add_files(tmp, license=license if license in sfx.LICENSES else "", source="網頁上傳",
                                  category=category.strip()[:30], name=Path(name).stem if ext != ".zip" else "")
        except sfx.Rejected as e:
            sec_log(f"拒收音效 {name}：{e}", "virus" if "病毒" in str(e) else "reject", self.client_address[0])
            raise ValueError(str(e))
        finally:
            tmp.unlink(missing_ok=True)
        sec_log(f"匯入音效 {name}：{len(added)} 個（{license or '從授權檔判斷'}）", "sfx", self.client_address[0])
        self.send_json({"added": added})

    def save_slides(self, j: Job, rows):
        pages = j.d.get("pages", 0)
        lines = ["# 在網頁介面修改的換頁時間", ""]
        last_t = -1.0
        for r in sorted(rows, key=lambda r: float(r["time"])):
            t, page = float(r["time"]), str(r["page"])
            if t <= last_t:
                raise ValueError(f"{fmt_time(t)} 有兩個換頁，請刪掉其中一個")
            if t < 0 or t >= (j.d.get("duration") or 1e9):
                raise ValueError(f"{fmt_time(t)} 超過影片長度")
            if page != "-" and not (page.isdigit() and 1 <= int(page) <= pages):
                raise ValueError(f"第 {page} 頁不存在（簡報共 {pages} 頁）")
            note = re.sub(r"[\r\n#]+", " ", r.get("note") or "").replace("（信心低，請確認）", "").strip()
            lines.append(f"{fmt_time(t):<8} {page:<4}" + (f" # {note}" if note else ""))
            last_t = t
        if last_t < 0:
            raise ValueError("至少要有一個換頁時間")
        (j.outdir / "slide-times.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        j.d["slide_times_edited"] = True
        j.save()

    def save_subs(self, j: Job, cues):
        out = []
        for i, c in enumerate(sorted(cues, key=lambda c: float(c["start"])), 1):
            text = (c.get("text") or "").strip()
            if not text:
                continue
            a, b = float(c["start"]), float(c["end"])
            if b <= a:
                raise ValueError(f"第 {i} 句的結束時間要比開始晚")
            out.append(f"{len(out) + 1}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n")
        if not out:
            raise ValueError("字幕是空的")
        (j.outdir / "transcript.srt").write_text("\n".join(out), encoding="utf-8")
        j.d["transcript_edited"] = True
        j.save()

    def do_POST(self):
        if not self.guard(write=True):
            return
        p = unquote(urlparse(self.path).path)
        try:
            body = self.read_json()
            if p == "/api/sfx/builtin":
                added = sfx.make_builtin()
                return self.send_json({"added": added, "items": sfx.load()})
            if p == "/api/sfx/freesound":
                q = str(body.get("query", "")).strip()[:80]
                if not q:
                    raise ValueError("請輸入關鍵字")
                try:
                    added = sfx.freesound(q, int(body.get("n", 5)))
                except sfx.Rejected as e:
                    raise ValueError(str(e))
                except (OSError, PermissionError) as e:
                    raise ValueError(f"連不上 Freesound：{e}")
                sec_log(f"從 Freesound 下載 CC0 音效「{q}」：{len(added)} 個", "sfx", self.client_address[0])
                return self.send_json({"added": added})
            if p == "/api/jobs":
                job = new_job(body.get("video", ""), body.get("pdf", ""), body.get("options", {}))
                job.start(1)
                return self.send_json(job.view(), 201)
            m = re.fullmatch(r"/api/jobs/([^/]+)/cutpreview", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                return self.send_json(cut_preview(j, str(body.get("threshold", "4%")), str(body.get("margin", "0.2s"))))
            m = re.fullmatch(r"/api/jobs/([^/]+)/metadata", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                if body.get("model") is not None:
                    j.d["options"]["ai_model"] = str(body["model"])[:80]
                j.start_meta()
                return self.send_json(j.view())
            m = re.fullmatch(r"/api/jobs/([^/]+)/(rerun|cancel)", p)
            if m:
                j = self.job(m.group(1))
                if not j:
                    return
                if m.group(2) == "cancel":
                    j.cancel()
                    return self.send_json({"ok": True})
                step = int(body.get("from", 1))
                if not 1 <= step <= 8:
                    raise ValueError("步驟要在 1～8 之間")
                opts = body.get("options") or {}
                newopts = dict(j.d["options"])
                newopts.update({k: v for k, v in opts.items() if k in DEFAULTS})
                check_options(newopts)
                j.d["options"] = newopts
                if body.get("retranscribe") and step <= 2:
                    j.d["transcript_edited"] = False   # 「用新設定重新聽寫」：不沿用舊講稿
                j.start(step)
                return self.send_json(j.view())
        except ValueError as e:
            return self.error(str(e))
        except json.JSONDecodeError:
            return self.error("資料格式錯誤")
        self.error("找不到", 404)

    def do_DELETE(self):
        if not self.guard(write=True):
            return
        p = unquote(urlparse(self.path).path)
        m = re.fullmatch(r"/api/jobs/([^/]+)", p)
        if m:
            j = self.job(m.group(1))
            if not j:
                return
            if j.d["status"] == "running":
                return self.error("處理中，請先停止", 409)
            shutil.rmtree(j.outdir, ignore_errors=True)
            del JOBS[j.id]
            db.delete_job(j.id)
            return self.send_json({"ok": True})
        m = re.fullmatch(r"/api/jobs/([^/]+)/speaker", p)
        if m:
            j = self.job(m.group(1))
            if not j:
                return
            if (j.d.get("speaker") or {}).get("status") == "running":
                return self.error("追蹤進行中，請等它完成", 409)
            (j.outdir / "speaker-track.json").unlink(missing_ok=True)
            j.d["speaker"] = None
            j.save()
            return self.send_json({"ok": True})
        m = re.fullmatch(r"/api/sfx/([\w\-]+)", p)
        if m:
            try:
                sfx.remove(m.group(1))
            except sfx.Rejected as e:
                return self.error(str(e), 404)
            return self.send_json({"ok": True})
        m = re.fullmatch(r"/api/keys/(\w+)", p)
        if m:
            secrets_store.delete(m.group(1))
            sec_log(f"刪除金鑰 {m.group(1)}", "secret", self.client_address[0])
            return self.send_json({"ok": True, "keys": secrets_store.listing()})
        self.error("找不到", 404)


def main() -> int:
    ap = argparse.ArgumentParser(description="一鍵剪片的網頁介面")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1", help="只能是本機位址（127.0.0.1 或 ::1）")
    ap.add_argument("--open", action="store_true", help="啟動後打開瀏覽器")
    args = ap.parse_args()
    if not security.is_local_ip(args.host):
        print("錯誤：為了安全，網頁介面只開放本機連線。要從別台裝置使用，請用 VPN（例如 Tailscale）連回這台電腦，"
              "不要開放連接埠或設定 DMZ。", file=sys.stderr)
        return 1
    mode = security.scan_mode()
    eng = security.scanner_available()
    if mode == "required" and not eng:
        print("注意：沒有安裝 ClamAV，網頁會拒絕上傳。請執行 scripts/setup.sh（或設定 SCAN_MODE=auto 略過，不建議）", flush=True)
    dbs = db.status()
    print("資料庫：" + (f"本機 PostgreSQL（{dbs.get('where')}）" if dbs["connected"] else dbs["error"]), flush=True)
    load_jobs()
    if args.host == "::1":
        ThreadingHTTPServer.address_family = __import__("socket").AF_INET6
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{'[::1]' if ':' in args.host else args.host}:{srv.server_address[1]}/"
    print(f"網頁介面：{url}（按 Ctrl+C 結束）", flush=True)
    print(f"安全：只接受本機連線；上傳掃毒 {mode}（{eng or '未安裝 ClamAV'}）；紀錄在 output/web/security.log", flush=True)
    if args.open:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    for j in JOBS.values():
        j.cancel()
    return 0


if __name__ == "__main__":
    sys.exit(main())
