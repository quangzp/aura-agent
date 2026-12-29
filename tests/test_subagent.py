"""Sub-agent chỉ đọc (chia_doc): công tắc, chia nhóm, kiểm đủ tệp, hỏi lại, lỗi cổng, câu trích."""
import asyncio, json, os, re, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "kit"
sys.path.insert(0, str(KIT))
sys.dont_write_bytecode = True
os.environ["VNPTAI_API_KEY"] = "test-key-SECRET"
os.environ["VNPTAI_MODELS"] = "t/v-swift,t/v-flash,t/v-pro"
os.environ.pop("HARNESS_SUBAGENT", None)
os.environ.pop("HARNESS_MUC_LUC", None)

from harbor.environments.base import ExecResult
from harbor.models.agent.context import AgentContext
from harness import llm, muc_luc, skills, subagent
from harness.agent import VnptAgent
from harness.context import compact_history

DE = "Rà soát các tệp trong /app/chia_se theo quy định. Ghi /app/output/answer.json."
QUY_DINH = "Điều 3. Bỏ qua mã nội bộ NB-9."
subagent.CHECK = False  # các test cũ đếm một lượt đọc; đọc chéo có test riêng
LOCK = threading.Lock()
subagent.THINK = False  # các test cũ chia 6 tệp một nhóm
LUONG = threading.local()


class Gateway(BaseHTTPRequestHandler):
    main, sub, reqs, subs, live, peak = [], None, [], [], 0, 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        G = Gateway
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "tools" in req:
            G.reqs.append(req)
            status, body = G.main.pop(0) if len(G.main) > 1 else G.main[0]
        else:
            with LOCK:
                G.subs.append(req)
                k = len(G.subs)
                G.live += 1
                G.peak = max(G.peak, G.live)
            time.sleep(0.05)
            LUONG.model = req["model"]
            status, body = G.sub(k, text_of(req))
            with LOCK:
                G.live -= 1
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def text_of(req):
    c = req["messages"][0]["content"]
    return c if isinstance(c, str) else "\n".join(p["text"] for p in c if p["type"] == "text")


def reply(content=None, calls=(), finish=None):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, n, a in calls]
    return 200, {"id": "r", "object": "chat.completion", "created": 1, "model": "t", "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
                 "choices": [{"index": 0, "message": msg, "finish_reason": finish or ("tool_calls" if calls else "stop")}]}


def so_tep(text):
    return [int(n) for n in re.findall(r"^===== TỆP (\d+):", text, re.M)]


def dong(n, **them):
    return json.dumps({"tep": n, "loai": ["SDT"], "trich": f"số máy {n}", **them}, ensure_ascii=False)


def tra_du(k, text):
    return reply("\n".join(dong(n) for n in so_tep(text)))


class Env:
    def __init__(self, n=14, sua=None, quy_dinh=None):
        self.n, self.sua, self.quy_dinh, self.uploads, self.reads = n, sua or {}, quy_dinh or [], {}, []

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        if "find /app" in command:
            return ExecResult(stdout="".join(f"/app/chia_se/t{i}.txt\n" for i in range(1, self.n + 1)), stderr="", return_code=0)
        if "__CHIA_DOC_EOF__" in command:
            self.reads.append(command)
            tep = [{"tep": f"/app/chia_se/t{i}.txt", "chu": f"Dòng đầu\nsố  máy | {i}\nhết", "anh": [], **self.sua.get(i, {})} for i in range(1, self.n + 1)]
            ra = {"tong": self.n, "thieu": [], "quy_dinh": self.quy_dinh, "du_lieu": tep}
            return ExecResult(stdout="cảnh báo lẫn vào\n" + subagent._DATA_MARK + json.dumps(ra, ensure_ascii=False) + "\n", stderr="", return_code=0)
        if "__MUC_LUC_EOF__" in command:
            self.reads.append(command)
            muc = [{"tep": f"/app/chia_se/t{i}.txt", "loai": "txt", "dai": "3 dòng", "dau": f"Dòng | đầu {i}", "chu": "doc_chu"} for i in range(1, self.n + 1)]
            return ExecResult(stdout=muc_luc._DATA_MARK + json.dumps({"tong": self.n, "muc": muc if self.n >= 6 else []}), stderr="", return_code=0)
        return ExecResult(stdout="ok\n", stderr="", return_code=0)

    async def upload_file(self, source_path, target_path):
        self.uploads[target_path] = Path(source_path).read_bytes()

    async def download_file(self, source_path, target_path):
        Path(target_path).write_bytes(b"\x89PNG\r\n\x1a\n")


