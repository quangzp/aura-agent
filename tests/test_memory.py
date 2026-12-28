"""Memory của harness bốn đơn vị: tách câu, quét bảng, ghép nguyên văn, chọn gói. Không gọi gateway thật."""
import asyncio, json, os, subprocess, sys, tempfile, time
from pathlib import Path
from types import SimpleNamespace as NS

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.path.insert(0, str(KIT / "harness" / "cong_cu" / "thu_vien.zip"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

from harness.bon_don_vi import boc_tach as bt, kinh_nghiem as kn, memory as mm
from harness.llm import ModelPool

QUY_CHE = """                QUY CHẾ NGHỈ PHÉP

Điều 1. Phép năm. Mỗi người có 12 ngày phép. Người làm dưới
một năm thì tính theo tháng.

Điều 2. Nghỉ ốm. Có giấy xác nhận thì không trừ vào phép năm (Điều 1).

Điều 3. Duyệt. Tối đa 5 ngày liền.
   1. Trưởng phòng duyệt trước.
   2. Giám đốc duyệt sau.

  Cấp      Số ngày
  A        5
  B        7
"""


class Gia:
    """Client giả: trả lần lượt các câu trả lời đã soạn, ghi lại lời nhắc."""

    def __init__(self, *tra):
        self.tra, self.nhac = list(tra), []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kw):
        self.nhac.append(kw["messages"][0]["content"])
        x = self.tra.pop(0)
        if isinstance(x, Exception):
            raise x
        return NS(id="r", usage=None, choices=[NS(finish_reason="stop", message=NS(content=x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))])


class Log:
    def __init__(self):
        self.goi = []

    def record_response(self, **kw):
        self.goi.append(kw)

    record_sub_call = record_response


def test_tach_cau():
    cau = bt.tach_cau([QUY_CHE])
    chu = [c.chu for c in cau]
    assert "Người làm dưới một năm thì tính theo tháng." in chu, chu
    assert "Điều 1. Phép năm." in chu
    assert [c.dieu for c in cau if c.chu.startswith("Có giấy")] == ["2"]
    # Mục con lùi vào vẫn thuộc Điều 3, bảng giữ nguyên thành một câu.
    assert [c.dieu for c in cau if "Trưởng phòng" in c.chu] == ["3"]
    bang = [c for c in cau if c.bang]
    assert len(bang) == 1 and bang[0].chu.count("\n") == 2
    # Không mất chữ nào.
    assert "".join(QUY_CHE.split()) == "".join("".join(chu).split())
    de = "Làm việc:\n\n```json\n{\"a\": 1}\n\n{\"b\": 2}\n```\n| a | b |\n|---|---|\n| 1 | 2 |\n- Ý một. Ý hai.\n"
    c2 = bt.tach_cau([de])
    assert [c.bang for c in c2] == [False, True, True, False, False], c2
    assert "".join(de.split()) == "".join("".join(c.chu for c in c2).split())
    assert bt.tham_chieu("theo Điều 2, 3 và Điều 14") == {"2", "3", "14"}
    # Câu hỏi đánh số trong đề không bị coi là "Điều 3" của một văn bản khác.
    c3 = bt.tach_cau(["1. Câu một\n2. Câu hai\n3. Câu ba"])
    assert [c.dieu for c in c3] == ["mục 1", "mục 2", "mục 3"]
    assert "mục 3" not in bt.tham_chieu("theo Điều 3") and "mục 3" in bt.tham_chieu("xem mục 3")


def test_bang_qua_trang():
    a, b = "VISCII\nc1 = Á   c0 = À   c4 = Ả\nfc = ỹ   fe = ỵ", "d4 = Ơ   d5 = Ỡ   d6 = Ư\nCP1258\nc1 = Á   c0 = À"
    cau = bt.tach_cau([a, b])
    assert [c.chu.split("\n")[0] for c in cau] == ["VISCII", "c1 = Á   c0 = À   c4 = Ả", "CP1258", "c1 = Á   c0 = À"], cau
    assert "d6 = Ư" in cau[1].chu and cau[1].trang == 1 and [c.so for c in cau] == [1, 2, 3, 4]
    # Bảng dài ba trang; khác số cột, có chữ xen giữa, hay có dòng tiêu đề mới thì là bảng khác.
    assert len(bt.tach_cau(["| a | b |\n|---|---|\n| 1 | 2 |", "| 3 | 4 |", "| 5 | 6 |"])) == 1
    assert len(bt.tach_cau(["A   1   2", "Ký tên   Đóng dấu"])) == 2
    assert len(bt.tach_cau(["A   1   2", "Bảng hai\nB   1   2"])) == 3
    assert len(bt.tach_cau(["| a | b |\n|---|---|\n| 1 | 2 |", "| c | d |\n|---|---|\n| 1 | 2 |"])) == 2
    assert len(bt.tach_cau(["A   1   2\nHết.", "B   1   2"])) == 3


def test_tach_muc_nhieu_bang():
    cau = bt.tach_cau(["Đọc kỹ.\n\nVISCII\nc1 = Á   c0 = À\nCP1258\nd1 = Á   d0 = À\n\nGhi chú cuối."])
    so = [c.so for c in cau]
    _, muc, _ = bt.kiem_ket_qua({"muc": [{"cau": so, "mo_ta": "hai bảng mã"}, {"cau": [1], "can_doc": [1]}]}, cau)
    assert [m["cau"] for m in muc] == [[1, 2, 3], [4, 5, 6], [1]], muc
    assert muc[1]["mo_ta"].startswith("CP1258") and muc[2]["can_doc"] == [0, 1]
    # Model bỏ quên tên bảng: vẫn tách, tên nằm trong mô tả.
    _, muc, _ = bt.kiem_ket_qua({"muc": [{"cau": [3, 5], "mo_ta": "x"}]}, cau)
    assert [m["cau"] for m in muc] == [[3], [5]] and "CP1258" in muc[1]["mo_ta"]
    # Một bảng dài in lại tên ở mỗi trang thì không tách.
    dai = bt.tach_cau(["DANH SÁCH\nMã   Tên\nA   1", "DANH SÁCH\nMã   Tên\nB   2"])
    _, muc, _ = bt.kiem_ket_qua({"muc": [{"cau": [c.so for c in dai]}]}, dai)
    assert len(muc) == 1


def test_gop_muc_trung():
    cau = [bt.Cau(1, "| a |"), bt.Cau(2, "b")]
    _, muc, _ = bt.kiem_ket_qua({"muc": [{"cau": [1], "mo_ta": "x"}, {"cau": [1], "mo_ta": "y"}, {"cau": [2], "can_doc": [2]}]}, cau)
    assert len(muc) == 2 and muc[0]["mo_ta"] == "x; y" and muc[1]["can_doc"] == [0]


def test_chia_luot():
    cau = [bt.Cau(i, "x" * 1000, str(i // 5)) for i in range(1, 31)]
    luot = bt.chia_luot(cau)
    assert [c.so for l in luot for c in l] == list(range(1, 31)) and len(luot) > 1
    for l in luot:
        assert sum(len(c.chu) for c in l) <= bt.MAX_KY_TU_LUOT
    for a, b in zip(luot, luot[1:]):
        assert a[-1].dieu != b[0].dieu
    assert bt.chia_luot([]) == []


def test_ghep_va_con_sot():
    cau = bt.tach_cau([QUY_CHE])
    so = {c.chu: c.so for c in cau}
    data = {"tom_tat": "Quy chế nghỉ", "muc": [
        {"cau": [so["Mỗi người có 12 ngày phép."], 999], "loai": "quy_dinh", "mo_ta": "số ngày phép năm", "can_doc": []},
        {"cau": [], "loai": "quy_dinh", "mo_ta": "rỗng"},
        {"cau": [so["Có giấy xác nhận thì không trừ vào phép năm (Điều 1)."]], "loai": "la_gi_do", "mo_ta": "nghỉ ốm", "can_doc": [1, 2, 3, 77]},
    ], "quan_he": ["hỏng", {"nguon": "phu_luc.pdf"}]}
    tt, muc, qh = bt.kiem_ket_qua(data, cau)
    assert len(muc) == 2 and muc[1]["can_doc"] == [0] and muc[1]["loai"] == "quy_dinh" and qh[0]["kieu"] == "tham_chieu"
    mem = mm.Memory()
    n = mem.them_nguon("quy_che.pdf", "pdf")
    ra = mem.ghi_muc(n, cau, tt, muc)
    assert ra[0].nguyen_van == "Mỗi người có 12 ngày phép."
    sot = "\n".join(m.nguyen_van for m in mem.chua_phan_loai())
    assert "Tối đa 5 ngày liền" in sot and "tính theo tháng" in sot
    # Mọi chữ của tài liệu đều nằm trong một mục nào đó.
    tat_ca = "".join("".join(m.nguyen_van for m in mem.muc.values()).split())
    assert all("".join(c.chu.split()) in tat_ca for c in cau)
    # "(Điều 1)" kéo theo mọi mục của Điều 1, kể cả câu model bỏ sót.
    assert any("tính theo tháng" in mem.muc[k].nguyen_van for k in ra[1].can_doc)


def mem_mau():
    mem = mm.Memory()
    n = mem.them_nguon("quy_che.pdf", "pdf", tom_tat="Quy chế nghỉ phép")
    a = mem.them_muc("dinh_nghia", n.ma, "số ngày phép năm", "Mỗi người có 12 ngày phép.")
    b = mem.them_muc("ngoai_le", n.ma, "nghỉ ốm không trừ phép", "Nghỉ ốm có giấy xác nhận thì không trừ vào phép năm.", can_doc=[a.ma])
    c = mem.them_muc("quy_dinh", n.ma, "công tác phí khách sạn", "Khách sạn tối đa 900.000 đồng mỗi đêm.")
    d = mem.them_muc("du_lieu", n.ma, "bảng nhân viên", "Nguyễn An " * 900)
    return mem, a, b, c, d


def chon(mem, dua_het=0, **kw):
    """Mặc định tắt đường "đưa hết" để thử phần chọn; memory mẫu vốn nhỏ."""
    cu, mm.TRAN_DUA_HET = mm.TRAN_DUA_HET, dua_het
    try:
        return asyncio.run(mem.chon_goi(deadline=time.monotonic() + 20, **kw))
    finally:
        mm.TRAN_DUA_HET = cu


def test_dua_het():
    mem = mm.Memory()
    n = mem.them_nguon("quy_che.pdf", "pdf")
    ds = [mem.them_muc("quy_dinh", n.ma, f"điều {i}", f"Quy định số {i}.") for i in range(5)]
    k1, k2 = mem.them_ket_qua("B1", "đơn", "18 đơn"), mem.them_ket_qua("B1", "đơn", "20 đơn")
    # Nhỏ: đủ mọi mục còn hiệu lực, không gọi model (client giả hết câu trả lời sẽ lỗi nếu bị gọi).
    g = chon(mem, dua_het=2500, can_biet=["gì đó lạ"], can_du_lieu=["#Q99"], client=Gia(), pool=ModelPool(["m"]), model="m")
    assert set(g.ma) == {m.ma for m in ds} | {k2.ma} and not g.dung_model and not g.chua_dua and g.khong_thay == ["#Q99"]
    # Lớn hơn mức thì quay về chọn.
    mem.them_muc("du_lieu", n.ma, "bảng", "An " * 3000)
    assert len(chon(mem, dua_het=2500, can_biet=[], can_du_lieu=[ds[0].ma]).ma) == 1


def test_kinh_nghiem():
    kn.doc()  # kho thật phải đúng mẫu
    kho = {"thuc_thi": [{"luu_y": "Nhìn lại ô chọn trước khi bấm.", "khi": ["Biểu mẫu"]}, {"luu_y": "Ghi tệp sớm."}], "plan": [{"luu_y": "x" * 5000}, {"luu_y": "Gộp việc nhỏ."}]}
    assert "Nhìn lại" in kn.lay("thuc_thi", "điền biểu mẫu web", kho=kho) and "Nhìn lại" not in kn.lay("thuc_thi", "đọc pdf", kho=kho)
    # Mục quá dài bị bỏ, mục sau vẫn vào; không bao giờ vượt phần chừa.
    p = kn.lay("plan", kho=kho)
    assert "Gộp việc nhỏ" in p and mm.uoc_token(p) <= kn.TRAN_LUU_Y and kn.lay("memory", kho=kho) == ""
    nhieu = {"suy_luan": [{"luu_y": "lưu ý " * 20}] * 50}
    assert 0 < mm.uoc_token(kn.lay("suy_luan", kho=nhieu)) <= kn.TRAN_LUU_Y
    os.environ["AURA_KINH_NGHIEM"] = "0"
    assert kn.lay("thuc_thi", kho=kho) == ""
    del os.environ["AURA_KINH_NGHIEM"]
    with tempfile.TemporaryDirectory() as d:
        for hong in ('{"la": []}', '{"plan": [{"khi": ["a"]}]}', '{"plan": ["chuỗi"]}', '{"plan": [{"luu_y": "a", "khi": "b"}]}'):
            (Path(d) / "k.json").write_text(hong, encoding="utf-8")
            try:
                kn.doc(Path(d) / "k.json")
            except ValueError:
                continue
            raise AssertionError(hong)


def test_luu_y_khong_lan_du_lieu():
    # Kho đầy lưu ý: gói vẫn chứa đúng những mục như khi kho rỗng, và cả gói không vượt trần.
    mem = mm.Memory()
    n = mem.them_nguon("a", "văn bản")
    ma = [mem.them_muc("quy_dinh", n.ma, f"điều {i}", f"điều khoản {i} " * 40).ma for i in range(40)]
    trong = chon(mem, can_biet=[], can_du_lieu=ma)
    cu, kn.doc = kn.doc, lambda: {d: [{"luu_y": "lưu ý dài " * 12}] * 50 for d in kn.DON_VI}
    try:
        day = chon(mem, can_biet=[], can_du_lieu=ma)
        gia = Gia({"1": [ma[0]]})
        chon(mem, can_biet=["nhu cầu xyz"], client=gia, pool=ModelPool(["m"]), model="m")
    finally:
        kn.doc = cu
    assert day.ma == trong.ma and kn.TIEU_DE in day.chu and kn.TIEU_DE not in trong.chu
    assert 0.5 * mm.TRAN_GOI["thuc_thi"] < day.token <= mm.TRAN_GOI["thuc_thi"], day.token
    assert kn.TIEU_DE in gia.nhac[0]


def test_chon_goi():
    mem, a, b, c, d = mem_mau()
    g = chon(mem, can_biet=["nghỉ ốm có giấy xác nhận"])
    assert b.ma in g.ma and a.ma in g.ma and c.ma not in g.ma and not g.dung_model
    assert c.ma in g.chua_dua and c.ma in g.chu and "900.000" not in g.chu
    # Bảng quá lớn: hạ xuống tên, báo rõ, không cắt giữa chừng; ràng buộc vẫn đủ.
    g = chon(mem, can_biet=[], can_du_lieu=[d.ma, b.ma], tran=1500)
    assert b.nguyen_van in g.chu and "Nguyễn An Nguyễn An" not in g.chu and d.ma in g.chua_dua and not g.vuot_tran
    # Ràng buộc không vừa thì phải báo vượt trần.
    e = mem.them_muc("quy_dinh", "N1", "điều dài", "phải " * 2000)
    assert chon(mem, can_biet=[], can_du_lieu=[e.ma], tran=1500).vuot_tran
    # Mã lạ và nhu cầu không khớp được báo ra.
    g = chon(mem, can_biet=["lãi suất ngân hàng"], can_du_lieu=["Q99"])
    assert g.khong_thay == ["#Q99", "lãi suất ngân hàng"] and "CHƯA THẤY" in g.chu


def test_ca_bai_va_rut():
    mem = mm.Memory()
    n = mem.them_nguon("a.pdf", "pdf")
    mem.them_muc("quy_dinh", n.ma, "bảng mã", "BẢNG " * 2000)
    for i in range(6):
        mem.them_muc("quy_dinh", n.ma, f"điều {i}", f"NỘI DUNG {i} " + "chữ " * 300)
    lay = lambda **kw: asyncio.run(mem.chon_goi(can_biet=[], can_du_lieu=list(mem.muc), **kw))
    # Bảng lớn đẩy quy định ra ngoài; rút trước khi tính chỗ thì đủ cả.
    assert lay().vuot_tran and "NỘI DUNG 5" not in lay().chu
    rut = lambda chu: chu.replace("BẢNG " * 2000, "(bảng)")
    g = lay(rut=rut)
    assert not g.vuot_tran and "NỘI DUNG 5" in g.chu and "(bảng)" in g.chu
    # Bước làm cả bài: đưa hết khi vừa, dù không nêu mã nào; bước thường thì không.
    con = lambda **kw: asyncio.run(mem.chon_goi(can_biet=[], rut=rut, **kw))
    assert "NỘI DUNG 5" in con(ca_bai=True).chu and not con(ca_bai=True).chua_dua and "NỘI DUNG 5" not in con().chu


def test_cung_dieu():
    mem = mm.Memory()
    n = mem.them_nguon("huong_dan.txt", "văn bản")
    ds = [mem.them_muc("quy_dinh", n.ma, f"lỗi {i}", f"Lỗi {i} thì loại.", dieu="mục 3") for i in range(4)]
    khac = mem.them_muc("quy_dinh", n.ma, "điều khác", "Đọc theo thứ tự tên.", dieu="mục 1")
    g = chon(mem, can_biet=[], can_du_lieu=[ds[1].ma])
    assert set(g.ma) == {m.ma for m in ds} and khac.ma in g.chua_dua
    # Điều quá dài thì chỉ lấy đúng mục được chọn.
    mem.them_muc("quy_dinh", n.ma, "dài", "phải " * 2000, dieu="mục 3")
    assert chon(mem, can_biet=[], can_du_lieu=[ds[1].ma]).ma == [ds[1].ma]


def test_hoi_model():
    mem, a, b, c, d = mem_mau()
    gia = Gia({"1": [c.ma, "#Q77"], "2": []})
    g = chon(mem, can_biet=["tiền phòng khi đi xa", "lãi suất ngân hàng"], client=gia, pool=ModelPool(["m"]), model="m")
    assert g.dung_model and c.ma in g.ma and g.khong_thay == ["lãi suất ngân hàng"] and len(gia.nhac) == 1
    # Trả mã nguồn thì lấy mọi mục của nguồn; bối cảnh vẫn có trong danh mục để chọn.
    n = mem.them_nguon("đề", "đề")
    h = mem.them_muc("boi_canh", n.ma, "ngày hiện tại", "Hôm nay là ngày 11/10/2026.")
    gia = Gia({"1": [n.ma]})
    g = chon(mem, can_biet=["mốc thời gian đang xét"], client=gia, pool=ModelPool(["m"]), model="m")
    assert g.ma == [h.ma] and "ngày hiện tại" in gia.nhac[0]
    # Model trả bậy hai lần: vẫn có gói, vẫn báo thiếu.
    g = chon(mem, can_biet=["tiền phòng khi đi xa"], client=Gia("không phải JSON", "[1]"), pool=ModelPool(["m"]), model="m")
    assert not g.dung_model and g.khong_thay == ["tiền phòng khi đi xa"]


def test_ket_qua_va_ban_thay():
    mem, *_ = mem_mau()
    k1 = mem.them_ket_qua("B1", "danh sách đơn", "18 đơn")
    k2 = mem.them_ket_qua("B1", "danh sách đơn", "20 đơn")
    assert k1.bi_thay_boi == k2.ma
    g = chon(mem, can_biet=[], can_du_lieu=[k1.ma])
    assert g.ma == [k2.ma] and "18 đơn" not in g.chu
    assert "ĐÃ BỊ THAY" in mem.xem(k1.ma) and "Không có mục" in mem.xem("X1") and k2.ma in mem.tim("danh sách đơn")
    assert len(mem.nhat_ky) == 3


def test_map_dai():
    mem = mm.Memory()
    for i in range(200):
        mem.them_nguon(f"/app/files/tai_lieu_{i}.pdf", "pdf", tom_tat="x" * 200)
    m = mem.map()
    assert mm.uoc_token(m) <= mm.TRAN_MAP + 40 and "nguồn chưa in" in m


def quet(goc):
    ra = subprocess.run([sys.executable, "-B", str(KIT / "harness/bon_don_vi/quet.py"), str(goc)], capture_output=True)
    assert ra.returncode == 0, ra.stderr.decode("utf-8", "replace")
    return {Path(t["duong_dan"]).name: t for t in json.loads(ra.stdout.decode("utf-8"))["tep"]}


def test_quet():
    import openpyxl
    from openpyxl.comments import Comment

    with tempfile.TemporaryDirectory() as d:
        g = Path(d)
        (g / "files").mkdir(); (g / "output").mkdir()
        (g / "output" / "bo.txt").write_text("x")
        (g / "files" / "a.csv").write_text("ma;ten\nA1;Một\nA2;Hai\n", encoding="utf-8-sig")
        (g / "files" / "cu.csv").write_bytes("ma,ten\nA1,H\xe5\n".encode("latin-1"))
        (g / "files" / "hong.xlsx").write_bytes(b"khong phai excel")
        (g / "files" / "rong.csv").write_text("")
        (g / "files" / "lon.csv").write_text("ma,so\n" + "".join(f"M{i},{i % 3}\n" for i in range(500)))
        wb = openpyxl.Workbook(); ws = wb.active
        ws["A1"] = "BẢNG GIÁ"
        for r in (["Mã", "Giá"], ["A1", 5], ["A2", 6]):
            ws.append(r)
        # Bảng tra nằm cạnh, không có tiêu đề.
        for i, (x, y) in enumerate([("PRD1", "Nhóm 1"), ("PRD2", "Nhóm 2"), ("PRD3", "Nhóm 1")], 2):
            ws.cell(i, 5, x); ws.cell(i, 6, y)
        ws["B3"].comment = Comment("giá cũ", "x")
        an = wb.create_sheet("an"); an.append(["x", "y"]); an.sheet_state = "hidden"
        wb.save(g / "files" / "b.xlsx")
        t = quet(g)
    assert "bo.txt" not in t
    assert [c["ten"] for c in t["a.csv"]["bang"][0]["cot"]] == ["ma", "ten"] and t["a.csv"]["bang"][0]["cot"][0]["khoa"]
    assert t["cu.csv"]["bang"][0]["canh_bao"] and "loi" in t["hong.xlsx"] and t["rong.csv"]["bang"][0]["so_dong"] == 0
    lon = t["lon.csv"]["bang"][0]
    assert lon["so_dong"] == 500 and lon["dong"] is None and lon["cot"][1]["gia_tri"] == ["0", "1", "2"]
    gia, tra, sheet_an = t["b.xlsx"]["bang"]
    assert gia["dong_tieu_de"] == 2 and gia["phia_tren"] == ["BẢNG GIÁ"] and any("giá cũ" in x for x in gia["canh_bao"])
    assert tra["dong_tieu_de"] is None and tra["dong"][0] == [2, "PRD1", "Nhóm 1"] and tra["vung"] == "cột E-F"
    assert "SHEET ẨN" in sheet_an["canh_bao"]
    for b in (gia, tra, lon):
        mm.mo_ta_bang(b, "/app/files/x")


class Env:
    def __init__(self, tep, loi=False):
        self.tep, self.loi = tep, loi

    async def upload_file(self, *a):
        pass

    async def exec(self, lenh, **kw):
        if "quet.py" in lenh:
            return NS(return_code=1 if self.loi else 0, stdout=json.dumps({"tep": self.tep, "bo_qua": 0}), stderr="hỏng")
        return NS(return_code=0, stdout="", stderr="")

    async def download_file(self, a, b):
        raise OSError("mất tệp")


def dung(env, gia, de="Đọc `/app/files/quy_che.txt`. Ghi `/app/output/a.json`. Xem http://shop.local:8080/admin."):
    log = Log()
    mem = asyncio.run(mm.dung_memory(env, de, client=gia, pool=ModelPool(["m"]), model="m", trajectory=log, deadline=time.monotonic() + 20))
    return mem, log


def test_dung_memory():
    tep = [
        {"duong_dan": "/app/files/quy_che.txt", "loai": "van_ban", "kich_thuoc": 9, "chu": QUY_CHE},
        {"duong_dan": "/app/files/anh.png", "loai": "anh", "kich_thuoc": 9},
        {"duong_dan": "/app/files/x.bin", "loai": "khac", "kich_thuoc": 9},
    ]
    # Model hỏng hoàn toàn: memory vẫn đủ chữ, ảnh lỗi được ghi CHƯA ĐỌC.
    mem, log = dung(Env(tep), Gia(*["hỏng"] * 4))
    m = mem.map()
    assert m.count("CHƯA ĐỌC") == 3 and "shop.local:8080/admin" in m and "ĐẦU RA: /app/output/a.json" in m, m
    assert len(log.goi) == 4
    chu = "".join("".join(x.nguyen_van for x in mem.muc.values()).split())
    assert all("".join(c.chu.split()) in chu for c in bt.tach_cau([QUY_CHE]))
    assert any(x.loai == "quy_dinh" and x.dieu == "2" for x in mem.muc.values())
    # Quét hỏng: vẫn có đề.
    mem, _ = dung(Env([], loi=True), Gia(*["hỏng"] * 2))
    assert "quét lỗi" in mem.map() and mem.muc


for ten, f in list(globals().items()):
    if ten.startswith("test_"):
        f()
        print("ok", ten)
