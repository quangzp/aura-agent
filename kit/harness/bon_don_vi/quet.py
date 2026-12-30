#!/usr/bin/env python3
"""Chạy trong container: liệt kê mọi tệp của bài, lấy chữ và mô tả các bảng, in ra một JSON (chỉ đọc).

Dùng: python3 quet.py THƯ_MỤC [--nhu ĐƯỜNG_DẪN_GHI_RA] [--nhat-ky TỆP_CSV]. Cần doc.py nằm cùng chỗ (hoặc ở ../cong_cu).
Có --nhat-ky thì mọi tệp nhật ký được đọc thành một bảng ghi vào TỆP_CSV (nhat_ky.py).
Bảng do code đọc để model không phải chép số liệu.
"""
import argparse
import codecs
import csv
import datetime
import gzip
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (HERE, os.path.join(HERE, "..", "cong_cu")):
    if os.path.exists(os.path.join(p, "doc.py")):
        sys.path.insert(0, p)
        sys.path.append(os.path.join(p, "thu_vien.zip"))
        break
import doc  # noqa: E402

MAX_TEP = 400
MAX_CHU = 60_000
MAX_CHU_TONG = 600_000
MAX_DONG = 200_000
# Bảng nhỏ thì đưa đủ dòng, khỏi phải mở lại tệp.
DONG_DU, COT_DU = 15, 12
VAN_BAN = (".txt", ".md", ".html", ".htm", ".eml", ".docx", ".log", ".json", ".xml", ".yaml", ".yml", ".ini", ".conf", ".cfg", ".env", ".sql", ".gz")


def chuoi(v):
    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        return v.strftime("%Y-%m-%d" if v.time() == datetime.time(0) else "%Y-%m-%d %H:%M")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def kieu(gia_tri):
    if all(re.fullmatch(r"-?[\d.,]*\d", g) for g in gia_tri):
        return "số"
    if all(re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}([ T][\d:.]+)?", g) for g in gia_tri):
        return "ngày"
    return "chữ"


def khuon(s):
    """Dạng của một giá trị: PRD12 -> A9. Dùng để biết dòng đầu là tiêu đề hay đã là dữ liệu."""
    return re.sub(r"\d+", "9", re.sub(r"[^\W\d_]+", "A", s))


def mo_ta_bang(ten, luoi, dong_dau=1, cot_dau=0):
    """luoi: danh sách dòng, mỗi dòng là danh sách chuỗi. dong_dau: số dòng thật của dòng đầu trong tệp."""
    rong = max((len(d) for d in luoi), default=0)
    luoi = [d + [""] * (rong - len(d)) for d in luoi]
    tieu_de = next(
        (i for i, d in enumerate(luoi[:15])
         if sum(1 for o in d if o) >= max(1 if rong == 1 else 2, 0.6 * rong) and not any(re.fullmatch(r"-?[\d.,]*\d", o) for o in d if o)),
        None,
    )
    dau = tieu_de or 0
    if tieu_de is not None:
        for j, o in enumerate(luoi[tieu_de]):
            if "9" in khuon(o) and khuon(o) in {khuon(d[j]) for d in luoi[tieu_de + 1 :] if d[j]}:
                tieu_de = None  # dòng này cùng dạng với các dòng dưới nên là dữ liệu, bảng không có tiêu đề
                break
    tren = [" | ".join(o for o in d if o) for d in luoi[:dau] if any(d)]
    than = [(dong_dau + i, d) for i, d in enumerate(luoi) if i >= dau and i != tieu_de and any(d)]
    ten_cot = luoi[tieu_de] if tieu_de is not None else [f"cột {cot_dau + j + 1}" for j in range(rong)]
    cot = []
    for j, t in enumerate(ten_cot):
        gt = [d[j] for _, d in than if d[j]]
        khac = list(dict.fromkeys(gt))
        cot.append({
            "ten": t or f"cột {cot_dau + j + 1}", "kieu": kieu(gt) if gt else "trống", "rong": len(than) - len(gt), "khac_nhau": len(khac),
            "khoa": len(than) > 1 and len(khac) == len(than), "gia_tri": [g[:60] for g in khac[:12]] if len(khac) <= 12 else [g[:60] for g in khac[:3]],
        })
    return {
        "ten": ten, "so_dong": len(than), "dong_tieu_de": dong_dau + tieu_de if tieu_de is not None else None, "phia_tren": tren[:10], "cot": cot,
        "dong": [[n, *d] for n, d in than] if len(than) <= DONG_DU and rong <= COT_DU else None,
    }


