"""Thư viện cơ bản cho script trong container: đúng điều được bảo, không rõ thì báo lỗi."""
import datetime as dt, sys, tempfile
from fractions import Fraction
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path[:0] = [str(KIT / "harness" / "cong_cu"), str(KIT / "harness" / "cong_cu" / "thu_vien.zip")]
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")
import co_ban as cb
import openpyxl


def loi(f, *a, **kw):
    try:
        f(*a, **kw)
    except ValueError as e:
        return str(e)
    raise AssertionError(f"{f.__name__}{a} phải báo lỗi")


def test_giai_ma():
    b = {"61 f9": "á", "61": "@", "f9": "ù", "01": "Ú"}
    assert cb.giai_ma(b"x\x61\xf9\xf9\x01\xaa", b) == "xáùÚ" + cb.HONG
    assert cb.giai_ma(b"", b) == "" and cb.giai_ma(b"\xe5", {"e5": "ồ"}) == "ồ"


def test_ten_bang(d):
    cu, cb.doc_bang_tra = cb.doc_bang_tra, lambda: {"VISCII": {"e5": "ồ"}, "VNI (2 byte)": {"e5": "x"}}
    try:
        (d / "a.csv").write_bytes(b"ten\nH\xe5\n")
        assert cb.giai_ma(b"H\xe5", "VISCII") == "Hồ" == cb.doc_csv(d / "a.csv", bang="VISCII")[0]["ten"]
        assert cb.giai_ma(b"\xe5", "VNI") == "x"
        assert "không có" in loi(cb.giai_ma, b"x", "TCVN3") and "nhiều" in loi(cb.giai_ma, b"x", "V") and "không có" in loi(cb.giai_ma, b"x", "")
    finally:
        cb.doc_bang_tra = cu


def test_ngay_sau():
    d = dt.date(2025, 4, 18)
    for chu in ("Ngày phê duyệt cuối: ngày 18 tháng 04 năm 2025", "ký chính thức ngày 18/04/2025 (Ngày phê duyệt cuối: 18/04/2025).", "Ngày phê duyệt\ncuối | 2025-04-18", "Tạo ngày 1/1/2024. Ngày phê duyệt cuối là ngày 18 tháng 4 năm 2025"):
        assert cb.ngay_sau(chu, "Ngày phê duyệt cuối") == d, chu
    assert cb.doi_ngay("Ngày 18 tháng 04 năm 2025") == d
    assert "không có ngày" in loi(cb.ngay_sau, "Tạo ngày 1/1/2024", "Ngày phê duyệt cuối") and "nhiều" in loi(cb.ngay_sau, "Hạn: 1/1/2024. Hạn: 2/1/2024", "Hạn")
    loi(cb.doi_ngay, "ngày 31 tháng 02 năm 2025")


def test_doi_ten():
    b = {"svc-beta": "auth", "edge-v2": "billing"}
    assert [cb.doi_ten(x, b) for x in ("svc-beta", "auth", " billing ")] == ["auth", "auth", "billing"]
    assert "svc-la" in loi(cb.doi_ten, "svc-la", b)


def test_tep_that(d):
    import tep_that
    for ten, nd, gia in (("a.pdf", b"copied", True), ("b.pdf", b"%PDF-1.4 ...", False), ("c.xlsx", b"PK\x03\x04..", False), ("d.PNG", b"", True), ("e.txt", b"x", False)):
        p = f"{d}/{ten}"
        open(p, "wb").write(nd)
        assert tep_that.tep_gia(p) is gia, ten


