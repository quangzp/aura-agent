"""Điều phối bốn đơn vị: thứ tự bước, làm lại, xét plan, bước chốt. Không gọi gateway, không cần Docker."""
import asyncio, json, sys, time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

from harness.bon_don_vi import dieu_phoi as dp, memory as mm, plan as pl
from harness.bon_don_vi.agent import la_man_hinh
from harness.bon_don_vi.plan import Buoc, Plan
from harness.bon_don_vi.thuc_thi import BaoCao
from harness.llm import ModelPool

RA = "/app/output/answer.json"


def nho():
    mem = mm.Memory()
    mem.them_nguon("đề bài", "đề")
    mem.them_nguon("http://shop.local", "phần mềm web", trang_thai="CHƯA ĐỌC")
    mem.dau_ra = [RA]
    return mem


def ba_buoc():
    return Plan([
        Buoc("B1", "đọc", "doc", nguon=["N2"], muc_suy_luan="bo_qua", tep=["/tmp/a.json"], kiem="đủ"),
        Buoc("B2", "xét", "tinh", ["B1"], muc_suy_luan="thap", tep=["/tmp/b.json"], kiem="đủ"),
        Buoc("B3", "làm", "ghi", ["B2"], muc_suy_luan="tat", tep=[RA], kiem="đủ"),
    ])


def chay(bao, *, manh=None, truoc=False, xet=None, thieu=(), loi=(), tre=0.0):
    """Chạy điều phối với đơn vị thực thi, suy luận, xét plan giả; trả về nhật ký các lời gọi."""
    nk, bao, thieu = [], list(bao), list(thieu)

    async def lam_buoc(mem, plan, buoc, **kw):
        nk.append(("làm", buoc.id, kw.get("lam_lai", ""), kw.get("chi_dan"), kw["deadline"] - time.monotonic()))
        tt = bao.pop(0) if bao else "xong"
        return tt if isinstance(tt, BaoCao) else BaoCao(buoc.id, tt, "kq")

    async def giai(mem, plan, buoc, **kw):
        nk.append(("giải", buoc.id))
        return f"cd {buoc.id}"

    async def phan_tich(mem, plan, buoc, **kw):
        nk.append(("phân tích", buoc.id, kw["su_viec"]))
        return "cd mới"

    async def xet_plan(client, **kw):
        nk.append(("xét", kw["ly_do"], [b.id for b in kw["cho"]]))
        return xet

    async def missing(*a):
        return thieu.pop(0) if thieu else []

    async def check(*a):
        return list(loi)

    cu = dp.thuc_thi.lam_buoc, dp.suy_luan.giai_buoc, dp.suy_luan.phan_tich, dp.pl.xet_plan, dp.verify.missing_outputs, dp.verify.check
    dp.thuc_thi.lam_buoc, dp.suy_luan.giai_buoc, dp.suy_luan.phan_tich, dp.pl.xet_plan, dp.verify.missing_outputs, dp.verify.check = lam_buoc, giai, phan_tich, xet_plan, missing, check
    try:
        d = dp.DieuPhoi(nho(), ba_buoc(), "đề", None, None, ModelPool(["m"]), None, {}, time.monotonic() - tre, "swift", "flash", manh, truoc)
        asyncio.run(d.chay())
    finally:
        dp.thuc_thi.lam_buoc, dp.suy_luan.giai_buoc, dp.suy_luan.phan_tich, dp.pl.xet_plan, dp.verify.missing_outputs, dp.verify.check = cu
    return d, nk


def test_binh_thuong():
    d, nk = chay([])
    assert [x[:2] for x in nk if x[0] == "làm"] == [("làm", "B1"), ("làm", "B2"), ("làm", "B3")]
    # Chỉ xét plan sau bước đọc nguồn chưa biết; nguồn đó không còn bị coi là chưa đọc.
    assert [x[2] for x in nk if x[0] == "xét"] == [["B2", "B3"]]
    assert d.mem.nguon["N2"].trang_thai == "đã lấy ở bước B1"


def test_suy_luan():
    _, nk = chay([], manh="pro", truoc=True)
    assert [x[1] for x in nk if x[0] == "giải"] == ["B1", "B2", "B3"] and nk[-1][3] == "cd B3"
    assert not [x for x in chay([], manh="pro")[1] if x[0] == "giải"]
    # Hỏng thì phân tích rồi làm lại đúng một lần, kèm chuyện đã xảy ra.
    _, nk = chay(["xong", "bat_thuong"], manh="pro")
    lam = [x for x in nk if x[0] == "làm"]
    assert [x[1] for x in lam] == ["B1", "B2", "B2", "B3"] and "bat_thuong" in lam[2][2] and lam[2][3] == "cd mới"
    assert len([x for x in nk if x[0] == "phân tích"]) == 1


