"""Agent chính tự chia việc (giao_viec): mục lục và quy định mở đầu, sub-agent làm nhiều bước, đếm đủ tệp, rào quyền."""
import time
import asyncio, json, os, re, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.pop("HARNESS_GIAO_VIEC", None)
import test_subagent as ts
from test_subagent import reply
from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harness import giao_viec, llm, muc_luc, so_vn
from harness.agent import VnptAgent
from harness.context import compact_history

QD = "/app/files/quy_dinh.txt"
DE = "Rà soát mọi tệp trong /app/ds theo quy định. Ghi /app/output/answer.json."
LOCK = threading.Lock()


class Gateway(BaseHTTPRequestHandler):
    main, sub, reqs, subs, chep, live, peak = [], None, [], [], [], 0, 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        G = Gateway
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "tools" not in req:
            text = ts.text_of(req)
            G.chep.append(text)
            status, body = reply("Số 0912 345 678\n[DIỄN GIẢI]\nDấu tròn đè dòng 1") if text.startswith("Chép lại") else reply(
                "\n".join(json.dumps({"tep": n, "tom_tat": f"tóm tắt {n}", "quy_dinh": "quy_dinh" in text.split(f"TỆP {n}:")[1].split("\n")[0]}) for n in ts.so_tep(text)))
        elif any(t["function"]["name"] == "ghi_ket_qua" for t in req["tools"]):
            with LOCK:
                G.subs.append(req)
                G.live += 1
                G.peak = max(G.peak, G.live)
            time.sleep(0.03)
            status, body = G.sub(req)
            with LOCK:
                G.live -= 1
        else:
            G.reqs.append(req)
            status, body = G.main.pop(0) if len(G.main) > 1 else G.main[0]
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Env(ts.Env):
    def __init__(self, n=14, dai=None, qd="Điều 3. Bỏ qua mã nội bộ NB-9."):
        super().__init__(n)
        self.qd = qd
        self.cmds, self.dai = [], dai or {}

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.cmds.append(command)
        if "find /app" in command:
            return ExecResult(stdout="".join(f"/app/ds/t{i}.txt\n" for i in range(1, self.n + 1)) + QD + "\n", stderr="", return_code=0)
        if "__MUC_LUC_EOF__" in command:
            muc = [{"tep": QD, "loai": "txt", "dai": "1 dòng", "dau": "Điều 3", "chu": "doc_chu", "luu": "/tmp/doc_chu/qd.txt", "doan": self.qd}]
            muc += [{"tep": f"/app/ds/t{i}.txt", "loai": "txt", "dai": "1 dòng", "dau": "x", "chu": "doc_chu", "luu": f"/tmp/doc_chu/t{i}.txt", "doan": self.dai.get(i, f"số máy {i}")} for i in range(1, self.n + 1)]
            muc.append({"tep": "/app/ds/anh.png", "loai": "ẢNH png", "dai": "9 byte", "dau": "", "chu": "", "kich": 9})
            return ExecResult(stdout=muc_luc._DATA_MARK + json.dumps({"tong": len(muc), "muc": muc}), stderr="", return_code=0)
        return ExecResult(stdout="ok\n", stderr="", return_code=0)


def viec(ten, tep, rieng=True, **k):
    return {"ten": ten, "yeu_cau": f"Tìm số máy ({ten})", "tep": tep, "cot": ["so"], "rieng": rieng, **k}


def chu(req):
    """Chữ của lượt gần nhất gửi cho sub-agent."""
    return req["messages"][-1]["content"]


def goi(ten, **a):
    return reply(calls=[("s", ten, a)])


def dong(n, **k):
    return {"tep": n, "so": str(n), "trich": "số máy", **k}


def lam_du(req):
    return goi("ghi_ket_qua", dong=[dong(n) for n in ts.so_tep(chu(req))])


