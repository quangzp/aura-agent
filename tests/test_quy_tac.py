"""Luồng quy tắc: tải bảng của web, áp hai hàm quy tắc, kiểm sổ, chờ model. Không gọi gateway, không cần Docker."""
import asyncio, http.server, json, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
from types import SimpleNamespace as NS

GOC = Path(__file__).resolve().parents[1]
CC = GOC / "kit" / "harness" / "cong_cu"
sys.path[:0] = [str(GOC / "kit"), str(CC)]
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

import httpx, openai
import ap_quy_tac as ap, thu_web as tw
from harness.bon_don_vi import dieu_phoi as dp, memory as mm, quy_tac as q, thu_nguon as tn
from harness.bon_don_vi.plan import Buoc, Plan
from harness.llm import ModelPool

RA = "/app/output/answer.json"


# ---- bộ tải ----

def bang(dau, dong):
    return "<table>" + "".join("<tr>" + "".join(f"<{t}>{o}</{t}>" for o in h) + "</tr>" for t, h in [("th", dau), *(("td", d) for d in dong)]) + "</table>"


def trang(duong):
    menu = '<p><a href="/a/don">Đơn</a> <a href="/a?m=phieu">Phiếu</a> <a href="/logout">Thoát</a> <a href="/a/don/xoa">Xóa</a></p>'
    don = [(f"DH-{i}", "Đã giao" if i % 2 else "Mới", f"{i + 10}/03/2026") for i in range(1, 7)]
    link = lambda m: f'<a href="/a/don/xem?ma={m}">{m}</a>'
    if duong == "/a":
        return menu
    if duong.startswith("/a/don?trang=2") or duong == "/a/don":
        phan = don[3:] if "trang=2" in duong else don[:3]
        return menu + bang(["Mã đơn", "TT", "Ngày"], [(link(m), t, n) for m, t, n in phan]) + '<p><a href="/a/don?trang=1">1</a> <a href="/a/don?trang=2">2</a></p>'
    if duong.startswith("/a/don/xem?ma="):
        m = duong.split("=")[1]
        i = int(m[3:])
        return menu + f"<p>Phí: {i}.000 đ · Kênh: Web</p><p>Người nhận</p><p>Người {i}</p><p>Ghi chú</p><p>Hủy</p>" + bang(["SKU", "SL", "Giá"], [(f"A{i}", 2, "1.000 đ"), ("B", 1, "2.500 đ")]) + (bang(["Phiếu", "Tiền"], [("P1", "500 đ")]) if i == 1 else "")
    if duong == "/a?m=phieu":
        return menu + bang(["Phiếu", "Đơn", "Tiền"], [("P1", "DH-1", "500 đ"), ("P2", "DH-3", "1.500 đ")])
    return None


