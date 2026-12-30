"""Cụm việc: gom họ tệp, đọc khung model điền, gộp việc. Không gọi gateway thật."""
import asyncio, itertools, random, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

from harness.bon_don_vi import cum as cu, memory as mm
from harness.llm import ModelPool
from test_plan import Gia

DE = '''Làm báo cáo.
```json
{"tong": <số>, "theo_dv": {"<tên>": 1}, "su_co": [{"ma": "x"}]}
```'''


def mem_mau(phieu=12, web=False):
    """Bài nhật ký: F1 quy chế, F2 bộ phiếu, F3 bộ nhật ký, F4 bảng dịch vụ."""
    mem = mm.Memory()
    mem.them_nguon("đề bài", "đề")
    q = mem.them_nguon("/app/files/quy_che.pdf", "pdf")
    for i in range(phieu):
        mem.them_nguon(f"/app/files/phieu_{i:02d}.png", "ảnh", trang_thai="CHƯA ĐỌC")
    for c in "abc":
        mem.them_nguon(f"/app/logs/stream-{c}-2026-04-12.log", "văn bản")
    mem.them_nguon("/app/files/dich_vu.png", "ảnh")
    if web:
        mem.them_nguon("http://mail.local", "phần mềm web")
    mem.them_muc("quy_dinh", q.ma, "cách tính lỗi", "Lỗi là ...")
    mem.them_muc("quy_dinh", q.ma, "khoảng thiếu", "Thiếu là ...")
    return mem


def v(id, loai, tep=(), dung=(), ra=(), qd=()):
    return {"id": id, "loai": loai, "lam": f"làm {id}", "tep": list(tep), "dung": list(dung), "ra": list(ra), "quy_dinh": list(qd)}


def chia(viec, mem=None, **kw):
    return cu.chia({"viec": viec, **kw}, mem or mem_mau(), DE)


def nhat_ky():
    return [v("V1", "doc", ["F2", "F4"]), v("V2", "tinh", ["F1", "F3"], ["V1"]), v("V3", "tinh", ["F1"], ["V2"], ["tong", "theo_dv"]), v("V4", "tinh", ["F1"], ["V2"], ["su_co"])]


def id_viec(c):
    return [sorted(x.id for x in y.viec) for y in c.cum]


def test_ho_tep():
    ho = cu.gom_ho(mem_mau())
    assert [(h.ten.rsplit("/", 1)[-1], len(h.nguon), h.phai_doc) for h in ho.values()] == [("quy_che.pdf", 1, True), ("phieu_#.png", 12, True), ("stream-#-#-#-#.log", 3, False), ("dich_vu.png", 1, True)]
    assert "12 tệp chưa có chữ" in ho["F2"].mo_ta and "12 tệp" in cu.in_ho(ho)


def test_truong_json():
    assert cu.truong_json(DE) == ["tong", "theo_dv", "su_co"]
    assert cu.truong_json("không có mẫu") == []


def test_nhat_ky():
    c = chia(nhat_ky())
    assert not c.loi and not c.chua_nhan, (c.loi, c.chua_nhan)
    assert id_viec(c) == [["V1"], ["V2", "V3", "V4"]] and c.dot() == [["C1"], ["C2"]]
    assert c.cum[1].ra == ["tong", "theo_dv", "su_co"] and c.cum[1].tep == ["F1", "F3"]


def test_it_tep_mot_cum():
    c = chia([*nhat_ky(), v("V5", "ghi", [], ["V4"], ["gửi thư"])], mem_mau(phieu=3, web=True))
    assert id_viec(c) == [["V1", "V2", "V3", "V4"], ["V5"]]  # thao tác không gộp với phần quyết định
    c = chia([*nhat_ky(), v("V5", "ghi", [], ["V4"], ["ghi answer.json"])])
    assert id_viec(c) == [["V1"], ["V2", "V3", "V4", "V5"]]  # không có phần mềm thì ghi tệp thuộc luôn phần tính


def test_tep_sot_thi_giao_luon():
    """Bài nhật ký thật: model gạt phiếu chưa đọc với lý do đoán theo tên."""
    ds = nhat_ky()
    ds[0]["tep"], ds[1]["tep"] = ["F4"], ["F1"]
    c = chia(ds, khong_dung={"F2": "phiếu không liên quan"})
    assert c.cum[0].tep == ["F4", "F2"] and "F3" in c.cum[1].tep and not c.chua_nhan
    c = chia([v("V1", "tinh", ["F1", "F3", "F4"], ra=["tong", "theo_dv", "su_co"])])
    assert id_viec(c) == [["DS"], ["V1"]] and c.cum[1].cho == ["C1"]
    c = chia([v("V1", "doc", ["F3"]), *nhat_ky()[1:]])
    assert c.cum[-1].loai == "tinh" and "V1" in id_viec(c)[-1]  # nhật ký do script đọc