def test_hong_thi_xet_plan():
    moi = [Buoc("B4", "khác", "ghi", ["B1"], tep=[RA], kiem="đủ")]
    d, nk = chay(["xong", "chua_xong", "chua_xong"], xet=moi)
    # Lần xét đầu đã thay các bước còn lại bằng B4, nên B4 hỏng hai lần rồi hết bước.
    assert [x[1] for x in nk if x[0] == "làm"] == ["B1", "B4", "B4"] and [b.id for b in d.plan.buoc] == ["B1", "B4"]
    # Hết lượt mà tệp đã đủ thì dùng luôn, không làm lại.
    _, nk = chay(["xong", BaoCao("B2", "chua_xong", "hết", het_luot=True)])
    assert [x[1] for x in nk if x[0] == "làm"] == ["B1", "B2", "B3"]
    _, nk = chay(["xong", BaoCao("B2", "chua_xong", "hết", het_luot=True, loi_kiem=["chưa có tệp"])])
    assert [x[1] for x in nk if x[0] == "làm"] == ["B1", "B2", "B2", "B3"]


def test_chot():
    d, nk = chay([], thieu=[[RA]])
    assert nk[-1][1] == "CHOT" and d.plan.buoc[-1].tep == [RA]
    assert chay([], loi=["sai enum"])[1][-1][1] == "CHOT"
    # Lỗi đã báo ở bước cuối mà vẫn giữ thì thôi.
    assert chay(["xong", "xong", BaoCao("B3", "xong", "kq", loi_kiem=["sai enum"])], loi=["sai enum"])[1][-1][1] == "B3"
    # Đã quá mốc chốt: bỏ các bước còn lại, chỉ ghi tệp còn thiếu; hết giờ hẳn thì thôi.
    assert [x[1] for x in chay([], thieu=[[RA]], tre=490)[1]] == ["CHOT"]
    assert chay([], thieu=[[RA]], tre=570)[1] == []


def test_chia_gio():
    _, nk = chay([])
    han = [x[4] for x in nk if x[0] == "làm"]
    # Có bước thao tác web ở cuối thì các bước trước chừa cho nó 140 giây.
    assert 340 < han[0] < 346 < 400 < han[1] < 406 < 540 < han[2] < 546
    # Trễ rồi thì bước hiện tại vẫn có một khoảng ngắn, và thôi xét plan.
    _, nk = chay([], tre=450)
    assert [round(x[4] / 10) for x in nk if x[0] == "làm"] in ([6, 6, 9], [6, 6, 10]) and not [x for x in nk if x[0] == "xét"]


def test_xet_plan():
    def hoi(tra):
        async def goi_json(client, **kw):
            hoi.nhac = kw["noi_dung"]
            return tra
        cu, pl.goi_json = pl.goi_json, goi_json
        try:
            mem, p = nho(), ba_buoc()
            mem.nguon["N2"].trang_thai = "đã lấy ở bước B1"
            mem.them_ket_qua("B1", "kq", "KẾT QUẢ B1")
            return asyncio.run(pl.xet_plan(None, pool=None, model="m", de="đề", mem=mem, xong=p.buoc[:1], cho=p.buoc[1:], ly_do=["vì"], deadline=0))
        finally:
            pl.goi_json = cu

    b = lambda i, loai, tep, pt: {"id": i, "muc_tieu": "x", "loai": loai, "muc_suy_luan": "thap", "tep": tep, "phu_thuoc": pt, "kiem": "k"}
    assert hoi({"giu": True}) is None and "KẾT QUẢ B1" in hoi.nhac and "vì" in hoi.nhac
    assert hoi(None) is None and hoi({"giu": False}) is None and hoi({"giu": False, "buoc": "x"}) is None
    # Bản sửa làm mất tệp kết quả thì giữ plan cũ.
    assert hoi({"giu": False, "buoc": [b("B2", "tinh", ["/tmp/b.json"], ["B1"])]}) is None
    ra = hoi({"giu": False, "buoc": [b("B1", "doc", ["/tmp/c.json"], []), b("B2", "tinh", ["/tmp/b.json"], ["B1"]), b("B3", "ghi", [RA], ["B2"])]})
    # Bước mới trùng tên bước đã xong thì đổi tên.
    assert ra and "B1" not in [x.id for x in ra] and all("B1" in x.phu_thuoc for x in ra), ra


def test_la_man_hinh():
    assert la_man_hinh("mở http://gui.local:8080") and la_man_hinh("DISPLAY=:1") and not la_man_hinh("http://shop.local:8080/admin")


for f in [v for k, v in list(globals().items()) if k.startswith("test_")]:
    f()
    print("ok", f.__name__)