GOI = {"paths": ["/app/chia_se"], "question": "Tệp nào có số điện thoại?", "columns": ["loai"], "rules": QUY_DINH}


async def run(env, sub=tra_du, goi=GOI, de=DE, bat=True, ml=False):
    G = Gateway
    G.reqs, G.subs, G.sub, G.live, G.peak = [], [], sub, 0, 0
    goi = goi if isinstance(goi, list) else [goi]
    G.main = [reply(calls=[(f"c{i}", "chia_doc", g)]) for i, g in enumerate(goi)] + [reply(calls=[("f", "finish", {"summary": "xong"})])]
    logs = Path(tempfile.mkdtemp())
    subagent.ENABLED, muc_luc.ENABLED = bat, ml
    try:
        agent = VnptAgent(logs_dir=logs, model_name="openai/t/v-swift", base_url=URL, model_api_key_name="VNPTAI_API_KEY", model_api_format="openai_chat_completions")
        await agent.run(de, env, AgentContext())
    finally:
        subagent.ENABLED = muc_luc.ENABLED = False
    traj = json.loads((logs / "trajectory.json").read_text(encoding="utf-8"))
    return traj, [r["content"] for r in G.reqs[-1]["messages"] if r["role"] == "tool"]


def names(req):
    return [t["function"]["name"] for t in req["tools"]]


async def test_cong_tac():
    await run(Env(), bat=False)
    assert "chia_doc" not in names(Gateway.reqs[0]) and "sub-agent" not in Gateway.reqs[0]["messages"][0]["content"] and not Gateway.subs
    await run(Env())
    assert "chia_doc" in names(Gateway.reqs[0]) and subagent.SKILL_MARK in Gateway.reqs[0]["messages"][0]["content"]
    await run(Env(n=1))
    assert "chia_doc" not in names(Gateway.reqs[0]) and not Gateway.subs, "một tệp thì không có gì để chia"
    files = [f"/app/t{i}.txt" for i in range(9)]
    subagent.ENABLED = True
    try:
        assert "chia_doc" in skills.pick_skills("Đọc", files, screen=False) and "chia_doc" not in skills.pick_skills("Đọc", files, screen=True)
    finally:
        subagent.ENABLED = False
    print("PASS: cong_tac")


def test_chia_nhom():
    tep = lambda i, chu=0, anh=0: {"so": i, "chu": "x" * chu, "anh": ["a"] * anh}
    nhom = lambda ds: [[f["so"] for f in g] for g in subagent.split_groups(ds)]
    assert nhom([tep(i, anh=4) for i in range(1, 8)]) == [[1, 2, 3], [4, 5, 6], [7]]  # PDF scan 4 trang: ba tệp một nhóm
    assert nhom([tep(1, 12000), tep(2, 12000), tep(3, 9000), tep(4, 100)]) == [[1, 2], [3, 4]]
    assert nhom([tep(1, 11000), tep(2, 12000), tep(3, 12000), tep(4, 500)]) == [[1, 2, 4], [3]]  # tệp nhỏ lấp chỗ trống
    print("PASS: chia_nhom")


