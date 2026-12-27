"""So các mức suy luận trên bước tính của bài chỉ có tệp (d2, d3, d4), chấm theo gold.json.

    kit/.venv/Scripts/python.exe do-dac/thu_suy_luan.py d3 --muc bo_qua tat thap vua --lan 2

Đơn vị suy luận ra chỉ dẫn -> v-swift (tắt suy luận) viết một script theo chỉ dẫn -> chạy, chấm từng ô. Script lỗi
thì được sửa một lần. Dùng plan ở do-dac/xem/plan/<bài>_1.json và memory ở do-dac/xem/memory/<bài>.pkl (chạy thu_plan.py trước).
Script do model viết chạy trên máy này: chỉ được import thư viện trong CHO_PHEP, trong thư mục tạm, không có key trong môi trường.
"""
import argparse, ast, asyncio, csv, json, os, pickle, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

from thu_memory import GOC, RA, TEN, Env, Log, Pool, khoa, make_client
from harness.bon_don_vi import plan as pl, suy_luan as sl

LUU = GOC / "do-dac" / "xem" / "suy_luan"
CHO_PHEP = {"csv", "json", "re", "unicodedata", "datetime", "collections", "itertools", "openpyxl", "os", "pathlib", "math", "sys", "io", "copy", "calendar", "typing", "functools", "string", "codecs", "decimal"}
CAM = {"system", "popen", "unlink", "rmdir", "removedirs", "chmod", "kill", "startfile", "environ", "getenv", "eval", "exec", "compile", "__import__", "input", "breakpoint", "symlink", "link", "home", "expanduser", "modules"}

THUC_THI = """Bạn là người thực thi. Viết một script Python làm trọn bước dưới đây, theo đúng chỉ dẫn. Không tự đổi quyết định.

## Bước
{buoc}

## Chỉ dẫn
{chi_dan}

## Môi trường
{moi_truong}

{goi}

Chỉ dùng thư viện chuẩn và openpyxl, không gọi lệnh hệ thống, không xóa tệp. Trả về đúng một khối ```python."""


def kiem_an_toan(ma: str) -> str | None:
    try:
        cay = ast.parse(ma)
    except SyntaxError as e:
        return f"SyntaxError: {e}"
    for n in ast.walk(cay):
        ten = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
        if la := [t for t in ten if t.split(".")[0] not in CHO_PHEP]:
            return f"không được import {', '.join(la)}"
        goi = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
        if goi in CAM or (isinstance(goi, str) and goi.startswith("__") and goi not in ("__name__", "__file__")):
            return f"không được dùng {goi}"
        if goi == "remove" and isinstance(getattr(n, "value", None), ast.Name) and n.value.id == "os":
            return "không được xóa tệp"
        if isinstance(n, ast.ImportFrom) and any(a.name in CAM for a in n.names):
            return "import tên bị cấm"
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and (".." in n.value and "/" in n.value or re.match(r"[A-Za-z]:[\\/]|~|/(?!app|tmp|n)\w+/", n.value)):
            return f"đường dẫn ngoài /app và /tmp: {n.value[:60]!r}"
    return None


