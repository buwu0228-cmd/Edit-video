#!/usr/bin/env python3
"""產生測試用的 16:9 PDF 簡報：每頁一個底色和「Slide N」文字。

用法：python3 tests/make_pdf.py <輸出.pdf> [頁數] [標題1,標題2,…]
底色依序為紅、綠、藍、黃…，測試會量測畫面顏色來確認換頁時間。
"""
import sys

COLORS = [(1, 0, 0), (0, 0.8, 0), (0, 0, 1), (1, 1, 0), (1, 0, 1), (0, 1, 1)]


def make(path: str, pages: int, titles=()) -> None:
    W, H = 960, 540
    objs = []  # 物件內容（編號從 1 開始）

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    pages_id = len(objs) + 1 + 2 * pages + 1  # 先算好 Pages 物件的編號
    kids = []
    for i in range(pages):
        r, g, b = COLORS[i % len(COLORS)]
        stream = (f"{r} {g} {b} rg 0 0 {W} {H} re f "
                  f"1 1 1 rg BT /F1 96 Tf 250 230 Td (Slide {i + 1}) Tj ET")
        if i < len(titles):  # 英文標題（給自動換頁測試比對用）
            stream += f" 1 1 1 rg BT /F1 40 Tf 120 130 Td ({titles[i]}) Tj ET"
        stream = stream.encode()
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
            b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (pages_id, W, H, content, font)))
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    assert add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids), pages)) == pages_id

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, xref)
    with open(path, "wb") as f:
        f.write(out)


if __name__ == "__main__":
    make(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3,
         sys.argv[3].split(",") if len(sys.argv) > 3 else ())
