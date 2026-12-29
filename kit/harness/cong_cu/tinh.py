#!/usr/bin/env python3
"""Các phép tính hay phải làm lại, đã viết và thử sẵn. Chỉ đọc, không sửa tệp nào. Cột nào, điều kiện gì là do quy định của đề.

  tra    tra bảng/từ điển theo khóa và ngày hiệu lực
  sha    so mã băm của tệp với bảng ghi sẵn; không có bảng thì tìm các tệp trùng nội dung
  chuoi  dựng chuỗi theo cột cha (gói gia tăng, phụ lục, bản sửa đổi), dừng ở mục bị bỏ
  ngay   cộng ngày, tháng, ngày làm việc; đếm số ngày giữa hai ngày
  khoang gộp các khoảng ngày chồng nhau rồi đếm số ngày
  tien   đọc số tiền viết bằng số hoặc bằng chữ, so xem có khớp nhau
  log    đọc nhật ký nhiều định dạng, quy giờ về một múi giờ
  dang   soi số nào đúng dạng CCCD, SDT, HO_CHIEU

Cách dùng từng lệnh: python3 tinh.py LỆNH -h
Bảng là csv (tự nhận , ; tab |), xlsx (TỆP.xlsx#TênSheet), json hoặc jsonl. Ngày: 2026-09-08, 08/09/2026, 08-09-2026 (ngày trước, tháng sau), có thể kèm giờ.
"""
import argparse
import calendar
import csv
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import unicodedata

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__)), "/tmp/cong_cu/thu_vien.zip"]
IN_TOI_DA = 200


class Loi(Exception):
    pass


def chu(path):
    data = open(path, "rb").read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    try:
        return data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1258", "replace")


def o(v):
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.date().isoformat() if v.time() == dt.time() else v.isoformat(" ")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return unicodedata.normalize("NFC", str(v)).strip()


def bang(path):
    """Các dòng của bảng, mỗi dòng là dict cột → chữ."""
    path, _, sheet = path.partition("#")
    if not os.path.isfile(path):
        raise Loi(f"không có tệp {path}")
    if path.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl

        wb = openpyxl.load_workbook(path, data_only=True)
        if not sheet and len(wb.sheetnames) > 1:
            raise Loi(f"{path} có nhiều sheet, ghi rõ {path}#TÊN: {', '.join(wb.sheetnames)}")
        if sheet and sheet not in wb.sheetnames:
            raise Loi(f"{path} không có sheet {sheet!r}, chỉ có: {', '.join(wb.sheetnames)}")
        hang = [[o(c) for c in r] for r in wb[sheet or wb.sheetnames[0]].iter_rows(values_only=True)]
    else:
        text = chu(path)
        if path.lower().endswith((".json", ".jsonl")):
            try:
                ds = json.loads(text)
            except ValueError:
                ds = [json.loads(d) for d in text.splitlines() if d.strip()]
            if not isinstance(ds, list) or not all(isinstance(r, dict) for r in ds):
                raise Loi(f"{path} không phải mảng các dòng JSON")
            return [{o(k): o(v) for k, v in r.items()} for r in ds]
        dau = next((d for d in text.splitlines() if d.strip()), "")
        ngan = max(",;\t|", key=dau.count)
        hang = [[o(c) for c in r] for r in csv.reader(io.StringIO(text), delimiter=ngan)]
    hang = [r for r in hang if any(r)]
    if not hang:
        return []
    cot = hang[0]
    return [dict(zip(cot, r + [""] * (len(cot) - len(r)))) for r in hang[1:]]


def co_cot(dong, cot, path):
    if dong and (thieu := [c for c in cot if c not in dong[0]]):
        raise Loi(f"{path} không có cột {', '.join(thieu)}; các cột: {', '.join(dong[0])}")


NGAY_RE = re.compile(r"\s*(?:(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})|(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}))(?:[T ]+(\d{1,2}):(\d\d)(?::(\d\d))?(?:\.\d+)?)?\s*$")


def ngay(s):
    """datetime của một ngày viết theo năm-tháng-ngày hoặc ngày-tháng-năm."""
    if not (m := NGAY_RE.match(o(s))):
        raise Loi(f"không đọc được ngày {s!r}")
    y, thang, d = (m[1], m[2], m[3]) if m[1] else (m[6], m[5], m[4])
    try:
        return dt.datetime(int(y), int(thang), int(d), int(m[7] or 0), int(m[8] or 0), int(m[9] or 0))
    except ValueError:
        raise Loi(f"ngày không có thật: {s!r} (đọc theo ngày/tháng/năm)")


def cuoi(s):
    """Biên cuối: chỉ ghi ngày thì tính hết ngày đó."""
    d = ngay(s)
    return d if ":" in o(s) else d.replace(hour=23, minute=59, second=59)


def cap(s):
    trai, _, phai = s.partition("=")
    return trai.strip(), (phai or trai).strip()


