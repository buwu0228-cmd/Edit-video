#!/usr/bin/env python3
"""音效庫：只收經過驗證的音效（授權清楚、掃毒、格式檢查、重新轉檔去掉夾帶內容）。

用法：
    python3 scripts/sfx.py builtin                      # 產生內建音效（本專案用 ffmpeg 合成，CC0，免下載）
    python3 scripts/sfx.py import 檔案或.zip [選項]      # 匯入下載的音效（例如 Kenney 的 CC0 音效包）
        --license CC0-1.0|自製|自有授權|Pixabay|其他   沒給就從壓縮檔裡的 License.txt 判斷，判斷不出來就拒絕
        --source 來源名稱  --origin-url 下載網址  --author 作者  --category 分類  --name 名稱
    python3 scripts/sfx.py freesound 關鍵字 [-n 5]      # 從 Freesound 下載 CC0 音效（需要 API 金鑰，見下方）
    python3 scripts/sfx.py list                          # 列出音效庫
    python3 scripts/sfx.py remove <id>
    python3 scripts/sfx.py times slide-times.txt [--cut-map cut.json]   # 換頁時間（剪輯後）給 pipeline 用

每個音效的驗證步驟（任何一步失敗就不收）：
  1. 大小限制：單檔 200 MB；壓縮檔解開最多 1 GB、500 個檔、壓縮比 100 倍以內（防壓縮炸彈）
  2. ClamAV 掃毒（壓縮檔連同裡面的檔案一起掃）
  3. 壓縮檔安全解開：只取音訊副檔名，拒絕 ../ 與絕對路徑、不跟隨捷徑（symlink）
  4. 授權：必須是 CC0、自製或使用者聲明有權使用；Freesound 只下載 CC0
  5. ffprobe 確認只有音訊（封面圖會丟掉），長度 10 分鐘以內
  6. 重新轉成 48 kHz WAV 並清除所有中繼資料：檔案裡夾帶的任何東西都不會進到音效庫
  7. 記錄來源、授權、原始檔與轉檔後的 SHA-256（音效庫的 catalog.json，有資料庫時也寫進 PostgreSQL）

Freesound API 金鑰：在網頁介面「設定」填寫，或 python3 scripts/secrets_store.py set freesound <金鑰>；
存在本機 .secrets/（權限 600、不進版控），只會送到 freesound.org。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scan  # noqa: E402

ROOT = HERE.parent
LIB = Path(os.environ.get("SFX_LIBRARY") or ROOT / "assets" / "sfx" / "library")   # SFX_LIBRARY 給測試用
CATALOG = LIB / "catalog.json"
AUDIO_EXT = {".wav", ".mp3", ".ogg", ".oga", ".flac", ".m4a", ".aac", ".aif", ".aiff", ".opus", ".webm"}
LICENSE_NAMES = re.compile(r"(licen[cs]e|copying|readme|credits)[^/]*\.(txt|md)$|^(licen[cs]e|copying)$", re.I)
CC0_WORDS = re.compile(r"creative\s*commons\s*zero|\bcc0\b|cc-?zero|publicdomain/zero|public\s+domain", re.I)
LICENSES = {
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "自製": "",
    "自有授權": "",
    "Pixabay": "https://pixabay.com/service/license-summary/",
    "其他": "",
}
MAX_FILE = 200 * 10**6
MAX_ZIP_TOTAL = 10**9
MAX_ZIP_FILES = 500
MAX_RATIO = 100
MAX_SECONDS = 600


class Rejected(Exception):
    pass


# ── 音效庫 ──
def load() -> list:
    try:
        return json.loads(CATALOG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save(items: list):
    LIB.mkdir(parents=True, exist_ok=True)
    tmp = CATALOG.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(CATALOG)


def find(sid: str):
    for e in load():
        if e["id"] == sid:
            return e
    return None


def path_of(sid: str):
    e = find(sid)
    if not e:
        return None
    p = (LIB / e["file"]).resolve()
    return p if p.is_relative_to(LIB.resolve()) and p.exists() else None


def _db(fn, *a):
    try:
        import db
        getattr(db, fn)(*a)
    except Exception:
        pass


def sha256(p: Path) -> str:
    return scan.sha256_of(p)


def slug(s: str) -> str:
    """檔名與 id 用的英數字串（中文名稱另外存在 name）。"""
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:40]


# ── 驗證 ──
def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:stream_disposition=attached_pic"
                        ":format=duration", "-of", "json", str(path)], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        d = {}
    streams = d.get("streams") or []
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    other = [s for s in streams if s.get("codec_type") != "audio"
             and not (s.get("codec_type") == "video" and (s.get("disposition") or {}).get("attached_pic"))]
    try:
        dur = float((d.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0.0
    return {"audio": len(audio), "other": len(other), "duration": dur}


def sanitize(src: Path, dest: Path):
    """重新編碼成乾淨的 WAV：只留第一條音軌、清除中繼資料與封面。"""
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-map_metadata", "-1",
                        "-map_chapters", "-1", "-fflags", "+bitexact", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
                        str(dest)], capture_output=True, text=True)
    if r.returncode != 0 or not dest.exists():
        raise Rejected("無法轉檔：" + (r.stderr.strip().splitlines() or ["格式錯誤"])[-1])


def check_scan(path: Path, what: str):
    res = scan.scan_file(path, source="sfx", kind="sfx")
    if res.status == "infected":
        raise Rejected(f"{what}偵測到病毒（{res.detail}）")
    if res.status == "error":
        raise Rejected(f"{what}無法掃毒：{res.detail}")
    return res


def safe_extract(zpath: Path, dest: Path) -> tuple:
    """回傳（音訊檔清單, 授權文字）。"""
    try:
        z = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise Rejected("不是正常的 zip 檔")
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_FILES * 4:
            raise Rejected(f"壓縮檔裡的檔案太多（{len(infos)} 個）")
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if total > MAX_ZIP_TOTAL:
            raise Rejected(f"解壓縮後太大（{total / 1e9:.1f} GB）")
        if total / packed > MAX_RATIO:
            raise Rejected("壓縮比異常（可能是壓縮炸彈）")
        lic, files = [], []
        for i in infos:
            name = i.filename.replace("\\", "/")
            if i.is_dir():
                continue
            if name.startswith("/") or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name):
                raise Rejected(f"壓縮檔裡有不安全的路徑：{name}")
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # 捷徑不跟隨
            base = name.rsplit("/", 1)[-1]
            if base.startswith("._") or "__MACOSX" in name:
                continue
            if LICENSE_NAMES.search(base) and i.file_size < 200_000:
                lic.append(z.read(i).decode("utf-8", "replace"))
                continue
            if Path(base).suffix.lower() not in AUDIO_EXT:
                continue
            if i.file_size > MAX_FILE:
                raise Rejected(f"{base} 太大")
            if len(files) >= MAX_ZIP_FILES:
                break
            out = dest / f"{len(files):04d}{Path(base).suffix.lower()}"
            with z.open(i) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f, 1 << 20)
            files.append((out, name))
    return files, "\n".join(lic)


def detect_license(text: str) -> str:
    return "CC0-1.0" if CC0_WORDS.search(text or "") else ""


def add_files(src: Path, license: str = "", source: str = "", origin_url: str = "", author: str = "",
              category: str = "", name: str = "", scanned: bool = False, sid: str = "") -> list:
    """驗證並加入音效庫，回傳新增的項目。src 可以是音訊檔或 zip。"""
    src = Path(src)
    if not src.is_file():
        raise Rejected(f"找不到檔案：{src}")
    if src.stat().st_size > (MAX_ZIP_TOTAL if src.suffix.lower() == ".zip" else MAX_FILE):
        raise Rejected("檔案太大")
    if license and license not in LICENSES:
        raise Rejected("授權要是：" + "、".join(LICENSES))
    res = None if scanned else check_scan(src, "")
    added = []
    with tempfile.TemporaryDirectory(dir=_tmp_root()) as tmpd:
        tmp = Path(tmpd)
        if src.suffix.lower() == ".zip":
            files, lic_text = safe_extract(src, tmp)
            if not files:
                raise Rejected("壓縮檔裡沒有音效檔")
            found = detect_license(lic_text)
            if not license:
                if not found:
                    raise Rejected("壓縮檔裡找不到 CC0 授權說明（License.txt）；確定可以使用的話請指定 --license")
                license = found
            pack = category or src.stem
        else:
            if src.suffix.lower() not in AUDIO_EXT:
                raise Rejected("只能匯入音訊檔（wav、mp3、ogg、flac、m4a…）或 zip")
            if not license:
                raise Rejected("請指定授權（--license），例如 CC0-1.0、自製、自有授權")
            files, pack = [(src, src.name)], category or "匯入"
        items = load()
        known = {e["sha256_original"]: e for e in items}
        skips = []

        def skip(msg):
            skips.append(msg)
            print("略過 " + msg, file=sys.stderr)
        for f, orig in files:
            info = probe(f)
            label = orig.rsplit("/", 1)[-1]
            if not info["audio"]:
                skip(f"{label}：不是音訊檔")
                continue
            if info["other"]:
                skip(f"{label}：含有影像或其他資料串流，不是單純的音效")
                continue
            if not 0 < info["duration"] <= MAX_SECONDS:
                skip(f"{label}：長度 {info['duration']:.0f} 秒（上限 {MAX_SECONDS} 秒）")
                continue
            h0 = sha256(f)
            if h0 in known:
                skip(f"{label}：已經在音效庫裡（{known[h0]['name']}）")
                continue
            nm = name if (name and len(files) == 1) else Path(label).stem
            eid = sid if (sid and len(files) == 1) else "-".join(x for x in (slug(pack), slug(nm), h0[:8]) if x)
            LIB.mkdir(parents=True, exist_ok=True)
            dest = LIB / f"{eid}.wav"
            sanitize(f, dest)
            e = {"id": eid, "name": nm.replace("_", " "), "category": pack, "license": license,
                 "license_url": LICENSES.get(license, ""), "source": source or "使用者匯入", "origin_url": origin_url,
                 "author": author, "sha256_original": h0, "sha256": sha256(dest), "duration": round(probe(dest)["duration"], 3),
                 "file": dest.name, "path": str(dest.relative_to(ROOT)) if dest.is_relative_to(ROOT) else str(dest),
                 "scan_status": (res.status if res else "clean"), "added_at": time.time(),
                 "checks": ["掃毒", "格式檢查", "重新轉檔去除中繼資料", "授權：" + license]}
            items.append(e)
            known[h0] = e
            added.append(e)
            _db("upsert_sfx", e)
        save(items)
    if not added and skips:
        raise Rejected(skips[0] if len(skips) == 1 else f"{len(skips)} 個檔案都沒有通過：{skips[0]}…")
    return added


def _tmp_root():
    d = ROOT / "data" / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── 內建音效（ffmpeg 合成）──
BUILTIN = [
    ("whoosh", "咻（換頁）", "換頁", "anoisesrc=d=0.7:c=pink:a=0.7:r=48000,bandpass=f=1400:width_type=h:w=1800,volume=3,"
     "afade=t=in:d=0.3:curve=qsin,afade=t=out:st=0.3:d=0.4:curve=qsin"),
    ("swipe", "刷（輕換頁）", "換頁", "anoisesrc=d=0.35:c=white:a=0.4:r=48000,highpass=f=2500,"
     "afade=t=in:d=0.12,afade=t=out:st=0.12:d=0.23"),
    ("ding", "叮（重點）", "提示", "aevalsrc='0.6*sin(2*PI*1318.5*t)*exp(-3.5*t)+0.25*sin(2*PI*2637*t)*exp(-6*t)':d=1.4:s=48000"),
    ("chime", "雙音提示", "提示", "aevalsrc='0.5*sin(2*PI*880*t)*exp(-5*t)*lt(t,0.18)"
     "+0.5*sin(2*PI*1318.5*(t-0.18))*exp(-4*(t-0.18))*gte(t,0.18)':d=1.2:s=48000"),
    ("click", "點擊", "介面", "aevalsrc='0.8*sin(2*PI*2200*t)*exp(-120*t)':d=0.06:s=48000"),
    ("pop", "啵", "介面", "aevalsrc='0.7*sin(2*PI*(300*t+2500*t*t))*exp(-22*t)':d=0.2:s=48000"),
    ("rise", "上升（片頭）", "片頭", "aevalsrc='0.45*sin(2*PI*(150*t+180*t*t))*(t/1.8)*(1-exp(-30*(1.8-t)))':d=1.8:s=48000"),
    ("impact", "重擊（片頭）", "片頭", "aevalsrc='0.9*sin(2*PI*52*t)*exp(-4*t)+0.4*sin(2*PI*104*t)*exp(-9*t)':d=1.5:s=48000"),
]


def make_builtin() -> list:
    added = []
    with tempfile.TemporaryDirectory(dir=_tmp_root()) as tmpd:
        for key, nm, cat, expr in BUILTIN:
            if any(e.get("builtin") == key for e in load()):
                continue
            raw = Path(tmpd) / f"{key}.wav"
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", expr,
                                "-af", "aformat=channel_layouts=stereo,alimiter=limit=0.89",
                                "-ar", "48000", "-c:a", "pcm_s16le", str(raw)], capture_output=True, text=True)
            if r.returncode != 0:
                raise Rejected(f"內建音效 {key} 產生失敗：{r.stderr.strip()[-200:]}")
            new = add_files(raw, license="CC0-1.0", source="內建（ffmpeg 合成）", author="Edit-video",
                            category=cat, name=nm, scanned=True, sid="builtin-" + key)
            items = load()
            for e in items:
                if new and e["id"] == new[0]["id"]:
                    e["builtin"] = key
                    e["checks"] = ["本機合成，不經網路", "授權：CC0-1.0"]
            save(items)
            added += new
    return added


# ── Freesound（CC0）──
FREESOUND_HOSTS = ("freesound.org", "cdn.freesound.org")


def freesound(query: str, n: int = 5) -> list:
    import secrets_store
    import urllib.parse
    key = secrets_store.get("freesound")
    if not key:
        raise Rejected("還沒有 Freesound API 金鑰：到 https://freesound.org/apiv2/apply 申請，再到網頁介面的「設定」填入")
    params = {"query": query, "filter": 'license:"Creative Commons 0"', "page_size": str(min(max(n, 1), 30)),
              "fields": "id,name,license,username,url,duration,previews"}
    data = json.loads(secrets_store.fetch("freesound", "https://freesound.org/apiv2/search/text/?" +
                                          urllib.parse.urlencode(params)))
    added = []
    with tempfile.TemporaryDirectory(dir=_tmp_root()) as tmpd:
        for r in data.get("results", [])[:n]:
            if "publicdomain/zero" not in (r.get("license") or ""):
                print(f"略過 {r.get('name')}：不是 CC0", file=sys.stderr)
                continue
            if float(r.get("duration") or 0) > MAX_SECONDS:
                continue
            url = (r.get("previews") or {}).get("preview-hq-mp3", "")
            f = Path(tmpd) / f"fs{int(r['id'])}.mp3"
            f.write_bytes(secrets_store.fetch("freesound", url, binary=True, max_bytes=MAX_FILE))
            try:
                added += add_files(f, license="CC0-1.0", source="Freesound", origin_url=r.get("url", ""),
                                   author=r.get("username", ""), category="freesound-" + slug(query),
                                   name=Path(r.get("name") or "freesound").stem)
            except Rejected as e:
                print(f"略過 {r.get('name')}：{e}", file=sys.stderr)
    return added


def remove(sid: str):
    items = load()
    e = next((x for x in items if x["id"] == sid), None)
    if not e:
        raise Rejected("找不到這個音效")
    (LIB / e["file"]).unlink(missing_ok=True)
    save([x for x in items if x["id"] != sid])
    _db("delete_sfx", sid)


# ── 換頁時間（給 pipeline 的換頁音效）──
def slide_change_times(path: Path, cut_map: Path = None) -> list:
    rows, last_page = [], None
    for raw in path.read_text(encoding="utf-8").splitlines():
        body = raw.split("#", 1)[0].split()
        if not body:
            continue
        try:
            t = 0.0
            for p in body[0].split(":"):
                t = t * 60 + float(p)
        except ValueError:
            continue
        page = body[1] if len(body) > 1 else "+"
        if t > 0.05 and page != last_page:
            rows.append(t)
        last_page = page
    if cut_map:
        from srt_remap import load_chunks, make_mapper
        chunks = load_chunks(cut_map)
        f, _ = make_mapper(chunks)
        keep = []
        for t in rows:
            # 換頁點落在被剪掉的地方時，音效放在下一段的開頭
            keep.append(f(t))
        rows = keep
    out = []
    for t in rows:
        if not out or t - out[-1] > 0.5:  # 太靠近的合併
            out.append(t)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="音效庫（驗證後才收）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("builtin")
    p = sub.add_parser("import")
    p.add_argument("file", type=Path)
    for o in ("license", "source", "origin-url", "author", "category", "name"):
        p.add_argument("--" + o, default="")
    p = sub.add_parser("freesound")
    p.add_argument("query")
    p.add_argument("-n", type=int, default=5)
    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("remove")
    p.add_argument("id")
    p = sub.add_parser("times")
    p.add_argument("slide_times", type=Path)
    p.add_argument("--cut-map", type=Path)
    a = ap.parse_args()
    try:
        if a.cmd == "builtin":
            new = make_builtin()
            print(f"內建音效：新增 {len(new)} 個，音效庫共 {len(load())} 個", file=sys.stderr)
        elif a.cmd == "import":
            new = add_files(a.file, license=a.license, source=a.source, origin_url=a.origin_url, author=a.author,
                            category=a.category, name=a.name)
            for e in new:
                print(f"已加入：{e['id']}（{e['license']}，{e['duration']:.1f} 秒）", file=sys.stderr)
            print(f"新增 {len(new)} 個音效", file=sys.stderr)
        elif a.cmd == "freesound":
            new = freesound(a.query, a.n)
            print(f"從 Freesound 新增 {len(new)} 個 CC0 音效", file=sys.stderr)
        elif a.cmd == "list":
            items = load()
            if a.json:
                print(json.dumps(items, ensure_ascii=False, indent=1))
            for e in items if not a.json else []:
                print(f"{e['id']:<44} {e['category']:<10} {e['license']:<8} {e['duration']:5.1f}s  {e['name']}")
        elif a.cmd == "remove":
            remove(a.id)
        elif a.cmd == "times":
            print(" ".join(f"{t:.3f}" for t in slide_change_times(a.slide_times, a.cut_map)))
    except Rejected as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