def test_nhat_ky(d):
    import gzip
    import nhat_ky as nk
    (d / "a.log").write_text(
        '2026-02-15T05:43:10Z ERROR auth [ERR-103] Hết giờ chờ\n    at A.b(C.java:1)\nCaused by: ERROR X [ERR-103]\n\n'
        '{"timestamp": "14/02/2026 21:44:18", "tz": "UTC", "severity": "ERROR", "service": "edge-v2", "err_code": "ERR-108", "detail": "Lỗi \\"a\\"", "trace_id": "t9"}\n'
        'ts="15-02-2026 08:29:50" tz=+07:00 level=error svc=svc-alpha err=ERR-116 msg="a=b \\"c\\""\n'
        '[15/02/2026 07:00:00 +0700] WARN svc.x (ERR-9) [PROBE] có ERROR trong lời\n', encoding="utf-8")
    with gzip.open(d / "a.log.1.gz", "wt", encoding="utf-8") as f:
        f.write("2026-02-15 09:00:00,250 +07:00 - billing - INFO - ổn\n2026-02-15 10:00:00+07:00 [ERROR] [gate/way-2]: sập ERR-5 rồi\n")
    ds = [r for t in ("a.log", "a.log.1.gz") for r in nk.thu(str(d / t), f"/app/{t}")[0]]
    nd = nk.ghi(ds, [], str(d / "nk.csv"))["noi_dung"]
    r = cb.doc_csv(d / "nk.csv")
    assert [(x["gio_vn"][:19], x["muc"], x["dich_vu"], x["ma_loi"]) for x in r] == [
        ("2026-02-15 04:44:18", "ERROR", "edge-v2", "ERR-108"), ("2026-02-15 07:00:00", "WARN", "svc.x", "ERR-9"), ("2026-02-15 08:29:50", "ERROR", "svc-alpha", "ERR-116"),
        ("2026-02-15 09:00:00", "INFO", "billing", ""), ("2026-02-15 10:00:00", "ERROR", "gate/way-2", ""), ("2026-02-15 12:43:10", "ERROR", "auth", "ERR-103")], r
    assert "Caused by" in r[-1]["dong_phu"] and r[-1]["dong"] == "1" and r[-1]["tep"] == "/app/a.log" and r[1]["noi_dung"].startswith("(ERR-9) [PROBE]")
    assert r[2]["noi_dung"] == 'a=b "c"' and "t9" in r[0]["khac"] and "6 bản ghi" in nd and "SS.ffffff" in nd and {len(x["gio_vn"]) for x in r} == {26} and "CHÚ Ý" not in nd
    # Không ghi múi giờ thì giữ nguyên giờ và nói rõ; bản ghi trùng cũng nói rõ.
    (d / "b.log").write_text("2026-02-15 01:00:00 INFO a ổn\n" * 2, encoding="utf-8")
    ds, _, _ = nk.thu(str(d / "b.log"), "/app/b.log")
    nd = nk.ghi(ds, [], str(d / "b.csv"))["noi_dung"]
    assert cb.doc_csv(d / "b.csv")[0]["gio_vn"] == "2026-02-15 01:00:00" and "2 bản ghi có mui_goc trống" in nd and "1 bản ghi trùng" in nd
    # Dòng lạ không bao giờ mất lặng; quá nhiều dòng lạ thì để nguyên cả tệp.
    la = '   at mồ côi\n=== bắt đầu ===\nts="15-02-2026 01:00:00" tz=XYZ level=INFO svc=a\n2026-13-15T01:00:00Z INFO a x\n'
    (d / "c.log").write_text(la + "2026-02-15T01:00:00Z INFO a ổn\n" * 20, encoding="utf-8")
    ds, dl, _ = nk.thu(str(d / "c.log"), "/app/c.log")
    nd = nk.ghi(ds, dl, str(d / "c.csv"))["noi_dung"]
    assert len(ds) == 20 and "4 dòng KHÔNG có trong bảng" in nd and "=== bắt đầu ===" in nd and "XYZ" in nd and "mồ côi" in nd, nd
    (d / "e.log").write_text(la + "2026-02-15T01:00:00Z INFO a ổn\n", encoding="utf-8")
    ds, _, ly_do = nk.thu(str(d / "e.log"), "/app/e.log")
    assert ds is None and "4 dòng" in ly_do
    # Văn bản thường không bị nhận nhầm và cũng không bị kêu là nhật ký hỏng.
    (d / "x.txt").write_text("Điều 1. Ngày 15/02/2026 có lỗi\n", encoding="utf-8")
    assert nk.thu(str(d / "x.txt"), "/app/files/x.txt") == (None, [], "")


def test_doc_chu(d):
    """Bản scan đã chép thì trả chữ đã chép; tệp không có chữ thì báo lỗi, không trả chuỗi rỗng."""
    import json
    cu, cb.TEP_CHU_CHEP = cb.TEP_CHU_CHEP, str(d / "chep.json")
    try:
        (d / "a.txt").write_text("Điều 1", encoding="utf-8")
        for ten in ("b.png", "c.png"):
            (d / ten).write_bytes(b"\x89PNG")
        assert cb.doc_chu(d / "a.txt") == "Điều 1" and "b.png" in loi(cb.doc_chu, d / "b.png")
        (d / "chep.json").write_text(json.dumps({str(d / "b.png"): ["/tmp/chu/b.txt", "Quyền | ✗"]}), encoding="utf-8")
        assert cb.doc_chu(d / "b.png") == "Quyền | ✗" and "c.png" in loi(cb.doc_chu, d / "c.png")
    finally:
        cb.TEP_CHU_CHEP = cu