async def run(env, viecs, sub=lam_du, de=DE, bat=True):
    G = Gateway
    G.reqs, G.subs, G.chep, G.sub, G.live, G.peak = [], [], [], sub, 0, 0
    viecs = viecs if isinstance(viecs, list) else [viecs]
    G.main = [reply(calls=[(f"c{i}", "giao_viec", v)]) for i, v in enumerate(viecs)] + [reply(calls=[("f", "finish", {"summary": "xong"})])]
    logs = Path(tempfile.mkdtemp())
    giao_viec.ENABLED = bat
    try:
        agent = VnptAgent(logs_dir=logs, model_name="openai/t/v-swift", base_url=URL, model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions")
        await agent.run(de, env, AgentContext())
    finally:
        giao_viec.ENABLED = False
    traj = json.loads((logs / "trajectory.json").read_text(encoding="utf-8"))
    return traj, [m["content"] for m in G.reqs[-1]["messages"] if m["role"] == "tool"][2:]


def bang(env, n=1):
    return json.loads(env.uploads[f"/tmp/viec/viec_{n}.json"])


async def test_mo_dau():
    env = Env(3)
    await run(env, {"viec": [viec("a", ["/app/ds"])]})
    dau = Gateway.reqs[0]
    ten = [t["function"]["name"] for t in dau["tools"]]
    assert "giao_viec" in ten and "chia_doc" not in ten and "## Chia việc cho người phụ" in dau["messages"][0]["content"]
    muc, quy = [m["content"] for m in dau["messages"] if m["role"] == "tool"]
    assert "/app/ds/t2.txt | txt | 1 dòng | tóm tắt" in muc and "/tmp/doc_chu/t2.txt" in muc and "/tmp/doc_text/_app_ds_anh.png.txt" in muc
    assert muc.index(QD) < muc.index("/app/ds/anh.png") and "QUY ĐỊNH, txt" in muc and "Điều 3. Bỏ qua" in quy
    # Bước chia việc suy luận bằng v-flash, bước sau thì không.
    assert dau["chat_template_kwargs"] == {"enable_thinking": True} and dau["model"] == "t/v-flash" and dau["max_tokens"] == giao_viec.PLAN_TOKENS
    assert "chat_template_kwargs" not in Gateway.reqs[1] and Gateway.reqs[1]["model"] == "t/v-swift"
    assert "[DIỄN GIẢI]" in next(t for t in Gateway.chep if t.startswith("Chép lại")) and "Dấu tròn đè" in env.uploads["/tmp/doc_text/_app_ds_anh.png.txt"].decode()
    print("PASS: mo_dau")


async def test_quyet_dinh():
    """Mấy bước đầu chỉ có công cụ chia việc; quyết định xong, hoặc hết lượt, mới có đủ công cụ."""
    ten = lambda r: {t["function"]["name"] for t in r["tools"]}
    await run(Env(3), {"viec": [viec("a", ["/app/ds"])]})
    assert ten(Gateway.reqs[0]) == {"giao_viec"} and {"shell", "finish", "giao_viec"} <= ten(Gateway.reqs[1])
    assert "quyết định chia việc" in Gateway.reqs[0]["messages"][-1]["content"]
    _, outs = await run(Env(3), {"viec": [], "ly_do_tu_lam": "mọi phần phụ thuộc nhau"})
    assert outs[0].startswith("OK: bạn tự làm hết") and "shell" in ten(Gateway.reqs[1]) and not Gateway.subs
    await run(Env(3), [{"viec": []}] * 4)
    assert [("shell" in ten(r)) for r in Gateway.reqs] == [False] * 3 + [True] * 2
    print("PASS: quyet_dinh")


async def test_loi_giao_rieng():
    """Mỗi người phụ chỉ thấy lời giao của mình: không thấy đề bài, không thấy việc khác."""
    ba = [viec(f"nhiệm vụ {c}", [f"/app/ds/t{i}.txt"], yeu_cau=f"Tìm mã {c * 3} trong tệp.") for i, c in enumerate("ABC", 1)]
    await run(Env(4), {"viec": ba})
    assert len(Gateway.subs) == 3
    for r in Gateway.subs:
        het = json.dumps(r, ensure_ascii=False)
        assert DE not in het and "answer.json" not in het and "/app/output" not in het and sum(f"mã {c * 3} " in het for c in "ABC") == 1 and sum(f"nhiệm vụ {c}" in het for c in "ABC") == 1, het[:3000]
    # Lời giao lẫn việc khác hoặc phần nộp bài: bắt viết lại một lần.
    for lan in ("Làm sau nhiệm vụ B.", "Rồi ghi /app/output/answer.json.", "Dùng kết quả của việc 2."):
        _, outs = await run(Env(4), [{"viec": [{**ba[0], "yeu_cau": lan}, ba[1]]}, {"viec": ba}])
        assert "Viết lại `yeu_cau`" in outs[0] and outs[1].startswith("[giao_viec]") and len(Gateway.subs) == 3, outs
    print("PASS: loi_giao_rieng")


async def test_xet_du():
    """Kết luận "không có" phải nhắc tới mọi giá trị trong tệp; hỏi lại một lần, không trả lời thì đánh dấu."""
    chu1 = "Ngày 2026-04-12\nSố cũ | 092 152 716 754 | ✗\nMã hiệu lực | 001 760 245 089 | ✓"
    khong = lambda **k: {"tep": 1, "khong_co": True, "trich": "đều bị gạch", **k}
    def sub(req):
        if len(Gateway.subs) == 1:
            return goi("ghi_ket_qua", dong=[khong(da_xet={"092152716754": "có dấu ✗"})])
        return goi("ghi_ket_qua", dong=[{"tep": 1, "so": "001760245089", "trich": "001 760 245 089 | ✓"}])
    env = Env(3, dai={1: chu1})
    await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, sub)
    hoi = chu(Gateway.subs[1])
    assert "tệp 1: 001 760 245 089." in hoi and "092" not in hoi and "2026" not in hoi and len(Gateway.subs) == 2, hoi
    assert "001 760" in str(Gateway.subs[1]["messages"][1]["content"]), "chữ của tệp đang hỏi lại không được gỡ"
    assert [r.get("so") for r in bang(env)["dong"]] == ["001760245089"] and "chua_ro" not in bang(env)["dong"][0]
    # Vẫn không xét: không hỏi mãi, agent chính thấy dòng còn nghi ngờ.
    env = Env(3, dai={1: chu1})
    _, outs = await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, lambda r: goi("ghi_ket_qua", dong=[khong()]))
    assert len(Gateway.subs) == 2 and "CHƯA RÕ: kết luận không có nhưng chưa xét: 092 152 716 754, 001 760 245 089" in outs[0]
    # Đã xét đủ thì không hỏi.
    env = Env(3, dai={1: chu1})
    await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, lambda r: goi("ghi_ket_qua", dong=[khong(da_xet=[{"gia_tri": "092-152-716-754"}, {"gia_tri": "001.760.245.089"}])]))
    assert len(Gateway.subs) == 1 and "chua_ro" not in bang(env)["dong"][0]
    assert giao_viec.unmentioned("\n".join(f"{i:07d}" for i in range(41)), "") == []
    print("PASS: xet_du")


