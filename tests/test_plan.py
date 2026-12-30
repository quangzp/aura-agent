"""Đơn vị plan: đọc JSON của model, kiểm bằng code, sửa một lần, plan dự phòng. Không gọi gateway thật."""
import asyncio, json, sys, time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

from harness.bon_don_vi import memory as mm, plan as pl
from harness.llm import ModelPool


class Gia:
    def __init__(self, *tra):
        self.tra, self.nhac = list(tra), []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kw):
        self.nhac.append(kw["messages"][0]["content"])
        x = self.tra.pop(0)
        return NS(id="r", usage=None, choices=[NS(finish_reason="stop", message=NS(content=x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)))])


def mem_mau(web=True, lon=False):
    mem = mm.Memory()
    de = mem.them_nguon("đề bài", "đề")
    n = mem.them_nguon("quy_che.pdf", "pdf")
    if web:
        mem.them_nguon("http://shop.local", "phần mềm web", trang_thai="CHƯA ĐỌC")
    mem.dau_ra = ["/app/output/answer.json"]
    mem.them_muc("yeu_cau", de.ma, "duyệt đơn", "CHỮ CỦA ĐỀ")
    mem.them_muc("quy_dinh", n.ma, "điều kiện duyệt", "NGUYÊN VĂN QUY ĐỊNH")
    if lon:
        mem.them_muc("du_lieu", n.ma, "bảng", "An " * 25000)
    return mem


def buoc(id, loai, phu=(), muc="bo_qua", **kw):
    return {"id": id, "muc_tieu": f"việc {id}", "loai": loai, "phu_thuoc": list(phu), "muc_suy_luan": muc, "kiem": "đủ", **kw}


def tot():
    return {"buoc": [
        buoc("B1", "doc", nguon=["#N3"]), buoc("B2", "tinh", ["B1"], "thap", can_du_lieu=["#Q01", "Y01"], can_biet="một ý"),
        buoc("B3", "ghi", ["B2"], tep=["/app/output/answer.json"], so_muc=3),
    ]}


def soan(gia, mem):
    return asyncio.run(pl.soan_plan(gia, pool=ModelPool(["m"]), model="m", de="Đề", mem=mem, deadline=time.monotonic() + 20))


def loi(sua, mem=None):
    d = tot()
    sua(d["buoc"])
    return " | ".join(pl.doc_plan(d, mem or mem_mau()).loi)


def test_plan_tot():
    p = pl.doc_plan(tot(), mem_mau())
    assert p.loi == [] and p.buoc[1].can_du_lieu == ["#Q01", "#Y01"] and p.buoc[1].can_biet == ["một ý"] and p.buoc[2].so_muc == 3
    assert p.buoc[0].re_nhanh and not p.buoc[2].re_nhanh
    json.loads(p.json())
    # Mã nguồn được đổi ra các mục; nhiều tệp thì bỏ số mục; memory nhỏ thì mã lạ bỏ qua, không bắt sửa.
    d = tot()
    d["buoc"][1]["can_du_lieu"] = ["N2", "#Q77"]
    d["buoc"][2]["tep"].append("/tmp/a.json")
    p = pl.doc_plan(d, mem_mau())
    assert p.loi == [] and p.buoc[1].can_du_lieu == ["#Q01"] and p.buoc[2].so_muc is None


def test_muc_buoc_tinh():
    # Bước tính phải suy luận; bài chỉ có tệp thì bước chép kết quả ra tệp nhập vào bước tính dù plan để `tat`.
    d = {"buoc": [buoc("B1", "tinh", muc="tat", tep=["/tmp/a.json"]), buoc("B2", "ghi", ["B1"], "tat", tep=["/app/output/answer.json"])]}
    p = pl.doc_plan(d, mem_mau(web=False))
    assert [(b.id, b.muc_suy_luan, b.tep) for b in p.buoc] == [("B1", "thap", ["/app/output/answer.json"])]