def bang_csv(path):
    with (gzip.open if path.lower().endswith(".gz") else open)(path, "rb") as f:
        data = f.read()
    chu = doc.giai_ma(data)
    canh_bao = []
    if chu.startswith("[không phải UTF-8"):
        canh_bao.append("tệp không phải UTF-8: chữ có dấu ở đây có thể sai, phải giải mã đúng bảng mã")
        chu = chu.split("\n", 1)[1]
    dau = chu.split("\n", 1)[0]
    phan_cach = max(",;\t|", key=dau.count)
    luoi = []
    for i, d in enumerate(csv.reader(io.StringIO(chu, newline=""), delimiter=phan_cach)):
        if i >= MAX_DONG:
            canh_bao.append(f"chỉ xét {MAX_DONG} dòng đầu")
            break
        luoi.append([o.strip() for o in d])
    b = mo_ta_bang("", luoi)
    b["canh_bao"] = canh_bao
    return [b]


def khoi_cot(luoi):
    """Tách các bảng nằm cạnh nhau: chỗ ngăn là cột trống hoàn toàn."""
    rong = max((len(d) for d in luoi), default=0)
    co = [any(j < len(d) and d[j] for d in luoi) for j in range(rong)]
    khoi, dau = [], None
    for j, c in enumerate([*co, False]):
        if c and dau is None:
            dau = j
        elif not c and dau is not None:
            khoi.append((dau, j))
            dau = None
    return khoi


def bang_xlsx(path):
    import openpyxl
    from openpyxl.utils import get_column_letter as chu_cot

    gia_tri, goc = openpyxl.load_workbook(path, data_only=True), openpyxl.load_workbook(path)
    out = []
    for ws in goc.worksheets:
        if not hasattr(ws, "iter_rows"):
            continue
        wv, luoi, ghi_chu, so_ct = gia_tri[ws.title], [], [], 0
        for row in ws.iter_rows(max_row=min(ws.max_row, MAX_DONG)):
            d = []
            for c in row:
                v = wv[c.coordinate].value
                la_ct = isinstance(c.value, str) and c.value.startswith("=")
                so_ct += la_ct
                d.append(chuoi(c.value if v is None else v))
                if c.comment:
                    ghi_chu.append(f"ô {c.coordinate} có ghi chú: {c.comment.text.strip()[:200]}")
                if c.value is not None and c.font and c.font.strike:
                    ghi_chu.append(f"ô {c.coordinate} bị gạch ngang: {chuoi(c.value)[:80]}")
            luoi.append(d)
        an = [str(n) for n, r in ws.row_dimensions.items() if r.hidden]
        if ws.sheet_state != "visible":
            ghi_chu.insert(0, "SHEET ẨN")
        if an:
            ghi_chu.append(f"dòng ẩn: {', '.join(an[:20])}")
        if so_ct:
            ghi_chu.append(f"có {so_ct} ô công thức")
        for a, b in khoi_cot(luoi) or [(0, 0)]:
            m = mo_ta_bang(ws.title, [d[a:b] for d in luoi], cot_dau=a)
            m["vung"] = f"cột {chu_cot(a + 1)}-{chu_cot(max(b, 1))}"
            m["canh_bao"] = ghi_chu[:30]
            out.append(m)
    return out


def chu_pdf(path):
    ra = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"], capture_output=True)
    if ra.returncode:
        raise RuntimeError(ra.stderr.decode("utf-8", "replace").strip()[:200] or "pdftotext lỗi")
    trang = ra.stdout.decode("utf-8", "replace").replace("\r\n", "\n").split("\f")[:-1]
    return trang, [i for i, t in enumerate(trang, 1) if len(t.strip()) < 20]