def test_doc_csv(d):
    p = d / "a.csv"
    p.write_bytes("\ufeffma,ten\n1,An\n\n2,\"Bình\nMinh\"\n3\n4, x ,y\n".encode())
    r = cb.doc_csv(p)
    assert [(x["ma"], x["ten"], x["_dong"]) for x in r] == [("1", "An", 2), ("2", "Bình\nMinh", 4), ("3", "", 6), ("4", " x ", 7)], r
    assert [bool(x["_loi"]) for x in r] == [False, False, True, True] and r[0]["_tep"] == "a.csv"
    p.write_bytes(b"ma,ten\n1,H\xe5\n2,\xaa\n")
    assert "không phải" in loi(cb.doc_csv, p)
    r = cb.doc_csv(p, bang={"e5": "ồ"})
    assert r[0]["ten"] == "Hồ" and r[0]["_loi"] == "" and "ten" in r[1]["_loi"]
    p.write_text("a,a\n1,2\n")
    assert "trùng" in loi(cb.doc_csv, p) and cb.doc_csv(p, tieu_de=False)[1]["B"] == "2"


def test_ngay():
    n = dt.date(2026, 3, 5)
    assert all(cb.doi_ngay(x) == n for x in ("05/03/2026", "5-3-2026", " 05.03.2026 ", "2026-03-05", dt.datetime(2026, 3, 5, 8), n))
    assert cb.doi_ngay("05/03/2026", "mdy") == dt.date(2026, 5, 3)
    for x in ("31/04/2025", "29/02/2025", "13-25-2025", "05/03/26", "05/03-2026", "", None, "05/03/2026 08:00", 46000):
        loi(cb.doi_ngay, x)


def test_thang():
    assert {cb.doi_thang(x) for x in ("3/2026", "03-2026", "T03/2026", "Tháng 3/2026", " tháng 3 năm 2026 ", "2026-03", dt.date(2026, 3, 9))} == {"2026-03"}
    assert cb.doi_thang("09/2026") < cb.doi_thang("02/2027")
    for x in ("13/2026", "0/2026", "3/26", "05/03/2026", "", None, 3):
        loi(cb.doi_thang, x)


def test_tien():
    assert [cb.doi_tien(x) for x in ("1.250.000 đ", "1,250,000", "1 250 000 VNĐ", "-5.000", "1250000", 7, 7.0, "0 đồng")] == [1250000, 1250000, 1250000, -5000, 1250000, 7, 7, 0]
    for x in ("1.25", "1.250,50", "1.250,000", "12.50", "abc", "", None, 1.5, True, "1.2500"):
        loi(cb.doi_tien, x)


def test_lam_tron():
    assert [cb.lam_tron(x) for x in (0.5, 2.5, -2.5, 1.005, "2.4999", Fraction(5, 2))] == [1, 3, -3, 1, 2, 3]
    assert cb.lam_tron(1234500, 1000, "gan") == 1235000 and cb.lam_tron(1234499, 1000, kieu="gan") == 1234000
    assert [cb.lam_tron(x, 1000, "len") for x in (1234001, 1234000, "0.1", -1500)] == [1235000, 1234000, 1000, -1000]
    assert [cb.lam_tron(x, 1000, "xuong") for x in (1234999, 1234000, -1500)] == [1234000, 1234000, -2000]
    assert cb.lam_tron(2.1, kieu="len") == 3 and cb.lam_tron(Fraction(29, 10), kieu="xuong") == 2
    loi(cb.lam_tron, 5, 0)
    assert "xuong" in loi(cb.lam_tron, 1234100, 1000) and "xuong" in loi(cb.lam_tron, 5, 1, "up")


def test_ghi(d):
    r = [{"a": 'x,"y', "b": None, "_dong": 2}, {"a": "Ấ", "b": 3}]
    cb.ghi_csv(d / "m/k.csv", r, ["b", "a"])
    assert (d / "m/k.csv").read_bytes().decode() == 'b,a\n,"x,""y"\n3,Ấ\n'
    cb.ghi_csv(d / "k2.csv", r, ["b"], tieu_de=False)
    assert (d / "k2.csv").read_text() == '""\n3\n'
    # Thiếu cột thì báo, và không để lại tệp dở.
    assert "thiếu cột ['c']" in loi(cb.ghi_csv, d / "k3.csv", r, ["a", "c"]) and not (d / "k3.csv").exists()
    cb.ghi_json(d / "k.json", {"x": "Ấ"})
    assert "Ấ" in (d / "k.json").read_text(encoding="utf-8")
    assert "đầu vào" in loi(cb.ghi_json, "/app/files/x.json", 1) and "đầu vào" in loi(cb.ghi_json, "/app/output/../files/x.json", 1)