def ds(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def dieu_kien(loc):
    """--loc cot=a|b giữ dòng có giá trị đó; cot!=a thì bỏ."""
    ra = []
    for x in loc or []:
        if not (m := re.match(r"(.+?)(!?=)(.*)$", x)):
            raise Loi(f"--loc phải có dạng cot=giá_trị hoặc cot!=giá_trị, nhận {x!r}")
        ra.append((m[1].strip(), m[2] == "=", {o(v) for v in m[3].split("|")}))
    return ra


def dat(dong, dk):
    return all((dong[c] in gt) == giu for c, giu, gt in dk)


def in_ra(ket_qua, ra):
    if ra:
        with open(ra, "w", encoding="utf-8") as f:
            json.dump(ket_qua, f, ensure_ascii=False, indent=1)
        print(f"[đã ghi {len(ket_qua)} dòng vào {ra}]")
    for r in ket_qua[:IN_TOI_DA]:
        print(json.dumps(r, ensure_ascii=False))
    if len(ket_qua) > IN_TOI_DA:
        print(f"[còn {len(ket_qua) - IN_TOI_DA} dòng chưa in; thêm --ra TỆP.json để lấy đủ]")


def tra(a):
    td = bang(a.tu_dien)
    khoa = [cap(x) for x in ds(a.khop)]
    hl = ds(a.hieu_luc)
    if bool(hl) != bool(a.ngay) or len(hl) not in (0, 2):
        raise Loi("--ngay và --hieu-luc TỪ,ĐẾN phải đi cùng nhau")
    uu = [(c, h or "lon") for c, _, h in (x.partition(":") for x in ds(a.uu_tien))]
    if sai := [h for _, h in uu if h not in ("lon", "nho")]:
        raise Loi(f"--uu-tien chỉ nhận cot:lon hoặc cot:nho, không nhận {sai[0]!r}")
    dk, lay = dieu_kien(a.loc), ds(a.lay)
    co_cot(td, [t for _, t in khoa] + hl + [c for c, _ in uu] + [c for c, *_ in dk] + lay, a.tu_dien)
    td = [r for r in td if dat(r, dk)]

    def hang(v):
        try:
            return (1, ngay(v).timestamp(), "")
        except Loi:
            return (0, float(v), "") if re.fullmatch(r"-?\d+(\.\d+)?", v) else (-1, 0.0, v)

    ra, gop, dem = [], {}, {}
    for path in a.du_lieu:
        dong = bang(path)
        co_cot(dong, [d for d, _ in khoa] + ([a.ngay] if a.ngay else []) + ds(a.bo_trong), path)
        gop[path] = {c: [] for c in lay}
        for n, r in enumerate(dong, 2):
            kq = {"tep": path, "dong": n, **{d: r[d] for d, _ in khoa}, **({a.ngay: r[a.ngay]} if a.ngay else {})}
            if trong := [c for c in ds(a.bo_trong) if not r[c]]:
                ra.append({**kq, "ket_luan": f"BỎ: ô {', '.join(trong)} trống"})
                continue
            hop = [t for t in td if all(r[d] == t[k] for d, k in khoa)]
            if hl:
                luc = ngay(r[a.ngay])
                hop = [t for t in hop if (not t[hl[0]] or ngay(t[hl[0]]) <= luc) and (not t[hl[1]] or luc <= cuoi(t[hl[1]]))]
            so_khop = len(hop)
            for c, h in uu:
                if hop:
                    chon = (max if h == "lon" else min)(hang(t[c]) for t in hop)
                    hop = [t for t in hop if hang(t[c]) == chon]
            khac = {tuple(t[c] for c in lay) for t in hop}
            if not hop:
                kq["ket_luan"] = "KHÔNG KHỚP dòng nào"
            elif len(khac) > 1:
                kq["ket_luan"] = f"CHƯA QUYẾT ĐƯỢC: {len(hop)} dòng cùng khớp, kết quả khác nhau {sorted(khac)}; thêm --uu-tien theo quy định"
            else:
                kq |= dict(zip(lay, khac.pop())) | {"so_dong_khop": so_khop, "ket_luan": "KHỚP"}
                for c in lay:
                    if kq[c] not in gop[path][c]:
                        gop[path][c].append(kq[c])
            ra.append(kq)
            dem[kq["ket_luan"].split(":")[0]] = dem.get(kq["ket_luan"].split(":")[0], 0) + 1
    in_ra(ra, a.ra)
    print("Gộp theo tệp (các giá trị khác nhau):")
    for p, v in gop.items():
        print(json.dumps({"tep": p, **v}, ensure_ascii=False))
    print("Đếm:", json.dumps(dem, ensure_ascii=False))


def cac_tep(ds_duong):
    ra = []
    for p in ds_duong:
        if os.path.isdir(p):
            ra += [os.path.join(g, f) for g, _, fs in os.walk(p) for f in fs]
        elif os.path.isfile(p):
            ra.append(p)
        else:
            raise Loi(f"không có {p}")
    return sorted(dict.fromkeys(p.replace(os.sep, "/") for p in ra))


def sha(a):
    tep = cac_tep(a.tep)
    if not a.bang:
        nhom = {}
        for p in tep:
            nhom.setdefault(hashlib.sha256(open(p, "rb").read()).hexdigest(), []).append(p)
        trung = [v for v in nhom.values() if len(v) > 1]
        print(f"{len(tep)} tệp, {len(nhom)} nội dung khác nhau, {len(trung)} nhóm trùng từng byte:")
        in_ra([{"trung": v} for v in trung], a.ra)
        return
    dong = bang(a.bang)
    if not a.cot_tep or not a.cot_ma:
        raise Loi(f"cần --cot-tep và --cot-ma; các cột của bảng: {', '.join(dong[0]) if dong else '(rỗng)'}")
    co_cot(dong, [a.cot_tep, a.cot_ma], a.bang)
    thuat = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}
    theo_ten = {}
    for p in tep:
        theo_ten.setdefault(os.path.basename(p), []).append(p)
    ra, da = [], set()
    for r in dong:
        ten, ma = r[a.cot_tep], r[a.cot_ma].lower()
        hop = [p for p in theo_ten.get(os.path.basename(ten), []) if p == ten or p.endswith("/" + ten.lstrip("./"))]
        if len(hop) != 1:
            ra.append({"tep": ten, "ket_luan": "KHÔNG THẤY TỆP" if not hop else f"TRÙNG TÊN: {hop}"})
            continue
        da.add(hop[0])
        if len(ma) not in thuat:
            ra.append({"tep": ten, "ket_luan": f"MÃ TRONG BẢNG KHÔNG ĐỦ DÀI: {ma!r}"})
            continue
        that = hashlib.new(thuat[len(ma)], open(hop[0], "rb").read()).hexdigest()
        ra.append({"tep": ten, "ket_luan": "ĐÚNG" if that == ma else "SAI", **({} if that == ma else {"that": that, "trong_bang": ma})})
    in_ra(ra, a.ra)
    for k in ("ĐÚNG", "SAI", "KHÔNG THẤY TỆP"):
        print(f"{k}: {', '.join(r['tep'] for r in ra if r['ket_luan'] == k) or 'không có'}")
    bang_that = os.path.realpath(a.bang.partition("#")[0])
    if ngoai := [p for p in tep if p not in da and os.path.realpath(p) != bang_that]:
        print(f"Có tệp nhưng bảng không ghi: {', '.join(ngoai)}")