def quet_tep(path):
    low = path.lower()
    t = {"kich_thuoc": os.path.getsize(path)}
    if low.endswith(doc.ANH):
        return {**t, "loai": "anh"}
    if low.endswith(".pdf"):
        trang, anh = chu_pdf(path)
        return {**t, "loai": "pdf", "trang": trang, "trang_anh": anh}
    if low.endswith((".xlsx", ".xlsm")):
        return {**t, "loai": "bang", "bang": bang_xlsx(path)}
    if low.endswith((".csv", ".tsv", ".csv.gz")):
        return {**t, "loai": "bang", "bang": bang_csv(path)}
    if low.endswith(VAN_BAN) or "." not in os.path.basename(low):
        return {**t, "loai": "van_ban", "chu": doc.doc(path)}
    # Đuôi lạ (nhật ký xoay vòng .log.1, .bak, .rules) mà nội dung là chữ thì vẫn là văn bản.
    with open(path, "rb") as f:
        dau = f.read(8192)
    if dau and b"\0" not in dau and not low.endswith(".zip"):
        try:
            codecs.getincrementaldecoder("utf-8")().decode(dau)
            return {**t, "loai": "van_ban", "chu": doc.doc(path)}
        except UnicodeDecodeError:
            pass
    return {**t, "loai": "khac"}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("goc")
    ap.add_argument("--nhu")
    ap.add_argument("--nhat-ky")
    a = ap.parse_args()
    goc, nhu = a.goc, a.nhu or a.goc
    if a.nhat_ky:
        import nhat_ky
    ban_ghi, dong_la = [], []
    tep = []
    for r, ds, ns in os.walk(goc):
        ds[:] = sorted(d for d in ds if os.path.join(r, d) != os.path.join(goc, "output"))
        tep += [os.path.join(r, n) for n in sorted(ns) if not n.startswith(".")]
    # Tài liệu của đề thường ở files/, xét trước để không bị cắt khi bài có rất nhiều tệp.
    tep.sort(key=lambda p: (not p.startswith(os.path.join(goc, "files")), p))
    out, tong = [], 0
    for p in tep[:MAX_TEP]:
        try:
            t = quet_tep(p)
        except Exception as e:
            t = {"loai": "khac", "loi": f"{type(e).__name__}: {e}"[:300]}
        ten = nhu.rstrip("/") + "/" + os.path.relpath(p, goc).replace(os.sep, "/")
        if a.nhat_ky and t["loai"] == "van_ban":
            ds, la, ly_do = nhat_ky.thu(p, ten)
            if ds:
                ban_ghi += ds
                dong_la += la
                t = {"kich_thuoc": t["kich_thuoc"], "loai": "nhat_ky", "so": len(ds), "la": len(la)}
            elif ly_do:
                t["nhat_ky_loi"] = ly_do
        for k in ("chu", "trang"):
            if k in t:
                dai = len(t[k]) if k == "chu" else sum(map(len, t[k]))
                if dai > MAX_CHU or tong + dai > MAX_CHU_TONG:
                    t["bi_cat"] = dai
                    if k == "chu":
                        t[k] = t[k][: min(MAX_CHU, max(0, MAX_CHU_TONG - tong))]
                    else:
                        giu, con = [], min(MAX_CHU, max(0, MAX_CHU_TONG - tong))
                        for x in t[k]:
                            giu.append(x[:con])
                            con = max(0, con - len(x))
                        t[k] = giu
                    dai = min(dai, MAX_CHU)
                tong += dai
        t["duong_dan"] = ten
        out.append(t)
    ra = {"tep": out, "bo_qua": max(0, len(tep) - MAX_TEP)}
    if ban_ghi:
        ra["nhat_ky"] = nhat_ky.ghi(ban_ghi, dong_la, a.nhat_ky)
    print(json.dumps(ra, ensure_ascii=False))


if __name__ == "__main__":
    main()
