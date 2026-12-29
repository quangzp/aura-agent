#!/usr/bin/env python3
"""Đọc chữ của nhiều tệp trong một lần: python3 doc.py TỆP_HOẶC_THƯ_MỤC... (chỉ đọc, không sửa tệp nào)."""
import email.policy
import gzip
import html.parser
import os
import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

LUU = "/tmp/doc_chu"
MOI_TEP, TONG = 1500, 7000
ANH = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff")


def giai_ma(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if b"\0" in data[:4096]:
            return "[tệp nhị phân, không đọc được chữ]"
        return "[không phải UTF-8, đọc tạm bằng cp1258]\n" + data.decode("cp1258", "replace")


class LayChu(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.bo = [], 0

    def handle_starttag(self, tag, attrs):
        self.bo += tag in ("script", "style")
        self.out.append(" | " if tag in ("td", "th") else "\n" if tag in ("p", "div", "br", "tr", "li", "h1", "h2", "h3") else "")

    def handle_endtag(self, tag):
        self.bo -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.bo:
            self.out.append(data)


def chu_html(text):
    p = LayChu()
    p.feed(text)
    return re.sub(r"\s*\n\s*", "\n", "".join(p.out)).strip()


def chu_xlsx(path):
    import openpyxl

    gia_tri = openpyxl.load_workbook(path, data_only=True)
    cong_thuc = openpyxl.load_workbook(path)
    out = []
    for ws in cong_thuc.worksheets:
        wv = gia_tri[ws.title]
        an = "" if ws.sheet_state == "visible" else ", SHEET ẨN"
        gop = f", ô gộp: {', '.join(map(str, list(ws.merged_cells.ranges)[:8]))}" if ws.merged_cells.ranges else ""
        out.append(f"## Sheet {ws.title!r} ({ws.dimensions}{an}{gop})")
        for row in ws.iter_rows():
            o = []
            for c in row:
                if c.value is None:
                    o.append("")
                    continue
                v = wv[c.coordinate].value
                s = str(c.value) if v is None else str(v)
                if isinstance(c.value, str) and c.value.startswith("=") and v is not None:
                    s += f" {{{c.value}}}"
                if c.font and c.font.strike:
                    s += " [gạch ngang]"
                if c.comment:
                    s += f" [ghi chú: {c.comment.text.strip()}]"
                o.append(s)
            if any(o):
                an = " [dòng ẩn]" if ws.row_dimensions[row[0].row].hidden else ""
                out.append(f"{row[0].row}{an}: " + " | ".join(o).rstrip(" |"))
    return "\n".join(out)


def chu_docx(path):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def doan(p):
        s = ""
        for r in p.iter(w + "r"):
            chu = "".join(t.text or "" for t in r.findall(w + "t"))
            gach = r.find(f"{w}rPr/{w}strike")
            s += f"{chu} [gạch ngang]" if chu.strip() and gach is not None and gach.get(w + "val") not in ("0", "false") else chu
        return s

    out = []
    with zipfile.ZipFile(path) as z:
        ten = [n for n in z.namelist() if re.fullmatch(r"word/(document|header\d*|footer\d*|footnotes|comments)\.xml", n)]
        for n in sorted(ten, key=lambda n: n != "word/document.xml"):
            root = ET.fromstring(z.read(n))
            if n != "word/document.xml":
                out.append(f"## {n}")
            trong_bang = {id(p) for t in root.iter(w + "tbl") for p in t.iter(w + "p")}
            for el in root.iter():
                if el.tag == w + "tr":
                    out.append(" | ".join(" ".join(doan(p) for p in c.iter(w + "p")) for c in el.iter(w + "tc")))
                elif el.tag == w + "p" and id(el) not in trong_bang:
                    out.append(doan(el))
    return "\n".join(s for s in out if s.strip())


def chu_eml(path):
    with open(path, "rb") as f:
        m = email.message_from_binary_file(f, policy=email.policy.default)
    out = [f"{k}: {m[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if m[k]]
    body = m.get_body(preferencelist=("plain", "html"))
    if body is not None:
        text = body.get_content()
        out.append(chu_html(text) if body.get_content_type() == "text/html" else text)
    out += [f"[đính kèm: {a.get_filename()}]" for a in m.iter_attachments()]
    return "\n".join(out)


def doc(path):
    low = path.lower()
    if low.endswith(ANH):
        return "[ảnh: xem bằng công cụ view_image]"
    if low.endswith(".pdf"):
        text = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True).stdout.decode("utf-8", "replace")
        trang = text.split("\f")[:-1]
        trong = [str(i) for i, t in enumerate(trang, 1) if len(t.strip()) < 20]
        note = f"[trang {', '.join(trong)} là ảnh: đọc bằng công cụ read_document]\n" if trong or not trang else ""
        return note + "\n".join(f"-- trang {i}\n{t.strip()}" for i, t in enumerate(trang, 1) if str(i) not in trong)
    if low.endswith((".xlsx", ".xlsm")):
        return chu_xlsx(path)
    if low.endswith(".docx"):
        return chu_docx(path)
    if low.endswith(".eml"):
        return chu_eml(path)
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            return "\n".join(f"{i.filename} ({i.file_size} byte)" for i in z.infolist())
    with (gzip.open if low.endswith(".gz") else open)(path, "rb") as f:
        text = giai_ma(f.read())
    return chu_html(text) if low.endswith((".html", ".htm")) else text


def luu_chu(p, text):
    """Lưu chữ của tệp vào LUU, trả về đường dẫn bản lưu."""
    luu = os.path.join(LUU, re.sub(r"[^\w.-]+", "_", p).strip("_") + ".txt")
    with open(luu, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    return luu


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    tep = []
    for p in sys.argv[1:]:
        if os.path.isdir(p):
            tep += sorted(os.path.join(r, n) for r, _, ns in os.walk(p) for n in ns)
        elif os.path.exists(p):
            tep.append(p)
        else:
            print(f"=== {p}: không tồn tại")
    os.makedirs(LUU, exist_ok=True)
    da_in, con_lai = 0, []
    for p in tep:
        try:
            text = doc(p).strip()
        except Exception as e:
            text = f"[không đọc được: {type(e).__name__}: {e}]"
        luu = luu_chu(p, text)
        gioi_han = MOI_TEP if len(tep) > 1 else TONG
        if da_in >= TONG:
            con_lai.append(p)
            continue
        cat = f"\n[còn {len(text) - gioi_han} ký tự, xem đủ ở {luu}]" if len(text) > gioi_han else ""
        khoi = f"=== {p} ({os.path.getsize(p)} byte)\n{text[:gioi_han]}{cat}\n"
        print(khoi)
        da_in += len(khoi)
    if con_lai:
        print(f"[chưa in {len(con_lai)} tệp vì dài, từ {con_lai[0]}; chữ của mọi tệp đã lưu trong {LUU}/]")
    elif len(tep) > 1:
        print(f"[{len(tep)} tệp; chữ của từng tệp lưu trong {LUU}/]")


if __name__ == "__main__":
    main()