def chuoi(a):
    dong = bang(a.bang)
    co_cot(dong, [a.ma, a.cha] + ([a.ngay] if a.ngay else []) + ([a.ten] if a.ten else []), a.bang)
    if a.den and not a.ngay:
        raise Loi("--den cần có --ngay CỘT")
    theo = {}
    for r in dong:
        if r[a.ma] in theo:
            raise Loi(f"mã {r[a.ma]} có hai dòng")
        theo[r[a.ma]] = r
    ten = lambda r: r[a.ten or a.ma]
    bo = {o(x) for x in ds(a.bo)}
    if la := bo - {v for r in dong for v in (r[a.ma], ten(r))}:
        raise Loi(f"--bo có mục không có trong bảng: {', '.join(sorted(la))}")
    luc = lambda r: ngay(r[a.ngay]) if a.ngay else dt.datetime.min
    han = cuoi(a.den) if a.den else None
    ly = {}
    for m, r in theo.items():
        if r[a.ma] in bo or ten(r) in bo:
            ly[m] = "nằm trong --bo"
        elif han and luc(r) > han:
            ly[m] = f"sau mốc {a.den}"
    con = {}
    for m, r in theo.items():
        con.setdefault(r[a.cha], []).append(m)
    goc = sorted((m for m, r in theo.items() if not r[a.cha]), key=lambda m: luc(theo[m]), reverse=True)
    da = set()
    print("Các chuỗi, gốc mới nhất đứng trước. Áp dụng theo đúng thứ tự trong `dung`:" if a.ngay else "Các chuỗi. Áp dụng theo đúng thứ tự trong `dung`:")
    for g in goc:
        dung, loai, hang = [], [], [(g, None)]
        while hang:
            m, vi = hang.pop(0)
            da.add(m)
            vi = vi or ly.get(m)
            if vi:
                loai.append({"muc": ten(theo[m]), "vi": vi})
            else:
                dung.append(m)
            sau = vi and (vi if vi.startswith("nối sau") else f"nối sau {ten(theo[m])} đã bị bỏ")
            hang += [(c, sau) for c in sorted(con.get(m, []), key=lambda m: luc(theo[m])) if c not in da]
        dung.sort(key=lambda m: luc(theo[m])) if a.ngay else None
        nhanh = [ten(theo[m]) for m in dung if len([c for c in con.get(m, []) if c in dung]) > 1]
        print(json.dumps({"goc": ten(theo[g]), **({"ngay": theo[g][a.ngay]} if a.ngay else {}), "dung": [ten(theo[m]) for m in dung], "bo": loai, **({"re_nhanh_tai": nhanh} if nhanh else {})}, ensure_ascii=False))
    if con_lai := [m for m in theo if m not in da]:
        print("Mồ côi (cha không có trong bảng, hoặc nối vào mục mồ côi): " + ", ".join(f"{ten(theo[m])} (cha {theo[m][a.cha]})" for m in con_lai))