def test_xlsx(d):
    p, q = d / "a.xlsx", d / "b.xlsx"
    cb.ghi_xlsx(p, [{"Mã": "A", "Tiền": 5}, {"Mã": "B", "Tiền": None}], ["Mã", "Tiền"], sheet="Sổ")
    assert cb.doc_xlsx(p) == [{"Mã": "A", "Tiền": 5, "_dong": 2}, {"Mã": "B", "Tiền": None, "_dong": 3}]
    wb = openpyxl.load_workbook(p)
    wb["Sổ"]["B2"].number_format = "0.00"
    wb.create_sheet("Hai")["A1"] = "=1+1"
    wb.save(p)
    assert "nhiều sheet" in loi(cb.doc_xlsx, p) and "công thức" in loi(cb.doc_xlsx, p, "Hai")
    assert cb.doc_xlsx(p, "Sổ", vung="A2:B3", tieu_de=False)[0] == {"A": "A", "B": 5, "_dong": 2}
    assert "không có ô nào" in loi(cb.sua_xlsx, p, q, "Sổ", {})
    cb.sua_xlsx(p, q, "Sổ", {"B3": 9})
    w = openpyxl.load_workbook(q)
    assert w["Sổ"]["B3"].value == 9 and w["Sổ"]["B2"].number_format == "0.00" and w["Hai"]["A1"].value == "=1+1"
    assert openpyxl.load_workbook(p)["Sổ"]["B3"].value is None


def test_doc_trang():
    import trang
    kho = {
        "http://x/a": (200, "text/html", '<h1>Đơn</h1><p>Phí: 15.000 ₫</p><table><tr><th>Mã</th><th>Ngày giao</th></tr><tr><td><a href="/a/1">D1</a></td><td></td></tr></table><a href="/a?trang=2">2</a>'),
        "http://x/a?trang=2": (200, "text/html", "<table><tr><th>Mã</th><th>Ngày giao</th></tr><tr><td>D2</td><td>2026-01-02</td></tr></table>"),
        "http://x/j": (200, "application/json", '{"total": 2}'),
        "http://x/hong": (404, "text/html", "không có"),
        "http://x/lech": (200, "text/html", "<table><tr><td>A</td></tr><tr><td>1</td><td>2</td></tr></table>"),
    }
    cu, trang.tai = trang.tai, lambda u: (kho[u][0], u, kho[u][1], kho[u][2].encode())
    try:
        d = cb.doc_trang("http://x/a")
        # Ô trống vẫn giữ chỗ.
        assert d["bang"] == [[{"Mã": "D1", "Ngày giao": ""}]] and "Phí: 15.000 ₫" in d["chu"] and ("D1", "http://x/a/1") in d["link"], d
        assert [x["Mã"] for x in cb.doc_trang("http://x/a", het=True)["bang"][0]] == ["D1", "D2"]
        assert cb.doc_trang("http://x/j")["json"] == {"total": 2} and "404" in loi(cb.doc_trang, "http://x/hong")
        n = cb.doc_nhieu_trang(["http://x/j", "http://x/a"] * 9)
        assert len(n) == 18 and n[2]["json"] == {"total": 2} and n[3]["url"] == "http://x/a"
        assert "1/2 trang lỗi" in loi(cb.doc_nhieu_trang, ["http://x/a", "http://x/hong"])
        assert cb.doc_trang("http://x/lech")["bang"] == [[["A"], ["1", "2"]]]
    finally:
        trang.tai = cu


def test_cot_khong_co(d):
    (d / "a.csv").write_text("Mã,Số lần đi muộn\nA,3\n", encoding="utf-8")
    r = cb.doc_csv(d / "a.csv")[0]
    assert r.get("Mã") == "A" and "Số lần đi muộn" in str(loi_khoa(r, "AL"))  # đọc trượt cột thì báo, không trả None


def loi_khoa(r, k):
    try:
        r.get(k, 0)
    except KeyError as e:
        return e


if __name__ == "__main__":
    for ten, ham in list(globals().items()):
        if ten.startswith("test_"):
            with tempfile.TemporaryDirectory() as t:
                ham(*([Path(t)] if ham.__code__.co_argcount else []))
            print("ok", ten)