async def test_gop_theo_tep():
    """Tệp có nhiều dòng thì harness gộp sẵn; dòng không có của tệp đã đạt không lẫn vào; cột trống cũng phải xét đủ."""
    def sub(req):
        if len(Gateway.subs) == 1:
            return goi("ghi_ket_qua", dong=[{"tep": 1, "loai": "A", "trich": "số máy"}, {"tep": 1, "loai": ["B", "A"], "trich": "số máy"}, {"tep": 1, "khong_co": True, "trich": "phần còn lại"},
                                            {"tep": 2, "khong_co": True, "trich": "hết"}, {"tep": 3, "loai": [], "trich": "hết"}])
        return goi("ghi_ket_qua", dong=[{"tep": 3, "loai": [], "trich": "hết", "da_xet": {"0912345678": "bị gạch"}}])
    env = Env(3, dai={3: "Di động 0912 345 678 ✗", 1: "số máy 0933 444 555"})
    _, outs = await run(env, {"viec": [viec("a", [f"/app/ds/t{i}.txt" for i in (1, 2, 3)], cot=["loai"])]}, sub)
    b = bang(env)
    assert b["theo_tep"] == {"/app/ds/t1.txt": {"loai": ["A", "B"]}, "/app/ds/t2.txt": {"loai": []}, "/app/ds/t3.txt": {"loai": []}}, b
    assert len(b["dong"]) == 4 and "tệp 3: 0912 345 678" in chu(Gateway.subs[1]) and "tệp 1:" not in chu(Gateway.subs[1]) and "theo_tep" in outs[0]
    # Câu trích lẫn lời giải thích: đúng số hiệu thì không báo nhầm, sai số thì vẫn báo.
    t = "Di động | +84 904 535 554 | ✓\nKD,2026-04-12,R-32193175"
    assert giao_viec.quoted("Dòng 'Di động | +84 904 535 554 | ✓' còn hiệu lực", t) and giao_viec.quoted("KD,2026-04-12,R-32193175 tra từ điển từ 2026-01-01", t)
    assert not giao_viec.quoted("Di động 0904535559 còn hiệu lực", t) and not giao_viec.quoted("còn hiệu lực", t)
    # Trống một cột mà cột khác có giá trị thì không phải nghi ngờ.
    env = Env(3)
    _, outs = await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"], cot=["loai", "phu"])]}, lambda r: goi("ghi_ket_qua", dong=[{"tep": 1, "loai": "A", "trich": "số máy"}]))
    assert "0 dòng cần xem lại" in outs[0] and bang(env)["theo_tep"] == {"/app/ds/t1.txt": {"loai": ["A"], "phu": []}}
    print("PASS: gop_theo_tep")