def test_bat_loi():
    assert "tối đa 6" in loi(lambda b: b.extend(buoc(f"C{i}", ("tinh", "ghi")[i % 2], muc="thap") for i in range(6)))
    assert "/app/output/answer.json" in loi(lambda b: b[2].update(tep=[]))
    assert "đứng trước" in loi(lambda b: b[0].update(phu_thuoc=["B3"]))
    assert "trùng id" in loi(lambda b: b[1].update(id="B1"))
    assert "không có trong memory: #Q77" in loi(lambda b: b[1].update(can_du_lieu=["#Q77"]), mem_mau(lon=True))
    assert "`muc_suy_luan`" in loi(lambda b: b[1].update(muc_suy_luan="cao"))
    assert "`loai`" in loi(lambda b: b[1].update(loai="nghĩ"))
    assert "thiếu `kiem`" in loi(lambda b: b[1].update(kiem=""))
    assert "nguồn N3 CHƯA ĐỌC" in loi(lambda b: b[0].update(nguon=[]))
    # Mở lại thứ đã có trong memory không phải bước đọc, không gây xét plan; nguồn thật sự chưa đọc vẫn bị báo.
    assert "nguồn N3 CHƯA ĐỌC" in loi(lambda b: b[0].update(nguon=["N2"]))
    d = tot()
    d["buoc"][0]["nguon"] = ["N2"]
    p = pl.doc_plan(d, mem_mau(web=False))
    assert p.loi == [] and not any(b.re_nhanh for b in p.buoc)
    # Bước đó cơ học thì dồn vào bước dùng nó, giữ nhu cầu và phụ thuộc; có phải nghĩ thì để riêng.
    d = {"buoc": [
        buoc("B1", "tinh", muc="thap"), buoc("B2", "doc", ["B1"], can_biet=["bảng mã"], nguon=["N2"]),
        buoc("B3", "tinh", ["B2"], "thap"), buoc("B4", "tinh", ["B2", "B3"], "vua", tep=["/app/output/answer.json"]),
    ]}
    p = pl.doc_plan(d, mem_mau(web=False))
    assert p.loi == [] and [(b.id, b.phu_thuoc, b.can_biet) for b in p.buoc] == [("B1", [], ["bảng mã"])] and "việc B2" not in p.buoc[0].muc_tieu
    d = {"buoc": [buoc("B1", "tinh", muc="tat", tep=["/app/output/answer.json"])], "khong_lien_quan": {"N3": "đề không cần"}}
    assert pl.doc_plan({**d, "sua_phan_mem": False}, mem_mau()).loi == []
    # Đề đòi thao tác thì phải có bước thao tác, và mỗi loại việc phải thuộc một bước như thế.
    assert "không có bước `ghi`" in pl.doc_plan(d, mem_mau()).loi[0]
    d = {**tot(), "viec_de": [{"viec": "duyệt phiếu", "buoc": "B3"}, {"viec": "gửi thư báo", "buoc": "B2"}]}
    p = pl.doc_plan(d, mem_mau())
    assert p.loi == ["việc chưa thuộc bước `ghi` nào: gửi thư báo"] and "duyệt phiếu; gửi thư báo" in p.buoc[-1].kiem
    # Ghi mà cả chuỗi trước nó không ai suy luận; suy luận ở bước xa hơn thì được.
    assert "không bước nào trước nó suy luận" in loi(lambda b: b[1].update(muc_suy_luan="bo_qua"))
    assert loi(lambda b: (b[1].update(muc_suy_luan="bo_qua"), b[0].update(muc_suy_luan="tat"))) == ""
    # Đọc sau khi đã ghi thì vô nghĩa.
    assert "trước mọi bước `ghi`" in loi(lambda b: b.insert(0, buoc("B0", "ghi", muc="tat")))


