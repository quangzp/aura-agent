#!/usr/bin/env python3
"""Đọc trang web thành chữ và bảng: python3 trang.py [--het] URL...
--het: lấy đủ mọi trang của bảng có phân trang, lưu ra tệp TSV; API JSON phân trang (offset, page, next) thì gộp mọi trang vào một tệp JSON. Chỉ đọc (GET), tự gửi cookie trong /app/.session."""
import html.parser
import json
import os
import re
import sys
import urllib.error
import urllib.parse as up
import urllib.request

LUU = "/tmp/trang"
PHIEN = "/app/.session"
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
        self.js, self.ma, self.trong_js = [], [], False
        self.chon, self.vung = {}, False  # lựa chọn của từng ô chọn theo (số thứ tự biểu mẫu, tên ô)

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
            self.trong_js = tag == "script" and "json" not in d.get("type", "")
            if self.trong_js and d.get("src"):
                self.js.append(d["src"])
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
            kieu = d.get("type", "text").lower()
            if "disabled" in d:
                self.ghi(f" [{d.get('value', '')}]")
                self.truong(d.get("name", ""), d.get("value", ""), "bị khóa")
            elif kieu in ("checkbox", "radio"):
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
            self.truong(d.get("name", ""), "", "bị khóa" if "disabled" in d else "tự điền, nhiều dòng")
            self.vung = True
        elif tag == "select":
            self.sel = [d.get("name", ""), [], "disabled" in d]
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
            self.trong_js = False
        elif tag == "title":
            self.trong_title = False
        elif tag == "table":
            self.trong_bang = max(0, self.trong_bang - 1)
            self.o = self.hang = None
        elif tag in ("td", "th"):
            self.o = None
        elif tag == "tr":
            self.hang = None
        elif tag == "textarea":
            self.vung = False
        elif tag == "a" and self.a:
            nguon = self.o if self.o is not None else self.chu
            self.link.append((re.sub(r"\s+", " ", "".join(nguon[self.a[1]:])).strip(), self.a[0], self.o is not None))
            self.a = None
        elif tag == "option":
            self.opt = None
        elif tag == "select" and self.sel is not None:
            ten, chon, khoa_o = self.sel
            self.opt = self.sel = None
            ds = [(v if v is not None else t.strip(), t.strip(), s) for v, t, s in chon]
            hien = next((x for x in ds if x[2]), ds[0] if ds else ("", "", True))
            self.ghi(f" [{hien[1] or hien[0]}]")
            self.chon[max(0, len(self.form) - 1), ten] = [v for v, _, _ in ds]
            self.truong(ten, hien[0], "bị khóa" if khoa_o else "chọn: " + ", ".join(v if v == t else f"{v} ({t})" for v, t, _ in ds[:20]))
        elif tag in KHOI and self.o is None:
            self.xuong_dong()

    def handle_data(self, data):
        if self.bo:
            if self.trong_js and data.strip():
                self.ma.append(data)
            return
        if self.trong_title:
            self.tieu_de += data
        else:
            if self.vung:
                n, v, k = self.form[-1][2][-1]
                self.form[-1][2][-1] = (n, v + (data if v else data.removeprefix("\n")), k)
            self.ghi(data)


def cookie():
    try:
        with open(PHIEN, encoding="utf-8") as f:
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


_DS = ("items", "data", "results", "rows", "records", "list", "content")


