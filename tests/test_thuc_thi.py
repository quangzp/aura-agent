"""Đơn vị thực thi: vòng công cụ, kiểm báo cáo, soi tệp, giới hạn lượt. Không gọi gateway, không cần Docker."""
import asyncio, json, sys, time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kit"))
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding="utf-8")

from harness.bon_don_vi import doi_soat as ds, huong_dan as hd, lap_tinh as lt, memory as mm, thuc_thi as tt
from harness.bon_don_vi.plan import Buoc, Plan
from harness.llm import ModelPool

RA = "/app/output/answer.json"


class Env:
    """Tệp nằm trong dict; lệnh shell `ghi X` ghi X vào tệp kết quả."""

    def __init__(self):
        self.tep, self.lenh, self.ra = {}, [], "chạy xong"

    async def upload_file(self, a, b):
        self.gui = {b: Path(a).read_text(encoding="utf-8")}

    async def exec(self, lenh, **kw):
        self.lenh.append(lenh)
        if "__XEM_TEP__" in lenh:
            kq = {p: None for p in (RA, "/tmp/a.json")} | {p: {"byte": len(c), "so": len(json.loads(c)), "ma": c, "chu": c} for p, c in self.tep.items()}
            return NS(return_code=0, stdout=json.dumps(kq), stderr="")
        if "__DOC_KEM__" in lenh:
            return NS(return_code=0, stdout="--- /app/b.txt\nQUY ĐỊNH B", stderr="")
        if lenh.startswith("cat "):
            return NS(return_code=1, stdout="", stderr="")
        if "__VERIFY_EOF__" in lenh:
            return NS(return_code=1, stdout="", stderr="")
        if "ghi " in lenh:
            self.tep[RA] = lenh.split("ghi ")[1].split("'")[0].strip()
        return NS(return_code=0, stdout=self.ra, stderr="")


class Gia:
    def __init__(self, *tra):
        self.tra, self.kw = list(tra), []
        self.chat = NS(completions=NS(create=self._create))

    async def _create(self, **kw):
        self.kw.append(json.loads(json.dumps(kw["messages"])) and {**kw, "messages": json.loads(json.dumps(kw["messages"]))})
        x = self.tra.pop(0)
        cat = x == "bị cắt"
        goi = [NS(id=f"c{len(self.kw)}_{i}", function=NS(name=t, arguments=a if isinstance(a, str) else json.dumps(a))) for i, (t, a) in enumerate(x)] if isinstance(x, list) else None
        return NS(id="r", usage=NS(prompt_tokens=10, completion_tokens=1), choices=[NS(finish_reason="length" if cat else "stop", message=NS(content=None if goi else x, tool_calls=goi))])


class Log:
    def __init__(self):
        self.goi, self.kq = [], []

    def record_response(self, **kw):
        self.goi.append(kw)

    def record_tool_results(self, r, elapsed_sec):
        self.kq += [x["output"] for x in r]


def sh(x):
    return [("shell", {"command": x})]


def bao(tt_="xong", **kw):
    return [("bao_cao", {"trang_thai": tt_, "ket_qua": "đã ghi", **kw})]


def lam(*tra, so_muc=None, tep=(RA,), lon=False, env=None, them_tep="", quy_dinh="", giay=20, sua=False, **kw):
    mem = mm.Memory()
    n = mem.them_nguon("quy_che.pdf", "pdf")
    if them_tep:
        mem.them_nguon(them_tep, "bảng")
    mem.them_muc("quy_dinh", n.ma, "điều kiện duyệt", "QUY ĐỊNH DUYỆT")
    if quy_dinh:
        mem.them_muc("quy_dinh", n.ma, "tiền hoàn", quy_dinh)
    if lon:
        mem.them_muc("du_lieu", n.ma, "bảng lương", "An " * 25000)
    mem.dau_ra = [RA]
    b = [Buoc("B1", "Đọc danh sách", "tinh", tep=["/tmp/a.json"]), Buoc("B2", "Xét đơn", "tinh", ["B1"], can_du_lieu=["#Q01"], tep=list(tep), so_muc=so_muc)]
    mem.them_ket_qua("B1", "danh sách", "KẾT QUẢ B1")
    gia, log, env = Gia(*tra), Log(), env or Env()
    bc = asyncio.run(tt.lam_buoc(mem, Plan(b, sua_phan_mem=sua), b[1], de=f"Ghi {RA}", environment=env, client=gia, pool=ModelPool(["x/v-swift"]), model="x/v-swift", model_chon="x/v-flash", trajectory=log, deadline=time.monotonic() + giay, **kw))
    return bc, gia, log, mem


