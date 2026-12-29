"""Khảo sát tệp: đọc scan -> tóm tắt đủ -> chọn bằng suy luận; đúng thứ tự, không bỏ tệp chưa đọc được."""
import asyncio, json, os, re, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.pop("HARNESS_CHON_TEP", None)
import test_subagent as ts
from test_subagent import Gateway, reply, so_tep, text_of
from harbor.environments.base import ExecResult
from harness import documents, khao_sat, loop, muc_luc, subagent

QC = "/app/files/quy_che.pdf"
MUC = [
    {"tep": QC, "loai": "pdf SCAN", "dai": "1 trang", "trang": 1},
    {"tep": "/app/ds/a.csv", "loai": "csv", "dai": "9 dòng", "dau": "ma,so", "chu": "doc_chu", "doan": "ma,so\n" + "A,1\n" * 80},
    {"tep": "/app/ds/anh.png", "loai": "ẢNH png", "dai": "9 byte", "kich": 9},
    {"tep": "/app/ds/ngan.txt", "loai": "txt", "dai": "1 dòng", "dau": "Ghi", "chu": "doc_chu", "doan": "Ghi chú ngắn"},
    {"tep": "/app/ds/thuc_don.txt", "loai": "txt", "dai": "50 dòng", "dau": "Thực đơn", "chu": "doc_chu", "doan": "Thực đơn căng tin\n" * 40},
    {"tep": "/app/ds/goi.tar.gz", "loai": "gói nén tar", "dai": "3 tệp bên trong", "dau": "x.txt"},
]


class Env(ts.Env):
    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        if "find /app" in command:
            return ExecResult(stdout="".join(m["tep"] + "\n" for m in MUC), stderr="", return_code=0)
        if "__MUC_LUC_EOF__" in command:
            muc = [{"dau": "", "chu": "", **m} for m in MUC]
            return ExecResult(stdout=muc_luc._DATA_MARK + json.dumps({"tong": len(muc), "muc": muc}), stderr="", return_code=0)
        if "__DOC_EOF__" in command:
            doc = {"path": QC, "num_pages": 1, "target_pages": [1], "text_pages": {}, "scan_images": {"1": "/tmp/q.png"}, "has_txt": False, "existing_pages": {}}
            return ExecResult(stdout=json.dumps({"docs": [doc]}), stderr="", return_code=0)
        return await super().exec(command, timeout_sec=timeout_sec)


LOAI = lambda text: "tach" if text.startswith("Bạn phân việc") else "chep" if text.startswith("Chép lại") else "tom_tat" if "lập mục lục" in text else "chon"


def mac_dinh(k, text, chon=None, chep=None, tom=None, tach=None):
    loai = LOAI(text)
    if loai == "tach":
        return reply(tach or "[]")
    if loai == "chep":
        return chep(text) if chep else reply("Điều 5. Xét mọi dòng của a.csv, trừ mã X.")
    if loai == "tom_tat":
        return tom(text) if tom else reply("\n".join(json.dumps({"tep": n, "tom_tat": f"tóm tắt {n}", "quy_dinh": n == 1, "nhac_toi": ["a.csv"] if n == 1 else []}) for n in so_tep(text)))
    return reply(chon or "<think>{\"nhom\": \"BO_QUA\", \"tep\": [2]}</think>\n" + "\n".join((
        '{"nhom": "QUY_DINH", "tep": [1], "ly_do": "quy chế"}', '{"nhom": "CAN_DOC", "tep": [2, 3], "ly_do": "dữ liệu"}', '{"nhom": "BO_QUA", "tep": [5, 6], "ly_do": "không liên quan"}')))


async def run(sub=mac_dinh, bat=True, **k):
    env = Env()
    khao_sat.ENABLED = muc_luc.ENABLED = bat
    # ts.run tắt lại muc_luc.ENABLED khi xong.
    try:
        traj, outs = await ts.run(env, sub, ml=bat, **k)
    finally:
        khao_sat.ENABLED = False
    return env, traj, outs


def dong(env, ten):
    return next(l for l in env.uploads[muc_luc.PATH].decode("utf-8").splitlines() if l.startswith(f"/app/ds/{ten} |") or l.startswith(f"{ten} |"))