def test_bang_khong_qua_tay_nguoi_doc():
    ds = nhat_ky()
    ds[0]["tep"], ds[1]["tep"] = ["F2", "F3", "F4"], ["F1"]
    c = chia(ds)
    assert "F3" in c.cum[1].tep and "F2" not in c.cum[1].tep
    # Quy định cũng vậy: người tính phải thấy nguyên văn, không qua bản tóm của người đọc.
    ds[0]["tep"], ds[1]["tep"] = ["F1", "F2", "F4"], ["F3"]
    assert "F1" in chia(ds).cum[1].tep


def test_doc_chung_mot_lan():
    c = chia([v("V1", "tinh", ["F1", "F2"], ra=["tong", "theo_dv"]), v("V2", "tinh", ["F1", "F2", "F3", "F4"], ra=["su_co"])])
    doc = c.cum[0]
    assert doc.loai == "doc" and doc.tep == ["F2"] and "làm V1" in doc.viec[0].lam
    assert all("F2" not in x.tep and "C1" in x.cho for x in c.cum[1:])


def test_viec_doc_lap_thi_tach():
    c = chia([v("V1", "tinh", ["F1", "F2"], ra=["tong"]), v("V2", "tinh", ["F1", "F3"], ra=["theo_dv"]), v("V3", "tinh", ["F4"], ra=["su_co"])])
    assert id_viec(c) == [["V1"], ["V2"], ["V3"]] and c.dot() == [["C1", "C2", "C3"]]  # chỉ chung quy định


def test_loi_va_chua_nhan():
    c = chia([v("V1", "tính", ["F2", "F99"], ["V9"], ["tong"], ["Q01"])])
    chu = " | ".join(c.loi)
    assert "`loai`" in chu and "F99" in chu and "V9" in chu and "theo_dv, su_co" in chu and "Q01" not in chu
    assert c.chua_nhan == ["theo_dv", "su_co"] and {f for x in c.cum for f in x.tep} == {"F1", "F2", "F3", "F4"}


def test_vong():
    c = chia([v("V1", "tinh", ["F2"], ["V2"]), v("V2", "tinh", ["F3"], ["V1"], ["tong"])])
    assert any("vòng" in x for x in c.loi) and c.dot()
    assert chia([]).cum == []


def test_ngau_nhien():
    """Khung nào cũng phải ra các cụm không vòng, đủ việc, đúng trần, thao tác tách riêng."""
    r = random.Random(1)
    for _ in range(1500):
        n = r.randint(1, 9)
        ds = [v(f"V{i}", r.choice(["doc", "tinh", "tinh", "ghi"]), r.sample(["F1", "F2", "F3", "F4"], r.randint(0, 3)), r.sample([f"V{j}" for j in range(i)], r.randint(0, min(i, 2)))) for i in range(n)]
        c = chia(ds, mem_mau(r.choice([2, 12]), web=True))
        c.dot()
        co = [x.id for y in c.cum for x in y.viec]
        assert len(co) == len(set(co)) and {f"V{i}" for i in range(n)} <= set(co)
        for y in c.cum:
            assert (y.loai == "ghi") == any(x.loai == "ghi" for x in y.viec) == all(x.loai == "ghi" for x in y.viec)
        # Quá trần chỉ khi thao tác xen giữa các phần quyết định, gộp nữa là thành vòng hoặc trộn thao tác với quyết định.
        if not any(x["loai"] == "ghi" for x in ds):
            assert len(c.cum) <= cu.MAX_CUM, id_viec(c)


def test_lap_cum():
    xau = {"viec": nhat_ky()[:3]}
    gia = Gia(xau, {"viec": nhat_ky()})
    goi = lambda g: asyncio.run(cu.lap_cum(g, pool=ModelPool(["m"]), model="m", de=DE, mem=mem_mau(), deadline=time.monotonic() + 20))
    c = goi(gia)
    assert len(c.cum) == 2 and not c.loi and "su_co" in gia.nhac[1] and "phieu_#.png" in gia.nhac[0]
    gia = Gia({"viec": nhat_ky()})
    assert goi(gia) and len(gia.nhac) == 1  # khung đúng thì không hỏi lại
    assert goi(Gia({"viec": []}, {"viec": []})) is None


for ten, ham in list(globals().items()):
    if ten.startswith("test_") and callable(ham):
        ham()
        print("ok", ten)