def test_xong_phai_soi():
    bc, gia, log, mem = lam(sh("ghi [1,2]"), bao(), bao(phat_hien_moi=["có khách mới"]), so_muc=2)
    assert bc.trang_thai == "xong" and bc.luot == 3 and bc.loi_kiem == [] and "[1,2]" in log.kq[1] and "Chưa kết thúc" in log.kq[1]
    n = gia.kw[0]["messages"][1]["content"]
    assert "Xét đơn" in n and "QUY ĐỊNH DUYỆT" in n and "KẾT QUẢ B1" in n and "Đọc danh sách" in n and "tự áp quy định" in n
    assert "{" not in tt.HE_THONG and "doc_bang_tra()" in tt.HE_THONG and "from co_ban import" in n
    k = [m for m in mem.muc.values() if m.nguon == "B2"]
    assert len(k) == 1 and "có khách mới" in k[0].nguyen_van and RA in k[0].nguyen_van


def test_bang_tra():
    # Lấy đúng hàm nằm trong script gửi vào container.
    ma = tt._LIET_KE[tt._LIET_KE.index("def bang_tra") : tt._LIET_KE.index("bang = {}")]
    ns = {"re": __import__("re")}
    exec(ma, ns)
    f = ns["bang_tra"]
    cot = lambda a, b: "\n".join(f" 0{i} = {a}{i}     4{i} d9 = {b}{i}" for i in range(6))
    kq = f("Bảng A\n" + cot("Á", "À") + "\n\fBảng B\n" + cot("X", "Y").replace("\n", "\n\f", 1))
    assert list(kq) == ["Bảng A", "Bảng B"] and all(len(v) == 12 for v in kq.values()) and kq["Bảng A"]["45 d9"] == "À5"
    # Khóa trùng khác giá trị, hoặc quá ít cặp: không nhận.
    assert f("T\n" + "\n".join(f"A{i % 5} = {i}" for i in range(12))) == {} and f("T\nx = 1\ny = 2") == {}


def test_thu_vien():
    # Mô tả cho model phải khớp hàm thật: mọi hàm công khai đều được nhắc và ngược lại.
    import inspect, re
    sys.path.insert(0, str(tt._CO_BAN.parent))
    import co_ban
    ham = {k: v for k, v in vars(co_ban).items() if inspect.isfunction(v) and not k.startswith("_")}
    assert set(re.findall(r"\b([a-z_]+)\(", tt.THU_VIEN + tt.THU_VIEN_WEB)) == set(ham)
    for ten, ts in re.findall(r"\b([a-z_]+)\(([^)]*=[^)]*)\)", tt.THU_VIEN):
        assert set(re.findall(r"(\w+)=", ts)) <= set(inspect.signature(ham[ten]).parameters), ten


def test_rut_bang_tra():
    bang = "- 'VISCII': 4 cặp, ví dụ 'c1': 'Á'\n- 'B': 12 cặp, ví dụ 'x': 'y'"
    chu = "#Q1 [quy_dinh]\nVISCII\nc1 = Á   c0 = À\nd1 = a   d0 = b\n\nKHÁC\nx = 1   y = 2\nVISCII\nchữ thường"
    assert tt._rut_bang_tra(chu, bang) == "#Q1 [quy_dinh]\nVISCII\n(bảng 4 cặp, lấy bằng doc_bang_tra()['VISCII'])\n\nKHÁC\nx = 1   y = 2\nVISCII\nchữ thường"


def test_soi_mot_lan():
    bc, _, log, _ = lam(sh("ghi [1]"), bao(), sh("ghi [2]"), bao())
    assert bc.trang_thai == "xong" and bc.luot == 4 and "[1]" in log.kq[1]


def test_thieu_tep():
    bc, _, log, mem = lam(bao(), bao())
    assert "chưa có tệp" in log.kq[0] and bc.trang_thai == "chua_xong" and bc.loi_kiem and "chưa có tệp" in list(mem.muc.values())[-1].nguyen_van
    # Lệch số mục: bắt xem lại một lần, model giữ ý thì nhận nhưng ghi lại chỗ lệch.
    bc, _, log, _ = lam(sh("ghi [1]"), bao(), bao(), bao(), so_muc=3)
    assert "có 1 mục, kế hoạch dự kiến 3" in log.kq[1] and bc.trang_thai == "xong" and bc.loi_kiem
    # Bước không tạo tệp thì không có gì để soi.
    assert lam(bao(), tep=())[0].luot == 1