async def test_thu_tu():
    env, traj, _ = await run()
    het = [LOAI(text_of(r)) for r in Gateway.subs if not text_of(r).startswith("Bạn là người đọc")]
    # Chọn tệp và tách việc chạy song song (tách việc có thể hỏi lại một lần), nên thứ tự giữa hai bước này không cố định.
    k = len([x for x in het if x in ("chep", "tom_tat")])
    assert het[:k] == ["chep", "chep", "tom_tat"] and het.count("chon") == 1 and set(het[k:]) == {"chon", "tach"}, het
    chon = next(r for r in Gateway.subs if LOAI(text_of(r)) == "chon" and "Bạn chuẩn bị" in text_of(r))
    assert chon["chat_template_kwargs"] == {"enable_thinking": True} and "Điều 5. Xét mọi dòng" in text_of(chon) and "tools" not in chon
    assert all("chat_template_kwargs" not in r for r in Gateway.subs if LOAI(text_of(r)) not in ("chon", "tach")), "chỉ bước chọn và tách việc bật suy luận"
    # Mọi tệp đều có tóm tắt trước khi chọn; gói nén không gọi model.
    assert "CHƯA ĐỌC ĐƯỢC" not in text_of(chon) and "không có chữ để tóm tắt" in text_of(chon)
    assert "| CAN_DOC (dữ liệu) |" in dong(env, "a.csv") and "| BO_QUA (không liên quan) |" in dong(env, "thuc_don.txt")
    assert "| CHUA_RO (model không nhắc tới) |" in dong(env, "ngan.txt") and "| QUY_DINH (quy chế) |" in dong(env, QC)
    he_thong = Gateway.reqs[0]["messages"][0]["content"]
    assert f"Đọc trọn trước tiên: `{QC}`" in he_thong and "2 BO_QUA" in he_thong
    ks = traj["khao_sat"]
    assert ks["chon_duoc"] and ks["co_tom_tat"] == 6 and set(ks["giay"]) == {"doc_scan", "tom_tat", "chon"} and all(c["response_id"] for c in ks["sub_calls"])
    assert traj["total_input_tokens"] == 100 * (len(Gateway.reqs) + len(Gateway.subs))
    print("PASS: thu_tu")


async def test_khong_bo_nham():
    # Không chép được scan và ảnh: hai tệp đó tự được chọn dù model bảo bỏ.
    bo_het = '{"nhom": "BO_QUA", "tep": [1, 2, 3, 4, 5, 6], "ly_do": "x"}'
    env, _, _ = await run(lambda k, t: mac_dinh(k, t, chon=bo_het, chep=lambda t: (400, {"error": {"message": "x"}})))
    assert "CAN_DOC (chưa đọc hết" in dong(env, QC) and "CAN_DOC (chưa đọc hết" in dong(env, "anh.png") and "| BO_QUA" in dong(env, "a.csv")
    # Tệp có quy định không bị bỏ.
    env, _, _ = await run(lambda k, t: mac_dinh(k, t, chon=bo_het))
    assert "CHUA_RO (có quy định" in dong(env, QC), env.uploads[muc_luc.PATH].decode()
    # Thiếu tóm tắt thì hỏi lại đúng tệp thiếu; vẫn thiếu thì tự được chọn.
    def tom(text):
        return reply("\n".join(json.dumps({"tep": n, "tom_tat": "t"}) for n in so_tep(text) if n != 2))
    env, _, _ = await run(lambda k, t: mac_dinh(k, t, tom=tom, chon=bo_het))
    assert [so_tep(text_of(r)) for r in Gateway.subs if LOAI(text_of(r)) == "tom_tat"] == [[1, 2, 3, 4, 5], [2]] and "CAN_DOC (chưa đọc hết" in dong(env, "a.csv")
    # Bước chọn hỏng: giữ hết.
    env, traj, _ = await run(lambda k, t: mac_dinh(k, t, chon="Không biết"))
    assert not traj["khao_sat"]["chon_duoc"] and not traj["khao_sat"]["nhom"]["BO_QUA"] and len(traj["khao_sat"]["nhom"]["CAN_DOC"]) == 6
    g = khao_sat.parse_groups('{"nhom": "BO_QUA", "tep": [1, 9]}{"nhom": "CAN_DOC", "tep": 1, "ly_do": "a"}', 3)
    assert g == {1: ("CAN_DOC", "a")}, "xếp hai nơi thì giữ nhóm an toàn hơn"
    print("PASS: khong_bo_nham")