async def test_soi_dang():
    """Regex nói số nào đúng dạng; sub-agent không được loại vì "sai đầu số", phải nêu lý do khác, kể cả khi tệp đã có kết quả."""
    qd = "Tìm CCCD: 12 chữ số đầu 001 đến 096.\nSDT: 10 chữ số đầu 03.\nMã 0987 250 935 là đầu số công khai."
    giao = {"viec": [viec("a", ["/app/ds/t1.txt"], cot=["loai"], yeu_cau="Tìm CCCD và SDT còn hiệu lực.")]}
    tep = {1: "mst,cccd,di_dong,hotline\n0705763744,079367795313,+84 351 222 064,0987250935"}
    def sub(req):
        if len(Gateway.subs) == 1:
            return goi("ghi_ket_qua", dong=[{"tep": 1, "loai": ["SDT"], "trich": "+84 351 222 064", "giai_thich": "0705763744 là MST. 079367795313 có 12 số, đầu 079 (không phải 001-096) nên không phải CCCD."}])
        return goi("ghi_ket_qua", dong=[{"tep": 1, "loai": ["CCCD", "SDT"], "trich": "079367795313"}])
    env = Env(3, dai=tep, qd=qd)
    await run(env, giao, sub)
    dua = Gateway.subs[0]["messages"][1]["content"]
    assert "- 079367795313: 12 số, đầu 079 nằm trong 001-096, ĐÚNG dạng CCCD\n" in dua and "0987250935: 10 số" in dua and "có mặt trong tệp quy định" in dua
    hoi = chu(Gateway.subs[1])
    assert "tệp 1: 079367795313 (CCCD)." in hoi and "0705763744" not in hoi and "0987250935" not in hoi and len(Gateway.subs) == 2, hoi
    assert bang(env)["theo_tep"]["/app/ds/t1.txt"] == {"loai": ["CCCD", "SDT"]} and "chua_ro" not in bang(env)["dong"][0]
    # Lý do hợp lệ thì không hỏi; cứ khăng khăng sai dạng thì hỏi một lần rồi đánh dấu cho agent chính.
    ly_do = lambda s: lambda r: goi("ghi_ket_qua", dong=[{"tep": 1, "loai": ["SDT"], "trich": "+84 351 222 064", "da_xet": {"079 367 795 313": s}}])
    env = Env(3, dai=tep, qd=qd)
    await run(env, giao, ly_do("có dấu ✗, đã hủy bỏ"))
    assert len(Gateway.subs) == 1 and "chua_ro" not in bang(env)["dong"][0]
    env = Env(3, dai=tep, qd=qd)
    _, outs = await run(env, giao, ly_do("không bắt đầu bằng 001-096"))
    assert len(Gateway.subs) == 2 and "CHƯA RÕ: số đúng dạng nhưng chưa có lý do loại hợp lệ: 079367795313 (CCCD)" in outs[0]
    # Việc không tìm loại số này, hoặc đề không phân loại theo dạng: không soi.
    env = Env(3, dai=tep, qd=qd)
    await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"], cot=["loai"], yeu_cau="Tìm tên kho.")]}, lambda r: goi("ghi_ket_qua", dong=[{"tep": 1, "loai": ["X"], "trich": "mst"}]))
    assert "SOI DẠNG" not in str(Gateway.subs[0]["messages"]) and len(Gateway.subs) == 1
    assert so_vn.kinds("Tìm dữ liệu cá nhân", qd) == {"CCCD", "SDT"} and so_vn.kinds("Gọi số điện thoại khách", "") == set()
    dang = lambda t: [(f.key, f.kind) for f in so_vn.scan(t, {"CCCD", "SDT", "HO_CHIEU"})]
    assert dang("092 010 - 988 040 | 0912.930.245 | C4334392 | R-44966330 | M022255A | 000 157 961 793") == [("092010988040", "CCCD"), ("0912930245", "SDT"), ("C4334392", "HO_CHIEU"), ("000157961793", None)]
    # Cột có/không ghi false cạnh cột trống cũng là kết luận không có.
    w = giao_viec.Worker({"cot": ["co", "loai"], "rieng": True}, [{"tep": "/a", "chu": "", "loai": "txt"}], "/tmp/viec/1_1")
    assert w.save([{"tep": 1, "co": False, "loai": [], "trich": "x"}]) is None and w.rows[0].get("khong_co") is True
    print("PASS: soi_dang")