def test_bat_thuong_nhan_ngay():
    bc, *_ = lam(bao("bat_thuong", gia_dinh_sai="kỳ báo cáo sai"))
    assert bc.trang_thai == "bat_thuong" and bc.luot == 1 and bc.gia_dinh_sai == ["kỳ báo cáo sai"]


def test_het_luot():
    bc, gia, _, _ = lam(*[sh(f"lệnh {i}") for i in range(6)], tran_luot=6)
    assert bc.trang_thai == "chua_xong" and bc.luot == 6 and bc.loi_kiem == [f"chưa có tệp {RA}"]
    assert "chỉ đọc" in str(gia.kw[3]["messages"]) and "chỉ đọc" not in str(gia.kw[2]["messages"])
    assert len(gia.kw[1]["tools"]) == 5 and {t["function"]["name"] for t in gia.kw[2]["tools"]} == {"shell", "write_file", "bao_cao"}
    assert [t["function"]["name"] for t in gia.kw[5]["tools"]] == ["bao_cao"]
    # Báo cáo ở đúng lượt cuối thì nhận luôn, không bắt soi nữa.
    assert lam(*[sh(f"ghi [{i}]") for i in range(5)], bao(), tran_luot=6)[0].trang_thai == "xong"
    assert "Còn 4 lượt" not in str(gia.kw[1]["messages"]) and "Còn 4 lượt" in str(gia.kw[2]["messages"])


def test_tra_loi_hong():
    bc, gia, log, _ = lam("nói suông", "bị cắt", [("bao_cao", "{hỏng")], [("bao_cao", {"trang_thai": "ok"})], [("finish", {})], sh("a"), sh("a"), sh("ghi [1]"), bao(), bao())
    assert bc.trang_thai == "xong"
    m = gia.kw
    assert tt.NHAC_CONG_CU in str(m[1]["messages"][-1]) and "bị cắt" in str(m[2]["messages"][-1])
    assert "không hợp lệ" in log.kq[0] and "cần `trang_thai`" in log.kq[1] and "không có công cụ" in log.kq[2]
    assert "lặp lại y hệt" in log.kq[4] and m[7]["temperature"] == 0.7 and m[8]["temperature"] == 0.1
    # Tham số hỏng không được gửi lại nguyên văn.
    assert all(json.loads(c["function"]["arguments"]) is not None for x in m[-1]["messages"] for c in x.get("tool_calls") or [])


def test_cong_cu_nho():
    ten = lambda gia: {t["function"]["name"] for t in gia.kw[0]["tools"]}
    assert "nho_tim" not in ten(lam(bao("chua_xong"))[1])
    bc, gia, log, _ = lam([("nho_tim", {"tu_khoa": "bảng lương"}), ("nho_xem", {"ma": "Q01"})], bao("chua_xong"), lon=True)
    assert "nho_tim" in ten(gia) and "#D01" in log.kq[0] and "QUY ĐỊNH DUYỆT" in log.kq[1]


def test_doc_kem():
    # Mở một tệp thì được kèm các tệp chữ còn lại, đúng một lần; lệnh xử lý thì không kèm.
    _, _, log, _ = lam(sh("python3 /tmp/a.py"), sh("cat /app/a.txt"), sh("cat /app/c.txt"), bao("chua_xong"))
    assert ["QUY ĐỊNH B" in x for x in log.kq] == [False, True, False, False]
    f = lambda x: tt._tep_vua_doc("shell", json.dumps({"command": x}))
    assert f("od -A x -t x1z /app/a.csv | head -20") == "/app/a.csv" and f("cat /app/output/a.csv") is None and f("head -5 /tmp/chu/b.txt") == "/tmp/chu/b.txt"
    assert f("cat > /app/output/a.csv <<E") is None and f("cat /app/a.txt; python3 x.py") is None and tt._tep_vua_doc("shell", "{hỏng") is None