def test_json_hong():
    for d in ({}, {"buoc": None}, {"buoc": ["x", 3, {}]}, {"buoc": [{"muc_tieu": "a", "phu_thuoc": 5, "can_biet": [1], "so_muc": True, "tep": None}], "khong_lien_quan": ["x"]}):
        p = pl.doc_plan(d, mem_mau())
        assert p.loi and all(b.loai in pl.LOAI and b.muc_suy_luan in pl.MUC and b.so_muc is None for b in p.buoc)


def test_gan_ma_khi_lon():
    d = tot()
    d["buoc"][1]["can_du_lieu"] = ["#Q01"]
    assert pl.doc_plan(d, mem_mau()).loi == []
    # Quy định bị quên được code gắn vào mọi bước làm việc, không gắn vào bước đọc.
    p = pl.doc_plan(d, mem_mau(lon=True))
    assert p.loi == [] and p.gan_them == ["#Y01"] and ["#Y01" in b.can_du_lieu for b in p.buoc] == [False, True, True]
    assert pl.doc_plan({**d, "khong_lien_quan": {"Y01": "chỉ là bối cảnh"}}, mem_mau(lon=True)).gan_them == []


def test_gop_buoc_chep_tep():
    ra = "/app/output/answer.json"
    chep = {"tep": [ra], "so_muc": 3}
    # Bài chỉ có tệp: gộp, bỏ tệp trung gian, giữ số mục.
    d = {"buoc": [buoc("B1", "tinh", muc="thap", tep=["/tmp/a.json"], can_du_lieu=["#Q01"], kiem="có /tmp/a.json"), buoc("B2", "ghi", ["B1"], can_du_lieu=["#Y01"], **chep)]}
    p = pl.doc_plan(d, mem_mau(web=False))
    assert p.loi == [] and len(p.buoc) == 1 and p.buoc[0].tep == [ra] and p.buoc[0].so_muc == 3 and p.buoc[0].can_du_lieu == ["#Q01", "#Y01"] and p.buoc[0].loai == "tinh" and "/tmp" not in p.buoc[0].kiem
    # Có phần mềm: không gộp bước ghi vào bước quyết định (nó có thể là bước gửi), nhưng gộp vào bước thao tác thì được.
    assert len(pl.doc_plan(tot(), mem_mau()).buoc) == 3
    d = tot()
    d["buoc"][2] = buoc("B3", "ghi", ["B2"])
    d["buoc"].append(buoc("B4", "ghi", ["B3"], **chep))
    p = pl.doc_plan(d, mem_mau())
    assert p.loi == [] and [b.id for b in p.buoc] == ["B1", "B2", "B3"] and p.buoc[2].tep == [ra]


