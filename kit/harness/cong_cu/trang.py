#!/usr/bin/env python3
"""Đọc trang web thành chữ và bảng: python3 trang.py [--het] URL...
--het: lấy đủ mọi trang của bảng có phân trang, lưu ra tệp TSV. Chỉ đọc (GET), tự gửi cookie trong /app/.session."""
import html.parser
import os
import re
import sys
import urllib.error
import urllib.parse as up
import urllib.request

LUU = "/tmp/trang"
MAX_TRANG = 200
MAX_O = 15
MAX_IN = 5500  # một lượt shell chỉ trả về khoảng 8.000 ký tự
KHOI = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "form", "section", "dt", "dd", "pre", "label", "tr"}


class Trang(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tieu_de, self.muc, self.bang, self.form, self.link = "", [], [], [], []
        self.chu, self.o, self.hang, self.a, self.sel, self.opt = [], None, None, None, None, None
        self.trong_bang, self.bo, self.trong_title, self.nhap = 0, 0, False, None

    def ghi(self, s):
        if self.opt is not None:
            self.opt[1] += s
        elif self.o is not None:
            self.o.append(s)
        else:
            self.chu.append(s)

    def xuong_dong(self):
        s = re.sub(r"\s+", " ", "".join(self.chu)).strip()
        self.chu = []
        if s:
            self.muc.append(s)

    def truong(self, ten, gia_tri, them=""):
        if not self.form:
            self.form.append(("", "", []))
        self.form[-1][2].append((ten, gia_tri, them))

    def handle_starttag(self, tag, attrs):
        d = {k: v or "" for k, v in attrs}
        if tag in ("script", "style"):
            self.bo += 1
        elif tag == "title":
            self.trong_title = True
        elif tag == "table":
            self.xuong_dong()
            self.trong_bang += 1
            self.bang.append([])
            self.muc.append(self.bang[-1])
        elif tag == "tr" and self.trong_bang:
            self.hang = []
            self.bang[-1].append(self.hang)
        elif tag in ("td", "th") and self.hang is not None:
            self.o = []
            self.hang.append(self.o)
        elif tag == "a" and d.get("href"):
            self.ghi(" ")
            self.a = [d["href"], len(self.o if self.o is not None else self.chu)]
        elif tag == "form":
            self.form.append((d.get("method", "get").upper(), d.get("action", ""), []))
        elif tag == "input":
            kieu = d.get("type", "text")
            if kieu in ("checkbox", "radio"):
                self.ghi(" [x]" if "checked" in d else " [ ]")
                self.truong(d.get("name", ""), d.get("value", "on"), kieu + (", đang chọn" if "checked" in d else ""))
            elif kieu in ("submit", "button"):
                self.ghi(f" <{d.get('value', '')}>")
                if d.get("name"):
                    self.truong(d["name"], d.get("value", ""), "nút")
            else:
                if kieu != "hidden":
                    self.ghi(f" [{d.get('value', '')}]")
                # Nói rõ ô nào tự điền, kẻo bị hiểu là chỉ được dùng giá trị của danh sách chọn bên cạnh.
                loai = "chỉ đọc" if "readonly" in d else "tự điền" if kieu == "text" else f"tự điền, {kieu}"
                self.truong(d.get("name", ""), d.get("value", ""), "ẩn" if kieu == "hidden" else loai)
        elif tag == "button":
            self.ghi(" ")
            if d.get("name"):
                self.truong(d["name"], d.get("value", ""), "nút")
        elif tag == "textarea":
            self.truong(d.get("name", ""), "", "tự điền, nhiều dòng")
        elif tag == "select":
            self.sel = [d.get("name", ""), []]
        elif tag == "option" and self.sel is not None:
            self.opt = [d.get("value"), "", "selected" in d]
            self.sel[1].append(self.opt)
        elif tag == "img":
            self.ghi(f" [ảnh {d.get('alt', '')} {d.get('src', '')}]")
        elif tag in KHOI:
            self.xuong_dong() if self.o is None else self.ghi(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.bo = max(0, self.bo - 1)
        elif tag == "title":
            self.trong_title = False
        elif tag == "table":
            self.trong_bang = max(0, self.trong_bang - 1)
            self.o = self.hang = None
        elif tag in ("td", "th"):
            self.o = None
        elif tag == "tr":
            self.hang = None
        elif tag == "a" and self.a:
            nguon = self.o if self.o is not None else self.chu
            self.link.append((re.sub(r"\s+", " ", "".join(nguon[self.a[1]:])).strip(), self.a[0], self.o is not None))
            self.a = None
        elif tag == "option":
            self.opt = None
        elif tag == "select" and self.sel is not None:
            ten, chon = self.sel
            self.opt = self.sel = None
            ds = [(v if v is not None else t.strip(), t.strip(), s) for v, t, s in chon]
            hien = next((x for x in ds if x[2]), ds[0] if ds else ("", "", True))
            self.ghi(f" [{hien[1] or hien[0]}]")
            self.truong(ten, hien[0], "chọn: " + ", ".join(v if v == t else f"{v} ({t})" for v, t, _ in ds[:20]))
        elif tag in KHOI and self.o is None:
            self.xuong_dong()

    def handle_data(self, data):
        if self.bo:
            return
        if self.trong_title:
            self.tieu_de += data
        else:
            self.ghi(data)


def cookie():
    try:
        with open("/app/.session", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def tai(url):
    req = urllib.request.Request(url, headers={"Cookie": cookie()} if cookie() else {})
    try:
        res = urllib.request.urlopen(req, timeout=20)
    except urllib.error.HTTPError as e:
        res = e
    with res:
        return res.status if hasattr(res, "status") else res.code, res.geturl(), res.headers.get_content_type(), res.read()


def phan_tich(data):
    t = Trang()
    t.feed(data.decode("utf-8", "replace"))
    t.xuong_dong()
    return t


def cac_hang(bang):
    return [[re.sub(r"\s+", " ", "".join(o)).strip() for o in h] for h in bang if h]


def trang_khac(url, t):
    """Các trang còn lại: liên kết chỉ khác địa chỉ hiện tại ở một tham số mang số, và chữ là số hoặc "sau"."""
    goc = up.urlsplit(url)
    q0 = dict(up.parse_qsl(goc.query, keep_blank_values=True))
    so = {}
    for chu, href, trong_o in t.link:
        u = up.urlsplit(up.urljoin(url, href))
        q = dict(up.parse_qsl(u.query, keep_blank_values=True))
        khac = [k for k in {*q, *q0} if q.get(k) != q0.get(k)]
        if u.path != goc.path or len(khac) != 1 or not q.get(khac[0], "").isdigit():
            continue
        if chu == q[khac[0]] or re.search(r"(?i)sau|tiếp|cuối|next|last|[»›>]", chu):
            so.setdefault(khac[0], set()).add(int(q[khac[0]]))
    if not so:
        return
    ten = max(so, key=lambda k: len(so[k]))
    for i in range(2, min(max(so[ten]), MAX_TRANG) + 1):
        q = {**q0, ten: str(i)}
        yield up.urlunsplit((goc.scheme, goc.netloc, goc.path, up.urlencode(q), ""))


def ten_luu(url, duoi):
    u = up.urlsplit(url)
    return os.path.join(LUU, (re.sub(r"\W+", "_", f"{u.path}_{u.query}").strip("_") or "trang") + duoi)


def in_trang(url, het, gioi_han):
    ma, that, kieu, data = tai(url)
    print(f"=== {that} (HTTP {ma})")
    if "html" not in kieu:
        ten = ten_luu(that, "")
        duoi = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "application/json": ".json"}.get(kieu, "")
        with open(ten + duoi, "wb") as f:
            f.write(data)
        print(f"{kieu}, đã lưu vào {ten + duoi}" + {".pdf": " (đọc bằng công cụ read_document)", ".png": " (xem bằng công cụ view_image)", ".jpg": " (xem bằng công cụ view_image)"}.get(duoi, ""))
        return
    t = phan_tich(data)
    if t.tieu_de.strip():
        print("#", t.tieu_de.strip())
    them = {}
    if het and t.bang:
        chinh = max(range(len(t.bang)), key=lambda i: len(t.bang[i]))
        hang = cac_hang(t.bang[chinh])
        n = 1
        for u in trang_khac(that, t):
            _, _, _, d = tai(u)
            b = phan_tich(d).bang
            moi = cac_hang(b[chinh]) if chinh < len(b) else []
            moi = moi[1:] if moi and moi[0] == hang[0] else moi
            if not moi:
                break
            # Dòng cuối giống hệt ở mọi trang (dòng nhập mới, chân bảng) chỉ giữ một lần.
            if len(hang) > 1 and moi[-1] == hang[-1]:
                cuoi = hang.pop()
                hang += [*moi[:-1], cuoi]
            else:
                hang += moi
            n += 1
        ten = ten_luu(that, ".tsv")
        with open(ten, "w", encoding="utf-8") as f:
            f.writelines("\t".join(h) + "\n" for h in hang)
        them[id(t.bang[chinh])] = (hang, f"[đủ {n} trang, {len(hang)} hàng kể cả tiêu đề, lưu ở {ten}]")
    than = []
    for m in t.muc:
        if isinstance(m, str):
            than.append(m)
            continue
        hang, ghi_chu = them.get(id(m), (cac_hang(m), ""))
        than += [" | ".join(h) for h in (hang[:6] if ghi_chu else hang)]
        if ghi_chu:
            than.append(ghi_chu)
    than = "\n".join(than)
    if len(than) > gioi_han:
        ten = ten_luu(that, ".txt")
        with open(ten, "w", encoding="utf-8") as f:
            f.write(than + "\n")
        dau = than[:gioi_han].rsplit("\n", 1)[0]
        dong, da_in = than.split("\n"), dau.count("\n") + 1
        # Cùng một mã có thể nằm ở nhiều bảng: chỉ ra dòng bắt đầu của từng mục để đọc đúng chỗ.
        muc = [f"dòng {i}: {d}" for i, d in enumerate(dong, 1) if i > da_in and " | " not in d and len(d) < 80][:15]
        than = f"{dau}\n[CÒN {len(dong) - da_in} DÒNG CHƯA IN, bạn chưa thấy phần này. Đủ chữ ở {ten}: xem bằng sed -n hoặc grep -n.{' Các mục chưa in: ' + '; '.join(muc) if muc else ''}]"
    print(than)
    trong_o = [x for x in t.link if x[2]]
    ngoai = [f"{c or '(ảnh)'} -> {h}" for c, h, o in t.link if not o and not c.isdigit()]
    if trong_o:
        mau = {}
        for c, h, _ in trong_o:
            mau.setdefault(re.sub(r"\d+", "N", h), f"{c} -> {h}")
        print("Liên kết trong bảng (mỗi dạng một ví dụ):", "; ".join(list(mau.values())[:8]))
    if ngoai:
        print("Liên kết:", "; ".join(dict.fromkeys(ngoai[:25])), "..." if len(ngoai) > 25 else "")
    # Tệp nằm trên trang web, không có sẵn trong container: in sẵn lệnh tải để khỏi đi tìm trong ổ đĩa.
    tep = dict.fromkeys(up.urljoin(that, h) for _, h, _ in t.link if re.search(r"(?i)\.(pdf|png|jpe?g|xlsx?|csv|docx?|xml|txt|zip)$", up.urlsplit(h).path))
    if tep:
        print("Tệp trên web, chưa có trong container; tải về bằng: python3 /tmp/cong_cu/trang.py " + " ".join(f"'{u}'" for u in list(tep)[:10]) + (f" ... còn {len(tep) - 10} tệp" if len(tep) > 10 else ""))
    for method, action, o in t.form:
        if o:
            ds = [f"{n}={v!r}" + (f" ({k})" if k else "") for n, v, k in o]
            print(f"Biểu mẫu {method} {action or '(trang này)'}: " + "; ".join(ds[:MAX_O]) + (f"; ... còn {len(ds) - MAX_O} ô" if len(ds) > MAX_O else ""))
    if not het and next(trang_khac(that, t), None):
        print("[Bảng có nhiều trang: thêm --het để lấy đủ]")
    print()


def main():
    url = [a for a in sys.argv[1:] if a != "--het"]
    if not url:
        sys.exit(__doc__)
    os.makedirs(LUU, exist_ok=True)
    for u in url:
        try:
            in_trang(u, "--het" in sys.argv, max(1000, MAX_IN // len(url)))
        except Exception as e:
            print(f"=== {u}: lỗi {type(e).__name__}: {e}")


main()
