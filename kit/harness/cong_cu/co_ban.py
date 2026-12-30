"""Thư viện cơ bản cho script: đọc, đổi kiểu, ghi. Không đoán: gặp giá trị không rõ thì báo ValueError.

Hàm ở đây chỉ làm đúng điều được bảo. Chọn bảng mã, chọn dòng, áp quy định là việc của script gọi nó.
"""
import csv
import datetime as dt
import io
import json
import os
import re
import zipfile
from fractions import Fraction

TEP_BANG_TRA = "/tmp/bang_tra.json"
TEP_CHU_CHEP = "/tmp/chu_chep.json"
HONG = "\ufffd"


# ---- đọc ----

def doc_bang_tra(tep=TEP_BANG_TRA):
    """{tên bảng: {khóa: giá trị}} của các bảng "khóa = giá trị" đã tách từ tài liệu."""
    with open(tep, encoding="utf-8") as f:
        return json.load(f)


def doc_chu(tep):
    """Chữ của một tệp bất kỳ: txt, csv, docx, xlsx, eml, html, gz, PDF, và cả bản scan hay ảnh đã được chép chữ lúc đầu bài."""
    tep = os.path.abspath(tep)
    if os.path.exists(TEP_CHU_CHEP):
        with open(TEP_CHU_CHEP, encoding="utf-8") as f:
            co = json.load(f)
        if tep in co:
            return co[tep][1]
    import doc  # cùng thư mục
    chu = doc.doc(tep)
    if chu.startswith(("[ảnh:", "[trang ", "[tệp nhị phân")):
        raise ValueError(f"{tep}: {chu.splitlines()[0]}")
    return chu