def test_kich_ban_xem_tep():
    # Chạy thật đoạn script gửi vào container.
    import subprocess, tempfile
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.csv").write_text("ma,ten\n1,An\n2,Bình\n", encoding="utf-8")
        (Path(d) / "b.json").write_text('{"dong_loai": []}', encoding="utf-8")
        (Path(d) / "thu").mkdir()
        (Path(d) / "thu/x.txt").write_text("abc")
        p = [str(Path(d) / x) for x in ("a.csv", "b.json", "c.json", "thu")]
        r = subprocess.run([sys.executable, "-X", "utf8", "-", json.dumps(p)], input=tt._XEM_TEP, capture_output=True, encoding="utf-8")
        kq = json.loads(r.stdout)
    assert kq[p[0]]["so"] == 2 and "Bình" in kq[p[0]]["chu"] and kq[p[1]]["so"] == 0 and kq[p[2]] is None and kq[p[3]]["so"] == 1 and "x.txt (3 byte)" in kq[p[3]]["chu"]


def test_huong_dan_theo_tep():
    f = lambda de, *tep: [x.split("\n")[0][3:] for x in hd.chon(de, tep)]
    assert f("Ghi /app/output/a.json", "/app/a.csv") == []
    assert f("", "/app/a.XLSX", "/app/b.pdf", "/app/c.jpg") == ["Bảng tính", "Tài liệu PDF", "Ảnh"]
    # Tệp kết quả và tệp trên web chỉ có trong lời đề.
    assert f("Ghi vào bao_cao.xlsx.") == ["Bảng tính"] and f("", *(f"/app/{i}.txt" for i in range(8))) == ["Nhiều tệp"]
    # Chỉ được nhắc công cụ mà đơn vị này có.
    ca = "\n".join((hd.BANG_TINH, hd.PDF, hd.ANH, hd.NHIEU))
    assert "`note`" not in ca and "finish" not in ca and all(x in tt.THU_VIEN for x in ("sua_xlsx", "doi_tien", "doi_ngay", "doc_xlsx", "vung"))
    # Vào lời hệ thống khi bài có loại tệp đó, không có thì thôi.
    assert "## Bảng tính" not in lam(bao("bat_thuong"))[1].kw[0]["messages"][0]["content"]
    assert "## Bảng tính" in lam(bao("bat_thuong"), them_tep="/app/files/a.xlsx")[1].kw[0]["messages"][0]["content"]


QD = "Điều 3. Tiền hoàn. Trừ vào kỳ của đơn nếu lập trước khóa sổ; lập sau thì trừ vào tháng lập phiếu. Không gồm phí. Khách A không tính. Đơn hủy không tính. Làm tròn xuống."


def test_lap_tinh():
    v = lt.tach_ve(QD)
    assert len(v) == 6 and v[0].startswith("Điều 3. Tiền hoàn. Trừ vào kỳ") and v[1] == "lập sau thì trừ vào tháng lập phiếu."
    import contextlib, io
    for so, co in (([{"loai": "đơn", "tien": 5}, {"loai": "hoàn", "tien": -1}], "{'đơn': 1, 'hoàn': 1}"), ([{"loai": "đơn", "hoan": [{"tien": 1}]}], "chứa danh sách ['hoan']"), ([], "rỗng")):
        with contextlib.redirect_stdout(io.StringIO()) as ra:
            exec(lt.KIEM_SO, {"so": so})
        assert co in ra.getvalue(), ra.getvalue()
    assert lt.tach_ve("a   b   c\nd   e   f") == []
    # Ít quy định thì không bắt lập.
    assert "tinh" not in [t["function"]["name"] for t in lam(bao("bat_thuong"))[1].kw[0]["tools"]]
    tinh = [("tinh", {"script": f"so.append(1); ghi_json('{RA}', 1)  # #Q02.1, #Q02.2"})]
    env = Env()
    env.tep[RA] = "[1,2]"
    ghi = [("shell", {"command": f"python3 -c 'import json; json.dump([1], open(\"{RA}\", \"w\"))'"})]
    xem = [("shell", {"command": f"python3 -c 'import json; print(json.load(open(\"{RA}\")))'"})]
    bc, gia, log, _ = lam(ghi, tinh, bao(), "{}", bao(), quy_dinh=QD, env=env, giay=200, model_so="x/v-pro")
    assert [k["model"] for k in gia.kw] == ["x/v-swift", "x/v-pro", "x/v-swift", "x/v-swift", "x/v-swift"]
    n = gia.kw[0]["messages"]
    assert "Ghi sổ trước" in n[0]["content"]
    # Script ghi kết quả mà không có sổ thì bị trả lại, dù qua công cụ nào; lời trả lại kèm cách làm và các vế.
    assert log.kq[0].startswith(lt.CHUA_LAP) and lt.BA_PHAN in log.kq[0] and "#Q02.6" in log.kq[0] and log.kq[1].endswith(lt.XONG)
    assert "Đối chiếu thêm" in log.kq[2] and bc.trang_thai == "xong"
    log = lam(tinh, ghi, xem, bao("bat_thuong"), quy_dinh=QD, giay=200)[2]
    assert log.kq[1].startswith(lt.CHUA_LAP) and not log.kq[2].startswith(lt.CHUA_LAP)
    # Xem mãi mà chưa lập thì có hai lượt chỉ còn `tinh`, gọi thứ khác không được chạy.
    _, gia, log, _ = lam(sh("a"), sh("b"), sh("c"), sh("d"), sh("e"), sh("f"), bao("bat_thuong"), quy_dinh=QD, giay=200)
    co = [[t["function"]["name"] for t in k["tools"]] for k in gia.kw]
    assert co[3] == ["tinh"] and any(str(m["content"]).startswith(lt.EP_LAP) for m in gia.kw[3]["messages"]) and "shell" in co[2] and co[4] == ["tinh"] and "shell" in co[5]
    assert log.kq[3] == log.kq[4] == lt.EP_LAP != log.kq[5]
    # Sổ nhét danh sách bên trong thì chưa tính là xong.
    env = Env()
    env.ra = f"[Kiểm sổ] {lt.CHUA_DAT}: dòng loại 'đơn' chứa danh sách"
    log = lam(tinh, bao("bat_thuong"), quy_dinh=QD, env=env, giay=200)[2]
    assert lt.GHI_LAI in log.kq[0] and lt.XONG not in log.kq[0]
    assert "tinh" not in [t["function"]["name"] for t in lam(bao("bat_thuong"), quy_dinh=QD, sua=True)[1].kw[0]["tools"]]
    # Dùng `tinh` chỉ để xem dữ liệu thì chưa tính là đã làm.
    log = lam([("tinh", {"script": "print(1)"})], ghi, bao("bat_thuong"), quy_dinh=QD, giay=200)[2]
    assert lt.MOI_XEM in log.kq[0] and log.kq[1].startswith(lt.CHUA_LAP)
    assert lam([("tinh", "{hỏng")], bao("bat_thuong"), quy_dinh=QD)[2].kq[0].startswith("Error (tinh)")