def test_gop_buoc_vun():
    ra = ["/app/output/a.csv", "/app/output/answer.json"]
    # Bài chỉ có tệp: chia thế nào cũng về một bước, đủ tệp kết quả, mức suy luận cao nhất.
    d = {"buoc": [
        buoc("B1", "tinh", muc="thap", tep=["/tmp/a.json"], kiem="có /tmp/a.json", can_du_lieu=["#Q01"]), buoc("B2", "tinh", muc="vua", tep=["/tmp/b.json"], can_biet=["sổ duyệt"]),
        buoc("B3", "tinh", ["B1", "B2"], "thap", tep=[ra[0]], kiem="đủ dòng"), buoc("B4", "ghi", ["B1"], tep=[ra[1]], kiem="đúng dạng", so_muc=5),
    ]}
    mem = mem_mau(web=False)
    mem.dau_ra = ra
    p = pl.doc_plan(d, mem)
    b = p.buoc[0]
    assert p.loi == [] and len(p.buoc) == 1 and (b.id, b.loai, b.phu_thuoc, b.muc_suy_luan, b.tep, b.so_muc) == ("B1", "tinh", [], "vua", ra, None)
    assert "/tmp" not in b.kiem and "đủ dòng" in b.kiem and b.can_biet == ["sổ duyệt"]
    # Ảnh chưa đọc được cũng không cần bước riêng.
    mem.them_nguon("/app/files/a.png", "ảnh", trang_thai="CHƯA ĐỌC")
    assert pl.doc_plan(d, mem).loi == [] and len(pl.doc_plan(d, mem).buoc) == 1
    # Có phần mềm: gộp bước cùng loại đứng liền nhau, không gộp quyết định với thao tác; tệp quyết định cho bước ghi được giữ.
    d = {"buoc": [
        buoc("B1", "doc", nguon=["N3"]), buoc("B2", "doc", ["B1"], nguon=["N3"]), buoc("B3", "tinh", ["B2"], "thap", tep=["/tmp/x.json"]), buoc("B4", "tinh", ["B1", "B3"], "thap", tep=["/tmp/qd.json"]),
        buoc("B5", "ghi", ["B4"], "tat"), buoc("B6", "ghi", ["B5", "B3"]), buoc("B7", "tinh", ["B6"], tep=[ra[1]]),
    ]}
    p = pl.doc_plan(d, mem_mau())
    assert p.loi == [] and [(b.id, b.loai, b.phu_thuoc, b.tep) for b in p.buoc] == [("B1", "doc", [], []), ("B3", "tinh", ["B1"], ["/tmp/qd.json"]), ("B5", "ghi", ["B3"], [ra[1]])], p.buoc
    # Phải thao tác rồi mới đọc tiếp được thì vẫn là các bước riêng.
    d = {"buoc": [buoc("B1", "doc", nguon=["N3"]), buoc("B2", "ghi", ["B1"], "thap"), buoc("B3", "doc", ["B2"], nguon=["N3"]), buoc("B4", "tinh", ["B3"], "thap", tep=[ra[1]])]}
    assert len(pl.doc_plan(d, mem_mau()).buoc) == 4


def test_nhin_lai_ban_goc():
    mem = mem_mau()
    mem.nguon["N2"].nghi_ngo = "chữ chép từ ảnh, có thể sai"
    p = pl.doc_plan(tot(), mem)
    assert ["bản gốc của N2" in b.kiem for b in p.buoc] == [False, True, False]


def test_soan():
    gia = Gia(tot())
    p = soan(gia, mem_mau())
    # Memory nhỏ: thấy nguyên văn tài liệu, còn mục của đề chỉ thấy tên vì đề đã in đủ.
    assert not p.loi and len(gia.nhac) == 1 and "NGUYÊN VĂN QUY ĐỊNH" in gia.nhac[0] and "CHỮ CỦA ĐỀ" not in gia.nhac[0] and "#Y01" in gia.nhac[0]
    gia = Gia(tot())
    soan(gia, mem_mau(lon=True))
    assert "NGUYÊN VĂN QUY ĐỊNH" not in gia.nhac[0] and "điều kiện duyệt" in gia.nhac[0]


def test_sua_mot_lan():
    hong = tot()
    hong["buoc"][2]["tep"] = []
    gia = Gia(hong, tot())
    p = soan(gia, mem_mau())
    assert not p.loi and len(gia.nhac) == 2 and "Lỗi phải sửa" in gia.nhac[1] and "/app/output/answer.json" in gia.nhac[1].split("Lỗi phải sửa")[1]
    # Bản sửa tệ hơn thì giữ bản đầu, lỗi còn lại được ghi ra; không gọi lần ba.
    gia = Gia(hong, {"buoc": []})
    p = soan(gia, mem_mau())
    assert len(p.buoc) == 3 and p.loi and len(gia.nhac) == 2


def test_du_phong():
    for mem in (mem_mau(), mem_mau(web=False), mem_mau(lon=True)):
        p = soan(Gia("hỏng", "hỏng"), mem)
        assert p.du_phong and pl.kiem_plan(p, mem) == [], pl.kiem_plan(p, mem)
    assert soan(Gia({"buoc": []}, {"buoc": []}), mem_mau()).du_phong


for ten, f in list(globals().items()):
    if ten.startswith("test_"):
        f()
        print("ok", ten)