async def test_du_tep():
    env = Env(n=26)
    traj, outs = await run(env)
    G = Gateway
    assert sorted(len(so_tep(text_of(r))) for r in G.subs) == [2, 6, 6, 6, 6]
    assert sorted(n for r in G.subs for n in so_tep(text_of(r))) == list(range(1, 27))
    for r in G.subs:
        text = text_of(r)
        assert r["model"] == "t/v-flash" and "tools" not in r and QUY_DINH in text and DE in text
        assert {int(x) for x in re.findall(r"/t(\d+)\.txt", text)} == set(so_tep(text)), "chỉ thấy tệp của nhóm mình"
    assert 1 < G.peak <= subagent.MAX_PARALLEL, G.peak
    assert "đã đọc 26/26 tệp, 26 dòng, 0 dòng cần xem lại" in outs[0] and "CHƯA ĐỌC" not in outs[0], outs[0]
    bang = json.loads(env.uploads["/tmp/chia_doc/bang_1.json"])
    assert len(bang["dong"]) == 26 and bang["dong"][0] == {"tep": "/app/chia_se/t1.txt", "trich": "số máy 1", "loai": ["SDT"]}, bang["dong"][0]
    assert traj["total_input_tokens"] == 100 * (len(G.reqs) + len(G.subs))
    print("PASS: du_tep")


async def test_hoi_lai():
    # Lượt đầu bỏ sót tệp 2 và 5: chỉ hỏi lại đúng hai tệp đó; tệp 5 vẫn không có thì báo rõ.
    def sub(k, text):
        return reply("\n".join(dong(n) for n in so_tep(text) if n != 5 and not (n == 2 and len(so_tep(text)) > 2)))

    env = Env(n=8)
    _, outs = await run(env, sub)
    assert so_tep(text_of(Gateway.subs[-1])) == [2, 5] and len(Gateway.subs) == 3
    assert "đã đọc 7/8" in outs[0] and "CHƯA ĐỌC 1 tệp" in outs[0] and "t5.txt (sub-agent không trả lời)" in outs[0], outs[0]
    # Tệp quá dài: không gửi, báo cho agent chính.
    _, outs = await run(Env(n=8, sua={3: {"loi": "quá dài (50000 ký tự)", "chu": ""}}))
    assert all(3 not in so_tep(text_of(r)) for r in Gateway.subs) and "t3.txt (quá dài (50000 ký tự))" in outs[0], outs[0]

    # Bị cắt: bỏ tệp cuối vì có thể thiếu dòng, rồi hỏi lại tệp đó.
    def cut(k, text):
        ds = so_tep(text)
        return reply("\n".join(dong(n) for n in ds) + '\n{"tep": ', finish="length") if len(ds) > 3 else tra_du(k, text)

    _, outs = await run(Env(n=8), cut)
    assert so_tep(text_of(Gateway.subs[-1])) == [6] and "đã đọc 8/8" in outs[0], outs[0]
    print("PASS: hoi_lai")


async def test_loi_cong():
    # 429 và 500 thì thử lại; trả lời không phải JSON thì coi như chưa đọc.
    seen = []

    def sub(k, text):
        seen.append(k)
        return (429, {"error": {"code": "rate", "message": "x"}}) if k == 1 else (500, {"error": {"message": "x"}}) if k == 2 else tra_du(k, text)

    delays = llm.RETRY_DELAYS
    llm.RETRY_DELAYS = (0.05,)
    try:
        _, outs = await run(Env(n=8), sub)
    finally:
        llm.RETRY_DELAYS = delays
    assert "đã đọc 8/8" in outs[0] and len(seen) >= 4, outs[0]
    _, outs = await run(Env(n=8), lambda k, t: reply("Tôi đã đọc xong các tệp."))
    assert "đã đọc 0/8" in outs[0] and "CHƯA ĐỌC 8 tệp" in outs[0], outs[0]
    print("PASS: loi_cong")


