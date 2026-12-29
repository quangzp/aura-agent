"""tinh.py: các phép tính dùng chung cho sub-agent, với các ca hay sai (biên ngày, hai dòng cùng khớp, ô trống, dd/mm)."""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

GOC = Path(__file__).resolve().parents[1] / "kit/harness"
TD = tempfile.TemporaryDirectory()
T = Path(TD.name)


def chay(*a):
    r = subprocess.run([sys.executable, str(GOC / "cong_cu/tinh.py"), *map(str, a)], capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONPATH": str(GOC)}, cwd=T)
    return r.returncode, r.stdout + r.stderr


def ghi(ten, chu):
    (T / ten).write_text(chu, encoding="utf-8")
    return ten


def test_tra():
    ghi("td.csv", "he;ma;tu;den;loai;tt\nA;1;01/01/2026;31/12/2026;X;AP\nA;1;06/04/2026;31/12/2026;Y;AP\nA;1;01/01/2020;;Z;HUY\nB;2;2026-01-01;2026-03-31;W;AP\n")
    ghi("dl.csv", "he,truong,ngay,gt\nA,1,2026-04-05,a\nA,1,2026-04-06,b\nB,2,2026-03-31,c\nB,2,2026-04-01,d\nA,1,2026-05-01,\n")
    chung = ["tra", "dl.csv", "--tu-dien", "td.csv", "--khop", "he,truong=ma", "--ngay", "ngay", "--hieu-luc", "tu,den", "--loc", "tt=AP", "--lay", "loai", "--bo-trong", "gt", "--ra", "ra.json"]
    ma, out = chay(*chung, "--uu-tien", "tu:lon")
    r = json.loads((T / "ra.json").read_text(encoding="utf-8"))
    assert ma == 0 and [x.get("loai") for x in r] == ["X", "Y", "W", None, None], out
    assert r[3]["ket_luan"].startswith("KHÔNG KHỚP") and r[4]["ket_luan"].startswith("BỎ") and r[1]["so_dong_khop"] == 2
    ma, out = chay(*chung)
    assert json.loads((T / "ra.json").read_text(encoding="utf-8"))[1]["ket_luan"].startswith("CHƯA QUYẾT ĐƯỢC"), out  # không tự chọn thay quy định
    ma, out = chay(*[x if x != "loai" else "nhan" for x in chung])
    assert ma and "không có cột nhan; các cột: he, ma" in out


def test_sha():
    d = T / "goi"
    d.mkdir()
    for ten, nd in {"a.bin": b"1", "b.bin": b"2", "c.bin": b"1"}.items():
        (d / ten).write_bytes(nd)
    h = lambda b: hashlib.sha256(b).hexdigest()
    ghi("goi/ds.csv", f"tep;ma\na.bin;{h(b'1').upper()}\nb.bin;{h(b'x')}\nz.bin;{h(b'1')}\n")
    ma, out = chay("sha", "goi", "--bang", "goi/ds.csv", "--cot-tep", "tep", "--cot-ma", "ma")
    assert ma == 0 and re.search(r"^ĐÚNG: a\.bin$", out, re.M) and re.search(r"^SAI: b\.bin$", out, re.M) and "KHÔNG THẤY TỆP: z.bin" in out, out
    assert "bảng không ghi: goi/c.bin" in out and "ds.csv" not in out.split("bảng không ghi")[1]
    assert '{"trung": ["goi/a.bin", "goi/c.bin"]}' in chay("sha", "goi")[1]


def test_chuoi():
    ghi("ch.csv", "ma;cha;ten;ngay\n1;;g1;06/09/2026\n2;1;g2;07/09/2026\n3;2;g3;08/09/2026\n4;;g4;29/08/2026\n5;4;g5;01/09/2026\n6;5;g6;04/09/2026\n7;99;g7;05/09/2026\n8;6;g8;09/09/2026\n")
    ma, out = chay("chuoi", "ch.csv", "--ma", "ma", "--cha", "cha", "--ten", "ten", "--ngay", "ngay", "--den", "2026-09-08", "--bo", "g2")
    r = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
    assert ma == 0 and [x["dung"] for x in r] == [["g1"], ["g4", "g5", "g6"]], out  # 06/09 mới hơn 29/08
    assert r[0]["bo"][1] == {"muc": "g3", "vi": "nối sau g2 đã bị bỏ"} and r[1]["bo"][0]["muc"] == "g8" and "g7 (cha 99)" in out
    assert "không có trong bảng: gX" in chay("chuoi", "ch.csv", "--ma", "ma", "--cha", "cha", "--bo", "gX")[1]


def test_ngay():
    assert "2026-02-28" in chay("ngay", "31/01/2026", "--cong", "1thang")[1] and "2028-02-29" in chay("ngay", "2027-08-31", "--cong", "6thang")[1]
    assert "2026-01-28" in chay("ngay", "31/01/2026", "--cong=-3ngay")[1]
    assert "2026-09-04" in chay("ngay", "01/09/2026", "--cong", "2lamviec", "--nghi-tuan", "t7,cn", "--nghi-le", "02/09/2026")[1]
    ma, out = chay("ngay", "2026-09-01", "--den", "2026-09-15", "--nghi-tuan", "cn", "--nghi-le", "2/9/2026")
    a, b = dt.date(2026, 9, 1), dt.date(2026, 9, 15)
    dung = sum((a + dt.timedelta(i)).weekday() != 6 and i != 1 for i in range(1, (b - a).days + 1))
    assert "không tính ngày đầu: 14" in out and f"làm việc, không tính ngày đầu: {dung}" in out, out
    assert "ngày không có thật" in chay("ngay", "31/02/2026", "--cong", "1ngay")[1] and "--nghi-tuan" in chay("ngay", "01/02/2026", "--cong", "1lamviec")[1]


def test_khoang():
    out = chay("khoang", "2026-01-03..2026-01-10", "08/01/2026..15/01/2026", "2026-02-01..2026-02-01")[1]
    assert '"so_ngay_khong_tinh_ngay_cuoi": 12, "so_ngay_tinh_ca_hai_dau": 14' in out, out
    ghi("k.csv", "s,a,b,l\n1,2026-01-01,2026-01-05,SUA\n1,2026-01-05,2026-01-07,SUA\n2,2026-01-01,2026-01-02,DOI\n")
    out = chay("khoang", "--bang", "k.csv", "--tu", "a", "--den", "b", "--nhom", "s", "--loc", "l=SUA")[1]
    assert '"nhom": "1"' in out and '"nhom": "2"' not in out and '"so_ngay_khong_tinh_ngay_cuoi": 6' in out, out


def test_tien():
    dung = {"hai mươi ba triệu bốn trăm năm mươi nghìn đồng chẵn": 23450000, "Ba mươi sáu triệu năm trăm nghìn đồng": 36500000, "một tỷ hai trăm linh năm triệu": 1205000000,
            "bốn trăm ba mươi lăm nghìn đồng": 435000, "mười lăm nghìn": 15000, "hai mươi mốt triệu không trăm lẻ năm nghìn": 21005000, "1.970.000đ": 1970000, "110,000 VNĐ": 110000}
    out = chay("tien", *dung)[1]
    assert [int(x.split("\t")[0]) for x in out.splitlines()[:-1]] == list(dung.values()), out
    assert "LỆCH" in chay("tien", "32.450.000", "hai mươi ba triệu bốn trăm năm mươi nghìn")[1]
    for sai in ("1.5", "ba hai triệu", "một nghìn hai triệu", "xin chào"):
        assert chay("tien", sai)[0], sai  # không chắc thì báo lỗi, không đoán


def test_log():
    ghi("a.log", '2026-04-11T17:05:00Z ERROR x [E1] hỏng\n  at dong.phu\n{"timestamp": "12/04/2026 05:05:00", "tz": "UTC", "severity": "INFO"}\n[12/04/2026 23:59:59 +0000] WARN y\nts="12-04-2026 12:05:00" tz=+07:00 level=INFO\n')
    (T / "b.log.gz").write_bytes(gzip.compress("2026-04-12T01:00:00+07:00 INFO nén\n".encode()))
    ma, out = chay("log", "a.log", "b.log.gz", "--gio", "+07:00", "--ngay", "2026-04-12", "--ra", "l.jsonl")
    r = [json.loads(x) for x in (T / "l.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ma == 0 and [x["gio"][11:] for x in r] == ["00:05:00", "01:00:00", "12:05:00", "12:05:00"], out
    assert r[0]["muc"] == "ERROR" and r[0]["dong_noi_tiep"] == 1
    ghi("c.log", "2026-04-12 01:00:00 INFO x\n")
    assert "không ghi múi giờ" in chay("log", "c.log", "--gio", "+07:00")[1] and "08:00" not in chay("log", "c.log", "--gio", "+07:00", "--mac-dinh", "Z")[1].split("{")[0]


def test_do_san():
    d = T / "app/kho"
    d.mkdir(parents=True)
    h = lambda b: hashlib.sha256(b).hexdigest()
    for i in range(1, 6):
        (d / f"t{i}.bin").write_bytes(str(i).encode())
    ghi("app/kho/ds.csv", "ma,tep,cha,ngay,bam\n" + "".join(f"K-{i},t{i}.bin,{cha},{ng},{h(str(i if i != 3 else 0).encode())}\n" for i, cha, ng in
        [(1, "", "06/09/2026"), (2, "", "29/08/2026"), (3, "K-2", "01/09/2026"), (4, "K-3", "04/09/2026"), (5, "K-9", "01/08/2026")]))
    ghi("app/kho/so.csv", "stt,sl\n1,\n2,1\n3,2\n4,2\n")  # số thứ tự và số lượng trùng tình cờ, không phải chuỗi
    ma, out = chay("do_san", "app")
    r = json.loads(out)
    assert ma == 0 and list(r) == ["app/kho/ds.csv"], out
    chu = r["app/kho/ds.csv"]
    assert "- SAI: t3.bin\n" in chu and "1. t1.bin (2026-09-06)\n2. t2.bin (2026-08-29) → t3.bin (2026-09-01) [SAI MÃ BĂM] → t4.bin (2026-09-04)\n" in chu and "t5.bin (2026-08-01) (cha K-9)" in chu and "dùng một hay nhiều chuỗi" in chu, chu
    assert json.loads(chay("do_san", "goi")[1])["goi/ds.csv"].count("KHÔNG THẤY TỆP: z.bin") == 1 if (T / "goi/ds.csv").exists() else True


def test_dang():
    ghi("d.txt", "CCCD 079367795313, mst 0705763744, hộ chiếu C4334392, 000157961793")
    out = chay("dang", "d.txt")[1]
    assert '"dang": "CCCD"' in out and '"C4334392", "dang": "HO_CHIEU"' in out and "ngoài 001-096" in out, out


if __name__ == "__main__":
    loi = 0
    with ThreadPoolExecutor(3) as ex:
        for ten, f in [(t, ex.submit(g)) for t, g in list(globals().items()) if t.startswith("test_")]:
            try:
                f.result()
                print("PASS:", ten[5:])
            except AssertionError as e:
                loi += 1
                print("FAIL:", ten[5:], str(e)[:1500])
    sys.exit(bool(loi))