class May(http.server.BaseHTTPRequestHandler):
    da_goi = []

    def do_GET(self):
        self.da_goi.append(self.path)
        t = trang(self.path)
        self.send_response(200 if t else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((t or "không có").encode())

    def log_message(self, *a):
        pass


may = http.server.ThreadingHTTPServer(("127.0.0.1", 0), May)
threading.Thread(target=may.serve_forever, daemon=True).start()
tap, thieu, them = tw.thu([f"http://127.0.0.1:{may.server_port}/a"], time.monotonic() + 20)
may.shutdown()
assert not thieu and not them, thieu
assert not any("logout" in x or "xoa" in x for x in May.da_goi), "không được mở trang thoát, xóa"
assert set(tap) == {"a_don", "a_phieu", "a_don_xem_chi_tiet_1"}, set(tap)  # bảng phiếu lặp lại ở trang đơn bị bỏ
assert len(tap["a_don"]["dong"]) == 6 and len(tap["a_don_xem_chi_tiet_1"]["dong"]) == 12
d1 = tap["a_don"]["dong"][0]
assert d1["Phí"] == "1.000 đ" and d1["Kênh"] == "Web" and d1["Người nhận"] == "Người 1" and "Ghi chú" not in d1, d1
assert tap["a_don_xem_chi_tiet_1"]["dong"][0] == {"Mã đơn": "DH-1", "SKU": "A1", "SL": "2", "Giá": "1.000 đ"}
for x in tap.values():
    x["kieu"] = tw.doi_cot(x["dong"])
assert d1["Phí"] == 1000 and d1["Ngày"] == "2026-03-11"
assert "Đủ mọi mục" in tw.mo_ta(tap)["a_phieu"]
tw.IN_HET = 0
assert "-> tra sang a_don.Mã đơn" in tw.mo_ta(tap)["a_phieu"]

# Đổi kiểu: chỉ khi cả cột chắc chắn.
t = [{"ma": "1", "sdt": "0912", "le": "1.500", "nghin": "5,600,000", "mo_ho": "01/02/2026", "sl": "3", "x": "[]"}, {"ma": "2", "sdt": "0913", "le": "2", "nghin": "700", "mo_ho": "03/04/2026", "sl": "3", "x": "[]"}]
tw.doi_cot(t)
assert t[1] == {"ma": "2", "sdt": "0913", "le": "2", "nghin": 700, "mo_ho": "03/04/2026", "sl": 3, "x": "[]"}, t[1]
t = [{"a": "1 đ"}, {"a": ""}]
tw.doi_cot(t)
assert t == [{"a": 1}, {"a": None}]
assert tw.dang("http://h/a?m=don&id=DH-1") == tw.dang("http://h/a?id=DH-2&m=don") != tw.dang("http://h/a?m=phieu&id=P-1")


# ---- áp quy tắc ----

DL = {"don": [{"ma": "D1", "ky": "2026-01"}, {"ma": "D2", "ky": "2026-02"}], "phieu": [{"so": "P1", "don": "D1"}, {"so": "P2", "don": "D2"}], "tong": [{"thang": "1", "tien": 5}]}
so = [{"tap": "phieu", "goc": "P1"}]
assert ap.tap_cha(DL) == {"don"}
assert ap.kiem(so, DL, {"tong": "số tổng hợp"}) == []  # `don` chỉ để tra cứu nên không cần khai
assert len(ap.kiem(so, DL, {})) == 1 and len(ap.kiem([{"tap": "don"}], DL, {"tong": "x"})) == 1
nhieu = {"don": [{"ma": f"D{i}", "hang": "Nội bộ" if i % 3 == 0 else "Lẻ", "tt": "Mới"} for i in range(9)]}
assert ap.bi_loai([{"tap": "don", "goc": f"D{i}"} for i in range(9) if i % 3], nhieu) == ["tập `don`: cả 3 mục có `hang` = 'Nội bộ' đều không vào sổ"]
assert ap.bi_loai([{"tap": "don", "goc": f"D{i}"} for i in range(9)], nhieu) == ap.bi_loai([{"tap": "don", "goc": "x"}], nhieu) == []
assert ap.kiem([], DL, {}) and ap.kiem([{"tap": "la"}], DL, {"tong": "x", "phieu": "x"}) and ap.kiem([{"tap": "phieu", "ds": [1]}], DL, {"tong": "x"})


def chay(script, tep):
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(f"{d}/dl")
        for k, v in DL.items():
            Path(f"{d}/dl/{k}.json").write_text(json.dumps(v), encoding="utf-8")
        Path(f"{d}/q.py").write_text(script, encoding="utf-8")
        r = subprocess.run([sys.executable, "-B", str(CC / "ap_quy_tac.py"), f"{d}/q.py", f"{d}/dl", *(f"{d}/{t}" for t in tep)], capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        return r.stdout + r.stderr, {t: Path(f"{d}/{t}").read_text(encoding="utf-8") for t in tep if os.path.exists(f"{d}/{t}")}


TOT = 'KHONG_DUNG = {"tong": "tổng hợp"}\ndef ghi_so(dl):\n    return [{"tap": "phieu", "goc": p["so"]} for p in dl["phieu"]]\n'
ra, f = chay(TOT + 'def tra_so(so):\n    return {"q1": len(so)}\n', ["a.json"])
assert ap.HONG not in ra and json.loads(f["a.json"]) == {"q1": 2}, ra
ra, f = chay(TOT + 'def tra_so(so):\n    return dl["phieu"]\n', ["a.json"])
assert "NameError" in ra and ap.HONG in ra and not f  # chỉ được dùng sổ
ra, f = chay(TOT.replace('"tong"', '"khac"') + 'def tra_so(so):\n    return {"q1": 1}\n', ["a.json"])
assert "`tong`" in ra and not f  # sổ thiếu tập thì không ghi kết quả
ra, f = chay(TOT + 'def tra_so(so):\n    return {"q1": 1}\n', ["a.json", "b.csv"])
assert ap.HONG in ra and not f


# ---- viết quy tắc ----

MODULE = "```python\ndef ghi_so(dl):\n    return []\ndef tra_so(so):\n    return {}\n```"
assert "def tra_so" in q.lay_script(MODULE) and q.lay_script("```python\nx = 1\n```") is None
LOI_429 = openai.RateLimitError("429", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)


class PoolGia:
    def __init__(self, ra):
        self.ra, self.goi = list(ra), []

    async def send(self, client, model, **kw):
        self.goi.append(model)
        x = self.ra.pop(0)
        if isinstance(x, Exception):
            raise x
        return NS(choices=[NS(message=NS(content=x))])


class LogGia:
    def __init__(self):
        self.steps, self.ra = [], []

    def record_response(self, **kw):
        self.steps.append(kw)

    def record_tool_results(self, ds, **kw):
        self.ra += ds


def viet(ra, cho=60.0):
    q.NHIP_CHO, q.CHO_MODEL, pool = 0.01, cho, PoolGia(ra)
    s = asyncio.run(q.viet([], client=None, pool=pool, model=["pro", "flash"], trajectory=LogGia(), deadline=time.monotonic() + 60))
    return s, pool.goi


s, goi = viet([LOI_429, LOI_429, MODULE])
assert s and goi == ["pro"] * 3, goi  # hết hạn mức thì chờ, không đổi sang model yếu hơn
s, goi = viet([LOI_429, MODULE], cho=0.0)
assert s and goi[-1] == "flash"  # chờ quá lâu mới đổi
s, goi = viet(["không phải code", MODULE])
assert s and goi == ["pro", "pro"]  # trả lời hỏng thì hỏi lại đúng model mạnh
q.CHO_TOI_DA = 0.0
s, goi = viet([LOI_429, LOI_429, LOI_429, MODULE], cho=0.0)
assert s is None and len(goi) < 4  # model cuối cũng hết hạn mức thì thôi, đừng chờ tới hết giờ
q.CHO_TOI_DA = 120.0
assert viet(["hỏng", "hỏng"])[0] is None


# ---- khi nào dùng, và nối vào điều phối ----

def nho(*loai, so_ve=8):
    mem = mm.Memory()
    mem.them_nguon("đề bài", "đề")
    for i, x in enumerate(loai):
        mem.them_nguon(f"http://m{i}.local", x)
    mem.da_tai = "phần mềm web" in loai
    n = mem.them_nguon("/app/files/a.pdf", "pdf")
    for i in range(so_ve):
        mem.them_muc("quy_dinh", n.ma, "quy định", f"Quy định số {i} nói rằng phải làm đúng như vậy.")
    mem.dau_ra = [RA]
    return mem


B = Buoc("B1", "tính", "tinh", tep=[RA])
assert q.kieu(nho("phần mềm web"), Plan([B]), B) == "so"
assert q.kieu(nho("phần mềm web"), Plan([B], sua_phan_mem=True), B) == q.kieu(nho("phần mềm web", "bảng"), Plan([B]), B) == "xet"
assert q.kieu(nho("phần mềm web", so_ve=2), Plan([B]), B) is q.kieu(nho(), Plan([B]), B) is None
do_dang = nho("phần mềm web")
do_dang.thieu = ["mới tải 3/9 trang"]
assert q.kieu(do_dang, Plan([B]), B) is None  # dữ liệu chưa đủ thì không áp quy tắc lên nó


# Bài chỉ có tệp, mọi nguồn đã đọc: một bước cuối tính ra đủ tệp phải nộp thì viết trọn một script.
assert q.kieu(nho("bảng"), Plan([B]), B) == q.kieu(nho("bảng", so_ve=0), Plan([B]), B) == "tep"
assert q.kieu(nho("bảng", "màn hình"), Plan([B]), B) is None
B2 = Buoc("B2", "ghi", "ghi", tep=[RA])
assert q.kieu(nho("bảng"), Plan([B, B2]), B) is None
chua = nho("bảng", "ảnh")
chua.nguon["N3"].trang_thai = "CHƯA ĐỌC"
assert q.kieu(chua, Plan([B]), B) is None
assert q.lay_script("```python\nx = 1\n```", ()) == "x = 1\n" and q.lay_script("x = 1", ()) is None


class MayTep:
    def __init__(self):
        self.co = set()

    async def upload_file(self, a, b):
        self.co.add(b)

    async def exec(self, lenh, timeout_sec=0):
        return NS(return_code=0, stdout=json.dumps({"chu": "bảng", "khung": []}) if "--khung" in lenh else "", stderr="")


# Script viết ra có `from co_ban import *`, nên thư viện phải được chép vào container trước đó.
may = MayTep()
nhac = asyncio.run(q.nhac_tep(nho("bảng"), "đề", [RA], may, time.monotonic() + 60))
assert "/tmp/cong_cu/co_ban.py" in may.co and "co_ban" in nhac

# Hộp thư: mỗi thư một dòng chờ điền; bỏ sót thư, để trống nhóm, điền rồi không dùng đều bị nêu ra.
hop = nho("bảng", *["văn bản"] * 5)
for i, n in enumerate(n for n in hop.nguon.values() if n.loai == "văn bản" and n.ma != "N1"):
    n.ten = f"/app/files/hop_thu/thu_{i}.txt"
nhac = asyncio.run(q.nhac_tep(hop, "đề", [RA], MayTep(), time.monotonic() + 60))
assert nhac.count('    {"tep": "thu_') == 5, nhac
du = "NGHIA_1 = {'a': 'x', 'b': 'y'}\nSU_VIEC = [" + ", ".join(f'{{"tep": "thu_{i}.txt"}}' for i in range(5)) + "]\nprint(NGHIA_1, SU_VIEC)\n"
assert q.chua_ten("%_phat = 0.1\ny = 2 * %_phat\n") == "pt_phat = 0.1\ny = 2 * pt_phat\n" and q.chua_ten("a = b %_c\n") == "a = b %_c\n"
assert q.soat_khung(nhac, du) == []
assert "doc_chu" in q.soat_khung(nhac, du + "x = open('a.png', encoding='latin-1').read()")[0]
# Tệp chữ nằm lẫn với PDF, ảnh là kho tài liệu: không bắt điền bảng thư.
hop.them_nguon("/app/files/hop_thu/ban_scan.pdf", "pdf")
lan = asyncio.run(q.nhac_tep(hop, "khôi phục bản sao lưu", [RA], MayTep(), time.monotonic() + 60))
assert '    {"tep": "thu_' not in lan and "ban_scan.pdf" in lan and "MỘT bản toàn phần" in lan and "MỘT bản toàn phần" not in nhac
assert "'b'" in q.soat_khung(nhac, du.replace("'y'", "''"))[0]
assert "thu_3" in q.soat_khung(nhac, du.replace("thu_3", "thu_0"))[0]
assert "SU_VIEC" in q.soat_khung(nhac, du.replace(", SU_VIEC)", ")"))[0]

import doc
k = []
doc.nghia_cot("D (Ghi chú)", ["Tạm tính", "Đã chốt", "Bổ sung sót", "Giảm trừ", "Số tạm"] * 2, k)
doc.nghia_cot("E", ["Đủ", "Chưa có"] * 5, k)
assert len(k) == 1 and k[0].count(": '',") == 5 and k[0].startswith("NGHIA_1 = {")
gc = ["Hủy phiếu chi số PC0108 - khách trả lại", "Chứng từ PC0107 bị huỷ", "Đã duyệt", "Chi hộ đối tác, sẽ thu lại", "Không phải chi hộ"]
doc.nghia_cot("G", gc * 2, m2 := [])
doc.nghia_cot("B", ["PC 0101", "PC 0102", "pc 0103", "PC-0104", "PC 0105"] * 2, m2)
assert len(m2) == 1 and "PC0108" in m2[0]  # câu có nhắc mã vẫn phải xếp nghĩa, cột mã thì không
with tempfile.TemporaryDirectory() as d:
    Path(d, "a.csv").write_text("so;ghi chú\n" + "".join(f"{i};{g}\n" for i, g in enumerate(gc * 2)), encoding="utf-8")
    assert doc.chu_csv(f"{d}/a.csv", m3 := []).count("\n") >= 10 and len(m3) == 1
assert "doi_thang" in doc.nghia_cot("C", ["T03/2026", "4/2026"], k)[0] and len(k) == 1


def dieu_phoi(ket_qua, manh="pro"):
    nk = []

    async def lam(mem, buoc, **kw):
        nk.append(("quy tắc", kw["model"]))
        return ket_qua

    async def lam_buoc(mem, plan, buoc, **kw):
        nk.append(("thực thi", buoc.id))
        return dp.thuc_thi.BaoCao(buoc.id, "xong", "kq")

    async def khong(*a):
        return []

    cu = q.lam, dp.thuc_thi.lam_buoc, dp.verify.check, dp.verify.missing_outputs
    q.lam, dp.thuc_thi.lam_buoc, dp.verify.check, dp.verify.missing_outputs = lam, lam_buoc, khong, khong
    try:
        d = dp.DieuPhoi(nho("phần mềm web"), Plan([B]), "đề", None, None, ModelPool(["m"]), None, {}, time.monotonic(), "swift", "flash", manh)
        asyncio.run(d.chay())
    finally:
        q.lam, dp.thuc_thi.lam_buoc, dp.verify.check, dp.verify.missing_outputs = cu
    return nk, d


nk, d = dieu_phoi("Sổ: ...")
assert nk == [("quy tắc", ["pro", "flash"])] and d.bao_cao[-1].trang_thai == "xong" and any(m.loai == "ket_qua" for m in d.mem.muc.values())
assert [x[0] for x in dieu_phoi(None)[0]] == ["quy tắc", "thực thi"]  # không làm được thì về cách thường
assert [x[0] for x in dieu_phoi("x", manh=None)[0]] == ["thực thi"]


# ---- bảng xét ----

def xet(script, *them):
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(f"{d}/dl")
        for k, v in DL.items():
            Path(f"{d}/dl/{k}.json").write_text(json.dumps(v), encoding="utf-8")
        Path(f"{d}/x.py").write_text(script, encoding="utf-8")
        r = subprocess.run([sys.executable, "-B", str(CC / "ap_bang_xet.py"), f"{d}/x.py", f"{d}/dl", f"{d}/a.json", *them], capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        return r.stdout + r.stderr, os.path.exists(f"{d}/a.json")


XET = 'KHONG_DUNG = {"tong": "số tổng hợp"}\ndef lap_bang(dl):\n    don = {d["ma"]: d for d in dl["don"]}\n    return [{"phieu": p["so"], "ky": don[p["don"]]["ky"]} for p in dl["phieu"]]\ndef quyet(bang):\n    return {"q": len(bang)}\n'
ra, co = xet(XET)
assert co and ap.HONG not in ra and "P2" in ra, ra
ra, co = xet(XET.replace('"tong"', '"khac"'))
assert co and "XEM LẠI: tập `tong`" in ra  # nguồn bỏ quên thì vẫn có kết quả nhưng bị nhắc
ra, co = xet(XET, "--chung-tu", "lich_ban.pdf")
assert "XEM LẠI: chứng từ `lich_ban.pdf`" in ra
assert "XEM LẠI" not in xet(XET + "DOC = {'bận': ('M-302', '16:30')}\n", "--chung-tu", "lich_ban.pdf|M-302")[0]
assert "XEM LẠI: việc 1 (gui): `to` để trống" in xet(XET.replace('{"q": len(bang)}', '{"viec": [{"loai": "gui", "to": ""}]}'))[0]
assert "XEM LẠI: cột ['khung']" in xet(XET.replace('{"phieu"', '{"khung": [], "phieu"'))[0]
assert not xet(XET.replace("len(bang)", "len(dl)"))[1]  # chỉ được quyết từ bảng


# Bị nhắc nguồn chưa dùng: chỉ khai lý do thì giữ kết quả; viết lại mà hỏng thì cũng giữ kết quả cũ.
XET_TIN = f"```python\n{XET}```"


class MoiTruongXet:
    def __init__(self, ra):
        self.ra = list(ra)

    async def exec(self, lenh, timeout_sec=0):
        return NS(return_code=0, stdout=self.ra.pop(0) if "ap_bang_xet.py" in lenh else "", stderr="")


NHAC = "Kết quả:\na\nXEM LẠI: tập `x` (3 mục)"
for tra_loi, ra, mong, so_ap in (
    ('```python\nKHONG_DUNG = {"x": "không liên quan"}\n```', [NHAC, "Kết quả:\na"], "Kết quả:\na", 0),
    (XET_TIN, [NHAC, "Kết quả:\nb"], "Kết quả:\nb", 0),
    (XET_TIN, [NHAC, "CHƯA ĐẠT: script lỗi", NHAC], NHAC, 0),
):
    mt, pool = MoiTruongXet(ra), PoolGia([XET_TIN, tra_loi])
    kq = asyncio.run(q.lam(nho("phần mềm web"), B, de="đề", environment=mt, client=None, pool=pool, model=["pro"], trajectory=LogGia(), deadline=time.monotonic() + 300, kieu="xet", viec_sau=True))
    assert kq == mong and len(pool.goi) == 2 and not mt.ra, kq


# Sửa một hàm thì phần viết lại nối vào sau module cũ.
s = asyncio.run(q.viet([], client=None, pool=PoolGia(["```python\ndef quyet(bang):\n    return {'q': 9}\n```"]), model=["pro"], trajectory=LogGia(), deadline=time.monotonic() + 60, kieu="xet", cu=XET))
assert xet(s)[1] and '"q": 9' in xet(s)[0]


# Chỗ sai là lỗi cú pháp trong hàm cũ thì hàm cũ phải biến mất hẳn.
hong = XET.replace('return {"q": len(bang)}', 'x = {\n    "q": 1\n return x')
moi = q.thay(hong + "NGAY = [\n  1,\n]\n", 'def quyet(bang):\n    return {"q": 7}\nNGAY = [2]')
assert moi.count("def quyet") == 1 and moi.count("NGAY") == 1 and "def lap_bang" in moi and "KHONG_DUNG" in moi
assert xet(moi)[1] and '"q": 7' in xet(moi)[0]


# ---- trọn vòng: tải, viết sai, được báo lỗi, viết lại ----

class MoiTruong:
    def __init__(self):
        self.lenh = []

    async def upload_file(self, a, b):
        assert Path(a).is_file()

    async def exec(self, lenh, timeout_sec=0):
        self.lenh.append(lenh)
        if "thu_web.py" in lenh:
            return NS(return_code=0, stdout=json.dumps({"tap": {"don": {"so_muc": 2, "mo_ta": "Tập `don`: 2 mục"}}, "tep": [], "thieu": THIEU}), stderr="")
        if "ap_quy_tac.py" in lenh and sum("__QUY_TAC__" in x for x in self.lenh) == 1:
            return NS(return_code=0, stdout="CHƯA ĐẠT: sổ rỗng", stderr="")
        return NS(return_code=0, stdout="Sổ: đủ", stderr="")


async def dat(*a):
    return []


cu, q.verify.check = q.verify.check, dat
for THIEU in ([], ["mới tải 3/9 trang"]):
    mt, pool, log, mem = MoiTruong(), PoolGia([MODULE, MODULE]), LogGia(), nho("phần mềm web")
    de = "Xem http://m0.local/a rồi ghi tệp"

    async def tai():
        kq = await tn.tai(mt, de, time.monotonic() + 100)
        await tn.ghi(mem, kq, de=de, environment=mt, client=None, pool=None, model="m", trajectory=log, deadline=time.monotonic() + 100)

    asyncio.run(tai())
    assert (q.kieu(mem, Plan([B]), B) is None) == bool(THIEU)
    kq = asyncio.run(q.lam(mem, B, de="đề", environment=mt, client=None, pool=pool, model=["pro"], trajectory=log, deadline=time.monotonic() + 300))
    assert kq == "Sổ: đủ" and len(pool.goi) == 2, kq
    assert any(m.loai == "du_lieu" for m in mem.muc.values())
    assert ("CÒN THIẾU" in mem.map()) == bool(THIEU)
q.verify.check = cu
nhac, _ = q.loi_nhac(mem, "đề", [RA])
assert "`don`" in nhac and RA in nhac and "Quy định số 3" in nhac
mem.them_nguon("/tmp/du_lieu/tep/lich_ban_0012.pdf", "tệp kèm", tom_tat="tệp kèm của M-302")
nhac, chung_tu = q.loi_nhac(mem, "đề", [q.BANG_XET], "xet", {"gia": {"tep": "/app/files/gia.csv", "mo_ta": "Tập `gia`: 3 mục, lấy từ /app/files/gia.csv"}}, True)
assert chung_tu == ["lich_ban_0012.pdf|M-302|0012"] and "`gia`" in nhac and "`viec`" in nhac and q.BANG_XET in nhac
assert tn.dia_chi("xem http://a.local:80/x, DISPLAY=:1") == [] and tn.dia_chi("ở http://a.local:80/x.") == ["http://a.local:80/x"]
# Vế bị bỏ quên: giá trị quy định có nhắc mà script không xét, hoặc so bằng với chữ không có trong dữ liệu.
import ap_quy_tac as aq
dl = {"k": [{"Mã": f"S{i}", "Loại": ["SUA_CHUA", "DOI_MOI"][i % 2], "TT": ["Đã duyệt", "Chờ duyệt"][i % 2]} for i in range(8)]}
luat = "tính từ ngày giao (hoặc từ ngày trả của lần ĐỔI MỚI gần nhất), cộng ngày sửa chữa; chỉ phiếu đã duyệt"
v = lambda s: aq.ve_sot(dl, s, luat)
assert "'DOI_MOI'" in v('a = x["Loại"] == "SUA_CHUA" and x["TT"] == "Đã duyệt"')[0]
assert "gần nhất: ['Đã duyệt']" in v('a = x["Loại"] in ("SUA_CHUA", "DOI_MOI") and x["TT"] == "Đã Duyệt"')[0]
assert v('a = x["Loại"] in ("SUA_CHUA", "DOI_MOI") and x["TT"] == "Đã duyệt"\nk = "HET_HAN"\nb = k == "HET_HAN"') == [] == v("a = (")

# Dòng đã gán mã kết luận mà hàm quyết nhảy qua.
import ap_bang_xet as ax
b = [{"sku": "SP01", "ly_do": "NGUNG_KINH_DOANH"}, {"sku": "SP02", "ly_do": None}, {"sku": "SP03", "ly_do": "NOI_BO"}]
assert "SP01 (NGUNG_KINH_DOANH)" in ax.dong_roi(b, {"giu": ["SP02"]}, "ghi mã NGUNG_KINH_DOANH")[0] and "SP03" not in ax.dong_roi(b, {}, "ghi mã NGUNG_KINH_DOANH")[0]
assert ax.dong_roi(b, {"giu": [{"m": "SP01"}]}, "NGUNG_KINH_DOANH") == [] == ax.dong_roi([{"a": 1}], {}, "")

print("ok")
