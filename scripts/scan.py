#!/usr/bin/env python3
"""掃毒（ClamAV）：網頁上傳、剪片流程的輸入、匯入的音效，所有「拉進來」的檔案都經過這裡。

用法：
    python3 scripts/scan.py <檔案>...        # 全部乾淨回傳 0，有病毒 1，無法掃描 2
    scripts/scan.sh <檔案>...                 # 同上

做法：
  - 有 clamd 常駐用 clamdscan（快），否則用 clamscan（每次載入病毒碼約 10～30 秒）。
  - ClamAV 單一檔案最多掃 2 GB；更大的影片切成 1 GB 一段（前後重疊 4 MB）逐段掃，整個檔案都掃得到。
  - 掃過且乾淨的檔案記在 data/scan-cache.json（路徑＋大小＋修改時間＋病毒碼版本），
    同一個檔案重跑流程不用再掃；病毒碼更新後會自動重掃。
  - 有設定本機資料庫時，掃描結果（含 SHA-256）也記到 PostgreSQL 的 files 資料表。

環境變數：
  SCAN_MODE      required（預設：沒有 ClamAV 就拒絕）、auto（有才掃）、off（不掃，不建議）
  CLAMSCAN_ARGS  額外傳給 clamscan 的參數，例如測試用病毒碼：-d tests/fixtures/eicar.hdb
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get("SCAN_CACHE") or ROOT / "data" / "scan-cache.json")   # SCAN_CACHE 給測試用
# ClamAV 1.x 的單檔上限（2 GiB − 1）；超過時每段 1 GiB，段與段重疊 4 MiB 避免病毒碼剛好被切開
# （SCAN_MAX_BYTES、SCAN_CHUNK_BYTES 只給測試用）
CLAM_MAX = int(os.environ.get("SCAN_MAX_BYTES", 2_000_000_000))
CHUNK = int(os.environ.get("SCAN_CHUNK_BYTES", 1 << 30))
OVERLAP = min(4 << 20, CHUNK // 4)
CLAM_LIMITS = ["--max-filesize=2000M", "--max-scansize=2000M", "--alert-exceeds-max=yes"]
_lock = threading.Lock()
_sigver = None


class ScanResult:
    def __init__(self, status: str, detail: str = "", engine: str = "", sha256: str = "", sigver: str = "",
                 cached: bool = False):
        self.status = status      # clean / infected / partial / skipped / error
        self.detail = detail
        self.engine = engine
        self.sha256 = sha256
        self.sigver = sigver
        self.cached = cached

    @property
    def ok(self) -> bool:
        return self.status in ("clean", "partial", "skipped")

    def as_dict(self):
        return {"status": self.status, "detail": self.detail, "engine": self.engine, "sha256": self.sha256,
                "sigver": self.sigver, "cached": self.cached}


def scan_mode() -> str:
    m = os.environ.get("SCAN_MODE", "required").lower()
    return m if m in ("required", "auto", "off") else "required"


def scanner_available() -> str:
    for exe in ("clamdscan", "clamscan"):
        if shutil.which(exe):
            return exe
    return ""


def extra_args() -> list:
    return shlex.split(os.environ.get("CLAMSCAN_ARGS", ""))


def signature_version() -> str:
    """病毒碼版本，例如「ClamAV 1.5.4/27845/Sat Dec  5 09:30:00 2026」；換病毒碼後快取失效。"""
    global _sigver
    if _sigver is None:
        v = ""
        if shutil.which("clamscan"):
            r = subprocess.run(["clamscan", "--version"], capture_output=True, text=True)
            v = r.stdout.strip()
        if extra_args():
            v += " +" + " ".join(extra_args())
        _sigver = v
    return _sigver


def db_info() -> dict:
    """病毒碼資料庫的日期（給安全中心顯示）。"""
    v = signature_version().split(" +")[0]
    parts = v.split("/")
    out = {"version": parts[0] if parts else "", "signatures": "", "date": ""}
    if len(parts) >= 3:
        out["signatures"], out["date"] = parts[1], parts[2]
    if extra_args():
        out["custom"] = " ".join(extra_args())
    return out


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ── 快取 ──
def _cache_key(path: Path):
    st = path.stat()
    return str(path.resolve()), {"size": st.st_size, "mtime": st.st_mtime_ns}


def _cache_load() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cached(path: Path):
    key, meta = _cache_key(path)
    e = _cache_load().get(key)
    if e and e.get("size") == meta["size"] and e.get("mtime") == meta["mtime"] and e.get("sigver") == signature_version():
        return ScanResult(e["status"], e.get("detail", ""), e.get("engine", ""), e.get("sha256", ""), e["sigver"], True)
    return None


def remember(path: Path, res: ScanResult):
    if res.status not in ("clean", "partial"):
        return
    key, meta = _cache_key(path)
    with _lock:
        c = _cache_load()
        c[key] = {**meta, "status": res.status, "detail": res.detail, "engine": res.engine, "sha256": res.sha256,
                  "sigver": res.sigver, "at": time.time()}
        # 只留最近 2000 筆
        if len(c) > 2000:
            c = dict(sorted(c.items(), key=lambda kv: kv[1].get("at", 0))[-2000:])
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CACHE)


# ── 掃描 ──
def _parse(out: str):
    found = re.findall(r":\s*(\S+)\s+FOUND\s*$", out, re.M)
    real = [f for f in found if not f.startswith("Heuristics.Limits.Exceeded")]
    return real, len(found) > len(real)


def _clamscan(args, stdin=None, timeout=3600):
    try:
        return subprocess.run(["clamscan", "--no-summary", *CLAM_LIMITS, *extra_args(), *args], stdin=stdin,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def _error_from(r) -> str:
    msg = (r.stderr or r.stdout).strip().splitlines()
    msg = [m for m in msg if "Warning" not in m] or msg
    hint = "（還沒有病毒碼，請執行 freshclam 或 scripts/setup.sh）" if "database" in " ".join(msg).lower() else ""
    return (msg[-1] if msg else "掃毒失敗") + hint


def _scan_chunks(path: Path, size: int) -> ScanResult:
    """大於 2 GB：逐段從標準輸入餵給 clamscan。"""
    found, pos, n = [], 0, 0
    with open(path, "rb") as f:
        while pos < size:
            f.seek(pos)
            proc = subprocess.Popen(["clamscan", "--no-summary", *CLAM_LIMITS, *extra_args(), "-"],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False)
            left = min(CHUNK, size - pos)
            try:
                while left > 0:
                    buf = f.read(min(1 << 20, left))
                    if not buf:
                        break
                    proc.stdin.write(buf)
                    left -= len(buf)
                proc.stdin.close()
            except BrokenPipeError:
                pass
            out, err = proc.communicate()
            n += 1
            if proc.returncode not in (0, 1):
                return ScanResult("error", _error_from(subprocess.CompletedProcess([], proc.returncode,
                                                                                    out.decode(errors="replace"),
                                                                                    err.decode(errors="replace"))),
                                  "clamscan")
            real, _ = _parse(out.decode(errors="replace"))
            found += real
            if pos + CHUNK >= size:
                break
            pos += CHUNK - OVERLAP
    if found:
        return ScanResult("infected", "、".join(sorted(set(found))), "clamscan")
    return ScanResult("clean", f"檔案超過 2 GB，分 {n} 段完整掃描", "clamscan")


def _scan(path: Path, timeout: int) -> ScanResult:
    mode = scan_mode()
    if mode == "off":
        return ScanResult("skipped", "掃毒已關閉（SCAN_MODE=off）")
    size = path.stat().st_size
    # clamd 常駐時最快；沒在跑會回傳 2，改用 clamscan
    if shutil.which("clamdscan") and not extra_args() and size <= CLAM_MAX:
        try:
            r = subprocess.run(["clamdscan", "--no-summary", "--fdpass", str(path)], capture_output=True, text=True,
                               timeout=timeout)
            if r.returncode in (0, 1):
                return _result(r, "clamdscan")
        except subprocess.TimeoutExpired:
            pass
    if shutil.which("clamscan"):
        if size > CLAM_MAX:
            return _scan_chunks(path, size)
        r = _clamscan([str(path)], timeout=timeout)
        if r is None:
            return ScanResult("error", "掃毒逾時", "clamscan")
        if r.returncode in (0, 1):
            return _result(r, "clamscan")
        return ScanResult("error", _error_from(r), "clamscan")
    if mode == "auto":
        return ScanResult("skipped", "沒有安裝 ClamAV，未掃毒")
    return ScanResult("error", "沒有安裝掃毒軟體 ClamAV，為了安全不使用這個檔案。請執行 scripts/setup.sh 安裝")


def _result(r, engine) -> ScanResult:
    real, partial = _parse(r.stdout)
    if real:
        return ScanResult("infected", "、".join(sorted(set(real))), engine)
    if partial:
        return ScanResult("partial", "檔案超過 ClamAV 單檔上限，只掃描了前面的部分", engine)
    return ScanResult("clean", "", engine)


def scan_file(path: Path, timeout: int = 3600, use_cache: bool = True, source: str = "", kind: str = "") -> ScanResult:
    path = Path(path)
    if use_cache and scan_mode() != "off":
        c = cached(path)
        if c:
            return c
    res = _scan(path, timeout)
    res.sigver = signature_version()
    if res.status in ("clean", "partial", "infected"):
        res.sha256 = sha256_of(path)
        remember(path, res)
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import db
            db.record_file(res.sha256, path, path.name, kind or path.suffix.lstrip(".").lower(), path.stat().st_size,
                           res.as_dict(), source or "scan")
            if res.status == "infected":
                db.record_event("virus", "", f"{path.name}：{res.detail}")
        except Exception:
            pass
    return res


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    quiet = "--quiet" in sys.argv
    no_cache = "--no-cache" in sys.argv
    if not args or "--help" in sys.argv or "-h" in sys.argv:
        print(__doc__.strip())
        return 2
    code = 0
    for a in args:
        p = Path(a)
        if not p.is_file():
            print(f"錯誤：找不到檔案 {a}", file=sys.stderr)
            code = max(code, 2)
            continue
        t0 = time.time()
        r = scan_file(p, use_cache=not no_cache, source="cli")
        tag = "（快取）" if r.cached else f"（{time.time() - t0:.1f} 秒）"
        if r.status == "infected":
            print(f"偵測到病毒：{a}：{r.detail}", file=sys.stderr)
            code = max(code, 1)
        elif r.status == "error":
            print(f"錯誤：無法掃毒 {a}：{r.detail}", file=sys.stderr)
            code = 2
        elif not quiet:
            label = {"clean": "掃毒通過", "partial": "掃毒（部分）", "skipped": "未掃毒"}[r.status]
            print(f"{label}：{a}{tag}" + (f"　{r.detail}" if r.detail else ""), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