def chay(ma: str, goc: Path) -> str | None:
    """Trả về lỗi, hoặc None nếu chạy xong."""
    if loi := kiem_an_toan(ma):
        return loi
    ma = re.sub(r"(?<![\w.])/(app|tmp)(?=[/'\"\s])", lambda m: f"{goc.as_posix()}/{m[1]}", ma)
    (goc / "s.py").write_text(ma, encoding="utf-8")
    env = {"PYTHONUTF8": "1", "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        r = subprocess.run([sys.executable, "s.py"], cwd=goc, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    except subprocess.TimeoutExpired:
        return "quá 30 giây"
    return (r.stderr or "lỗi không rõ")[-1500:] if r.returncode else None


def xem(goc: Path) -> str:
    """Phần đầu các tệp kết quả, như thực thi sẽ thấy khi mở ra."""
    ra = []
    for p in sorted((goc / "app/output").iterdir()):
        if p.suffix == ".xlsx":
            import openpyxl
            chu = "\n".join(" | ".join("" if v is None else str(v) for v in r) for r in openpyxl.load_workbook(p).worksheets[0].iter_rows(values_only=True))
        else:
            chu = p.read_text(encoding="utf-8", errors="replace")
        ra.append(f"--- /app/output/{p.name}\n{chu[:1500]}")
    return "\n".join(ra) or "(không có tệp nào trong /app/output)"


def cham(ten: str, app: Path) -> tuple[int, int, list[str]]:
    """(đúng, tổng, chỗ sai), từng ô so với đáp án."""
    gold = json.loads(next((GOC / "kit/tasks/examples").glob(ten + ".*")).joinpath("tests/gold.json").read_text(encoding="utf-8"))
    mong, co = {}, {}
    try:
        if ten == "d2":
            import openpyxl
            mong = next(iter(gold["groups"]))["cells"]
            ws = openpyxl.load_workbook(app / "output/data.xlsx")["Sheet1"]
            co = {k: ws[k.split("!")[1]].value for k in mong}
        elif ten == "d4":
            mong = {k: str(v) for k, v in gold["truong"].items()}
            co = {r["truong"]: r["gia_tri"] for r in csv.DictReader((app / "output/ket_qua.csv").open(encoding="utf-8-sig", newline=""))}
        else:
            for m, r in gold["expected_rows"].items():
                mong |= {f"{m}.{k}": v for k, v in r.items()}
            d = gold["dropped"]
            mong |= {f"loại {k}": v["ly_do"] for k, v in (d.items() if isinstance(d, dict) else ((f"{x['nguon']}:{x['dong']}", x) for x in d))}
            for r in csv.DictReader((app / "output/data_import.csv").open(encoding="utf-8-sig", newline="")):
                co |= {f"{r.get('ma_kh')}.{k}": v for k, v in r.items()}
            co |= {f"loại {x['nguon']}:{x['dong']}": x["ly_do"] for x in json.loads((app / "output/answer.json").read_text(encoding="utf-8"))["dong_loai"]}
    except Exception as e:
        co.setdefault("lỗi đọc kết quả", f"{type(e).__name__}: {e}"[:120])
    sai = [f"{k}: {co.get(k)!r} (đúng {v!r})" for k, v in mong.items() if co.get(k) != v] + [f"thừa {k}: {v!r}" for k, v in co.items() if k not in mong]
    return sum(co.get(k) == v for k, v in mong.items()), len(mong), sai


async def mot_luot(ten, muc, lan, client, pool, goc_chu):
    bai = next((GOC / "kit/tasks/examples").glob(ten + ".*"))
    d = json.loads((GOC / f"do-dac/xem/plan/{ten}_1.json").read_text(encoding="utf-8"))
    plan = pl.Plan([pl.Buoc(**b) for b in d["buoc"]])
    buoc = plan.buoc[-1]
    mem = pickle.loads((RA / f"{ten}.pkl").read_bytes())
    log_sl, log_tt = Log(), Log()
    chung = {"client": client, "pool": pool, "deadline": time.monotonic() + 200}
    with tempfile.TemporaryDirectory() as tam:
        goc = Path(tam)
        (goc / "tmp/goc").mkdir(parents=True)
        Env(bai, goc / "app")
        (goc / "app/output").mkdir(exist_ok=True)
        for ma, chu in goc_chu.items():
            (goc / f"tmp/goc/{ma}.txt").write_text(chu, encoding="utf-8")
        moi_truong = "Python 3, openpyxl. " + (f"Chữ của tài liệu PDF đã tách sẵn: {', '.join(f'{mem.nguon[m].ten} -> /tmp/goc/{m}.txt' for m in goc_chu)}." if goc_chu else "")
        t0 = time.monotonic()
        cd = await sl.giai_buoc(mem, plan, buoc, model=TEN + "v-pro", model_chon=TEN + "v-flash", muc=muc, moi_truong=moi_truong, trajectory=log_sl, **chung)
        giay = time.monotonic() - t0
        goi = await mem.chon_goi(can_biet=buoc.can_biet, can_du_lieu=sl.ma_can(mem, plan, buoc), model=TEN + "v-flash", **chung)
        tin = [{"role": "user", "content": THUC_THI.format(buoc=sl.in_buoc(buoc), chi_dan=cd.chu() if cd else "(không có, tự làm theo bước và quy định)", moi_truong=moi_truong, goi=goi.chu)}]
        loi = ma = ""
        for sua in range(4):
            res = await goi_chu(client, pool, tin, log_tt, chung["deadline"])
            m = re.search(r"```(?:python)?\n(.*?)```", res, re.S)
            ma = m[1] if m else res
            if m is None and sua and not loi:
                break  # đã xem kết quả và báo xong
            loi = await asyncio.to_thread(chay, ma, goc)
            tiep = f"Script lỗi:\n{loi}\nTrả về lại toàn bộ script đã sửa." if loi else f"Script chạy xong. Kết quả:\n{xem(goc)}\n\nĐối chiếu với quy định và phần kiểm. Đúng thì chỉ trả lời XONG, không kèm code. Sai hoặc bất thường thì tìm nguyên nhân và trả về lại toàn bộ script đã sửa."
            tin += [{"role": "assistant", "content": res}, {"role": "user", "content": tiep}]
        dung, tong, sai = cham(ten, goc / "app")
    LUU.mkdir(parents=True, exist_ok=True)
    (LUU / f"{ten}_{muc}_{lan}.md").write_text(f"# {ten} {muc} {lan}: {dung}/{tong}\nlỗi: {loi}\n\n" + "\n".join(sai) + f"\n\n## Chỉ dẫn\n{cd.chu() if cd else '-'}\n\n## Script\n```python\n{ma}\n```\n", encoding="utf-8")
    return {"bai": ten, "muc": muc, "dung": dung, "tong": tong, "sua": sua, "loi": loi[-120:] if loi else "", "sai": sai, "giay": giay, "sl": (log_sl.luot, log_sl.vao, log_sl.ra), "tt": (log_tt.vao, log_tt.ra), "hong": muc != "bo_qua" and cd is None}


async def goi_chu(client, pool, tin, log, deadline):
    import openai
    while True:
        try:
            res = await pool.send(client, TEN + "v-swift", deadline=deadline, messages=tin, temperature=0.1, max_tokens=8000)
            log.record_response(response=res)
            return res.choices[0].message.content or ""
        except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError):
            if time.monotonic() + 12 > deadline:
                return ""
            await asyncio.sleep(12)