async def test_quy_dinh_truoc():
    """Tệp đề nhắc tên luôn vào trọn; bộ phiếu cùng mẫu bị gắn nhầm là quy định thì trả về làm dữ liệu."""
    def muc(tep, chu, qd=True):
        return tep, {"tep": tep, "loai": "txt", "dai": "", "dau": "", "chu": "", "text": chu, "quy_dinh": qd}
    class Index:
        entries = dict([*(muc(f"/app/f/nhat_ky_{i:02}.pdf", "N" * 3000) for i in range(15)), muc("/app/f/phu_luc_1.pdf", "PHU LUC"), muc("/app/f/quy_che.pdf", "Q" * 18000), muc("/app/f/ds.csv", "x", False)])
    d = giao_viec.Dispatcher("m", Index(), "Đọc `/app/f/quy_che.pdf` rồi làm.")
    text, paths = d.rules()
    assert text.startswith("[/app/f/quy_che.pdf]\nQQQ") and "Q" * 18000 in text and "nhat_ky" not in text
    assert "/app/f/phu_luc_1.pdf" in paths and not Index.entries["/app/f/nhat_ky_03.pdf"]["quy_dinh"]
    assert "NNN" in d.rules(["/app/f/nhat_ky_03.pdf"])[0]
    print("PASS: quy_dinh_truoc")


async def test_tinh_san():
    """Kết quả harness tính sẵn: chỉ sub-agent được giao đúng bảng đó mới thấy; lỗi thì bỏ qua."""
    class E:
        def __init__(self, out, rc=0): self.out, self.rc = out, rc
        async def exec(self, command, timeout_sec=None): return type("R", (), {"stdout": self.out, "stderr": "", "return_code": self.rc})()
    d = giao_viec.Dispatcher.__new__(giao_viec.Dispatcher)
    d.ready = {}
    await d.prepare(E(json.dumps({"/app/a.csv": "- SAI: x", "/app/b.csv": "ZZ"})), time.monotonic() + 30)
    assert "- SAI: x" in d.ready_text() and "ZZ" in d.ready_text() and "ZZ" not in d.ready_text({"/app/a.csv"}) and d.ready_text({"/app/c.csv"}) == ""
    for hong in (E("không phải json"), E("", 1), E("[1]")):
        d.ready = {}
        await d.prepare(hong, time.monotonic() + 30)
        assert d.ready == {} and d.ready_text() == ""
    assert giao_viec.PLAN_TOOLS == ("giao_viec",)
    print("PASS: tinh_san")


async def test_tep_chua_mo():
    """Tệp không có bản chữ: chưa chạy lệnh nào thì không được kết luận, kể cả khi bảng viết ra bằng chữ."""
    job = {"ten": "a", "cot": ["dung"], "rieng": True, "yeu_cau": ""}
    w = giao_viec.Worker(job, [{"tep": "/app/goi/g1.bin", "chu": "", "loai": "bin"}], "/tmp/viec/1_1")
    d = giao_viec.Dispatcher.__new__(giao_viec.Dispatcher)
    row = json.dumps({"dong": [{"tep": 1, "dung": "co", "trich": "khớp"}]}, ensure_ascii=False)
    out, _ = await d._tool(w, "ghi_ket_qua", row, None, 0)
    assert "chưa chạy lệnh nào" in out and not w.rows
    w.ran = True
    assert (await d._tool(w, "ghi_ket_qua", row, None, 0))[0].startswith("Đã ghi") and len(w.rows) == 1
    assert json.loads(giao_viec.typed_table("```json\n" + row + "\n```"))["dong"] and giao_viec.typed_table("xong") is None and giao_viec.typed_table('{"dong": []}') is None
    # Thư mục giao trọn thì vào được, thư mục khác thì không.
    o = lambda s: giao_viec.outside(s, {"/app/goi/g1.bin"}, {"/app/goi"})
    assert o("cd /app/goi && sha256sum *.bin") is None and o("ls /app/goi/") is None
    assert o("ls /app/goi2") == "/app/goi2" and o("cat /app/goi/../files/x") and o("ls /app") == "/app"
    print("PASS: tep_chua_mo")