SCRIPT = """NGHI = {"A": [2, 3]}
so = []
for d in doc_csv("/tmp/a.csv"):
    gio = int(d["gio"])
    if gio in NGHI[d["ten"]]:
        continue
    so.append({"gio": gio, "ten": d["ten"]})
tong = len(so)
co = set()
for d in doc_csv("/tmp/a.csv"):
    gio = int(d["gio"])
    co.add(gio)
thieu = [h for h in range(24) if h not in co]
ghi_json("/app/output/answer.json", {"tong": tong, "thieu": thieu})"""


def test_lat_cat():
    """Dòng nào ảnh hưởng tới kết quả nào; tên biến dùng lại ở vòng lặp khác không bị lẫn."""
    l = ds._Lat(SCRIPT)
    assert {1, 5, 6, 8} <= l.dong("tong") and not {10, 12, 13} & l.dong("tong")
    assert {10, 11, 12, 13} <= l.dong("thieu") and not {1, 5, 6, 7} & l.dong("thieu") and l.dong("la") is None
    f = lambda s: ds._Lat(s).dong("k")
    # Giá trị vòng trước mang sang, hàm sửa biến chung, tham số, cột của sổ: đều phải tính là có ảnh hưởng.
    assert 4 in f("t = 0\nfor x in a:\n    b.append(t)\n    t = x\nr = {'k': b}")
    assert {2, 3, 4} <= f("so = []\ndef g(v):\n    so.append(v + 1)\ng(7)\nr = {'k': so}")
    assert 3 in f("def g(v):\n    return v\nn = 5\nr = {'k': g(n)}") and 1 in f("n = 5\nr = {}\nr['k'] = n") and 1 in f("n = 5\nr = dict(k=n)")
    # `continue` của vòng lặp trong không chi phối lệnh ở ngoài.
    assert 3 not in f("n = 1\nfor x in a:\n    if x in M: continue\n    b.append(x)\nr = {'k': n}")