def chu_pdf(ten):
    """Chữ gốc của các PDF trong bài, theo mã nguồn của memory."""
    mem = pickle.loads((RA / f"{ten}.pkl").read_bytes())
    bai = next((GOC / "kit/tasks/examples").glob(ten + ".*"))
    with tempfile.TemporaryDirectory() as d:
        Env(bai, Path(d))
        r = subprocess.run([sys.executable, "-B", str(GOC / "kit/harness/bon_don_vi/quet.py"), d, "--nhu", "/app"], capture_output=True, encoding="utf-8")
    trang = {t["duong_dan"]: "\n".join(t["trang"]) for t in json.loads(r.stdout)["tep"] if t["loai"] == "pdf"}
    return {n.ma: trang[n.ten] for n in mem.nguon.values() if n.ten in trang}


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("bai", nargs="+")
    p.add_argument("--muc", nargs="+", default=["bo_qua", "tat", "thap", "vua"])
    p.add_argument("--lan", type=int, default=2)
    a = p.parse_args()
    pool = Pool([TEN + "v-pro"])
    async with make_client(api_key=khoa(), base_url="https://api.genai.vnpt.vn/llm/v1") as client:
        cho = asyncio.Semaphore(3)  # cả đội chung 20 lượt mỗi phút

        async def giu(*x):
            async with cho:
                return await mot_luot(*x)

        kq = await asyncio.gather(*(giu(t, m, i, client, pool, chu) for t in a.bai for chu in [chu_pdf(t)] for m in a.muc for i in range(1, a.lan + 1)))
    for t in a.bai:
        for m in a.muc:
            r = [x for x in kq if x["bai"] == t and x["muc"] == m]
            print(f"{t} {m:7} đúng {', '.join(f'{x['dung']}/{x['tong']}' for x in r)} | suy luận {sum(x['giay'] for x in r) / len(r):.0f} s, token vào/ra {sum(x['sl'][1] for x in r) // len(r)}/{sum(x['sl'][2] for x in r) // len(r)} | thực thi ra {sum(x['tt'][1] for x in r) // len(r)}, sửa script {sum(x['sua'] for x in r)} lần{' | HỎNG ' + str(sum(x['hong'] for x in r)) if any(x['hong'] for x in r) else ''}")
            for x in r:
                if x["sai"]:
                    print("    sai:", "; ".join(x["sai"][:4]), f"(+{len(x['sai']) - 4})" if len(x["sai"]) > 4 else "", "| lỗi:" + x["loi"].replace("\n", " ") if x["loi"] else "")
    print("cổng:", [(x["sec"], x["model"][-7:], x["event"]) for x in pool.log])


if __name__ == "__main__":
    asyncio.run(main())
