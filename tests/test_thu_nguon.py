"""Thu đủ nguồn: chữ tự do, tệp kèm, trang JavaScript, lần theo mã, đổi bảng thành tập. Không gọi gateway, không cần Docker."""
import http.server, json, sys, tempfile, threading, time
from pathlib import Path

GOC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(GOC / "kit"), str(GOC / "kit" / "harness" / "cong_cu"), str(GOC / "kit/harness/bon_don_vi")]
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

import tach_bang, thu_web as tw

THU = [("M-1", "Lịch họp"), ("M-2", "Đổi giờ")]


def trang(duong):
    if duong == "/m":
        return "text/html", '<p><a href="/m/thu">Hộp thư</a></p>'
    if duong == "/m/thu":
        return "text/html", "<table><tr><th>Mã</th><th>Tiêu đề</th></tr>" + "".join(f'<tr><td><a href="/m/thu/{m}">{m}</a></td><td>{t}</td></tr>' for m, t in THU) + "</table>"
    if duong == "/m/thu/M-1":
        return "text/html", "<p>Mã: M-1</p><div>Phòng B bận từ 16:30 ngày 06/06, xem tệp kèm giúp tôi.</div>"
    if duong == "/m/thu/M-2":
        return "text/html", '<p>Mã: M-2</p><div>Chuyển sang buổi sáng nhé.</div><a href="/m/tep?f=lich_ban.txt">lich_ban.txt</a>'
    if duong == "/m/tep?f=lich_ban.txt":
        return "text/plain", "PV-01 bận 16:30-17:30 ngày 06/06"
    return None


class May(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        t = trang(self.path)
        self.send_response(200 if t else 404)
        self.send_header("Content-Type", (t or ("text/plain",))[0] + "; charset=utf-8")
        self.end_headers()
        self.wfile.write((t or ("", "không có"))[1].encode())

    def log_message(self, *a):
        pass


may = http.server.ThreadingHTTPServer(("127.0.0.1", 0), May)
threading.Thread(target=may.serve_forever, daemon=True).start()
with tempfile.TemporaryDirectory() as noi:
    tap, thieu, them = tw.thu([f"http://127.0.0.1:{may.server_port}/m"], time.monotonic() + 20)
    tep = tw.tai_tep(tap, them, noi, thieu, time.monotonic() + 20)
may.shutdown()
assert not thieu, thieu
thu = {d["Mã"]: d for d in tap["m_thu"]["dong"]}
# Nội dung thư không nằm trong bảng hay cặp nhãn nào vẫn phải còn; tệp kèm phải có chữ và biết của thư nào.
assert "bận từ 16:30" in thu["M-1"][tw.NOI_DUNG] and "buổi sáng" in thu["M-2"][tw.NOI_DUNG], thu
assert len(tep) == 1 and "PV-01 bận" in tep[0]["chu"] and "M-2" in tep[0]["cua"], tep
assert tw.la_tep("http://h/tep?f=a.pdf") and tw.la_tep("http://h/x/HD.XML") and not tw.la_tep("http://h/don?ma=1")

# Lần theo mã: đơn được nhắc kéo theo dòng con của nó, không kéo đơn khác.
kho = {
    "don": {"dong": [{"Mã đơn": f"DH-{i}", "Khách": "x" * 900} for i in range(1, 20)]},
    "don_chi_tiet_1": {"dong": [{"Mã đơn": f"DH-{i}", "SKU": f"SP-{i}", "Ghi": "y" * 900} for i in range(1, 20)]},
}
chu = tw.in_dinh(kho, ["DH-3"])
assert "DH-3" in chu and "SP-3" in chu and "DH-4" not in chu, chu[:300]

# Đối tượng lồng nhau của API thành cột phẳng.
assert tw.phang({"id": 1, "khach": {"ten": "A"}, "mon": [{"sku": "B"}]}) == ({"id": 1, "khach.ten": "A"}, {"mon": [{"sku": "B"}]})
assert tw.deu_cot([{"a": 1}, {"b": 2}])[0].keys() == {"a", "b"}

# Danh sách cắt cụt cột chữ: nối lại từ trang chi tiết, và chỉ khi thật sự bị cắt.
CAU = "Shop ơi, mình là Ngọc. Đơn DH-5 đã có mã giảm rồi, nhờ shop áp thêm giúp mình mã QUATANG80K nhé."
r = {"a": CAU[:70], "b": "Công ty Minh Long", "c": CAU[:20] + "…", "d": CAU, "e": None}
tw.noi_cho_cut(r, ["[MO]", CAU, "Cảm ơn shop.", "Công ty Minh Long (KH-1)"], {"a": 70, "b": 30, "c": 21, "d": len(CAU), "e": 0})
het = "\n".join([CAU, "Cảm ơn shop.", "Công ty Minh Long (KH-1)"])
assert r == {"a": het, "b": "Công ty Minh Long", "c": het, "d": CAU, "e": None}, r
r = {"a": CAU[:70]}
tw.noi_cho_cut(r, [CAU], {"a": 90})  # cột còn giá trị dài hơn: không phải bị cắt
assert r["a"] == CAU[:70]

# Bảng CSV thành tập.
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / "so_no.csv"
    p.write_text("ma,so_hd,tien\nBT-1,0000801,180000\nBT-2,0000802,310000\n", encoding="utf-8")
    ra = tach_bang.cac_tap(str(p))
assert list(ra) == ["so_no"] and len(ra["so_no"][0]) == 2 and str(ra["so_no"][0][0]["so_hd"]) == "0000801", ra  # giữ số 0 ở đầu
print("ok")