def test_kiem_doi_soat():
    ve = {"#Q02.1": "Giờ nghỉ được miễn."}
    f = lambda ap: [n.chu for n in ds.kiem({"#Q02.1": ap}, ve, ["tong", "thieu"], SCRIPT)]
    assert f({"ap": {"tong": [5], "thieu": [12]}}) == [] and f({"khong_ap": "định dạng"}) == [] and f({}) == [] and f({"ap": {"la": []}}) == []
    assert "không thấy dòng nào" in f({"ap": {"thieu": []}})[0] and "không thấy dòng nào" in f({"ap": {"thieu": [99]}})[0]
    # Để trống ở một kết quả trong khi kết quả khác đã làm: có thể model kê thừa, phải hỏi lại mới báo.
    assert [n.chac for n in ds.kiem({"#Q02.1": {"ap": {"tong": [5], "thieu": []}}}, ve, ["tong", "thieu"], SCRIPT)] == [False]
    assert ds.bien_doi("a = [x for x in b]\nc = 1\nd = len(a)\nr = {'ngay': '2026', 'n': d}", ["ngay", "n"]) == ["n"]
    assert ds.bien_doi("N = '2026'\nr = {'ngay': N, 'n': sum(a), 'm': [f(x)]}", ["ngay", "n", "m"]) == ["n", "m"]  # cùng một dòng
    # Dẫn dòng có thật nhưng chỉ dùng cho kết quả khác.
    x = f({"ap": {"tong": [5], "thieu": [5]}})
    assert len(x) == 1 and "không ảnh hưởng gì tới `thieu`" in x[0] and "`tong`" not in x[0]
    assert ds.cac_ket_qua({"/app/output/a.json": '{"x": 1, "y": []}', "/app/output/b.csv": "m,n", "/app/output/c.json": '[{"z": 1}]'}) == ["x", "y", "b.csv", "z"]


def test_doi_soat_trong_buoc():
    goi = lambda s: [("tinh", {"script": s})]
    CO = '{"1": {"ly_do": "x", "co": true}}'
    lt_ = lambda **ap: json.dumps({f"#Q02.{i}": {"nghia": "x", "ap": ap} if i == 1 else {"nghia": "x", "khong_ap": "định dạng"} for i in range(1, 7)})
    def env():
        e = Env()
        e.tep[RA] = '{"tong": 1, "thieu": []}'
        return e
    # Khớp hết thì nhận luôn, không bắt agent tự soi.
    bc, gia, log, _ = lam(goi(SCRIPT), bao(), lt_(tong=[5]), quy_dinh=QD, env=env(), giay=300)
    assert bc.trang_thai == "xong" and bc.luot == 2 and len(gia.kw) == 3 and log.kq[-1] == "Đã nhận báo cáo."
    n = gia.kw[2]["messages"][0]["content"]
    assert "#Q02.1: Điều 3" in n and "5|     if gio in NGHI" in n and "tong, thieu" in n and "code kiểm sổ" not in n
    # Có chỗ sót: trả lại nguyên văn vế đó; sửa script thì đối chiếu lại một lần nữa.
    sua = SCRIPT.replace("if h not in co]", "if h not in co and h not in NGHI['A']]")
    bc, gia, log, _ = lam(goi(SCRIPT), bao(), lt_(tong=[5], thieu=[]), CO, goi(sua), bao(), lt_(tong=[5], thieu=[13]), quy_dinh=QD, env=env(), giay=300)
    assert "Đối chiếu từng quy định" in log.kq[1] and "Điều 3. Tiền hoàn" in log.kq[1] and bc.trang_thai == "xong" and len(gia.kw) == 7
    assert "1. Vế #Q02.1 có chi phối `thieu` không?" in gia.kw[3]["messages"][0]["content"]
    # Nghi vấn không được xác nhận thì nhận luôn.
    assert lam(goi(SCRIPT), bao(), lt_(tong=[5], thieu=[]), CO.replace("true", "false"), quy_dinh=QD, env=env(), giay=300)[2].kq[-1] == "Đã nhận báo cáo."
    # Agent giữ nguyên script thì không hỏi lại, chỉ ghi vào báo cáo.
    bc, gia, _, _ = lam(goi(SCRIPT), bao(), lt_(thieu=[]), CO, bao(), quy_dinh=QD, env=env(), giay=300)
    assert len(gia.kw) == 5 and any("1 chỗ agent giữ nguyên" in x for x in bc.bang_chung)
    # Không đối chiếu được thì quay về cách soi cũ.
    log = lam(goi(SCRIPT), bao(), "{}", bao(), quy_dinh=QD, env=env(), giay=300)[2]
    assert "Xem như bạn đang kiểm bài của người khác" in log.kq[1]


if __name__ == "__main__":
    for ten, ham in list(globals().items()):
        if ten.startswith("test_"):
            ham()
            print("ok", ten)