async def test_cong_tac():
    env, traj, _ = await run(bat=False)
    assert "khao_sat" not in traj and muc_luc.PATH not in env.uploads and not any(LOAI(text_of(r)) != "chon" for r in Gateway.subs)
    print("PASS: cong_tac")


def viec(ten, tep, **k):
    return json.dumps({"viec": ten, "hoi": f"Hỏi {ten}?", "cot": ["loai"], "tep": tep, "moi_tep": False, "doc_lap": True, "vi_sao": "riêng", **k}, ensure_ascii=False)


NHOM = '{"nhom": "QUY_DINH", "tep": [1], "ly_do": "q"}\n{"nhom": "CAN_DOC", "tep": [2, 3, 4, 5, 6], "ly_do": "d"}\n'


class EnvGiao(Env):
    """chia_doc đọc đúng các tệp được nêu."""

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        if "__CHIA_DOC_EOF__" in command:
            ds = [m for m in MUC if f'"{m["tep"]}"' in command.split("rule_files")[0]]
            tep = [{"tep": m["tep"], "chu": m.get("doan", ""), "anh": ["/tmp/x.png"] if "ẢNH" in m["loai"] else []} for m in ds]
            return ExecResult(stdout=subagent._DATA_MARK + json.dumps({"tong": len(tep), "thieu": [], "quy_dinh": [], "du_lieu": tep}, ensure_ascii=False), stderr="", return_code=0)
        return await super().exec(command, timeout_sec=timeout_sec)


async def giao(chon):
    global Env
    cu, Env = Env, EnvGiao
    def sub(k, text):
        if text.startswith("Bạn là người đọc"):
            return reply("\n".join(json.dumps({"tep": n, "loai": "x", "trich": "không có trong tệp"}) for n in so_tep(text)))
        return mac_dinh(k, text, chon=NHOM, tach=chon)
    try:
        env, traj, _ = await run(sub)
    finally:
        Env = cu
    return env, traj, [text_of(r) for r in Gateway.subs if text_of(r).startswith("Bạn là người đọc") and "Hỏi " in text_of(r)]


async def thieu(*a):
    return ["/app/output/x.json"]