THU = {"t2": 0, "t3": 1, "t4": 2, "t5": 3, "t6": 4, "t7": 5, "cn": 6}


def cong_thang(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return d.replace(year=y, month=m + 1, day=min(d.day, calendar.monthrange(y, m + 1)[1]))


def nghi_cua(a):
    if sai := [t for t in ds(a.nghi_tuan) if t.lower() not in THU]:
        raise Loi(f"--nghi-tuan chỉ nhận t2..t7,cn, không nhận {sai[0]!r}")
    tuan, le = {THU[t.lower()] for t in ds(a.nghi_tuan)}, {ngay(x).date() for x in ds(a.nghi_le)}
    return lambda d: d.weekday() in tuan or d.date() in le


def lenh_ngay(a):
    d, nghi = ngay(a.ngay), nghi_cua(a)
    thu = lambda d: "Chủ nhật" if d.weekday() == 6 else f"thứ {d.weekday() + 2}"
    if a.den:
        e = ngay(a.den)
        n = (e.date() - d.date()).days
        print(f"{d:%Y-%m-%d} ({thu(d)}) → {e:%Y-%m-%d} ({thu(e)})")
        print(f"số ngày, không tính ngày đầu: {n}\nsố ngày, tính cả ngày đầu và ngày cuối: {n + 1 if n >= 0 else n - 1}")
        if n >= 0 and (a.nghi_tuan or a.nghi_le):
            lam = [not nghi(d + dt.timedelta(i)) for i in range(n + 1)]
            print(f"số ngày làm việc, không tính ngày đầu: {sum(lam[1:])}\nsố ngày làm việc, tính cả ngày đầu: {sum(lam)}")
        return
    if not a.cong:
        raise Loi("cần --den NGÀY để đếm, hoặc --cong 3ngay | 12thang | 5lamviec (có thể âm)")
    for x in ds(a.cong):
        if not (m := re.fullmatch(r"([+-]?\d+)(ngay|thang|nam|lamviec)", x)):
            raise Loi(f"--cong nhận 3ngay, 12thang, 2nam, 5lamviec; không nhận {x!r}")
        n, loai = int(m[1]), m[2]
        if loai == "ngay":
            d += dt.timedelta(n)
        elif loai in ("thang", "nam"):
            d = cong_thang(d, n * (12 if loai == "nam" else 1))
        else:
            if not a.nghi_tuan:
                raise Loi("cộng ngày làm việc phải ghi --nghi-tuan theo quy định, ví dụ cn hoặc t7,cn")
            if len(ds(a.nghi_tuan)) >= 7:
                raise Loi("--nghi-tuan không được là cả tuần")
            for _ in range(abs(n)):
                d += dt.timedelta(1 if n > 0 else -1)
                while nghi(d):
                    d += dt.timedelta(1 if n > 0 else -1)
    print(f"{d:%Y-%m-%d} ({thu(d)}, {d:%d/%m/%Y})")


def khoang(a):
    nhom = {}
    if a.bang:
        if not a.tu or not a.den:
            raise Loi("--bang cần --tu CỘT và --den CỘT")
        dong, dk = bang(a.bang), dieu_kien(a.loc)
        co_cot(dong, [a.tu, a.den] + ds(a.nhom) + [c for c, *_ in dk], a.bang)
        for r in dong:
            if dat(r, dk):
                nhom.setdefault(" | ".join(r[c] for c in ds(a.nhom)), []).append((ngay(r[a.tu]).date(), ngay(r[a.den]).date()))
    for k in a.khoang:
        if len(p := k.split("..")) != 2:
            raise Loi(f"khoảng viết dạng TỪ..ĐẾN, nhận {k!r}")
        nhom.setdefault("", []).append((ngay(p[0]).date(), ngay(p[1]).date()))
    mot = dt.timedelta(1)
    for ten, ks in nhom.items():
        if nguoc := [k for k in ks if k[1] < k[0]]:
            raise Loi(f"khoảng ngược: {nguoc[0][0]}..{nguoc[0][1]}")
        gop = []
        for t, d in sorted(ks):
            if gop and t <= gop[-1][1]:
                gop[-1][1] = max(gop[-1][1], d)
            else:
                gop.append([t, d])
        ngay_co = {t + i * mot for t, d in ks for i in range((d - t).days + 1)}
        print(json.dumps({**({"nhom": ten} if ten else {}), "gop": [f"{t}..{d}" for t, d in gop], "so_ngay_khong_tinh_ngay_cuoi": sum((d - t).days for t, d in gop),
                          "so_ngay_tinh_ca_hai_dau": len(ngay_co), "neu_cong_don_khong_gop": sum((d - t).days for t, d in ks)}, ensure_ascii=False))


SO = {"không": 0, "một": 1, "mốt": 1, "hai": 2, "ba": 3, "bốn": 4, "tư": 4, "năm": 5, "lăm": 5, "nhăm": 5, "sáu": 6, "bảy": 7, "bẩy": 7, "tám": 8, "chín": 9}
BAC = {"nghìn": 10**3, "ngàn": 10**3, "triệu": 10**6, "tỷ": 10**9, "tỉ": 10**9}
BO_QUA = {"lẻ", "linh", "đồng", "chẵn", "và", "vnđ", "vnd", "đ"}


def doc_tien(s):
    """Số nguyên đồng của "23.450.000 đ" hoặc "hai mươi ba triệu bốn trăm năm mươi nghìn đồng"."""
    s = unicodedata.normalize("NFC", s).lower().strip()
    if re.search(r"\d", s):
        so = re.sub(r"\s*(?:đồng|vnđ|vnd|đ|₫|/-|\.-)?\s*(?:chẵn)?[.\s]*$", "", s)
        if re.fullmatch(r"\d{1,3}([., ])\d{3}(?:\1\d{3})*(?:,0+)?|\d+", so):
            return int(re.sub(r"\D", "", re.sub(r",0{1,2}$", "", so)))
        raise Loi(f"không chắc đọc số tiền {s!r} thế nào")
    tong = cum = 0
    don = None  # chữ số đang chờ hàng trăm, mươi
    muoi = False
    truoc = 10**12
    tu = re.findall(r"\w+", s)
    if not tu or not any(t in SO or t == "mười" for t in tu):
        raise Loi(f"không phải số tiền: {s!r}")
    for t in tu:
        if t in BO_QUA:
            continue
        if t in SO:
            if don is not None:
                raise Loi(f"hai chữ số liền nhau ở {t!r} trong {s!r}")
            don = SO[t]
        elif t in ("trăm", "mươi"):
            if don is None:
                raise Loi(f"thiếu chữ số trước {t!r} trong {s!r}")
            cum, don, muoi = cum + don * (100 if t == "trăm" else 10), None, t == "mươi"
        elif t in ("mười", "chục"):
            cum, don = cum + (don or 1) * 10, None
        elif t in BAC:
            cum, don = cum + (don or 0), None
            if BAC[t] == 10**9:
                tong, cum, truoc = (tong + cum) * 10**9, 0, 10**9
            else:
                if BAC[t] >= truoc:
                    raise Loi(f"thứ tự nghìn, triệu không đúng trong {s!r}")
                tong, cum, truoc = tong + cum * BAC[t], 0, BAC[t]
        else:
            raise Loi(f"không hiểu chữ {t!r} trong {s!r}")
    return tong + cum + (don or 0)


def tien(a):
    so = [doc_tien(x) for x in a.so]
    for x, n in zip(a.so, so):
        print(f"{n}\t{n:,}\t{x}".replace(",", "."))
    if len(so) > 1:
        print("KHỚP: mọi số bằng nhau" if len(set(so)) == 1 else "LỆCH: các số không bằng nhau")


GIO = r"(\d{4}-\d\d-\d\d|\d\d[-/]\d\d[-/]\d{4})[T ](\d\d:\d\d:\d\d)(?:[.,]\d+)?"
MUI = r"(Z\b|UTC\b|GMT\b|[+-]\d\d:?\d\d)"
GIO_RE = re.compile(GIO + r"\"?,?\s*(?:\"?tz\"?\s*[:=]\s*\"?)?" + MUI + "?")
MUC_RE = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERROR|CRITICAL|FATAL)\b")


