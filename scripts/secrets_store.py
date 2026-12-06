#!/usr/bin/env python3
"""金鑰保管：API 金鑰只存在這台電腦，只送到該服務自己的網址。

存放位置：.secrets/keys.json（資料夾權限 700、檔案 600，已列在 .gitignore，不會進版控或上傳）。
每把金鑰綁定允許的主機（例如 Freesound 只能送到 freesound.org），送到其他地方會被拒絕；
網頁介面只顯示遮罩後的金鑰（前 4 碼）。

用法：
    python3 scripts/secrets_store.py set freesound      # 會提示輸入（不會留在指令歷史）
    python3 scripts/secrets_store.py list
    python3 scripts/secrets_store.py delete freesound
"""
import getpass
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / ".secrets"
FILE = DIR / "keys.json"

# 金鑰名稱 → 說明、允許送去的主機、放在哪個 HTTP 標頭
KEYS = {
    "freesound": {"label": "Freesound API 金鑰（下載 CC0 音效）", "hosts": ("freesound.org", "cdn.freesound.org"),
                  "header": ("Authorization", "Token {}"), "apply": "https://freesound.org/apiv2/apply"},
}


def _load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict):
    DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(DIR, 0o700)
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, FILE)
    os.chmod(FILE, 0o600)


def get(name: str) -> str:
    env = os.environ.get(name.upper() + "_API_KEY")
    return env or _load().get(name, "")


def set_key(name: str, value: str):
    if name not in KEYS:
        raise ValueError("不認得的金鑰：" + name)
    value = value.strip()
    if not value or len(value) > 512 or any(c.isspace() for c in value):
        raise ValueError("金鑰格式不正確")
    d = _load()
    d[name] = value
    _save(d)


def delete(name: str):
    d = _load()
    d.pop(name, None)
    _save(d)


def mask(v: str) -> str:
    return (v[:4] + "…" + "•" * 6) if v else ""


def listing() -> list:
    d = _load()
    return [{"name": k, "label": v["label"], "hosts": list(v["hosts"]), "apply": v["apply"],
             "set": bool(d.get(k) or os.environ.get(k.upper() + "_API_KEY")), "masked": mask(get(k))}
            for k, v in KEYS.items()]


def perms_ok() -> bool:
    if not FILE.exists():
        return True
    return (FILE.stat().st_mode & 0o077) == 0 and (DIR.stat().st_mode & 0o077) == 0


def fetch(name: str, url: str, binary: bool = False, max_bytes: int = 20 * 10**6, timeout: int = 30):
    """帶金鑰的 HTTPS 請求；只允許該金鑰綁定的主機，轉址到其他主機會被拒絕。"""
    spec = KEYS[name]

    def allowed(u: str) -> bool:
        p = urlparse(u)
        return p.scheme == "https" and (p.hostname or "") in spec["hosts"]

    if not allowed(url):
        raise PermissionError(f"金鑰「{name}」只能用 HTTPS 送到 {'、'.join(spec['hosts'])}，拒絕送到 {url[:80]}")

    class NoForeignRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not allowed(newurl):
                raise PermissionError(f"拒絕轉址到 {urlparse(newurl).hostname}（金鑰不能外流）")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    hk, hv = spec["header"]
    req = urllib.request.Request(url, headers={hk: hv.format(get(name)), "User-Agent": "edit-video"})
    opener = urllib.request.build_opener(NoForeignRedirect)
    with opener.open(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("下載的檔案太大")
    return data if binary else data.decode("utf-8")


def main() -> int:
    a = sys.argv[1:]
    try:
        if a[:1] == ["set"] and len(a) == 2:
            set_key(a[1], getpass.getpass(f"{KEYS.get(a[1], {}).get('label', a[1])}："))
            print("已儲存在 .secrets/keys.json（只在這台電腦）")
        elif a[:1] == ["delete"] and len(a) == 2:
            delete(a[1])
            print("已刪除")
        elif a[:1] == ["list"]:
            for k in listing():
                print(f"{k['name']:<12} {'已設定 ' + k['masked'] if k['set'] else '未設定':<16} 只送到：{'、'.join(k['hosts'])}")
        else:
            print(__doc__.strip())
            return 1
    except ValueError as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