def giai_ma(data, bang):
    """Đổi bytes ra chữ theo `bang` {"61 f9": "á", "e5": "ồ"}: khớp 2 byte trước, rồi 1 byte, rồi ASCII.

    `bang` cũng có thể là tên một bảng trong doc_bang_tra(), hoặc phần đầu tên nếu chỉ khớp một bảng. Byte không có trong bảng thành ký tự U+FFFD.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("giai_ma cần bytes: mở tệp bằng open(tệp, 'rb')")
    if isinstance(bang, str):
        co = doc_bang_tra()
        khop = [bang] if bang in co else [k for k in co if bang and k.startswith(bang)]
        if len(khop) != 1:
            raise ValueError(f"{'nhiều' if khop else 'không có'} bảng {bang!r}; các bảng: {list(co)}")
        bang = co[khop[0]]
    tra = {bytes.fromhex(k): v for k, v in bang.items()}
    dai = sorted({len(k) for k in tra}, reverse=True)
    ra, i = [], 0
    while i < len(data):
        for n in dai:
            if len(k := bytes(data[i:i + n])) == n and k in tra:
                ra.append(tra[k])
                i += n
                break
        else:
            ra.append(chr(data[i]) if data[i] < 0x80 else HONG)
            i += 1
    return "".join(ra)


class Dong(dict):
    """Một dòng của bảng. Hỏi tên cột không có thì báo lỗi, kể cả .get(): trả None thì cột đọc trượt lặng lẽ thành 0."""

    def __missing__(self, k):
        raise KeyError(f"bảng không có cột {k!r}; các cột: {list(self)}")

    def get(self, k, mac_dinh=None):
        return self[k]


def _tieu_de(o, noi):
    ten = [str(x).strip() if x is not None else "" for x in o]
    trung = sorted({t for t in ten if t and ten.count(t) > 1})
    if trung:
        raise ValueError(f"{noi}: tiêu đề bị trùng {trung}; đọc với tieu_de=False")
    return ten


def _cot(i):
    ten = ""
    i += 1
    while i:
        i, du = divmod(i - 1, 26)
        ten = chr(65 + du) + ten
    return ten


def doc_csv(tep, bang=None, ma="utf-8-sig", ngan=None, tieu_de=True):
    """Danh sách dict, mọi giá trị là chuỗi nguyên văn. Thêm `_tep`, `_dong` (số dòng trong tệp, dòng đầu = 1), `_loi`.

    `bang` là bảng mã cho giai_ma: dict hoặc tên bảng. `_loi` là "" nếu dòng ổn, không thì nói ô nào hỏng byte hoặc lệch số ô.
    """
    with open(tep, "rb") as f:
        data = f.read()
    if bang is not None:
        chu = giai_ma(data, bang)
    else:
        try:
            chu = data.decode(ma)
        except UnicodeDecodeError as e:
            raise ValueError(f"{tep} không phải {ma} (byte {data[e.start]:02x} ở vị trí {e.start}): truyền bang= hoặc ma=") from None
    doc = csv.reader(io.StringIO(chu, newline=""), delimiter=ngan or ("\t" if str(tep).lower().endswith(".tsv") else ","))
    ten, ra, truoc = None, [], 0
    for o in doc:
        dong, truoc = truoc + 1, doc.line_num
        if not o:
            continue
        if ten is None:
            ten = _tieu_de(o, tep) if tieu_de else [_cot(i) for i in range(len(o))]
            if tieu_de:
                continue
        loi = [f"ô {t} có byte không giải mã được" for t, x in zip(ten, o) if HONG in x]
        if len(o) != len(ten):
            loi.append(f"có {len(o)} ô, cần {len(ten)}")
        ra.append(Dong({**dict(zip(ten, o + [""] * (len(ten) - len(o)))), "_tep": os.path.basename(tep), "_dong": dong, "_loi": "; ".join(loi)}))
    return ra


def doc_xlsx(tep, sheet=None, vung=None, tieu_de=True):
    """Danh sách dict kèm `_dong` (số dòng trên sheet), giá trị giữ kiểu của ô. `vung` như "A10:G67", dòng đầu là tiêu đề.

    tieu_de=False thì khóa là chữ cột "A", "B". Ô trống là None; ô gộp chỉ có giá trị ở ô đầu.
    """
    import openpyxl

    wb, wf = openpyxl.load_workbook(tep, data_only=True), openpyxl.load_workbook(tep)
    if sheet is None and len(wb.sheetnames) > 1:
        raise ValueError(f"{tep} có nhiều sheet, phải nêu sheet=: {wb.sheetnames}")
    ws = wb[sheet or wb.sheetnames[0]]
    cong_thuc = wf[ws.title]
    ten, ra = None, []
    for o in ws[vung or ws.dimensions] if ":" in (vung or ws.dimensions) else ((ws[vung or ws.dimensions],),):
        for c in o:
            if c.value is None and cong_thuc[c.coordinate].value is not None:
                raise ValueError(f"ô {c.coordinate} là công thức chưa có giá trị: {cong_thuc[c.coordinate].value}")
        gia_tri = [c.value for c in o]
        if ten is None:
            ten = _tieu_de(gia_tri, f"{tep} sheet {ws.title}") if tieu_de else [c.column_letter for c in o]
            ten = [t or c.column_letter for t, c in zip(ten, o)]
            if tieu_de:
                continue
        if any(v is not None for v in gia_tri):
            ra.append(Dong({**dict(zip(ten, gia_tri)), "_dong": o[0].row}))
    return ra


# ---- đổi kiểu ----

def doc_trang(url, het=False):
    """Tải một trang hoặc API của phần mềm web (chỉ GET, tự gửi cookie trong /app/.session).

    Trả về {"url", "json", "chu", "bang", "link", "tep"}: `json` là dữ liệu nếu trang trả JSON; `chu` là các dòng chữ ngoài
    bảng; `bang` là mọi bảng, mỗi bảng một list dict theo dòng tiêu đề (list list nếu tiêu đề không dùng làm khóa được);
    `link` là list (chữ, địa chỉ đầy đủ); `tep` là nơi lưu khi trang là PDF, ảnh... `het`: nối đủ các trang của bảng phân trang.
    Máy chủ báo lỗi thì ValueError.
    """
    import urllib.parse as up

    import trang

    def tai(u):
        ma, cuoi, loai, data = trang.tai(u)
        if ma >= 400:
            raise ValueError(f"{u}: máy chủ trả lỗi {ma}")
        return cuoi, loai, data

    cuoi, loai, data = tai(url)
    ra = {"url": cuoi, "json": None, "chu": [], "bang": [], "link": [], "tep": None}
    if loai == "application/json":
        ra["json"] = json.loads(data)
        return ra
    if loai != "text/html":
        os.makedirs(trang.LUU, exist_ok=True)
        ra["tep"] = trang.ten_luu(cuoi, os.path.splitext(up.urlsplit(cuoi).path)[1])
        with open(ra["tep"], "wb") as f:
            f.write(data)
        return ra
    t = trang.phan_tich(data)
    hang = [trang.cac_hang(b) for b in t.bang]
    ra["chu"] = [m for m in t.muc if isinstance(m, str)]
    ra["link"] = [(chu, up.urljoin(cuoi, h)) for chu, h, _ in t.link]
    for u in trang.trang_khac(cuoi, t) if het else ():
        c2, _, d2 = tai(u)
        t2 = trang.phan_tich(d2)
        them = [trang.cac_hang(b) for b in t2.bang]
        if len(them) != len(hang) or any(a[:1] != b[:1] for a, b in zip(hang, them)):
            raise ValueError(f"{u}: bảng khác dạng trang đầu, không nối được")
        for a, b in zip(hang, them):
            a += b[1:]
        ra["link"] += [(chu, up.urljoin(c2, h)) for chu, h, _ in t2.link]
    for h in hang:
        dau = h[0] if h else []
        dung = len(dau) > 1 and all(dau) and len(set(dau)) == len(dau) and all(len(x) == len(dau) for x in h)
        ra["bang"].append([dict(zip(dau, x)) for x in h[1:]] if dung else h)
    return ra


def doc_nhieu_trang(urls):
    """[doc_trang(u) for u in urls] nhưng tải song song, giữ đúng thứ tự. Có trang lỗi thì ValueError, không trả thiếu."""
    from concurrent.futures import ThreadPoolExecutor

    def mot(u):
        try:
            return doc_trang(u), None
        except (ValueError, OSError) as e:
            return None, f"{u}: {e}"

    urls = list(urls)
    with ThreadPoolExecutor(8) as p:
        ra = list(p.map(mot, urls))
    if hong := [e for _, e in ra if e]:
        raise ValueError(f"{len(hong)}/{len(urls)} trang lỗi, ví dụ {hong[:3]}")
    return [x for x, _ in ra]


def doi_ngay(x, thu_tu="dmy"):
    """datetime.date từ ô ngày hoặc chữ như 05/03/2026, 5-3-2026, 2026-03-05, ngày 05 tháng 03 năm 2026. Ngày không có thật thì ValueError.

    `thu_tu` ("dmy" hoặc "mdy") cho dạng năm đứng cuối; năm 4 chữ số đứng đầu luôn là năm-tháng-ngày.
    """
    if thu_tu not in ("dmy", "mdy"):
        raise ValueError("thu_tu phải là 'dmy' hoặc 'mdy'")
    if isinstance(x, dt.datetime):
        return x.date()
    if isinstance(x, dt.date):
        return x
    s = str(x).strip()
    if m := re.fullmatch(r"(\d{4})([-/.])(\d{1,2})\2(\d{1,2})", s, re.A):
        nam, thang, ng = m[1], m[3], m[4]
    elif m := re.fullmatch(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})", s, re.A):
        nam, (ng, thang) = m[4], (m[1], m[3]) if thu_tu == "dmy" else (m[3], m[1])
    elif m := re.fullmatch(r"(?:ngày\s+)?(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})", s, re.A | re.I):
        ng, thang, nam = m.groups()
    else:
        raise ValueError(f"không phải ngày: {x!r}")
    try:
        return dt.date(int(nam), int(thang), int(ng))
    except ValueError:
        raise ValueError(f"ngày không có thật: {x!r}") from None


def ngay_sau(chu, nhan):
    """Ngày đứng ngay sau `nhan` ("Ngày phê duyệt cuối") trong đoạn chữ, viết kiểu nào doi_ngay hiểu cũng được. Không có, hoặc các chỗ ghi khác nhau, thì ValueError."""
    kieu = r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|(?:ngày\s+)?\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4}"
    nhan = r"\s+".join(map(re.escape, nhan.split()))
    co = {doi_ngay(" ".join(x.split())) for x in re.findall(rf"{nhan}[\s:|*-]*(?:là\s+|ngày\s+)?({kieu})", chu, re.I)}
    if len(co) != 1:
        raise ValueError(f"{'nhiều ngày khác nhau' if co else 'không có ngày'} sau {nhan!r} trong: {chu[:500]!r}")
    return co.pop()


def doi_thang(x):
    """Chữ "YYYY-MM" từ 3/2026, 03-2026, T03/2026, Tháng 3/2026, tháng 3 năm 2026, 2026-03 hoặc ô ngày; so trước sau được bằng <, >=."""
    if isinstance(x, (dt.date, dt.datetime)):
        return f"{x.year:04d}-{x.month:02d}"
    s = str(x).strip()
    if m := re.fullmatch(r"(\d{4})[-/.](\d{1,2})", s, re.A):
        nam, thang = m[1], m[2]
    elif m := re.fullmatch(r"(?:tháng|thg\.?|t)?\s*(\d{1,2})\s*(?:[-/.]|năm)\s*(\d{4})", s, re.A | re.I):
        nam, thang = m[2], m[1]
    else:
        raise ValueError(f"không phải tháng: {x!r}")
    if not 1 <= int(thang) <= 12:
        raise ValueError(f"tháng không có thật: {x!r}")
    return f"{nam}-{int(thang):02d}"


def doi_ten(x, bang):
    """Tên chuẩn của `x` theo `bang` {tên phụ: tên chuẩn}. `x` đã là một tên chuẩn thì giữ nguyên; không phải cả hai thì ValueError, để không dòng nào bị bỏ lặng lẽ."""
    x = str(x).strip()
    if x in bang:
        return bang[x]
    if x in bang.values():
        return x
    raise ValueError(f"{x!r} không phải tên phụ hay tên chuẩn nào trong bảng: {bang}")


def doi_tien(x):
    """Số nguyên đồng từ số hoặc chữ như "1.250.000 đ", "1,250,000", "-5.000". Có phần lẻ hoặc chữ khác thì ValueError."""
    if isinstance(x, int) and not isinstance(x, bool):
        return x
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, str):
        s = re.sub(r"\s*(?:đồng|vnđ|vnd|đ|₫)$", "", x.strip(), flags=re.I)
        if re.fullmatch(r"-?\d+|-?\d{1,3}(?:([.,\s])\d{3})(?:\1\d{3})*", s, re.A):
            return int(re.sub(r"[.,\s]", "", s))
    raise ValueError(f"không phải số tiền nguyên: {x!r}")


def lam_tron(x, don_vi=1, kieu=None):
    """Làm tròn tới bội số của `don_vi`, trả về int. `kieu`: "gan" (đúng một nửa thì ra xa 0, khác round() của Python), "len", "xuong".

    don_vi > 1 mà không nêu kiểu thì ValueError: "làm tròn lên bội số 1.000" từng bị tính thành làm tròn gần nhất.
    """
    if not isinstance(don_vi, int) or don_vi < 1:
        raise ValueError("don_vi phải là số nguyên dương")
    if kieu is None and don_vi == 1:
        kieu = "gan"
    if kieu not in ("gan", "len", "xuong"):
        raise ValueError('lam_tron cần kieu="gan", "len" hoặc "xuong", đúng như quy định viết')
    q = (x if isinstance(x, Fraction) else Fraction(str(x))) / don_vi
    if kieu != "gan":
        return (q.numerator // q.denominator if kieu == "xuong" else -(-q.numerator // q.denominator)) * don_vi
    n = (2 * abs(q.numerator) + q.denominator) // (2 * q.denominator)
    return (n if q >= 0 else -n) * don_vi


# ---- ghi ----

def _cho_ghi(tep):
    that = os.path.realpath(tep)
    if that.startswith("/app/") and not that.startswith("/app/output/"):
        raise ValueError(f"không ghi vào tệp đầu vào: {tep}")
    os.makedirs(os.path.dirname(that), exist_ok=True)


def _hang(dong, cot):
    ra = []
    for i, d in enumerate(dong, 1):
        if thieu := [c for c in cot if c not in d]:
            raise ValueError(f"dòng thứ {i} thiếu cột {thieu}")
        ra.append([d[c] for c in cot])
    return ra


def ghi_csv(tep, dong, cot, tieu_de=True):
    """Ghi danh sách dict ra CSV UTF-8 theo đúng thứ tự `cot`; khóa khác bị bỏ. None thành ô trống."""
    hang = _hang(dong, cot)
    _cho_ghi(tep)
    with open(tep, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        if tieu_de:
            w.writerow(cot)
        w.writerows(hang)
    print(f"đã ghi {tep}: {len(hang)} dòng")


def ghi_json(tep, du_lieu):
    chu = json.dumps(du_lieu, ensure_ascii=False, indent=2, allow_nan=False)
    _cho_ghi(tep)
    with open(tep, "w", encoding="utf-8") as f:
        f.write(chu + "\n")
    print(f"đã ghi {tep}")


def ghi_xlsx(tep, dong, cot, sheet="Sheet1"):
    """Tạo tệp mới có một sheet: dòng 1 là `cot`, sau đó mỗi dict một dòng."""
    import openpyxl

    hang = _hang(dong, cot)
    _cho_ghi(tep)
    wb = openpyxl.Workbook()
    wb.active.title = sheet
    for h in [list(cot), *hang]:
        wb.active.append(h)
    wb.save(tep)
    print(f"đã ghi {tep}: {len(hang)} dòng")


def sua_xlsx(nguon, dich, sheet, o):
    """Chép `nguon` sang `dich`, chỉ đổi các ô trong `o`, ví dụ {"D5": 12, "D6": None}. Các ô khác giữ nguyên."""
    import openpyxl

    with zipfile.ZipFile(nguon) as z:
        if mat := [n for n in z.namelist() if re.match(r"xl/(media|charts|drawings/drawing)", n)]:
            raise ValueError(f"tệp có ảnh hoặc biểu đồ, lưu bằng openpyxl sẽ mất: {mat[:3]}")
    if not o:
        raise ValueError("không có ô nào để đổi. Nếu tìm ô đổi bằng cách so hai bảng thì bảng gốc phải là bản đọc riêng, không phải chính các dòng đã sửa")
    _cho_ghi(dich)
    wb = openpyxl.load_workbook(nguon)
    for ten, v in o.items():
        wb[sheet][ten].value = v
    wb.save(dich)
    print(f"đã ghi {dich}: đổi {len(o)} ô ở sheet {sheet}")