def lech(m):
    if m in ("Z", "UTC", "GMT"):
        return 0
    return (1 if m[0] == "+" else -1) * (int(m[1:3]) * 60 + int(m[-2:]))


def log(a):
    ra, noi, bo, thieu_mui = [], 0, 0, 0
    for p in cac_tep(a.tep):
        cuoi_cung = None
        for n, d in enumerate(chu(p).splitlines(), 1):
            if not d.strip():
                continue
            if not (m := GIO_RE.search(d[:300])):
                if cuoi_cung is None:
                    bo += 1
                else:
                    noi += 1
                    cuoi_cung["dong_noi_tiep"] = cuoi_cung.get("dong_noi_tiep", 0) + 1
                continue
            mui = m[3]
            if not mui:
                if a.mac_dinh is None:
                    thieu_mui += 1
                    if thieu_mui == 1:
                        dau = f"{p} dòng {n}"
                    continue
                mui = a.mac_dinh
            t = ngay(f"{m[1]} {m[2]}") + dt.timedelta(minutes=lech(a.gio) - lech(mui))
            muc = MUC_RE.search(d)
            cuoi_cung = {"tep": p, "dong": n, "gio": t.isoformat(" "), "muc": muc[1] if muc else "", "chu": d.strip()}
            if not a.ngay or t.date() == ngay(a.ngay).date():
                ra.append(cuoi_cung)
    if thieu_mui:
        raise Loi(f"{thieu_mui} dòng không ghi múi giờ (đầu tiên: {dau}); thêm --mac-dinh +07:00 hoặc Z theo quy định")
    ra.sort(key=lambda r: r["gio"])
    if a.ra:
        with open(a.ra, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in ra)
    print(f"{len(ra)} dòng nhật ký{' ngày ' + a.ngay if a.ngay else ''}, giờ đã quy về {a.gio}" + (f", ghi vào {a.ra} (jsonl: tep, dong, gio, muc, chu)" if a.ra else "; thêm --ra TỆP.jsonl để lấy đủ"))
    print(f"dòng nối tiếp (không có giờ riêng, thuộc dòng trên nó): {noi}; dòng đầu tệp không có giờ: {bo}")
    dem = {}
    for r in ra:
        dem.setdefault(r["tep"], {}).setdefault(r["muc"] or "(không rõ)", []).append(r["gio"])
    for p, v in dem.items():
        co = {g[:13] for gs in v.values() for g in gs}
        print(json.dumps({"tep": p, "dem": {k: len(g) for k, g in v.items()}, "gio_co_dong": sorted({int(c[11:]) for c in co}) if a.ngay else len(co)}, ensure_ascii=False))


