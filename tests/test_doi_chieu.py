"""So việc phải làm với điều đã đổi thật: trên web bằng hai lần tải, trên màn hình bằng sổ thao tác."""
import asyncio
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

G = Path(__file__).resolve().parents[1] / "kit"
sys.path[:0] = [str(G), str(G / "harness" / "cong_cu"), str(G / "harness" / "cong_cu" / "thu_vien.zip")]
import ap_bang_xet as bx  # noqa: E402
import doi_chieu as dc  # noqa: E402
import gui  # noqa: E402

from harness import screen, screen_doc  # noqa: E402

PC = [{"ma": f"PC-210{i}", "phong": "Mua sắm", "trang_thai": "Chờ duyệt"} for i in range(3)]


def test_so_tap():
    moi = [dict(PC[0], trang_thai="Đã duyệt"), PC[1], PC[2]]
    assert dc.so_tap(PC, moi) == [{"muc": {"ma": "PC-2100", "phong": "Mua sắm"}, "doi": {"trang_thai": ["Chờ duyệt", "Đã duyệt"]}}]
    assert dc.so_tap(PC, PC) == [] and dc.so_tap(PC[:2], PC) == [{"moi": PC[2]}] and dc.so_tap(PC, PC[:2]) == [{"mat": PC[2]}]
    # Không có cột nào định danh được thì so theo cả dòng.
    a = [{"x": 1}, {"x": 1}]
    assert dc.so_tap(a, [*a, {"x": 1}]) == [{"moi": {"x": 1}}]


def test_viec_chua_thay():
    viec = [{"thao_tac": "duyet", "phieu": "PC-2100"}, {"thao_tac": "tu_choi", "phieu": "PC-2101"}, {"thao_tac": "gui_thu", "phieu": "PC-2101", "tra_loi": "M-2101"}]
    da = ['{"muc": {"ma": "PC-2100"}}', '{"muc": {"ma": "PC-2101"}}']
    # Phiếu đã từ chối mà thư báo chưa gửi thì vẫn còn một việc.
    assert dc.viec_chua_thay(viec, da) == [viec[2]]
    assert dc.viec_chua_thay(viec, [*da, '{"moi": {"re": "M-2101", "noi_dung": "Số phiếu chi: PC-2101"}}']) == []
    assert dc.viec_chua_thay(viec, []) == viec


def test_viec_sot():
    kl = {"phieu_chi": {"PC-2100": {"status": "Đã duyệt", "but_toan": ["BT-4566"]}, "PC-2101": {"status": "Từ chối"}}, "hoa_don_lech": []}
    assert "PC-2100" in bx.viec_sot({"viec": [{"phieu": "PC-2101"}], "ket_luan": kl})[0] and "BT-4566" not in bx.viec_sot({"viec": [], "ket_luan": kl})[0]
    assert bx.viec_sot({"viec": [{"p": "PC-2100"}, {"p": "PC-2101"}], "ket_luan": kl}) == [] and bx.viec_sot({"khac": 1}) == []


def test_gui_loat(tmp_path, monkeypatch, capsys):
    da = []

    def mot(co, url, cap, cap_goc=None):
        if url == "/hong":
            raise gui.Chan("sai ô")
        da.append((url, cap, co["--tiep"]))
        return 0, url == "/hoi"
    monkeypatch.setattr(gui, "mot", mot)
    tep = tmp_path / "v.json"
    tep.write_text(json.dumps([{"url": "/a", "o": {"x": 1, "ds": ["m", "n"]}}, {"url": "/hoi", "o": {}}, {"url": "/hong"}, {"api": "/api", "o": {"so": 5}}]))
    assert gui.gui_loat(str(tep)) == 1
    # Trang hỏi xác nhận thì bấm tiếp ngay; API giữ nguyên kiểu; mục hỏng không chặn mục sau.
    assert da == [("/a", [("x", "1"), ("ds", "m"), ("ds", "n")], False), ("/hoi", [], False), ("", [], True), ("/api", [("so", 5)], False)]
    assert "CHƯA XONG các mục: 3" in capsys.readouterr().out
    tep.write_text(json.dumps([{"url": "/hong"}] * 5))
    da.clear()
    assert gui.gui_loat(str(tep)) == 1 and "3, 4, 5" in capsys.readouterr().out


def test_so_man_hinh():
    st = screen.ScreenState(http=True)
    screen._ghi_so({"item": "DH-1", "button": "Từ chối", "fields": [{"name": "Lý do", "shown": "", "needed": "NO_QUA_HAN"}]}, st, ["1. click: màn hình đổi ở vùng"])
    screen._ghi_so({"item": "DH-2", "button": "Duyệt", "fields": []}, st, ["1. click: màn hình KHÔNG đổi"])
    screen._ghi_so({"button": None, "fields": []}, st, [])
    assert [x["muc"] for x in st.so] == ["DH-1", "DH-2"]

    async def chay(tep):
        async def exec(c, **k):
            return SimpleNamespace(stdout=tep, stderr="", return_code=0)
        return await screen_doc.so_voi_ket_qua(st, SimpleNamespace(exec=exec), "ghi /app/output/answer.json", time.monotonic() + 9)
    ra, thieu = asyncio.run(chay('{"da_duyet": ["DH-2"], "tu_choi": {"DH-1": "NO_QUA_HAN"}}'))
    assert thieu and "chưa thấy bấm nút ghi nhận: DH-2." in ra and "Lý do: NO_QUA_HAN" in ra
    ra, thieu = asyncio.run(chay('{"tu_choi": {"DH-9": "X"}}'))
    assert "không có trong tệp kết quả: DH-1" in ra


def test_gop_chu():
    a = "Menu chung của trang\nDH-1 | khách một\nDH-2 | khách hai"
    b = "Menu chung của trang\nDH-2 |  khách hai\nDH-3 | khách ba\nxong"
    assert screen_doc.gop_chu([a, b]) == "Menu chung của trang\nDH-1 | khách một\nDH-2 | khách hai\nDH-3 | khách ba\nxong"


def test_phan_memory():
    st = screen.ScreenState(http=True)
    assert screen_doc.phan_memory(st) == ""
    st.da_doc = {"[Đ1] cũ": "x" * 20_000, "[Đ2] mới": "y" * 10_000}
    ra = screen_doc.phan_memory(st)
    assert "yyy" in ra and "xxx" not in ra and "Đã bỏ vì quá dài: [Đ1] cũ" in ra