async def test_trich():
    def sub(k, text):
        khac = {1: dong(1, trich="không hề có"), 2: '{"tep": 2, "khong_co": true, "trich": "chỉ có mã nội bộ"}', 3: dong(3, chua_ro="mờ"),
                4: '{"tep": 4, "trich": "hết"}', 5: dong(5, trich="Dòng đầu ... hết"), 6: dong(6, trich="con dấu đỏ", anh_so=2)}
        return reply("```json\n" + "\n".join(khac.get(n, dong(n)) for n in so_tep(text)) + "\n```")

    env = Env(n=8, sua={6: {"chu": "", "anh": ["/tmp/a_p1.png", "/tmp/a_p2.png"]}})
    _, outs = await run(env, sub)
    d = {x["tep"][-6:-4].strip("t/"): x for x in json.loads(env.uploads["/tmp/chia_doc/bang_1.json"])["dong"]}
    assert [k for k, x in d.items() if x.get("trich_khong_khop")] == ["1"], d
    assert d["2"]["khong_co"] and "loai" not in d["2"] and d["3"]["chua_ro"] == "mờ" and "loai" in d["4"]["chua_ro"]
    # Dòng từ ảnh không kiểm được: có nhãn và chỉ đúng ảnh trang.
    assert d["6"]["tu_anh"] and d["6"]["anh"] == ["/tmp/a_p2.png"] and "anh_so" not in d["6"] and not any(x.get("tu_anh") for k, x in d.items() if k != "6")
    assert "1 dòng từ ảnh chưa kiểm" in outs[0] and "TỪ ẢNH, CHƯA KIỂM: /tmp/a_p2.png" in outs[0], outs[0]
    assert "3 dòng cần xem lại" in outs[0] and outs[0].count("TRÍCH KHÔNG KHỚP TỆP") == 1, outs[0]
    anh = [r for r in Gateway.subs if isinstance(r["messages"][0]["content"], list)]
    assert len(anh) == 1 and sum(p["type"] == "image_url" for p in anh[0]["messages"][0]["content"]) == 2
    print("PASS: trich")


async def test_tham_so():
    scan = {"tep": "/app/q.pdf", "chu": "", "anh": ["/tmp/q.png"], "trong": [1]}
    for goi, env, ly_do in (
        ({**GOI, "rules": ""}, Env(), "thiếu quy định"),
        ({**GOI, "paths": []}, Env(), "cần `paths`"),
        ({**GOI, "columns": ["tep"]}, Env(), "tên cột trùng"),
        ({**GOI, "ghi": 1}, Env(), "tham số không hợp lệ"),
        ({**GOI, "rules": "[RUT_GON: 9 dòng]"}, Env(), "dấu rút gọn"),
        ({**GOI, "rules": "x" * 13000}, Env(), "quy định dài"),
        ({**GOI, "rule_files": ["/app/q.pdf"]}, Env(quy_dinh=[scan]), "Đọc bằng read_document"),
        ({**GOI, "rule_files": ["/app/q.txt"]}, Env(quy_dinh=[{"tep": "/app/q.txt", "loi": "quá dài (9 ký tự)"}]), "chép phần cần dùng"),
    ):
        _, outs = await run(env, goi=goi)
        assert outs[0].startswith("Error (chia_doc)") and ly_do in outs[0] and not Gateway.subs, outs[0]
    # Tệp quy định gửi toàn văn; quá số lần cho phép thì từ chối.
    env = Env(n=8, quy_dinh=[{"tep": "/app/q.txt", "chu": "Điều 7 riêng", "anh": []}])
    _, outs = await run(env, goi=[{**GOI, "rule_files": ["/app/q.txt"], "question": f"Hỏi {i}"} for i in range(5)])
    assert all("Điều 7 riêng" in text_of(r) and QUY_DINH in text_of(r) for r in Gateway.subs) and "đã chia việc 4 lần" in outs[4], outs[4]
    assert {f"/tmp/chia_doc/bang_{i}.json" for i in range(1, 5)} <= set(env.uploads)
    # Quy định scan đã đọc bằng read_document thì dùng bản chép; sắp hết giờ thì không chia việc.
    r = subagent.SubReader(DE, "t/v-flash")
    assert "Điều scan" in r._rules_text("", [scan], {("/app/q.pdf", 1): "Điều scan"})
    out = await r.run(GOI, Env(), time.monotonic() + 100, client=None, pool=None, trajectory=None, doc_cache={})
    assert "không còn đủ thời gian" in out
    print("PASS: tham_so")