def dang(a):
    import so_vn

    ra = []
    for p in a.tep:
        ra += [{"tep": p, "so": f.raw, "dang": f.kind or "", "ghi_chu": f.note} for f in so_vn.scan(chu(p), {"CCCD", "SDT", "HO_CHIEU"})]
    in_ra(ra, a.ra)
    print("ĐÚNG dạng chưa phải là đạt: còn xét nhãn, dấu gạch bỏ, danh sách loại trừ. Tệp nhị phân thì đưa bản chữ, không đưa tệp gốc.")


HEX_RE = re.compile(r"[0-9a-fA-F]+")
DO_SAN_DONG, DO_SAN_TEP = 5000, 400  # bảng lớn hơn thì để agent tự chọn lệnh


def la_ngay(v):
    try:
        return bool(ngay(v))
    except Loi:
        return False


def cot_ma_bam(dong):
    for c in dong[0]:
        gt = [r[c] for r in dong if r[c]]
        if len(gt) >= 2 and all(len(v) in (32, 40, 64, 128) and HEX_RE.fullmatch(v) for v in gt):
            return c


def cot_cha(dong):
    """(cột mã, cột mục cha): phần lớn ô cột cha trỏ tới mã của dòng khác, và có ít nhất một dòng gốc để trống."""
    for ma in dong[0]:
        id_ = [r[ma] for r in dong]
        if len(set(id_)) < len(id_) or not all(re.search(r"[^\W\d_]", v) for v in id_):  # số thứ tự, số lượng thì dễ trùng tình cờ
            continue
        for cha in dong[0]:
            tro = [r[cha] for r in dong if r[cha]]
            if cha != ma and 2 <= len(tro) < len(dong) and sum(v in id_ for v in tro) >= 0.6 * len(tro) and not any(r[cha] == r[ma] for r in dong):
                return ma, cha
    return None