async def test_dieu_khoan():
    """Quy định được đánh mã từng điều; lần ghi đầu phải kê đủ, thiếu thì hỏi đúng các điều đó một lần."""
    qd = "QUY CHẾ\n1. Chỉ lấy dòng áp dụng.\n2. Trùng ngày thì lấy dòng\nmới nhất.\n   - Bỏ dòng rỗng."
    def sub(req):
        return goi("ghi_ket_qua", dong=[dong(1)], dieu_khoan={"Đ1": "tệp 1", "[Đ3]": "không gặp"})
    env = Env(3, qd=qd)
    traj, _ = await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, sub)
    he = Gateway.subs[0]["messages"][0]["content"]
    assert "[Đ2] 2. Trùng ngày thì lấy dòng\nmới nhất.\n   [Đ3] - Bỏ" in he and "từ Đ1 tới Đ3" in he
    assert "chưa nói tới: Đ2." in chu(Gateway.subs[1]) and len(Gateway.subs) == 2 and not bang(env)["chua_co"]
    phu = [c for c in traj["steps"][0]["sub_calls"] if c.get("viec")]
    assert "Trùng ngày" in phu[0]["loi_nhac"] and "loi_nhac" not in phu[1]
    # Agent chính đọc quy định nguyên bản, và được dặn không tóm tắt.
    assert "[Đ1]" not in str(Gateway.reqs[0]["messages"]) and "KHÔNG tóm tắt" in json.dumps(Gateway.reqs[0]["tools"], ensure_ascii=False)
    # Quy định không chia điều, hoặc quá dài: không bắt kê.
    for q in ("Bỏ mã nội bộ.", "\n".join(f"{i}. x" for i in range(1, 42))):
        assert giao_viec.number_clauses(q) == (q, 0)
    print("PASS: dieu_khoan")


async def test_cong_tac():
    env = Env(9)
    await run(env, {"viec": []}, bat=False)
    assert "giao_viec" not in json.dumps(Gateway.reqs[0], ensure_ascii=False) and not Gateway.chep and muc_luc.PATH not in env.uploads
    # Bài màn hình giữ như cũ.
    env = Env(9)
    await run(env, {"viec": []}, de=DE + " Mở http://gui.local/ để xem.")
    assert "giao_viec" not in [t["function"]["name"] for t in Gateway.reqs[0]["tools"]] and not Gateway.chep
    print("PASS: cong_tac")