async def test_giao_viec():
    # Hai việc độc lập, mỗi việc một sub-agent, chỉ thấy tệp của mình cùng quy định; việc phụ thuộc để lại cho agent chính.
    env, traj, subs = await giao("\n".join((viec("A", [2, 4]), viec("B", [3]), viec("C", [2, 3], doc_lap=False, vi_sao="cộng dồn"))))
    assert len(subs) == 2 and all("Điều 5. Xét mọi dòng" in s for s in subs)
    a, b = sorted(subs, key=lambda s: "Hỏi B?" in s)
    assert "a.csv" in a.split("=====", 1)[1] and "/app/ds/ngan.txt" in a and "cùng một việc" in a and "/app/ds/ngan.txt" not in b and "/app/ds/anh.png" in b
    msgs = Gateway.reqs[0]["messages"]
    goi, kq = msgs[2], [m for m in msgs if m["role"] == "tool"]
    assert [c["function"]["name"] for c in goi["tool_calls"]] == ["chia_doc"] * 2 and [c["id"] for c in goi["tool_calls"]] == [m["tool_call_id"] for m in kq]
    assert "Điều 5" not in json.dumps(goi, ensure_ascii=False) and all(m["content"].startswith("[chia_doc] đã đọc") for m in kq)
    assert "2 việc độc lập: A; B" in msgs[0]["content"] and "C (cộng dồn)" in msgs[0]["content"]
    assert traj["khao_sat"]["giao"]["xong"] == ["A", "B"] and "sub-agent" in dong(env, "anh.png")
    # Bảng số liệu không giao, và kết quả trả về phải nói rõ còn tệp chưa ai xét.
    env, traj, subs = await giao(viec("A", [2, 3, 4, 5], moi_tep=True))
    kq = [m["content"] for m in Gateway.reqs[0]["messages"] if m["role"] == "tool"]
    assert len(subs) == 1 and "a.csv" not in subs[0].split("=====", 1)[1] and "TỆP CHƯA GIAO" in kq[-1].splitlines()[0] and "a.csv" in kq[-1].splitlines()[0], kq
    # Một việc, hỏi riêng từng tệp: mỗi tệp là một mục độc lập nên vẫn chia. Một việc trên một tệp thì không.
    assert len((await giao(viec("A", [2, 4, 5], moi_tep=True)))[2]) == 1
    assert not (await giao(viec("A", [2, 4, 5])))[2] and not (await giao(viec("A", [2], moi_tep=True)))[2]
    # Việc cần script (gói nén) hoặc không nói rõ độc lập thì agent chính làm.
    _, traj, subs = await giao("\n".join((viec("A", [5]), viec("G", [6]), viec("B", [3]), viec("K", [4], doc_lap=None))))
    assert len(subs) == 2 and {v: w for v, w in traj["khao_sat"]["giao"]["de_lai"]}["G"].startswith("có tệp phải xử lý bằng script") and "K" not in traj["khao_sat"]["giao"]["xong"]
    # Bảng số liệu xét chung thì để script tính.
    _, traj, subs = await giao("\n".join((viec("A", [4]), viec("B", [3]), viec("S", [2]))))
    assert len(subs) == 2 and "script" in dict(traj["khao_sat"]["giao"]["de_lai"])["S"]
    # Quy định bị xếp nhầm vào CAN_DOC thì sub-agent vẫn nhận được.
    # Quy định không đưa đủ thì không giao.
    ix = muc_luc.FileIndex([{"dau": "", "chu": "", "doan": "x", "chon": "CAN_DOC", **m} for m in MUC], 6)
    ix.jobs = khao_sat.parse_jobs(viec("A", [3]) + viec("B", [4]), 6)
    ix.entries[QC].update(chon="QUY_DINH", text="q", thieu_trang=False)
    assert len(khao_sat.plan(ix)[0]) == 2
    ix.entries[QC].update(chon="CAN_DOC", quy_dinh=True)
    assert khao_sat.plan(ix)[2] == f"[{QC}]\nq"
    ix.entries[QC]["thieu_trang"] = True
    assert khao_sat.plan(ix)[0] == [] and "quy định quá dài hoặc chưa đọc hết" in khao_sat.plan(ix)[1][0][1]
    assert khao_sat.parse_jobs('{"viec": "x", "hoi": ""}' + viec("y", [9, 2], cot=["tep"]), 6)[0] | {} == {**khao_sat.parse_jobs(viec("y", [2], cot=[]), 6)[0]}
    p = khao_sat.parse_jobs("".join(viec("A", [n], hoi=f"Tệp {n} có gì?", moi_tep=True) for n in (2, 3, 5)) + viec("B", ["1-3", 6, "5–99"]), 6)
    assert [(j["viec"], j["tep"]) for j in p] == [("A", [2, 3, 5]), ("B", [1, 2, 3, 6, 5])], p
    # Tệp nằm trong hai việc hỏi từng tệp thì chỉ đọc một lần, trả lời cả hai câu; việc phụ thuộc giữ nguyên.
    p = khao_sat.parse_jobs(viec("A", [2, 3, 4], moi_tep=True) + viec("Anh", [4, 5], moi_tep=True, cot=["dau"]) + viec("T", [2, 4], doc_lap=False), 6)
    assert [(j["viec"], j["tep"], j["cot"]) for j in p] == [("A", [2, 3], ["loai"]), ("A + Anh", [4], ["loai", "dau"]), ("Anh", [5], ["dau"]), ("T", [2, 4], ["loai"])] and "Hỏi A?" in p[1]["hoi"] and "Hỏi Anh?" in p[1]["hoi"], p
    # Đã giao việc mà nửa thời gian chưa có tệp đầu ra thì nhắc ghi ngay, một lần.
    cu, loop.SCREEN_OUTPUT_INTERIM_AT_SEC = loop.SCREEN_OUTPUT_INTERIM_AT_SEC, 0.0
    goc, loop.missing_outputs = loop.missing_outputs, thieu
    try:
        await giao("\n".join((viec("A", [2, 4]), viec("B", [3]))))
        assert sum("ghi ngay đủ mọi tệp đầu ra" in str(m["content"]) for m in Gateway.reqs[-1]["messages"] if m["role"] == "user") == 1
    finally:
        loop.SCREEN_OUTPUT_INTERIM_AT_SEC, loop.missing_outputs = cu, goc
    print("PASS: giao_viec")