def do_san(a):
    """Tự nhận bảng có cột mã băm hoặc cột mục cha rồi tính luôn; in JSON {bảng: chữ}."""
    tep = [p for p in cac_tep([a.goc]) if "/output/" not in p]
    ten_tep, ra = {}, {}
    for p in tep:
        ten_tep.setdefault(os.path.basename(p), []).append(p)
    for p in [p for p in tep if p.lower().endswith((".csv", ".xlsx"))][:DO_SAN_TEP]:
        try:
            if os.path.getsize(p) > 3_000_000 or not (dong := bang(p)) or len(dong) > DO_SAN_DONG:
                continue
        except Exception:
            continue  # nhiều sheet, sai định dạng: bỏ qua, agent tự xem
        phan, sai = [], {}
        c_ten = next((c for c in dong[0] if sum(os.path.basename(r[c]) in ten_tep for r in dong if r[c]) >= 0.5 * len(dong)), None)
        ma = cot_ma_bam(dong)
        if ma and c_ten:
            kq = {"ĐÚNG": [], "SAI": [], "KHÔNG THẤY TỆP": [], "TRÙNG TÊN, CHƯA SO": []}
            for r in dong:
                cung_ten = ten_tep.get(os.path.basename(r[c_ten]), [])
                hop = [q for q in cung_ten if os.path.dirname(q) == os.path.dirname(p)] or [q for q in cung_ten if q.endswith("/" + r[c_ten].lstrip("./"))]
                if len(hop) != 1:
                    kq["TRÙNG TÊN, CHƯA SO" if hop else "KHÔNG THẤY TỆP"].append(r[c_ten])
                    continue
                thuat = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}.get(len(r[ma]))
                dung = thuat and hashlib.new(thuat, open(hop[0], "rb").read()).hexdigest() == r[ma].lower()
                kq["ĐÚNG" if dung else "SAI"].append(r[c_ten])
                if not dung:
                    sai[r[c_ten]] = True
            phan.append(f"Mã băm thật của từng tệp so với cột `{ma}`:\n" + "\n".join(f"- {k}: {', '.join(v) or 'không có'}" for k, v in kq.items() if v or k == "SAI"))
        if cap_ := cot_cha(dong):
            c_ma, c_cha = cap_
            c_ngay = [c for c in dong[0] if all(la_ngay(r[c]) for r in dong)]
            c_ngay = c_ngay[0] if len(c_ngay) == 1 else None
            ten = c_ten or c_ma
            luc = lambda r: ngay(r[c_ngay]) if c_ngay else dt.datetime.min
            ghi = lambda r: r[ten] + (f" ({ngay(r[c_ngay]):%Y-%m-%d})" if c_ngay else "") + (" [SAI MÃ BĂM]" if r.get(c_ten or c_ma) in sai else "")
            con, da, ds_chuoi = {}, set(), []
            for r in dong:
                con.setdefault(r[c_cha], []).append(r)
            for g in sorted((r for r in dong if not r[c_cha]), key=luc, reverse=True):
                chuoi_, hang = [], [(g, "")]
                while hang:
                    r, truoc = hang.pop(0)
                    if r[c_ma] in da:
                        continue
                    da.add(r[c_ma])
                    chuoi_.append((" → " if chuoi_ else "") + ghi(r) + truoc)
                    sau = sorted(con.get(r[c_ma], []), key=luc)
                    hang += [(x, f" {{nối vào {r[ten]}}}" if len(sau) > 1 else "") for x in sau]
                ds_chuoi.append("".join(chuoi_))
            mo_coi = [f"{ghi(r)} (cha {r[c_cha]})" for r in dong if r[c_ma] not in da]
            phan.append(
                f"Các chuỗi theo cột `{c_cha}`" + (f", chuỗi có gốc mới nhất theo `{c_ngay}` đứng trước" if c_ngay else "") + f"; trong mỗi chuỗi là từ gốc tới ngọn, đúng thứ tự áp dụng ({len(ds_chuoi)} chuỗi TÁCH RỜI nhau):\n"
                + "\n".join(f"{i}. {c}" for i, c in enumerate(ds_chuoi, 1)) + (f"\n- Mồ côi, không nối được tới gốc nào: {', '.join(mo_coi)}" if mo_coi else "")
                + ("\n- Mỗi gốc là một điểm bắt đầu lại từ đầu, các chuỗi không nối tiếp nhau. Trước khi làm, trích nguyên văn câu quy định cho biết dùng một hay nhiều chuỗi và chọn chuỗi nào; không có câu nào bảo gộp thì không gộp các chuỗi." if len(ds_chuoi) > 1 else ""))
        if phan:
            ra[p] = "\n".join(phan)
    print(json.dumps(ra, ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    con = p.add_subparsers(dest="lenh", required=True, metavar="LỆNH")

    def lenh(ten, ham, mo_ta, vi_du):
        q = con.add_parser(ten, description=mo_ta, epilog="Ví dụ:\n  python3 tinh.py " + vi_du, formatter_class=argparse.RawDescriptionHelpFormatter)
        q.set_defaults(ham=ham)
        return q

    q = lenh("tra", tra, "Tra mỗi dòng dữ liệu vào từ điển. Nhiều dòng cùng khớp mà quy định chưa được khai thì báo CHƯA QUYẾT ĐƯỢC, không tự chọn.",
             "tra a.csv b.csv --tu-dien td.csv --khop he,ma=ma_truong --ngay ngay_ghi --hieu-luc tu_ngay,den_ngay --loc trang_thai=AP_DUNG --uu-tien tu_ngay:lon --lay loai --bo-trong gia_tri")
    q.add_argument("du_lieu", nargs="+")
    q.add_argument("--tu-dien", required=True)
    q.add_argument("--khop", required=True, help="cột khóa, phẩy ngăn cách; tên khác nhau thì cot_du_lieu=cot_tu_dien")
    q.add_argument("--ngay", help="cột ngày của dữ liệu")
    q.add_argument("--hieu-luc", help="hai cột từ ngày,đến ngày của từ điển; tính cả hai biên, ô trống là không giới hạn")
    q.add_argument("--loc", action="append", help="chỉ dùng dòng từ điển có cot=a|b, hoặc cot!=a; lặp lại được")
    q.add_argument("--uu-tien", help="nhiều dòng khớp thì chọn cot:lon hoặc cot:nho, theo thứ tự")
    q.add_argument("--lay", required=True, help="cột cần lấy")
    q.add_argument("--bo-trong", help="dòng dữ liệu có cột này trống thì bỏ")
    q.add_argument("--ra")
    q = lenh("sha", sha, "So mã băm (md5, sha1, sha256, sha512: tự nhận theo độ dài). Không có --bang thì tìm tệp trùng từng byte.", "sha /app/goi/a.zip /app/goi/b.zip --bang ds.csv --cot-tep tep --cot-ma sha256")
    q.add_argument("tep", nargs="+", help="tệp hoặc thư mục")
    q.add_argument("--bang")
    q.add_argument("--cot-tep")
    q.add_argument("--cot-ma")
    q.add_argument("--ra")
    q = lenh("chuoi", chuoi, "Dựng chuỗi theo cột cha. Mục bị bỏ kéo theo mọi mục nối sau nó. Chọn chuỗi nào là do quy định.", "chuoi ds.csv --ma ma --cha ma_cha --ten tep --ngay ngay_tao --den 2026-09-08 --bo tep_hong_1,tep_hong_2")
    q.add_argument("bang")
    q.add_argument("--ma", required=True)
    q.add_argument("--cha", required=True)
    q.add_argument("--ten", help="cột dùng để in, mặc định là cột mã")
    q.add_argument("--ngay", help="cột ngày, để xếp thứ tự")
    q.add_argument("--den", help="bỏ mục sau ngày này")
    q.add_argument("--bo", help="các mục phải bỏ, ghi theo mã hoặc tên")
    q = lenh("ngay", lenh_ngay, "Cộng ngày hoặc đếm số ngày. Cộng tháng theo lịch: 31/01 + 1 tháng là ngày cuối tháng 2.", "ngay 31/01/2026 --cong 12thang,5ngay\n  python3 tinh.py ngay 01/09/2026 --den 15/09/2026 --nghi-tuan cn --nghi-le 02/09/2026")
    q.add_argument("ngay")
    q.add_argument("--den")
    q.add_argument("--cong", help="3ngay, 12thang, 2nam, 5lamviec; phẩy ngăn cách, làm lần lượt; số âm viết --cong=-3ngay")
    q.add_argument("--nghi-tuan", help="ngày nghỉ hằng tuần: cn hoặc t7,cn")
    q.add_argument("--nghi-le", help="các ngày nghỉ lễ, phẩy ngăn cách")
    q = lenh("khoang", khoang, "Gộp các khoảng ngày chồng nhau để không đếm trùng.", "khoang 2026-01-03..2026-01-10 2026-01-08..2026-01-15\n  python3 tinh.py khoang --bang so.xlsx#SuaChua --tu nhan --den tra --nhom serial --loc loai=SUA")
    q.add_argument("khoang", nargs="*")
    q.add_argument("--bang")
    q.add_argument("--tu")
    q.add_argument("--den")
    q.add_argument("--nhom")
    q.add_argument("--loc", action="append")
    q = lenh("tien", tien, "Đọc số tiền bằng số hoặc bằng chữ. Đưa cả hai để biết có khớp.", 'tien "23.450.000 đ" "hai mươi ba triệu bốn trăm năm mươi nghìn đồng"')
    q.add_argument("so", nargs="+")
    q = lenh("log", log, "Đọc nhật ký (chữ, jsonl, key=value, .gz), quy mọi giờ về một múi. Dòng không có giờ riêng được tính vào dòng trên nó.", "log /app/logs --gio +07:00 --ngay 2026-04-12 --ra /tmp/log.jsonl")
    q.add_argument("tep", nargs="+")
    q.add_argument("--gio", required=True, help="múi giờ cần quy về, ví dụ +07:00")
    q.add_argument("--mac-dinh", help="múi giờ của dòng không ghi múi giờ")
    q.add_argument("--ngay", help="chỉ lấy dòng của ngày này, tính theo giờ đã quy")
    q.add_argument("--ra")
    q = lenh("dang", dang, "Đếm chữ số và so đầu số: số nào đúng dạng CCCD, SDT di động, HO_CHIEU.", "dang ban_chu_1.txt ban_chu_2.txt")
    q.add_argument("tep", nargs="+")
    q.add_argument("--ra")
    q = con.add_parser("do_san")  # harness gọi lúc đầu bài
    q.add_argument("goc")
    q.set_defaults(ham=do_san)
    a = p.parse_args()
    for k in ("gio", "mac_dinh"):
        if getattr(a, k, None) and not re.fullmatch(MUI.replace(r"\b", ""), getattr(a, k)):
            p.error(f"múi giờ viết +07:00 hoặc Z, nhận {getattr(a, k)!r}")
    a.ham(a)


if __name__ == "__main__":
    for luong in (sys.stdout, sys.stderr):
        luong.reconfigure(encoding="utf-8", errors="replace")
    try:
        main()
    except Loi as e:
        sys.exit(f"LỖI: {e}")
