#!/usr/bin/env python3
"""語法檢查：用「系統的 python3」執行的程式碼，只能用 Python 內建的模組。

numpy、opencv 這類第三方套件只裝在專案的 .venv 裡。系統的 python3 不一定有：
本機剛好裝過就會通過，到了 GitHub 的測試機才失敗（2026-12 就發生過一次）。

檢查 tests/*.sh 與 scripts/*.sh 裡的：
  python3 -c '程式碼'
  python3 - 參數 <<'PY' … PY
  python3 tests/某個檔案.py（只檢查 tests/ 裡的檔案）
用到第三方套件的請改成 .venv/bin/python。確定沒問題的，在 python3 那一行的行尾、
或程式碼裡（Python 註解）加上「# system-python: ok」可以略過，順便寫下原因。

用法：python3 tests/check_system_python.py [檔案…]（不給檔案就檢查 tests/*.sh 與 scripts/*.sh）
只用內建模組，GitHub 的語法檢查直接用系統 Python 執行。
"""
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OK_MARK = "# system-python: ok"
STDLIB = set(sys.stdlib_module_names) | {"__future__"}
CALL = re.compile(r"(?<![\w/.-])python3(?=\s)")


def quoted(text, i):
    """text[i] 是引號：回傳 (引號裡的內容, 結束位置)。"""
    q, j, out = text[i], i + 1, []
    while j < len(text):
        c = text[j]
        if q == '"' and c == "\\" and j + 1 < len(text):
            out.append(text[j + 1])
            j += 2
            continue
        if c == q:
            return "".join(out), j + 1
        out.append(c)
        j += 1
    return "".join(out), j


def snippets(path: Path):
    """找出這支 shell 腳本裡交給系統 python3 執行的程式碼 → [(行號, 程式碼, 說明)]"""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    out = []
    for m in CALL.finditer(text):
        lineno = text.count("\n", 0, m.start()) + 1
        line = lines[lineno - 1]
        before = line[: m.start() - (text.rfind("\n", 0, m.start()) + 1)]
        if OK_MARK in line or re.search(r"(^|\s)#", before):   # 標記略過、或是在註解裡
            continue
        rest = text[m.end():]
        if (c := re.match(r"\s+-c\s+(['\"])", rest)):
            code, _ = quoted(rest, c.start(1))
            if OK_MARK not in code:
                out.append((lineno, code, "python3 -c"))
        elif (h := re.match(r"\s+-\s[^\n]*?<<-?\s*['\"]?(\w+)['\"]?[^\n]*\n", rest)):
            body = rest[h.end():]
            end = re.search(rf"^\s*{h.group(1)}\s*$", body, re.M)
            body = body[: end.start()] if end else body
            if OK_MARK not in body:
                out.append((lineno, body, "python3 - <<"))
        elif (f := re.match(r"\s+([\w./-]+\.py)\b", rest)):
            p = ROOT / f.group(1)
            if f.group(1).startswith("tests/") and p.is_file():
                out.append((lineno, p.read_text(encoding="utf-8"), f"python3 {f.group(1)}"))
    return out


def imports(code: str):
    try:
        tree = ast.parse(code)
    except SyntaxError:   # 程式碼裡有 shell 變數（"$1"）等：改用逐行比對
        names = []
        for stmt in re.split(r"[;\n]", code):
            if (m := re.match(r"\s*import\s+([\w.,\s]+)", stmt)):
                names += [n.strip().split(" ")[0] for n in m.group(1).split(",")]
            elif (m := re.match(r"\s*from\s+([\w.]+)\s+import", stmt)):
                names.append(m.group(1))
        return {n.split(".")[0] for n in names if n}
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def main():
    files = [Path(a) for a in sys.argv[1:]] or sorted((ROOT / "tests").glob("*.sh")) + sorted((ROOT / "scripts").glob("*.sh"))
    bad = 0
    for f in files:
        for lineno, code, how in snippets(f):
            for mod in sorted(imports(code) - STDLIB):
                rel = f.resolve().relative_to(ROOT) if f.resolve().is_relative_to(ROOT) else f
                print(f"{rel}:{lineno}: 系統 Python（{how}）載入第三方套件「{mod}」，"
                      f"測試機上可能沒有 → 改用 .venv/bin/python（確定沒問題就加上「{OK_MARK}」並寫下原因）")
                bad += 1
    if bad:
        print(f"共 {bad} 處", file=sys.stderr)
        return 1
    print(f"系統 Python 只用到內建模組（檢查 {len(files)} 個檔案）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
