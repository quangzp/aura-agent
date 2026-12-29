"""Khung chung cho việc trên dữ liệu: đọc -> tính -> ra. Model chọn phép và điền công thức ngắn, code tính.

{"doc": [...], "tinh": [...], "ra": ...}; `doc` và `tinh` được bỏ trống. Không phép nào gắn với nghiệp vụ cụ thể.
Lỗi báo ra kèm thứ đang có thật (cột, giá trị) để model sửa đúng chỗ.
"""
import ast
import calendar
import collections
import json
import re
import sys
import unicodedata
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal


class Loi(Exception):
    pass


def khong_dau(s):
    s = unicodedata.normalize("NFD", str(s).lower().replace("đ", "d"))
    return re.sub(r"[\W_]+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip()


def ngay(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if m := re.match(r"(\d{4})-(\d\d?)-(\d\d?)", s):
        y, t, n = m.groups()
    elif m := re.match(r"(\d\d?)[/.-](\d\d?)[/.-](\d{4})", s):
        n, t, y = m.groups()
    else:
        raise Loi(f"{v!r} không phải ngày")
    return date(int(y), int(t), int(n))


def so(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        return v
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", s):
        s = s.replace(".", "")
    s = s.replace(",", ".") if s.count(",") == 1 and not re.fullmatch(r"-?\d{1,3},\d{3}", s) else s.replace(",", "")
    try:
        return int(s) if re.fullmatch(r"-?\d+", s) else float(s)
    except ValueError:
        raise Loi(f"{v!r} không phải số") from None


def tron(x, don_vi=1, kieu=ROUND_HALF_UP):
    if x is None:
        return None
    dv = Decimal(str(don_vi))
    r = (Decimal(str(round(x, 9) if isinstance(x, float) else x)) / dv).quantize(Decimal(1), kieu) * dv
    return int(r) if r == r.to_integral_value() else float(r)


def cong_thang(d, n):
    d = ngay(d)
    if d is None or n is None:
        return None
    y, m = divmod(d.month - 1 + int(so(n)), 12)
    return date(d.year + y, m + 1, min(d.day, calendar.monthrange(d.year + y, m + 1)[1]))


def cong_ngay(d, n):
    d = ngay(d)
    return None if d is None or n is None else d + timedelta(int(so(n)))


def so_thang(a, b):
    """Số tháng đã đủ ngày từ a đến b."""
    a, b = ngay(a), ngay(b)
    if a is None or b is None:
        return None
    n = (b.year - a.year) * 12 + b.month - a.month
    return n - (b < cong_thang(a, n))


def so_ngay(a, b):
    a, b = ngay(a), ngay(b)
    return None if a is None or b is None else (b - a).days


def ngay_lam(d, nghi=(), lui=False, bo_thu=(7, 1)):
    d = ngay(d)
    while d is not None and (thu(d) in bo_thu or d in nghi):
        d += timedelta(-1 if lui else 1)
    return d


def thu(d):
    d = ngay(d)
    return None if d is None else 1 if d.weekday() == 6 else d.weekday() + 2


def rut(s, mau):
    m = re.search(mau, str(s or ""))
    return None if not m else m.group(1) if m.groups() else m.group(0)


def bo_none(f):
    def g(*a):
        a = [x for x in a if x is not None]
        return f(a) if a else None
    return g


HAM = {
    "MAC_DINH": lambda x, m: m if x is None or x == "" else x, "RONG": lambda x: x is None or x == "",
    "SO": so, "NGAY": ngay, "CHU": lambda x: "" if x is None else str(x), "CHUA": lambda s, *m: any(f" {khong_dau(x)} " in f" {khong_dau(s or '')} " for x in m),
    "GIONG": lambda a, b: khong_dau(a or "") == khong_dau(b or ""), "RUT": rut, "GON": lambda s: re.sub(r"[\s\-_.]+", "", str(s or "")).upper(),
    "TRON": tron, "TRON_LEN": lambda x, d=1: tron(x, d, ROUND_CEILING), "TRON_XUONG": lambda x, d=1: tron(x, d, ROUND_FLOOR),
    "NHO": bo_none(min), "LON": bo_none(max), "ABS": abs,
    "CONG_THANG": cong_thang, "CONG_NGAY": cong_ngay, "SO_NGAY": so_ngay, "SO_THANG": so_thang, "THU": thu, "NAM": lambda d: ngay(d).year if ngay(d) else None,
    "THANG": lambda d: ngay(d).month if ngay(d) else None, "NGAY_TRONG_THANG": lambda d: ngay(d).day if ngay(d) else None,
}
GOP = {"TONG", "DEM", "LON_NHAT", "NHO_NHAT", "TRUNG_BINH", "DAU", "CUOI", "DEM_KHAC", "NOI_CHU", "SO_NGAY_GOP"}
SS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}


def dich(ct):
    """Công thức -> cây. [Tên cột] là cột; `=` đơn và `<>` hiểu như Excel."""
    if not isinstance(ct, str):
        return ast.Constant(ct)
    ngoai = re.split(r"(\"[^\"]*\"|'[^']*')", ct.strip().removeprefix("="))
    for i in range(0, len(ngoai), 2):
        s = re.sub(r"\[([^\[\]]+)\]", lambda m: "\x02" + m.group(1) + "\x03", re.sub(r"\s+", " ", ngoai[i]))
        manh = re.split(r"(\x02[^\x03]*\x03)", s)
        for j in range(0, len(manh), 2):
            manh[j] = re.sub(r"(?<![<>=!])=(?!=)", "==", manh[j].replace("<>", "!=")).replace(";", ",")
            for a, b in (("AND", "and"), ("OR", "or"), ("NOT", "not"), ("null", "None"), ("true", "True"), ("false", "False")):
                manh[j] = re.sub(rf"\b{a}\b", b, manh[j])
        ngoai[i] = "".join(manh)
    s = re.sub(r"\x02([^\x03]*)\x03", lambda m: f"_C({m.group(1).strip()!r})", "".join(ngoai))
    try:
        return ast.parse(s.strip(), mode="eval").body
    except SyntaxError:
        raise Loi(f"công thức hỏng: {ct!r}") from None


class May:
    def __init__(self, dl):
        self.bang = {k: [dict(x) for x in v] for k, v in dl.items()}
        self.goc, self.dung, self.chu = set(dl), set(), set()

    def lay(self, ten):
        if not isinstance(ten, str) or ten not in self.bang:
            raise Loi(f"không có bảng {ten!r}; đang có {list(self.bang)}")
        self.dung.add(ten)
        return self.bang[ten]

    @staticmethod
    def cot(ten, dong):
        """Tên cột thật ứng với `ten`; sai dấu hoặc hoa thường mà chỉ khớp một cột thì vẫn nhận."""
        if not dong or ten in dong[0]:
            return ten
        gan = [c for c in dong[0] if khong_dau(c) == khong_dau(ten)]
        if len(gan) == 1:
            return gan[0]
        raise Loi(f"không có cột {ten!r}; đang có {list(dong[0])}")

    def soat_cay(self, cay, dong, gop):
        """Kiểm tên cột, tên hàm, và chữ đem so bằng với cột gốc phải có thật."""
        for n in ast.walk(cay):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                self.chu.add(n.value)
            if isinstance(n, ast.Call):
                t = getattr(n.func, "id", None)
                if t == "_C":
                    n.args[0] = ast.Constant(self.cot(n.args[0].value, dong))
                elif t in GOP and not gop:
                    raise Loi(f"{t} chỉ dùng trong phép gom")
                elif t not in HAM and t not in GOP and t != "NEU":
                    raise Loi(f"không có hàm {t}; các hàm: NEU, {', '.join([*HAM, *sorted(GOP)])}")
            elif isinstance(n, ast.Name) and n.id not in {"_C", "NEU", *HAM, *GOP}:
                raise Loi(f"{n.id!r} là gì? Cột thì viết [{n.id}], chữ thì để trong nháy kép")
        for n in ast.walk(cay):
            if isinstance(n, ast.Compare) and len(n.ops) == 1:
                a, b = n.left, n.comparators[0]
                if isinstance(b, ast.Call) and getattr(b.func, "id", "") == "_C":
                    a, b = b, a
                if not (isinstance(a, ast.Call) and getattr(a.func, "id", "") == "_C"):
                    continue
                can = [b] if isinstance(n.ops[0], (ast.Eq, ast.NotEq)) else b.elts if isinstance(n.ops[0], (ast.In, ast.NotIn)) and isinstance(b, (ast.Tuple, ast.List)) else []
                co = {x.get(a.args[0].value) for x in dong}
                for v in can:
                    if isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value and v.value not in {str(x) for x in co} and a.args[0].value not in self.tinh_ra:
                        raise Loi(f"cột [{a.args[0].value}] không có giá trị {v.value!r}; các giá trị thật: {sorted(map(str, co))[:12]}")

    def tinh(self, c, r, nhom=None):
        t = lambda x: self.tinh(x, r, nhom)
        if isinstance(c, ast.Constant):
            return c.value
        if isinstance(c, (ast.Tuple, ast.List)):
            return tuple(t(x) for x in c.elts)
        if isinstance(c, ast.BoolOp):
            v = None
            for x in c.values:
                v = t(x)
                if bool(v) != isinstance(c.op, ast.And):
                    return v
            return v
        if isinstance(c, ast.UnaryOp):
            v = t(c.operand)
            return not v if isinstance(c.op, ast.Not) else None if v is None else -so(v)
        if isinstance(c, ast.BinOp):
            a, b = t(c.left), t(c.right)
            if isinstance(c.op, ast.Add) and isinstance(a, str) and isinstance(b, str):
                return a + b
            if a is None or b is None:
                return None
            if isinstance(a, date) or isinstance(b, date):
                if isinstance(c.op, ast.Sub):
                    return so_ngay(b, a) if isinstance(b, date) or isinstance(b, str) else cong_ngay(a, -b)
                if isinstance(c.op, ast.Add):
                    return cong_ngay(a, b) if isinstance(a, date) else cong_ngay(b, a)
            a, b = so(a), so(b)
            phep = {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b, ast.Div: lambda: None if b == 0 else a / b, ast.FloorDiv: lambda: a // b, ast.Mod: lambda: a % b}
            if type(c.op) not in phep:
                raise Loi("phép toán không hỗ trợ")
            return phep[type(c.op)]()
        if isinstance(c, ast.Compare):
            trai = t(c.left)
            for op, x in zip(c.ops, c.comparators):
                phai = t(x)
                if not self.so_sanh(trai, op, phai):
                    return False
                trai = phai
            return True
        if isinstance(c, ast.Call):
            ten = c.func.id
            if ten == "_C":
                return r.get(c.args[0].value)
            if ten == "NEU":
                a = c.args
                for i in range(0, len(a) - 1, 2):
                    if t(a[i]):
                        return t(a[i + 1])
                return t(a[-1]) if len(a) % 2 else None
            if ten in GOP:
                return self.gop(ten, c.args, nhom)
            return HAM[ten](*[t(x) for x in c.args])
        raise Loi(f"công thức có phần không hỗ trợ: {type(c).__name__}")

    @staticmethod
    def so_sanh(a, op, b):
        if isinstance(op, (ast.In, ast.NotIn)):
            return (a in b if b is not None else False) == isinstance(op, ast.In)
        if isinstance(op, (ast.Is, ast.IsNot)):
            return (a is b) == isinstance(op, ast.Is)
        if isinstance(a, date) or isinstance(b, date):
            a, b = ngay(a), ngay(b)
        elif isinstance(a, (int, float)) != isinstance(b, (int, float)) and a is not None and b is not None:
            try:
                a, b = so(a), so(b)
            except Loi:
                pass
        if isinstance(op, ast.Eq):
            return a == b
        if isinstance(op, ast.NotEq):
            return a != b
        if a is None or b is None:
            return False
        return {ast.Lt: a < b, ast.LtE: a <= b, ast.Gt: a > b, ast.GtE: a >= b}[type(op)]

    def gop(self, ten, args, nhom):
        n_gt = 2 if ten == "SO_NGAY_GOP" else 0 if ten == "DEM" else 1
        dk = args[n_gt] if len(args) > n_gt else None
        ds = [r for r in nhom if dk is None or self.tinh(dk, r)]
        if ten == "DEM":
            return len(ds)
        if ten == "SO_NGAY_GOP":
            ngay_co = set()
            for r in ds:
                a, b = ngay(self.tinh(args[0], r)), ngay(self.tinh(args[1], r))
                if a and b:
                    ngay_co |= {a + timedelta(i) for i in range((b - a).days)}
            return len(ngay_co)
        v = [x for x in (self.tinh(args[0], r) for r in ds) if x is not None and x != ""]
        if ten == "TONG":
            return sum(so(x) for x in v)
        if ten == "DEM_KHAC":
            return len(set(v))
        if ten == "NOI_CHU":
            return ", ".join(map(str, v))
        if not v:
            return None
        return {"LON_NHAT": max, "NHO_NHAT": min, "DAU": lambda x: x[0], "CUOI": lambda x: x[-1], "TRUNG_BINH": lambda x: sum(map(so, x)) / len(x)}[ten](v)

    def ct(self, ct, dong, gop=False):
        c = dich(ct)
        self.soat_cay(c, dong, gop)
        return c

    # --- các phép ---
    def loc(self, s):
        d = self.lay(s["tu"])
        c = self.ct(s["neu"], d)
        return [r for r in d if self.tinh(c, r)]

    def them(self, s):
        d = [dict(r) for r in self.lay(s["tu"])]
        for ten, ct in s["cot"].items():
            c = self.ct(ct, d)
            for r, v in [(r, self.tinh(c, r)) for r in d]:
                r[ten] = v
            self.tinh_ra.add(ten)
        return d

    def noi(self, s):
        a, b = self.lay(s["tu"]), self.lay(s["voi"])
        kh = [x if isinstance(x, list) else [x, x] for x in ([s["khoa"]] if isinstance(s["khoa"], str) else s["khoa"])]
        ka, kb = [self.cot(x, a) for x, _ in kh], [self.cot(y, b) for _, y in kh]
        muc = collections.defaultdict(list)
        for r in b:
            muc[tuple(str(r.get(k)) for k in kb)].append(r)
        them = [c for c in (b[0] if b else {}) if c not in kb]
        ten = {c: c if not a or c not in a[0] else f"{c} ({s['voi']})" for c in them}
        self.tinh_ra |= {t for c, t in ten.items() if c in self.tinh_ra}
        ra, trung = [], 0
        for r in a:
            k = muc.get(tuple(str(r.get(x)) for x in ka), [])
            trung += len(k) > 1
            if not k and s.get("chi_khop"):
                continue
            ra += [{**r, **{ten[c]: x.get(c) for c in them}} for x in (k or [{}])]
        if trung and not s.get("nhieu_dong"):
            raise Loi(f"{trung} dòng của {s['tu']} khớp nhiều dòng của {s['voi']}; gom hoặc lọc {s['voi']} trước, hoặc đặt \"nhieu_dong\": true nếu thật sự cần")
        return ra

    def gom(self, s):
        d = self.lay(s["tu"])
        theo = [self.cot(c, d) for c in s.get("theo") or []]
        cay = {t: self.ct(c, d, True) for t, c in s["cot"].items()}
        nhom = collections.OrderedDict()
        for r in d:
            nhom.setdefault(tuple(r[c] for c in theo), []).append(r)
        if not theo and not nhom:
            nhom[()] = []
        self.tinh_ra |= set(cay)
        return [{**dict(zip(theo, k)), **{t: self.tinh(c, v[0] if v else {}, v) for t, c in cay.items()}} for k, v in nhom.items()]

    def sap(self, s):
        d = [dict(r) for r in self.lay(s["tu"])]
        for c in reversed(s["theo"] if isinstance(s["theo"], list) else [s["theo"]]):
            giam, c = c.startswith("-"), self.cot(c.lstrip("-+"), d)
            co = [r for r in d if r[c] not in (None, "")]
            co.sort(key=lambda r: r[c], reverse=giam)
            d = co + [r for r in d if r[c] in (None, "")]
        if s.get("thu_tu"):
            dem, trong = collections.Counter(), [self.cot(c, d) for c in s.get("trong") or []]
            for r in d:
                k = tuple(r[c] for c in trong)
                dem[k] += 1
                r[s["thu_tu"]] = dem[k]
        return d

    def phan_bo(self, s):
        """Đi lần lượt theo thứ tự dòng, mỗi dòng xin một lượng, nhóm có trần chung."""
        d = [dict(r) for r in self.lay(s["tu"])]
        can, tran, trong = self.ct(s["can"], d), self.ct(s["tran"], d), [self.cot(c, d) for c in s.get("trong") or []]
        da, dung = collections.defaultdict(int), set()
        for r in d:
            k, x = tuple(r[c] for c in trong), so(self.tinh(can, r)) or 0
            con = (so(self.tinh(tran, r)) or 0) - da[k]
            cho = 0 if k in dung else x if x <= con else max(con, 0) if s.get("kieu") == "mot_phan" else 0
            if cho < x and s.get("het_thi_dung"):
                dung.add(k)
            da[k] += cho
            r[s["ten_cot"]] = cho
        self.tinh_ra.add(s["ten_cot"])
        return d

    def tach(self, s):
        d = self.lay(s["tu"])
        c, ngan = self.cot(s["cot"], d), "|".join(map(re.escape, s["ngan"] if isinstance(s["ngan"], list) else [s["ngan"]]))
        return [{**r, c: x.strip()} for r in d for x in re.split(ngan, str(r[c] or "")) if x.strip()]

    def ghep(self, s):
        ds = [self.lay(t) for t in s["tu"]]
        cot = list(dict.fromkeys(c for d in ds for c in (d[0] if d else {})))
        return [{c: r.get(c) for c in cot} | ({s["nguon"]: t} if s.get("nguon") else {}) for t, d in zip(s["tu"], ds) for r in d]

    def ham(self, s):
        """Lối ra: việc không ghép được bằng phép có sẵn."""
        moi = {}
        exec(s["python"], moi)
        self.dung |= set(self.bang)
        self.chu |= set(re.findall(r"[\"']([^\"'\n]+)[\"']", s["python"]))
        d = moi["f"]({k: [dict(r) for r in v] for k, v in self.bang.items()})
        if not isinstance(d, list) or not all(isinstance(r, dict) for r in d):
            raise Loi("hàm f phải trả về list dict")
        self.tinh_ra |= {c for r in d for c in r}
        return d

    PHEP = ("loc", "them", "noi", "gom", "sap", "phan_bo", "tach", "ghep", "ham")

    def ra(self, m, r=None, dong=None):
        if isinstance(m, str) and m.startswith("="):
            v = self.tinh(self.ct(m, dong or []), r or {})
            return v.isoformat() if isinstance(v, date) else v
        if isinstance(m, list):
            return [self.ra(x, r, dong) for x in m]
        if not isinstance(m, dict):
            if isinstance(m, str):
                self.chu.add(m)
            return m
        if "tung_dong" in m:
            d = self.lay(m["tung_dong"])
            if m.get("neu"):
                c = self.ct(m["neu"], d)
                d = [x for x in d if self.tinh(c, x)]
            if "khoa" in m:
                return {str(self.ra(m["khoa"], x, d)): self.ra(m["thanh"], x, d) for x in d}
            return [self.ra(m["thanh"], x, d) for x in d]
        if "mot_o" in m:
            d = self.lay(m["mot_o"])
            return self.ra(m["lay"], d[0], d) if d else None
        return {k: self.ra(v, r, dong) for k, v in m.items()}

    def chay(self, k):
        self.tinh_ra = set()
        if not isinstance(k, dict) or "ra" not in k:
            raise Loi('phải là {"doc": [...], "tinh": [...], "ra": ...}')
        for b in k.get("doc") or []:
            if not isinstance(b.get("dong"), list) or not all(isinstance(r, dict) for r in b["dong"]):
                raise Loi(f"doc: bảng {b.get('ten')!r} phải có \"dong\" là list đối tượng")
            if b.get("ten") in self.bang:
                raise Loi(f"doc: bảng `{b['ten']}` đã có sẵn đủ mọi dòng, dòng in trong đề chỉ là mẫu; bỏ phần doc này, dùng thẳng bảng đó trong `tinh`")
            cot = list(dict.fromkeys(c for r in b["dong"] for c in r))
            self.bang[b["ten"]] = [{c: r.get(c) for c in cot} for r in b["dong"]]
        for i, s in enumerate(k.get("tinh") or [], 1):
            noi = f"bước {i} ({s.get('ten')})" if isinstance(s, dict) else f"bước {i}"
            try:
                if s.get("phep") not in self.PHEP:
                    raise Loi(f"không có phép {s.get('phep')!r}; chỉ có {', '.join(self.PHEP)}")
                self.bang[s["ten"]] = getattr(self, s["phep"])(s)
            except Loi as e:
                raise Loi(f"{noi}: {e}") from None
            except KeyError as e:
                raise Loi(f"{noi}: thiếu khóa {e}") from None
            except Exception as e:
                raise Loi(f"{noi}: {type(e).__name__}: {e}") from None
        try:
            return self.ra(k["ra"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise Loi(f"ra: {type(e).__name__}: {e}") from None


def bo_quen(dl, de, chu, code=""):
    """Giá trị phân loại có thật mà đề nhắc tới nhưng lời giải không đụng tới; và mã viết hoa đề nêu mà lời giải không có."""
    ra, d, co = [], f" {khong_dau(de)} ", [khong_dau(c) for c in chu]
    for t, m in dl.items():
        for c in m[0] if m else {}:
            g = collections.Counter(str(r[c]) for r in m if r.get(c) not in (None, ""))
            if not 2 <= len(g) <= 12 or len(g) == len(m) or any(re.search(r"\d", v) for v in g):
                continue
            for v, n in g.items():
                ten = khong_dau(re.sub(r"\(.*?\)", "", v))
                if ten and f" {ten} " in d and not any(x and (x == ten or f" {x} " in f" {khong_dau(v)} " or f" {ten} " in f" {x} ") for x in co):
                    ra.append(f"bảng `{t}`, cột [{c}]: {n} dòng có giá trị {v!r} mà lời giải không nhắc tới, trong khi đề có nói tới")
    for ma in dict.fromkeys(re.findall(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b", de)):
        if not any(ma in c for c in chu) and ma not in code:
            ra.append(f"đề có {ma} mà lời giải không nhắc tới")
    return ra


def giai(k, dl, de):
    """(kết quả, lỗi phải sửa, điều nên xem lại)."""
    may = May(dl)
    try:
        kq = may.chay(k)
    except Loi as e:
        return None, str(e), []
    doc = {str(v) for b in k.get("doc") or [] for r in b["dong"] for v in r.values()}
    xem = bo_quen(dl, de, may.chu | doc | set(re.findall(r'"([^"]+)"', json.dumps(k, ensure_ascii=False))))
    xem += [f"bảng `{s['ten']}` tính ra mà không dùng" for s in k.get("tinh") or [] if s["ten"] not in may.dung]
    return kq, None, xem


if __name__ == "__main__":
    v = json.load(sys.stdin)
    print("\n@@" + json.dumps(giai(v["khung"], v["dl"], v["de"]), ensure_ascii=False, default=str))