def ds_json(obj):
    """Tên khóa và danh sách mục của một trang API JSON, hoặc (None, None)."""
    if isinstance(obj, dict):
        for k in _DS:
            if isinstance(obj.get(k), list):
                return k, obj[k]
        ds = [k for k, v in obj.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
        if len(ds) == 1:
            return ds[0], obj[ds[0]]
    return None, None


def _so(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else int(v) if isinstance(v, str) and v.isdigit() else None


def tong_json(obj):
    for k in ("total", "totalCount", "total_count", "count", "totalItems", "total_items"):
        if (n := _so(obj.get(k))) is not None:
            return n
    return None


def trang_sau_json(url, obj, da_lay):
    """Địa chỉ trang kế của API JSON theo các kiểu phân trang thường gặp; None khi hết."""
    goc = up.urlsplit(url)
    q = dict(up.parse_qsl(goc.query, keep_blank_values=True))

    def voi(**kv):
        return up.urlunsplit((goc.scheme, goc.netloc, goc.path, up.urlencode({**q, **{k: str(v) for k, v in kv.items()}}), ""))

    for k in ("next", "nextUrl", "next_url", "nextPage", "next_page"):
        v = obj.get(k)
        if isinstance(v, str) and v and not v.isdigit():
            return up.urljoin(url, v)
    for k in ("nextOffset", "next_offset"):
        if k in obj:
            n = _so(obj.get(k))
            return voi(offset=n) if n is not None else None
    for k in ("nextCursor", "next_cursor", "cursor"):
        v = obj.get(k)
        if isinstance(v, str) and v:
            return voi(cursor=v)
    for k in ("nextPage", "next_page"):
        if (n := _so(obj.get(k))) is not None:
            return voi(page=n)
    trang = _so(obj.get("page")) or _so(q.get("page"))
    so_trang = next((n for k in ("totalPages", "total_pages", "pages", "pageCount") if (n := _so(obj.get(k))) is not None), None)
    if trang and so_trang:
        return voi(page=trang + 1) if trang < so_trang else None
    tong = tong_json(obj)
    if tong is not None and da_lay < tong:
        if "offset" in obj or "offset" in q:
            return voi(offset=da_lay)
        if "skip" in obj or "skip" in q:
            return voi(skip=da_lay)
        if trang:
            return voi(page=trang + 1)
    return None


def het_json(url, obj, ten):
    """Gộp mọi trang của API JSON vào một tệp; trả về dòng báo cho agent."""
    khoa_ds, muc = ds_json(obj)
    muc, n, thay = list(muc), 1, {json.dumps(x, sort_keys=True, ensure_ascii=False) for x in muc}
    trang = obj
    while n < MAX_TRANG and (u := trang_sau_json(url, trang, len(muc))):
        ma, url, kieu, data = tai(u)
        try:
            trang = json.loads(data)
        except ValueError:
            break
        _, moi = ds_json(trang)
        moi = [x for x in moi or [] if json.dumps(x, sort_keys=True, ensure_ascii=False) not in thay]
        if ma != 200 or not moi:
            break
        thay.update(json.dumps(x, sort_keys=True, ensure_ascii=False) for x in moi)
        muc += moi
        n += 1
    tong = tong_json(obj)
    gop = {**obj, khoa_ds: muc}
    for k in ("nextOffset", "next_offset", "next", "nextUrl", "next_url", "nextCursor", "next_cursor", "nextPage", "next_page"):
        if k in gop:
            gop[k] = None
    with open(ten, "w", encoding="utf-8") as f:
        json.dump(gop, f, ensure_ascii=False)
    thieu = f" CHƯA ĐỦ: total={tong} nhưng chỉ lấy được {len(muc)} mục." if tong is not None and len(muc) < tong else ""
    return f"[đủ {n} trang, {len(muc)} mục trong '{khoa_ds}'" + (f" (total={tong})" if tong is not None else "") + f", lưu ở {ten}: lọc bằng script.{thieu}]"


def ten_luu(url, duoi):
    u = up.urlsplit(url)
    return os.path.join(LUU, (re.sub(r"\W+", "_", f"{u.path}_{u.query}").strip("_") or "trang") + duoi)


# --- Trang dựng bằng JavaScript: dữ liệu không nằm trong HTML, nên tìm địa chỉ API trong chính mã của trang ---
# Chỉ dựa vào cú pháp chung (chuỗi đường dẫn, fetch, .post(...), hàm bọc), không dựa vào tên tệp hay tiền tố riêng của phần mềm nào.
DAU_DUONG = re.compile(r"""(["'`])(?=/[\w$]|\$\{\w+\}/)""")
TEP_TINH = re.compile(r"(?i)\.(js|mjs|css|png|jpe?g|svg|gif|ico|woff2?|ttf|map|webp|html?)$")
MO, DONG = "([{", ")]}"


def het_chuoi(ma, i):
    """Vị trí ngay sau dấu đóng của chuỗi mở ở `i`; hiểu ${...} lồng trong dấu huyền."""
    q, j = ma[i], i + 1
    while j < len(ma):
        if ma[j] == "\\":
            j += 1
        elif ma[j] == q:
            return j + 1
        elif ma[j] == "\n" and q != "`":
            return -1
        elif q == "`" and ma.startswith("${", j):
            j = het_ngoac(ma, j + 1) - 1
            if j < 0:
                return -1
        j += 1
    return -1


def het_ngoac(ma, i, toi_da=20000):
    """Vị trí ngay sau ngoặc đóng ứng với ngoặc mở ở `i`; bỏ qua ngoặc nằm trong chuỗi."""
    sau, j = 0, i
    while j < min(len(ma), i + toi_da):
        c = ma[j]
        if c in "\"'`":
            k = het_chuoi(ma, j)
            j = k if k > 0 else j + 1
            continue
        sau += (c in MO) - (c in DONG)
        j += 1
        if sau == 0:
            return j
    return -1


def ngoac_bao(ma, i, toi_da=4000):
    """Các ngoặc tròn đang mở bao quanh vị trí `i`, từ trong ra ngoài."""
    sau = 0
    for j in range(i - 1, max(-1, i - toi_da), -1):
        if ma[j] in DONG:
            sau += 1
        elif ma[j] in MO:
            if sau:
                sau -= 1
            elif ma[j] == "(":
                yield j


def tach(ma, i, j):
    """Tách phần giữa hai ngoặc `i` và `j` theo dấu phẩy ở mức ngoài cùng."""
    phan, dau, k = [], i + 1, i + 1
    while k < j - 1:
        c = ma[k]
        k2 = het_chuoi(ma, k) if c in "\"'`" else het_ngoac(ma, k) if c in MO else 0
        if k2 > 0:
            k = k2
            continue
        if c == ",":
            phan.append(ma[dau:k].strip())
            dau = k + 1
        k += 1
    return [p for p in [*phan, ma[dau:j - 1].strip()] if p]


def ten_cuoi(bieu_thuc):
    ten = [t for t in re.findall(r"[A-Za-z_$][\w$]*", bieu_thuc) if t not in ("encodeURIComponent", "String")]
    return ten[-1] if ten else "..."


def duong_dan(ma, i, j):
    """Chuỗi đường dẫn đã thay ${...} bằng {tên}; hằng ghép ở đầu thì thay bằng giá trị. Không phải đường dẫn thì trả về ""."""
    s, ra, k = ma[i + 1:j - 1], "", 0
    while k < len(s):
        if not s.startswith("${", k):
            ra += s[k]
            k += 1
            continue
        het = het_ngoac(s, k + 1)
        if het < 0:
            return ""
        bt, k = s[k + 2:het - 1], het
        if re.fullmatch(r"\w+", bt):
            gan = [m[1] for m in re.finditer(rf"\b{bt}\s*=\s*([^;\n]{{1,200}})", ma[:i])]
            hang = re.match(r"""["'`]([^"'`$]*)["'`]""", gan[-1]) if gan else None
            if hang and not ra:
                ra += hang[1].rstrip("/")
                continue
            bt = gan[-1].split(",")[0] if gan and "encodeURIComponent" in gan[-1] else bt
        # Phần nối thêm có điều kiện ở cuối (?a=1, #trang) không thuộc đường dẫn.
        if "?" in bt or not (ra == "" or ra.endswith(("/", "=", "?", "&", "-", "_", "."))):
            break
        ra += "{" + ten_cuoi(bt) + "}"
    ra = re.sub(r"\?\{\w+\}$", "", ra)
    dau = ra.split("?")[0]
    return ra if re.fullmatch(r"/[\w\-./{}$~:]*\w[\w\-./{}$~:]*", dau) and not dau.endswith("...") and not TEP_TINH.search(dau) and not re.search(r"\s", ra) else ""


def cac_o(doan):
    """Các ô nhập khai báo dạng {name: "x", label: "..."} trong một đoạn mã."""
    o = {}
    for m in re.finditer(r"""\bname\s*:\s*(["'])([\w.\-]+)\1""", doan):
        mo = doan.rfind("{", 0, m.start())
        het = het_ngoac(doan, mo) if mo >= 0 else -1
        khai = doan[mo:het] if het > m.end() else ""
        nhan = [x[3] for x in re.finditer(r"""\b(label|hint|placeholder)\s*:\s*(["'`])((?:(?!\2)[^$\n]){1,120})\2""", khai)]
        o.setdefault(m[2], "; ".join(nhan))
    return [f"{k} ({v})" if v else k for k, v in o.items()]


def khoa(doi_tuong):
    """Tên các khóa ngoài cùng của {a: 1, b}; None nếu không phải đối tượng viết thẳng."""
    doi_tuong = doi_tuong.strip()
    if not doi_tuong.startswith("{") or (het := het_ngoac(doi_tuong, 0)) < 0:
        return None
    ten = [re.match(r"""["']?([\w$.\-]+)["']?\s*(?::|$|\()""", p) for p in tach(doi_tuong, 0, het)]
    return [t[1] for t in ten if t]


def ham_gui(ma, ten):
    """Hàm bọc `ten` có gửi POST khi được đưa tham số thứ hai không."""
    m = re.search(rf"function\s+{re.escape(ten)}\s*\(|\b{re.escape(ten)}\s*=\s*(?:async\s*)?(?:function\s*)?\(", ma)
    if not m or (het := het_ngoac(ma, m.end() - 1)) < 0 or len(tach(ma, m.end() - 1, het)) < 2:
        return False
    mo = ma.find("{", het, het + 40)
    return mo > 0 and bool(re.search(r"""["'`]POST["'`]""", ma[mo:max(mo, het_ngoac(ma, mo))]))


def tim_api(ma):
    """{(phương thức, đường dẫn): các trường gửi đi} theo thứ tự gặp trong mã."""
    api, boc = {}, {}
    for m in DAU_DUONG.finditer(ma):
        i, j = m.start(), het_chuoi(ma, m.start())
        dd = duong_dan(ma, i, j) if 0 < j - i < 400 else ""
        mo = next(ngoac_bao(ma, i, 200), None) if dd else None
        if mo is None or ma[mo + 1:i].strip():
            # Không phải tham số đầu của một lời gọi: chỉ giữ khi đường dẫn tự nói là API hoặc có phần thay đổi.
            if dd and re.search(r"/api\b|/v\d+/|\{", dd):
                api.setdefault(("GET", dd), [])
            continue
        goi = re.search(r"([\w$]+)\s*$", ma[max(0, mo - 60):mo])
        ten = goi[1] if goi else ""
        het = het_ngoac(ma, mo)
        doi = tach(ma, mo, het) if het > 0 else []
        hai = doi[1] if len(doi) > 1 else ""
        cach = re.search(r"""\bmethod\s*:\s*["'`](\w+)""", hai) if hai.startswith("{") else None
        than = hai
        if ten.lower() in ("get", "post", "put", "patch", "delete"):
            pt = ten.upper()
        elif cach:
            pt = cach[1].upper()
            goi_body = re.search(r"\bbody\s*:\s*(?:JSON\.stringify\s*\()?", hai)
            than = hai[goi_body.end():] if goi_body else "{}"
        else:
            if hai and ten not in boc:
                boc[ten] = ten != "fetch" and ham_gui(ma, ten)
            pt = "POST" if hai and boc.get(ten) else "GET"
        o = []
        if pt not in ("GET", "DELETE"):
            o = khoa(than)
            if o is None:
                # Trường nằm ở phần khai báo ô nhập trong cùng lời gọi bao ngoài; ngoặc không khớp thì không đoán.
                bao = [k for k in list(ngoac_bao(ma, mo))[:3] if het_ngoac(ma, k) >= het]
                o = next((x for k in bao if (x := cac_o(ma[k:i]))), ["chưa rõ trường"])
        if api.get((pt, dd)) in (None, [], ["chưa rõ trường"]):
            api[pt, dd] = o
    # Cùng một địa chỉ có thể được viết với tên biến khác nhau: giữ một dòng.
    gon, thay = {}, set()
    for (pt, dd), o in api.items():
        if (k := (pt, re.sub(r"\{[^}]*\}", "{}", dd))) not in thay:
            thay.add(k)
            gon[pt, dd] = o
    return gon


def ma_trang(url, t):
    """Mã JavaScript của trang: viết thẳng trong trang, tệp cùng máy chủ, và các mô-đun mà những tệp đó nạp thêm."""
    may = up.urlsplit(url).netloc
    cho, da, ma = [up.urljoin(url, s) for s in t.js], set(), list(t.ma)
    while cho and len(da) < 15:
        u = cho.pop(0)
        if u in da or up.urlsplit(u).netloc != may:
            continue
        da.add(u)
        try:
            tt, _, _, d = tai(u)
        except Exception:
            continue
        if tt == 200:
            ma.append(d.decode("utf-8", "replace"))
            cho += [up.urljoin(u, x) for x in re.findall(r"""(?:import|from)\s*\(?\s*["'](\.{0,2}/[^"']+\.m?js)["']""", ma[-1])]
    return "\n;\n".join(ma)


def in_api(url, t, gioi_han):
    ma = ma_trang(url, t)
    api = tim_api(ma)
    if not api:
        print("[Trang này dựng bằng JavaScript nên nội dung không nằm trong HTML, và không tìm thấy địa chỉ API trong mã của trang]")
        return
    doc = [dd for (pt, dd) in api if pt == "GET"]
    gui = [f"{pt} {dd}" + (f": {', '.join(o)}" if o else "") for (pt, dd), o in api.items() if pt != "GET"]
    hoi = dict.fromkeys(re.findall(r"""\.(?:set|append)\(\s*["'](\w+)["']\s*,""", ma))
    goc = "{0.scheme}://{0.netloc}".format(up.urlsplit(url))
    dong = ["Đọc (GET): " + "  ".join(doc)] if doc else []
    if hoi:
        dong.append("Tham số có thể thêm sau dấu ?: " + ", ".join(list(hoi)[:15]))
    dong += ["Ghi (chỉ gọi khi đề yêu cầu); sau dấu hai chấm là các trường:", *gui] if gui else []
    chu = "\n".join(dong)
    luu_ma = ten_luu(url, "_ma.js")
    with open(luu_ma, "w", encoding="utf-8") as f:
        f.write(ma)
    print(f"[Trang này dựng bằng JavaScript nên dữ liệu không nằm trong HTML. Các địa chỉ dưới đây lấy từ mã của trang (lưu ở {luu_ma}); {{..}} là mã phải thay]")
    if len(chu) > gioi_han:
        ten = ten_luu(url, "_api.txt")
        with open(ten, "w", encoding="utf-8") as f:
            f.write(chu + "\n")
        chu = chu[:gioi_han].rsplit("\n", 1)[0] + f"\n[Còn nữa, đủ danh sách ở {ten}]"
    print(chu)
    if doc:
        print(f"Đọc bằng: python3 /tmp/cong_cu/trang.py '{goc}{next((d for d in doc if '{' not in d), doc[0])}'")
    if gui:
        if "JSON.stringify" in ma:
            print(f"Ghi bằng: python3 /tmp/cong_cu/gui.py --api '{goc}/...' 'trường=giá trị' (danh sách hoặc đối tượng thì viết 'trường:=JSON')")
        else:
            print(f"Ghi bằng: curl -s -b \"$(cat /app/.session)\" -X POST --data-urlencode 'trường=giá trị' '{goc}/...'")


def in_trang(url, het, gioi_han):
    ma, that, kieu, data = tai(url)
    print(f"=== {that} (HTTP {ma})")
    if "html" not in kieu:
        ten = ten_luu(that, "")
        duoi = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg", "application/json": ".json"}.get(kieu, "")
        with open(ten + duoi, "wb") as f:
            f.write(data)
        if duoi == ".json":
            chu = data.decode("utf-8", "replace")
            try:
                obj = json.loads(chu)
            except ValueError:
                obj = None
            khoa_ds, muc = ds_json(obj)
            sau = trang_sau_json(that, obj, len(muc)) if khoa_ds else None
            if het and sau:
                bao = het_json(that, obj, ten + duoi)
                print(chu[:gioi_han // 2] + ("\n[...]" if len(chu) > gioi_han // 2 else ""))
                print(bao)
                return
            print(chu if len(chu) <= gioi_han else f"{chu[:gioi_han]}\n[CÒN {len(chu) - gioi_han} KÝ TỰ CHƯA IN, bạn chưa thấy phần này. Đủ ở {ten + duoi}: lọc bằng script.]")
            if sau:
                tong = tong_json(obj)
                print(f"[API CÓ NHIỀU TRANG: trang này chỉ có {len(muc)} mục" + (f" trong tổng {tong}" if tong is not None else "") + f". Tệp {ten + duoi} CHƯA ĐỦ; chạy lại với --het để gộp đủ mọi trang]")
            return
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
    if (t.js or t.ma) and not t.bang and not any(o for _, _, o in t.form) and len(than) < 400:
        in_api(that, t, gioi_han)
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
            ds = [f"{n}={(v if len(v) < 80 else v[:77] + '...')!r}" + (f" ({k})" if k else "") for n, v, k in o]
            print(f"Biểu mẫu {method} {action or '(trang này)'}: " + "; ".join(ds[:MAX_O]) + (f"; ... còn {len(ds) - MAX_O} ô" if len(ds) > MAX_O else ""))
    gui = next((f[1] or "." for f in t.form if f[0] == "POST" and f[2]), None)
    if gui:
        print(f"Gửi biểu mẫu bằng: python3 /tmp/cong_cu/gui.py '{that}' --form '{gui}' 'tên=giá trị' (ô không nêu thì giữ giá trị đang có, kể cả ô ẩn)")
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


if __name__ == "__main__":
    main()