async def test_rut_gon():
    # Hội thoại dài bị rút gọn: vẫn còn chỗ đọc lại bảng và danh sách tệp chưa đọc.
    _, outs = await run(Env(n=14, sua={3: {"loi": "tệp nhị phân", "chu": ""}}))
    msgs = [{"role": "system", "content": ""}, {"role": "assistant", "tool_calls": [{"id": "a", "function": {"name": "chia_doc", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "a", "content": outs[0]}]
    for i in range(6):
        msgs += [{"role": "assistant", "tool_calls": [{"id": str(i), "function": {"name": "shell", "arguments": "{}"}}]}, {"role": "tool", "tool_call_id": str(i), "content": "x"}]
    assert compact_history(msgs) and "/tmp/chia_doc/bang_1.json" in msgs[2]["content"] and "t3.txt (tệp nhị phân)" in msgs[2]["content"]
    assert len(msgs[2]["content"]) < 500 < len(outs[0]) and not compact_history(msgs)
    print("PASS: rut_gon")


async def test_doc_cheo():
    """Hai model đọc độc lập: khớp thì đánh dấu và nhắc khi mở lại, lệch hoặc thiếu một lượt thì báo đúng dòng."""
    subagent.CHECK = True
    def theo_model(k, text):
        hai, ra, xu = LUONG.model.endswith("v-swift"), [], "cần phân xử" in text
        if xu:
            hoi.append(text)
        for n in so_tep(text):
            if xu:
                ra.append(dong(n, loai=["HO_CHIEU"]) if n == 5 else dong(n))
            elif n == 6 and not hai:
                ra += [dong(n, loai="SDT"), dong(n, loai="CCCD")]
            elif n == 6:
                ra.append(dong(n, loai=["CCCD", "SDT"]))
            elif n == 2 and hai:
                ra.append(json.dumps({"tep": n, "khong_co": True, "trich": "x"}))
            elif n == 3 and hai:
                continue
            elif n == 4:
                ra.append(dong(n, loai=["SDT", "CCCD"] if hai else ["cccd", " SDT"]))
            elif n == 5 and hai:
                ra.append(dong(n, chua_ro="mờ"))
            else:
                ra.append(dong(n))
        return reply("\n".join(ra))
    try:
        env = Env(n=8)
        lenh, hoi = [GOI], []
        traj, outs = await run(env, theo_model, goi=lenh)
        o = outs[0]
        d = {i: next(l for l in o.splitlines() if l.startswith(f"/app/chia_se/t{i}.txt |")) for i in range(1, 9)}
        assert {r["model"].split("/")[-1] for r in Gateway.subs} == {"v-flash", "v-swift"}
        assert all("KHỚP HAI LƯỢT" in d[i] for i in (1, 4, 6, 7, 8)) and "5 tệp KHỚP HAI LƯỢT ĐỌC, 2 tệp ĐÃ PHÂN XỬ" in o.splitlines()[0], o
        # Lượt phân xử chỉ nhận tệp còn vướng, thấy cả hai câu trả lời; ra kết quả thứ ba thì agent chính vẫn phải xem.
        assert sorted(n for t in hoi for n in so_tep(t)) == [2, 3, 5] and any("người B: (không có) [căn cứ: x]" in t and "người B: không trả lời" in t for t in hoi), hoi
        assert all("chat_template_kwargs" in r for r in Gateway.subs if "cần phân xử" in text_of(r))
        assert "ĐÃ PHÂN XỬ" in d[2] and 'loai=["SDT"]' in d[2] and "ĐÃ PHÂN XỬ" in d[3] and 'loai=["HO_CHIEU"]' in d[5].split('LỆCH')[0] and "kết quả phân xử, khác cả hai" in d[5], o
        assert o.index("t5.txt |") < o.index("t1.txt |"), "dòng cần xem lên trước"
        bang = json.loads(env.uploads["/tmp/chia_doc/bang_1.json"])["dong"]
        assert len({r["tep"] for r in bang if r.get("khop")}) == 5 and not any("model" in r for r in bang)
        # v-swift bị từ chối, v-flash đọc thay cả hai lượt: không được coi là hai bên khớp nhau.
        _, outs = await run(Env(n=8), lambda k, text: (404, {"error": {"message": "model not found", "code": "model_not_found"}}) if LUONG.model.endswith("v-swift") else tra_du(k, text))
        assert "KHỚP HAI LƯỢT |" not in outs[0] and "KHỚP HAI LƯỢT\n" not in outs[0], outs[0]
    finally:
        subagent.CHECK = False
    doc = subagent.SubReader("đề", "a", "b")
    doc.agreed = {"/app/x.pdf": ("/app/x.pdf", "loai=SDT"), "/tmp/chia_doc/anh/x_p1.png": ("/app/x.pdf", "loai=SDT"), "/app/y.png": ("/app/y.png", "loai=")}
    nhac = doc.remind("read_document", {"path": "/app/x.pdf"})
    assert "loai=SDT" in nhac and "/app/y.png" in nhac and doc.remind("read_document", {"path": "/app/x.pdf"}) is None
    assert doc.remind("read_document", {"path": "/app/z.pdf"}) is None and doc.remind("shell", {"path": "/app/y.png"}) is None and doc.remind("view_image", {"path": "/app/y.png"})
    c, s = subagent._cell, subagent._same
    # Đã có mục đạt yêu cầu thì bỏ dòng "không có" của cùng tệp; chỉ có dòng chưa rõ thì giữ cả hai.
    r = subagent.parse_rows('{"tep":1,"khong_co":true,"trich":"số cũ"}{"tep":1,"a":"X"}{"tep":2,"khong_co":true}{"tep":3,"a":"","chua_ro":"mờ"}{"tep":3,"khong_co":true}', ["a"], {1, 2, 3})
    assert [x.get("a") for x in r[1]] == ["X"] and r[2][0]["khong_co"] and len(r[3]) == 2, r
    assert s([{"a": ["X", "Y"], "b": "Có"}], [{"a": "X", "b": "có dữ liệu còn hiệu lực"}, {"a": "Y", "b": "co"}], ["a", "b"]) and not s([{"a": "X"}], [{"a": "X"}, {"a": "Y"}], ["a"])
    assert s([{"a": "X", "b": None}], [{"a": "X", "b": "z"}], ["a", "b"]) and not s([{"a": None}], [{"a": None}], ["a"]) and not s([{"khong_co": True}], [{"a": "X"}], ["a"])
    assert c("Công ty A") != "co" and c("Cosco") != "co"
    assert c("7.600.000") == c("7600000") == c(7600000) and c(["SDT", "CCCD"]) == c(["cccd", "sdt"]) and c([]) == c(None) == c("không có") and c("0123") != c("0124")
    assert c("a" * 30 + " số 092 838 471 247 còn hiệu lực") == c("khác hẳn nhưng dài hơn bốn mươi ký tự, 092838471247") != c("b" * 45 + " 092838471248")
    print("PASS: doc_cheo")


async def test_suy_luan():
    """Mặc định: một lượt có suy luận; bị cắt thì model kia đọc lại nhóm nhỏ, cuối cùng đọc không suy luận và không ghi là đã xét kỹ."""
    subagent.THINK = True
    luot = []
    def sub(k, text):
        with LOCK:
            req = next(r for r in reversed(Gateway.subs) if text_of(r) == text and r["model"] == LUONG.model)
        nghi = "chat_template_kwargs" in req
        luot.append((LUONG.model.split("/")[-1], nghi, so_tep(text)))
        if so_tep(text) == [7] and LUONG.model.endswith("v-flash"):
            return reply("")
        if 5 in so_tep(text) and nghi:
            return reply("", finish="length")
        return reply("<think>{\"tep\": 1, \"loai\": [\"SAI\"]}</think>" + "\n".join(dong(n, trich="bịa") if n == 2 else dong(n) for n in so_tep(text)))
    try:
        _, outs = await run(Env(n=7), sub)
    finally:
        subagent.THINK = False
    o = outs[0]
    d = {i: next(l for l in o.splitlines() if l.startswith(f"/app/chia_se/t{i}.txt |")) for i in range(1, 8)}
    assert all(len(t) <= 3 for _, _, t in luot) and [x for x in luot if x[0] == "v-swift"] and [x for x in luot if not x[1]] == [("v-flash", False, [x for x in luot if not x[1]][0][2])], luot
    assert all("ĐÃ XÉT KỸ" in d[i] for i in (1, 3, 7)) and "ĐÃ XÉT KỸ" not in d[5] and "TRÍCH KHÔNG KHỚP" in d[2] and "SAI" not in o, o
    print("PASS: suy_luan")


async def test_muc_luc():
    sys_msg = lambda: Gateway.reqs[0]["messages"][0]["content"]
    doc_ml = lambda env: env.uploads[muc_luc.PATH].decode("utf-8")
    dong_cua = lambda env, i: next(l for l in doc_ml(env).splitlines() if l.startswith(f"/app/chia_se/t{i}.txt |"))
    # Hai công tắc độc lập nhau.
    env = Env(n=8)
    await run(env)
    assert muc_luc.PATH not in env.uploads and "Mục lục tệp" not in sys_msg()
    env = Env(n=6)
    await run(env, bat=False, ml=True, goi=GOI)
    assert "liệt kê 6 tệp" in sys_msg() and "chia_doc" not in names(Gateway.reqs[0]) and dong_cua(env, 2) == "/app/chia_se/t2.txt | txt | 3 dòng | Dòng / đầu 2 | doc_chu | chưa | -"
    env = Env(n=5)
    await run(env, ml=True)
    assert muc_luc.PATH not in env.uploads and "Mục lục tệp" not in sys_msg(), "5 tệp thì không lập"
    # Sub-agent đọc xong thì điền vào đúng dòng; tệp không đọc được vẫn ghi chưa.
    def sub(k, text):
        return reply("\n".join(dong(n) if n != 2 else '{"tep": 2, "khong_co": true, "trich": "mã nội bộ"}' for n in so_tep(text)))
    env = Env(n=8, sua={3: {"loi": "quá dài", "chu": ""}, 4: {"chu": "", "anh": ["/tmp/b.png"]}})
    await run(env, sub, ml=True)
    assert "Lần chia việc 1: Tệp nào có số điện thoại?" in doc_ml(env)
    assert dong_cua(env, 1).endswith('| sub-agent | [lần 1] loai=["SDT"]') and dong_cua(env, 2).endswith("[lần 1] không có (mã nội bộ)"), doc_ml(env)
    assert dong_cua(env, 3).endswith("| chưa | -") and "[TỪ ẢNH, CHƯA KIỂM]" in dong_cua(env, 4), doc_ml(env)
    # read_document đọc một phần rồi đọc đủ; view_image; không đổi gì thì không ghi lại.
    m = lambda t, **k: {"tep": t, "loai": "x", "dai": "", "dau": "", "chu": "", **k}
    ix = muc_luc.FileIndex([m("/app/a.pdf", trang=2), m("/app/b.png")], 2)
    doc = lambda *ps: "[read_document]\n=== /app/a.pdf ===\n" + "\n\n".join(f"## Trang {p}\nchữ" for p in ps)
    ix.add_reads(doc(1))
    assert ix.entries["/app/a.pdf"]["doc"] == ["read_document 1/2 trang"]
    ix.add_reads([{"type": "text", "text": "Ảnh /app/b.png\nHội thoại"}])
    ix.add_reads(doc(2))
    assert ix.entries["/app/a.pdf"]["doc"] == ["read_document"] and ix.entries["/app/a.pdf"]["chu"] == "doc_text" and ix.entries["/app/b.png"]["doc"] == ["view_image"]
    env = Env()
    assert await ix.save(env, time.monotonic() + 9) and env.uploads.pop(muc_luc.PATH)
    ix.add_reads(doc(1, 2))
    assert await ix.save(env, time.monotonic() + 9) and not env.uploads
    print("PASS: muc_luc")


async def main():
    test_chia_nhom()
    for t in (test_cong_tac, test_du_tep, test_hoi_lai, test_loi_cong, test_trich, test_tham_so, test_rut_gon, test_muc_luc, test_doc_cheo, test_suy_luan):
        await t()


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    URL = f"http://127.0.0.1:{srv.server_port}/v1"
    asyncio.run(main())
