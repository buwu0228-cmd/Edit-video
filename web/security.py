"""網頁介面的安全措施：上傳掃毒（ClamAV）與連線檢查。

掃毒：
  檔案先收到隔離區（input/.quarantine/），用 ClamAV 掃過才搬到 input/web/。
  掃毒本身在 scripts/scan.py（剪片流程、音效匯入共用），這裡只是轉接。

連線檢查（程式層的防火牆）：
  只接受本機（127.0.0.1／::1）連線；Host 標頭必須是本機名稱（防 DNS rebinding）；
  會改資料的請求必須帶 X-Edit-Video 標頭且來源是自己（防其他網站透過瀏覽器偷呼叫，CSRF）。
"""
import ipaddress
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from scan import ScanResult, db_info, scan_file, scan_mode, scanner_available, signature_version  # noqa: E402,F401

LOCAL_NAMES = {"127.0.0.1", "localhost", "::1", "[::1]"}


# ── 連線檢查 ──
def is_local_ip(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr.split("%")[0]).is_loopback
    except ValueError:
        return False


def host_ok(host_header: str, port: int) -> bool:
    if not host_header:
        return False
    m = re.fullmatch(r"(\[[^\]]+\]|[^:]+)(?::(\d+))?", host_header.strip().lower())
    if not m:
        return False
    name, p = m.group(1), m.group(2)
    return name in LOCAL_NAMES and (p is None or int(p) == port)


def origin_ok(origin: str, port: int) -> bool:
    """沒有 Origin（curl、同源的舊瀏覽器）或來源是本機這個埠才接受。"""
    if not origin:
        return True
    m = re.fullmatch(r"https?://(\[[^\]]+\]|[^:/]+)(?::(\d+))?/?", origin.strip().lower())
    return bool(m) and m.group(1) in LOCAL_NAMES and int(m.group(2) or 80) == port


SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
                               "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def port_exposed(port: int) -> tuple:
    """這台電腦的區域網路位址連得到 port 嗎？連得到＝服務在監聽所有網路介面（其他電腦也可能連得到）。"""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
            u.connect(("192.0.2.1", 9))    # UDP connect 不會送出封包，只用來找出對外的網路介面
            ip = u.getsockname()[0]
    except OSError:
        return "", False
    if ip.startswith("127.") or ip == "0.0.0.0":
        return "", False
    try:
        socket.create_connection((ip, port), timeout=0.3).close()
        return ip, True
    except OSError:
        return ip, False


def os_firewall() -> dict:
    """作業系統防火牆的狀態（只讀取，不更改設定）。"""
    import platform
    import shutil
    import subprocess

    def run(cmd):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            return r.returncode, (r.stdout + r.stderr).strip()
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""

    if platform.system() == "Darwin":
        fw = "/usr/libexec/ApplicationFirewall/socketfilterfw"
        _, out = run([fw, "--getglobalstate"])
        _, stealth = run([fw, "--getstealthmode"])
        on = "enabled" in out.lower() or "state = 1" in out
        return {"name": "macOS 防火牆", "state": "on" if on else ("off" if out else "unknown"),
                "detail": out + ("；隱身模式開啟" if "enabled" in stealth.lower() else ""),
                "hint": "" if on else "系統設定 → 網路 → 防火牆 → 開啟（建議同時開「隱身模式」）"}
    if shutil.which("ufw"):
        code, out = run(["ufw", "status"])
        if code == 0:
            on = "status: active" in out.lower()
            return {"name": "ufw", "state": "on" if on else "off", "detail": out.splitlines()[0] if out else "",
                    "hint": "" if on else "sudo ufw default deny incoming && sudo ufw enable"}
    if shutil.which("firewall-cmd"):
        code, out = run(["firewall-cmd", "--state"])
        return {"name": "firewalld", "state": "on" if out == "running" else "off", "detail": out,
                "hint": "" if out == "running" else "sudo systemctl enable --now firewalld"}
    if platform.system() == "Windows":
        _, out = run(["netsh", "advfirewall", "show", "allprofiles", "state"])
        on = "ON" in out
        return {"name": "Windows 防火牆", "state": "on" if on else "unknown", "detail": "", "hint": ""}
    return {"name": "作業系統防火牆", "state": "unknown", "detail": "無法偵測（沒有 ufw／firewalld，或需要系統管理員權限）",
            "hint": "Linux：sudo apt install ufw && sudo ufw default deny incoming && sudo ufw enable"}