async def test_nhieu_tep():
    # 40 tệp một việc: không bị từ chối, nhiều người phụ cùng làm, đủ tệp, mỗi lượt chỉ vài tệp.
    env = Env(40)
    traj, outs = await run(env, {"viec": [viec("số máy", ["/app/ds"])]})
    b = bang(env)
    assert len(b["dong"]) == 41 and not b["chua_co"] and {r["tep"] for r in b["dong"]} == {f"/app/ds/t{i}.txt" for i in range(1, 41)} | {"/app/ds/anh.png"}
    assert outs[0].startswith("[giao_viec] việc 1 (số máy): 41/41 tệp có kết quả") and "CÒN" not in outs[0].split("\n\n")[0]
    assert 2 <= Gateway.peak <= giao_viec.MAX_PARALLEL and max(len(ts.so_tep(chu(r))) for r in Gateway.subs) == giao_viec.BATCH_FILES
    # Phần đã có kết quả được gỡ, nên hội thoại của người phụ không dài theo số tệp.
    cuoi = max(Gateway.subs, key=lambda r: len(r["messages"]))
    assert sum("đã gỡ vì đã có kết quả" in str(m["content"]) for m in cuoi["messages"]) >= 2
    he = cuoi["messages"][0]["content"]
    assert "Bỏ qua mã nội bộ NB-9" in he and "Tìm số máy" in he and cuoi["model"] == "t/v-flash" and cuoi["chat_template_kwargs"] == {"enable_thinking": True}
    assert traj["total_input_tokens"] == 100 * (len(Gateway.reqs) + len(Gateway.subs) + len(Gateway.chep))
    goi_phu = [c for c in traj["steps"][0]["sub_calls"] if c.get("viec")]
    assert goi_phu[0]["tool_calls"][0]["name"] == "ghi_ket_qua" and goi_phu[0]["tool_results"] and traj["khao_sat"]["giao_viec"][0]["viec"][0]["tep"] == 41
    ml = env.uploads[muc_luc.PATH].decode()
    assert "[lần 1] so=" in ml
    # Rút gọn hội thoại vẫn giữ chỗ lưu bảng và số tệp.
    ms = [{"role": "system", "content": ""}, {"role": "assistant", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "giao_viec", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": "1", "content": outs[0]}]
    ms += [x for i in range(8) for x in ({"role": "assistant", "tool_calls": [{"id": f"x{i}", "type": "function", "function": {"name": "shell", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": f"x{i}", "content": "a"})]
    assert compact_history(ms) and "/tmp/viec/viec_1.json" in ms[2]["content"] and len(ms[2]["content"]) < 400
    print("PASS: nhieu_tep")


async def test_thieu_tep():
    # Người phụ bỏ sót: bị nhắc đúng tệp; tệp không bao giờ làm thì báo cho agent chính.
    def sub(req):
        nums = [n for n in ts.so_tep(chu(req)) if n != 2]
        if nums:
            return goi("ghi_ket_qua", dong=[dong(n) for n in nums])
        return reply("Tôi xong rồi.")
    env = Env(6)
    _, outs = await run(env, {"viec": [viec("a", [f"/app/ds/t{i}.txt" for i in range(1, 5)])]}, sub)
    assert any("Còn 1 tệp chưa có kết quả" in str(m["content"]) and "chưa ghi: 2" in str(m["content"]) for m in Gateway.subs[-1]["messages"])
    assert "CHƯA CÓ KẾT QUẢ 1 tệp, phải tự làm: /app/ds/t2.txt" in outs[0] and bang(env)["chua_co"] == ["/app/ds/t2.txt"] and len(bang(env)["dong"]) == 3
    assert "CÒN 3 TỆP CHƯA GIAO VIỆC NÀO" in outs[0].split("\n\n")[0] and "/app/ds/t5.txt" in outs[0]
    # Bị cắt vì nghĩ quá dài: lượt sau trả lời không suy luận.
    def cat(req):
        return reply("nghĩ mãi", finish="length") if "chat_template_kwargs" in req else goi("ghi_ket_qua", dong=[dong(1)])
    env = Env(3)
    await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, cat)
    assert len(Gateway.subs) == 2 and not bang(env)["chua_co"]
    # Trả lời suông hoặc bị cắt: lượt kế chỉ còn công cụ ghi kết quả.
    assert [len(r["tools"]) for r in Gateway.subs] == [3, 1]
    env = Env(3)
    await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"], cot=["tep", "so"])]}, lambda r: goi("ghi_ket_qua", dong=[dong(1)]) if len(r["tools"]) == 1 else reply('{"tep_du_lieu": []}'))
    assert not bang(env)["chua_co"] and bang(env)["cot"] == ["so"]
    print("PASS: thieu_tep")


async def test_doc_chung():
    # Đọc cùng nhau: một người phụ, thấy mọi tệp, bảng sau thay bảng trước, chỉ dừng khi nói xong.
    def sub(req):
        k = len(Gateway.subs)
        if k == 1:
            return goi("ghi_ket_qua", dong=[{"tep": [1, 2], "so": "sai", "trich": "số máy"}])
        if k == 2:
            return goi("ghi_ket_qua", dong=[{"tep": [1, 2], "so": "9", "trich": "số máy"}, dong(3, chua_ro="mờ")])
        return goi("ghi_ket_qua", xong=True)
    env = Env(12)
    _, outs = await run(env, {"viec": [viec("ghép", [f"/app/ds/t{i}.txt" for i in range(1, 4)], rieng=False)]}, sub)
    assert ts.so_tep(Gateway.subs[0]["messages"][1]["content"]) == [1, 2, 3] and len(Gateway.subs) == 3
    b = bang(env)["dong"]
    assert b[0]["tep"] == ["/app/ds/t1.txt", "/app/ds/t2.txt"] and b[0]["so"] == "9" and len(b) == 2 and "CHƯA RÕ: mờ" in outs[0]
    print("PASS: doc_chung")


async def test_rao():
    # Không chạm tệp ngoài việc, không vào web, không ghi tệp nộp; script đọc tệp của mình thì được.
    thu = ["cat /app/ds/t9.txt", "ls /app/ds", "echo 1 > /app/output/answer.json", "curl http://x.local/a", "cat /tmp/doc_chu/t9.txt", "cat /tmp/doc_chu/t1.txt /app/ds/t1.txt /tmp/doc_chu/qd.txt; ls /tmp/viec/1_1"]
    def sub(req):
        k = len(Gateway.subs) - 1
        return goi("shell", command=thu[k]) if k < len(thu) else goi("read_document", path="/app/ds/t1.txt") if k == len(thu) else goi("ghi_ket_qua", dong=[dong(1, trich="không có câu này")])
    env = Env(9)
    _, outs = await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, sub)
    kq = [m["content"] for m in Gateway.subs[-1]["messages"] if m["role"] == "tool"]
    assert all(k.startswith("Error (shell)") for k in kq[:5]) and kq[5].startswith("exit_code: 0") and "không có công cụ" in kq[6], kq
    assert not any(t in c for c in env.cmds for t in ("t9.txt;", "cat /app/ds/t9", "curl", "echo 1")) and "TRÍCH KHÔNG KHỚP BẢN CHỮ" in outs[0]
    # Dòng sai số thứ tự thì không ghi gì.
    w = giao_viec.Worker({"cot": ["so"], "rieng": True}, [{"tep": "/a", "chu": "", "loai": "txt"}], "/tmp/viec/1_1")
    assert "số thứ tự từ 1 tới 1" in w.save([dong(1), dong(7)]) and not w.rows and w.save([dong("1")]) is None and w.save([dong("a")]) is None and "có dòng ghi" in w.save([dong("b")]) and w.rows[0]["tep"] == [1]
    assert w.save([{"tep": 1, "trich": "x"}]) is None and w.rows == [{"tep": [1], "trich": "x", "chua_ro": "sub-agent không trả cột so"}]
    print("PASS: rao")


async def test_tu_tep_va_tep_dai():
    # Tệp dài chỉ đưa một phần kèm chỗ đọc đủ; kết quả nhiều dòng nộp bằng tệp JSON do script tạo.
    def sub(req):
        return goi("ghi_ket_qua", tu_tep="/tmp/khac/a.json") if len(Gateway.subs) == 1 else goi("ghi_ket_qua", tu_tep="/tmp/viec/1_1/ra.json")
    env = Env(3, dai={1: "a" * 10001})
    async def tai(src, dst):
        Path(dst).write_text(json.dumps([dong(1, so=str(i)) for i in range(300)]) if src.endswith("ra.json") else "", encoding="utf-8")
    env.download_file = tai
    _, outs = await run(env, {"viec": [viec("a", ["/app/ds/t1.txt"])]}, sub)
    assert "Bản chữ đủ ở /tmp/doc_chu/t1.txt" in Gateway.subs[0]["messages"][1]["content"] and "phải nằm trong /tmp/viec/1_1/" in str(Gateway.subs[1]["messages"][-1])
    assert len(bang(env)["dong"]) == 300 and "dòng chưa in, xem trong tệp JSON" in outs[0]
    print("PASS: tu_tep_va_tep_dai")


async def test_tham_so():
    sai = [{"viec": []}, {"viec": [viec("a", ["/app/khac.txt"])]}, {"viec": [viec("a", ["/app/ds/t1.txt"], cot=["trich"])]}, {"viec": [viec("a", [QD + "/"])]}, {"viec": [{"ten": "x"}]}, {"la": 1, "viec": []}]
    _, outs = await run(Env(9), sai)
    assert all(o.startswith("Error (giao_viec)") for i, o in enumerate(outs) if i != 3) and not any("NameError" in o or "KeyError" in o for o in outs), outs
    _, outs = await run(Env(9), [{"viec": [viec("a", ["/app/ds/t1.txt"])]}] * 5)
    assert "đã giao việc 4 lần" in outs[4] and outs[3].startswith("[giao_viec] việc 4")
    # Cổng hỏng ở sub-agent: agent chính vẫn chạy tiếp và biết tệp nào chưa có.
    giao_viec.BUDGET_SEC, cu = 1.0, giao_viec.BUDGET_SEC
    try:
        traj, outs = await run(Env(9), {"viec": [viec("a", ["/app/ds/t1.txt"])]}, lambda r: (400, {"error": {"message": "x", "code": "la"}}))
    finally:
        giao_viec.BUDGET_SEC = cu
    assert "CHƯA CÓ KẾT QUẢ 1 tệp" in outs[0] and "stop_reason" not in traj
    print("PASS: tham_so")


def test_docx_gach():
    """Bản chữ của docx nói rõ chỗ bị gạch; chữ không bị lặp."""
    import importlib.util, zipfile
    spec = importlib.util.spec_from_file_location("doc", ts.KIT / "harness/cong_cu/doc.py")
    doc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doc)
    p = Path(tempfile.mkdtemp()) / "a.docx"
    r = lambda chu, pr="": f"<w:r><w:rPr>{pr}</w:rPr><w:t>{chu}</w:t></w:r>"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p>'
                   + r("Số ") + r("0912", "<w:strike/>") + r(" mới 0913", '<w:strike w:val="0"/>') + "</w:p></w:body></w:document>")
    assert doc.chu_docx(p) == "Số 0912 [gạch ngang] mới 0913", doc.chu_docx(p)
    print("PASS: docx_gach")


async def main():
    test_docx_gach()
    for t in (test_mo_dau, test_quyet_dinh, test_loi_giao_rieng, test_xet_du, test_gop_theo_tep, test_soi_dang, test_quy_dinh_truoc, test_tinh_san, test_tep_chua_mo, test_dieu_khoan, test_cong_tac, test_nhieu_tep, test_thieu_tep, test_doc_chung, test_rao, test_tu_tep_va_tep_dai, test_tham_so):
        await t()


if __name__ == "__main__":
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    URL = f"http://127.0.0.1:{server.server_port}/v1"
    llm.RETRY_DELAYS = llm.RATE_LIMIT_DELAYS = (0.01,)
    asyncio.run(main())