async def test_duong_lui():
    """Suy luận bị cắt hoặc rỗng thì hỏi lại không suy luận; không việc nào độc lập dù nhiều tệp thì hỏi lại một lần, nói rõ chỗ cần xem."""
    phu_thuoc = viec("P", [3, 4], doc_lap=False)
    for hong, lan, xem_lai, ra in ((reply("", finish="length"), 2, 0, ["A", "B"]), (reply("[]"), 2, 1, ["A", "B"]), (reply(phu_thuoc), 2, 1, ["A", "B"]), (reply(viec("A", [3])), 1, 0, ["A"])):
        nhac = []
        dem = []
        def sub(k, text):
            if LOAI(text) == "tach":
                dem.append(1)
                nhac.append("# Xem lại" in text)
                return hong if len(dem) == 1 else reply(viec("A", [3]) + viec("B", [4]))
            return mac_dinh(k, text)
        _, traj, _ = await run(sub)
        assert len(dem) == lan and sum(nhac) == xem_lai and [v["viec"] for v in traj["khao_sat"]["viec"]] == ra, (dem, traj["khao_sat"]["viec"])
    print("PASS: duong_lui")


async def test_chia_doc_bo_qua():
    # Giao cả thư mục thì không gửi tệp BO_QUA; nêu đích danh thì vẫn đọc.
    pool = khao_sat_pool()
    r = subagent.SubReader("đề", "t/v-flash")
    r.skip = {"/app/chia_se/t2.txt"}
    for paths, so in ((["/app/chia_se"], 7), (["/app/chia_se", "/app/chia_se/t2.txt"], 8)):
        Gateway.subs, Gateway.sub = [], ts.tra_du
        async with pool["client"]() as client:
            out = await r.run({**ts.GOI, "paths": paths}, ts.Env(n=8), time.monotonic() + 500, client=client, pool=pool["pool"], trajectory=pool["traj"], doc_cache={})
        assert f"đã đọc {so}/{so} tệp" in out and ("Không giao 1 tệp" in out) == (so == 7), out
    print("PASS: chia_doc_bo_qua")


def khao_sat_pool():
    from harness.llm import ModelPool, make_client
    from harness.trajectory import TrajectoryLogger
    return {"client": lambda: make_client(api_key="k", base_url=ts.URL), "pool": ModelPool(["t/v-flash"]), "traj": TrajectoryLogger(Path(tempfile.mkdtemp()), "a", "1")}


def test_giu_tron_tep():
    trang = lambda **n: [(t, p, f"{t}{p}.png") for t, k in n.items() for p in range(1, k + 1)]
    gom = lambda **n: [[(t, p) for t, p, _ in b] for b in documents._pack_pages(trang(**n))]
    dem = lambda b: {t: sum(x == t for x, _ in b) for t in dict.fromkeys(t for t, _ in b)}
    assert [dem(b) for b in gom(a=4, b=4, c=4)] == [{"a": 4, "b": 4}, {"c": 4}]  # trước đây tệp c bị xẻ 2 trang và 2 trang
    assert [dem(b) for b in gom(a=6, b=7, c=3)] == [{"a": 6, "c": 3}, {"b": 7}]
    assert [dem(b) for b in gom(a=23, b=2)] == [{"a": 10}, {"a": 10}, {"a": 3, "b": 2}]  # chỉ tệp dài mới bị tách
    assert gom(a=23)[2] == [("a", 21), ("a", 22), ("a", 23)]
    ds = trang(a=9, b=8, c=1, d=12, e=5)
    assert sorted(x for b in documents._pack_pages(ds) for x in b) == sorted(ds) and all(len(b) <= 10 for b in documents._pack_pages(ds))
    assert documents._split_point(trang(a=2, b=6)) == 2 and documents._split_point(trang(a=3, b=3, c=3)) == 3 and documents._split_point(trang(a=5)) == 2
    print("PASS: giu_tron_tep")


async def main():
    test_giu_tron_tep()
    for t in (test_thu_tu, test_khong_bo_nham, test_cong_tac, test_giao_viec, test_duong_lui, test_chia_doc_bo_qua):
        await t()


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ts.URL = f"http://127.0.0.1:{srv.server_port}/v1"
    asyncio.run(main())
