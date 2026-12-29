import khung

DL = {"a": [{"Mã": "x", "Ngày giao": "2025-08-31", "Tháng": 6, "Loại": "A_B"}, {"Mã": "y", "Ngày giao": None, "Tháng": 6, "Loại": "C"}],
      "k": [{"Mã": "x", "Từ": "2025-01-01", "Đến": "2025-01-11", "Tiền": "1.000"}, {"Mã": "x", "Từ": "2025-01-05", "Đến": "2025-01-21", "Tiền": 500}]}


def ct(c):
    kq, loi, _ = khung.giai({"tinh": [{"ten": "b", "phep": "them", "tu": "a", "cot": {"h": c}}], "ra": {"tung_dong": "b", "khoa": "=[Mã]", "thanh": "=[h]"}}, DL, "")
    return loi or (kq["x"], kq["y"])


def buoc(*b, ra):
    return khung.giai({"tinh": list(b), "ra": ra}, DL, "")


def test_cong_thuc():
    assert ct("CONG_THANG([Ngay giao],[Tháng])") == ("2026-02-28", None)
    assert ct('NEU([Loại]="A_B" AND not RONG([Ngày giao]),"có","không")') == ("có", "không")
    assert ct('[Ngày giao]>="2025-01-01"') == (True, False)
    assert ct('SO("1.250.000 đ")+TRON(12.5)') == (1250013, 1250013)
    assert ct('NGAY("2026-01-05")-[Ngày giao]') == (127, None)
    assert ct('[Tháng] in (6,7)') == (True, True)
    assert "giá trị thật" in ct('[Loại]="A B"') and "[Loại]" in ct("Loại") and "không có hàm" in ct("XYZ(1)")


def test_so_thang_va_doc_trung():
    assert [str(khung.so_thang("2026-01-20", b)) for b in ("2026-02-19", "2026-02-20", "2027-01-20")] == ["0", "1", "12"]
    assert khung.so_thang("2026-01-31", "2026-02-28") == 1
    assert "đã có sẵn" in khung.giai({"doc": [{"ten": "a", "dong": [{"Mã": "x"}]}], "ra": 1}, DL, "")[1]


def test_phep():
    g = {"ten": "g", "phep": "gom", "tu": "k", "theo": ["Mã"], "cot": {"n": "SO_NGAY_GOP([Từ],[Đến])", "t": "TONG([Tiền])", "d": "DEM([Tiền]=500)"}}
    assert buoc(g, {"ten": "h", "phep": "noi", "tu": "a", "voi": "g", "khoa": ["Mã"]}, ra={"tung_dong": "h", "thanh": ["=[n]", "=[t]", "=[d]"]})[0] == [[20, 1500, 1], [None, None, None]]
    assert "khớp nhiều dòng" in buoc({"ten": "h", "phep": "noi", "tu": "a", "voi": "k", "khoa": ["Mã"]}, ra=[])[1]
    p = {"ten": "p", "phep": "phan_bo", "tu": "k", "can": "SO([Tiền])", "tran": 1200, "ten_cot": "c"}
    assert [buoc({**p, **x}, ra={"tung_dong": "p", "thanh": "=[c]"})[0] for x in ({}, {"kieu": "mot_phan"})] == [[1000, 0], [1000, 200]]
    s = {"ten": "s", "phep": "sap", "tu": "k", "theo": ["-Từ"], "thu_tu": "i"}
    assert buoc(s, ra={"tung_dong": "s", "thanh": ["=[Từ]", "=[i]"]})[0] == [["2025-01-05", 1], ["2025-01-01", 2]]


def test_bo_quen_va_doc():
    k = {"doc": [{"ten": "d", "dong": [{"m": "x"}]}], "ra": {"mot_o": "d", "lay": "=[m]"}}
    kq, loi, xem = khung.giai(k, {"a": DL["a"] * 2}, "loại A B thì ghi HET_HAN")
    assert kq == "x" and not loi and len(xem) == 2
