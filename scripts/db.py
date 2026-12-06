#!/usr/bin/env python3
"""本機 PostgreSQL 的存取（選用）：專案紀錄、檔案掃毒紀錄、安全事件、音效庫。

沒有設定資料庫、或資料庫沒啟動時，所有記錄函式都安靜地不做事，網頁和剪片照常運作
（專案仍存在 output/web/<工作>/job.json）。

連線設定依序讀：環境變數 DATABASE_URL → .secrets/db.env（scripts/db.sh init 產生）。
為了「金鑰與重要資料不上雲端」，只接受本機位址：Unix socket 路徑、localhost、127.0.0.1、::1。

用法：
    python3 scripts/db.py status     # 連線狀態與各表筆數
    python3 scripts/db.py migrate    # 建立／更新資料表
"""
import json
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".secrets" / "db.env"
LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "[::1]"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id text PRIMARY KEY, name text, status text, video text, pdf text, duration real,
    options jsonb, steps jsonb, error text,
    created timestamptz, ended timestamptz, updated timestamptz DEFAULT now()
);
CREATE TABLE IF NOT EXISTS files (
    sha256 text NOT NULL, path text NOT NULL, name text, kind text, size bigint,
    scan_status text, scan_detail text, engine text, sigver text, source text,
    scanned_at timestamptz DEFAULT now(),
    PRIMARY KEY (sha256, path)
);
CREATE TABLE IF NOT EXISTS security_events (
    id bigserial PRIMARY KEY, at timestamptz DEFAULT now(), kind text, ip text, detail text
);
CREATE INDEX IF NOT EXISTS security_events_at ON security_events (at DESC);
CREATE TABLE IF NOT EXISTS sfx (
    id text PRIMARY KEY, name text, category text, license text, license_url text,
    source text, origin_url text, author text, sha256_original text, sha256 text,
    duration real, path text, scan_status text, added_at timestamptz DEFAULT now()
);
"""
TABLES = ("jobs", "files", "security_events", "sfx")

_lock = threading.Lock()
_conn = None
_last_error = ""
_last_try = 0.0


def database_url() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url and ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip()
    return url


def check_local(url: str):
    """只允許本機資料庫；雲端或其他電腦的位址一律拒絕。"""
    u = urlparse(url)
    if u.scheme not in ("postgres", "postgresql"):
        raise ValueError("DATABASE_URL 要以 postgresql:// 開頭")
    hosts = [u.hostname or ""] + parse_qs(u.query).get("host", [])
    for h in hosts:
        for part in h.split(","):
            if not (part.startswith("/") or part.lower() in LOCAL_HOSTS):
                raise ValueError(f"拒絕連線到非本機的資料庫（{part}）：資料與金鑰只存在這台電腦")


def connect():
    """回傳連線，失敗回傳 None（30 秒內不重試，避免每個請求都卡住）。"""
    global _conn, _last_error, _last_try
    with _lock:
        if _conn is not None and not _conn.closed:
            return _conn
        url = database_url()
        if not url:
            _last_error = "未設定（執行 scripts/db.sh init 建立本機資料庫）"
            return None
        if time.time() - _last_try < 30 and _last_error:
            return None
        _last_try = time.time()
        try:
            check_local(url)
            import psycopg
            _conn = psycopg.connect(url, autocommit=True, connect_timeout=3)
            _conn.execute(SCHEMA)
            _last_error = ""
            return _conn
        except ImportError:
            _last_error = "沒有安裝 psycopg（pip install -r requirements.txt）"
        except ValueError as e:
            _last_error = str(e)
        except Exception as e:  # 連線失敗：資料庫沒啟動等
            _last_error = f"連不上資料庫：{str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__}"
        _conn = None
        return None


def _exec(sql, params=(), fetch=False):
    c = connect()
    if c is None:
        return [] if fetch else None
    try:
        with _lock:
            cur = c.execute(sql, params)
            return cur.fetchall() if fetch else None
    except Exception as e:
        global _last_error, _conn
        _last_error = f"資料庫錯誤：{e}"
        try:
            c.close()
        finally:
            _conn = None
        return [] if fetch else None


def ts(t):
    return None if not t else time.strftime("%Y-%m-%d %H:%M:%S%z", time.localtime(t))


# ── 記錄 ──
def record_job(d: dict):
    _exec("""INSERT INTO jobs (id, name, status, video, pdf, duration, options, steps, error, created, ended, updated)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
             ON CONFLICT (id) DO UPDATE SET status=EXCLUDED.status, options=EXCLUDED.options, steps=EXCLUDED.steps,
               error=EXCLUDED.error, ended=EXCLUDED.ended, updated=now()""",
          (d["id"], d.get("name"), d.get("status"), d.get("video"), d.get("pdf"), d.get("duration"),
           json.dumps(d.get("options") or {}, ensure_ascii=False), json.dumps(d.get("steps")),
           d.get("error") or "", ts(d.get("created")), ts(d.get("ended"))))


def delete_job(jid: str):
    _exec("DELETE FROM jobs WHERE id=%s", (jid,))


def record_file(sha256, path, name, kind, size, scan: dict, source="upload"):
    _exec("""INSERT INTO files (sha256, path, name, kind, size, scan_status, scan_detail, engine, sigver, source)
             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
             ON CONFLICT (sha256, path) DO UPDATE SET scan_status=EXCLUDED.scan_status, scan_detail=EXCLUDED.scan_detail,
               engine=EXCLUDED.engine, sigver=EXCLUDED.sigver, scanned_at=now()""",
          (sha256, str(path), name, kind, size, scan.get("status"), scan.get("detail"), scan.get("engine"),
           scan.get("sigver", ""), source))


def record_event(kind: str, ip: str, detail: str):
    _exec("INSERT INTO security_events (kind, ip, detail) VALUES (%s,%s,%s)", (kind, ip, detail))


def recent_events(limit=50) -> list:
    rows = _exec("SELECT at, kind, ip, detail FROM security_events ORDER BY at DESC LIMIT %s", (limit,), fetch=True)
    return [{"at": r[0].timestamp(), "kind": r[1], "ip": r[2], "detail": r[3]} for r in rows]


def recent_files(limit=30) -> list:
    rows = _exec("""SELECT name, kind, size, scan_status, scan_detail, engine, sha256, scanned_at, source
                    FROM files ORDER BY scanned_at DESC LIMIT %s""", (limit,), fetch=True)
    return [{"name": r[0], "kind": r[1], "size": r[2], "status": r[3], "detail": r[4], "engine": r[5],
             "sha256": r[6], "at": r[7].timestamp(), "source": r[8]} for r in rows]


def upsert_sfx(e: dict):
    _exec("""INSERT INTO sfx (id, name, category, license, license_url, source, origin_url, author,
               sha256_original, sha256, duration, path, scan_status)
             VALUES (%(id)s,%(name)s,%(category)s,%(license)s,%(license_url)s,%(source)s,%(origin_url)s,%(author)s,
               %(sha256_original)s,%(sha256)s,%(duration)s,%(path)s,%(scan_status)s)
             ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, category=EXCLUDED.category, license=EXCLUDED.license,
               sha256=EXCLUDED.sha256, path=EXCLUDED.path, scan_status=EXCLUDED.scan_status""",
          {k: e.get(k) for k in ("id", "name", "category", "license", "license_url", "source", "origin_url", "author",
                                 "sha256_original", "sha256", "duration", "path", "scan_status")})


def sync_sfx(items: list):
    """讓資料庫的音效表跟 catalog.json 一致（catalog.json 是正本）。"""
    if connect() is None:
        return
    ids = [e["id"] for e in items]
    _exec("DELETE FROM sfx WHERE NOT (id = ANY(%s))", (ids,))
    for e in items:
        upsert_sfx(e)


def delete_sfx(sid: str):
    _exec("DELETE FROM sfx WHERE id=%s", (sid,))


def status() -> dict:
    url = database_url()
    c = connect()
    out = {"configured": bool(url), "connected": c is not None, "error": "" if c else _last_error}
    if url:
        u = urlparse(url)
        host = (parse_qs(u.query).get("host") or [u.hostname or "localhost"])[0]
        out["where"] = "本機 socket" if host.startswith("/") else host
        out["database"] = u.path.lstrip("/")
    if c is not None:
        out["counts"] = {t: (_exec(f"SELECT count(*) FROM {t}", fetch=True) or [[0]])[0][0] for t in TABLES}
        out["version"] = (_exec("SHOW server_version", fetch=True) or [[""]])[0][0]
        listen = (_exec("SHOW listen_addresses", fetch=True) or [[""]])[0][0]
        out["listen"] = listen or "（無：不開網路連接埠）"
    return out


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "migrate":
        if connect() is None:
            print(f"無法連線：{_last_error}", file=sys.stderr)
            return 1
        print("資料表已就緒：" + "、".join(TABLES))
        return 0
    if cmd == "status":
        s = status()
        if not s["connected"]:
            print(f"資料庫：{s['error']}")
            return 1
        print(f"資料庫：已連線（PostgreSQL {s['version']}，{s['where']}，網路監聽：{s['listen']}）")
        for t, n in s["counts"].items():
            print(f"  {t:<16} {n} 筆")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
