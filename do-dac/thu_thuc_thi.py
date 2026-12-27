"""Chạy trọn các bước của bài chỉ có tệp (d2, d3, d4) trong container thật của BTC, chấm từng ô theo gold.json.

    kit/.venv/Scripts/python.exe do-dac/thu_thuc_thi.py d2 d3 d4 --lan 2

Dùng memory và plan đã lưu (chạy thu_plan.py trước); chưa hỏi đơn vị suy luận. Cần Docker và image track2-env-base.
Mỗi lượt để lại trajectory.json và tệp kết quả ở do-dac/xem/thuc_thi/<bài>_<lần>/. Container không có mạng, xóa khi xong.
"""
import argparse, asyncio, json, pickle, re, shutil, time
from pathlib import Path
from types import SimpleNamespace as NS

from thu_memory import GOC, RA, TEN, Pool, khoa, make_client
from thu_suy_luan import cham
from harness import verify
from harness.bon_don_vi import plan as pl, thuc_thi as tt
from harness.trajectory import TrajectoryLogger

LUU = GOC / "do-dac" / "xem" / "thuc_thi"


async def docker(*a, het=60):
    p = await asyncio.create_subprocess_exec("docker", *map(str, a), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    try:
        ra, _ = await asyncio.wait_for(p.communicate(), het)
    except asyncio.TimeoutError:
        p.kill()
        raise
    return p.returncode, ra.decode("utf-8", "replace")


class Hop:
    """Container của một lượt, cùng giao diện với environment của Harbor (stderr gộp vào stdout)."""

    async def mo(self, bai):
        dockerfile = (bai / "environment" / "Dockerfile").read_text(encoding="utf-8")
        anh = re.search(r"^FROM (\S+)", dockerfile, re.M)[1]
        ma, ra = await docker("run", "-d", "--rm", "--pull", "never", "--network", "none", "--memory", "1g", "--cpus", "2", anh, "sleep", "400")
        assert ma == 0, ra
        self.id = ra.strip().splitlines()[-1]
        await docker("exec", self.id, "mkdir", "-p", "/app/output", "/tmp/cong_cu")
        for a, b in re.findall(r"^COPY\s+(\S+)\s+(/app/\S*)", dockerfile, re.M):
            await docker("exec", self.id, "mkdir", "-p", b)
            await docker("cp", f"{bai / 'environment' / a}/.", f"{self.id}:{b}")
        for t in ("doc.py", "thu_vien.zip"):
            await self.upload_file(GOC / "kit/harness/cong_cu" / t, f"/tmp/cong_cu/{t}")
        return self

    async def exec(self, lenh, timeout_sec=60, **kw):
        ma, ra = await docker("exec", self.id, "timeout", timeout_sec, "bash", "-c", lenh, het=timeout_sec + 10)
        return NS(return_code=ma, stdout=ra, stderr="")

    async def upload_file(self, a, b):
        await docker("cp", a, f"{self.id}:{b}")

    async def download_file(self, a, b):
        ma, ra = await docker("cp", f"{self.id}:{a}", b)
        if ma:
            raise FileNotFoundError(ra.strip())

    async def dong(self):
        await docker("rm", "-f", self.id)


async def mot(ten, lan, client, pool, cho):
    async with cho:
        bai = next((GOC / "kit/tasks/examples").glob(ten + ".*"))
        de = (bai / "instruction.md").read_text(encoding="utf-8")
        plan = pl.Plan([pl.Buoc(**b) for b in json.loads((GOC / f"do-dac/xem/plan/{ten}_1.json").read_text(encoding="utf-8"))["buoc"]])
        mem = pickle.loads((RA / f"{ten}.pkl").read_bytes())
        ra = LUU / f"{ten}_{lan}"
        shutil.rmtree(ra, ignore_errors=True)
        ra.mkdir(parents=True)
        log = TrajectoryLogger(ra, "thuc_thi", "0")
        hop = await Hop().mo(bai)
        try:
            t0 = time.monotonic()
            han = t0 + 240
            dau = await verify.snapshot(hop, de, han)
            bcs = []
            for b in plan.buoc:
                bcs.append(await tt.lam_buoc(mem, plan, b, de=de, environment=hop, client=client, pool=pool, model=TEN + "v-swift", model_chon=TEN + "v-flash", trajectory=log, deadline=han, dau_vao=dau))
                if bcs[-1].trang_thai != "xong":
                    break
            giay = time.monotonic() - t0
            await docker("cp", f"{hop.id}:/app/output", ra)
        finally:
            await hop.dong()
            log.close()
        (ra / "app").mkdir()
        shutil.move(str(ra / "output"), str(ra / "app/output"))
        dung, tong, sai = cham(ten, ra / "app")
        print(f"{ten} lần {lan}: {dung}/{tong}{f', thừa hoặc sai {len(sai)}' if sai else ''} | {giay:.0f} s, token {log.total_input_tokens}/{log.total_output_tokens} | " + "; ".join(f"{b.buoc} {b.trang_thai} {b.luot} lượt{' KIỂM: ' + str(b.loi_kiem) if b.loi_kiem else ''}" for b in bcs), flush=True)
        for x in sai[:4]:
            print("     ", x[:160], flush=True)


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("bai", nargs="+")
    p.add_argument("--lan", type=int, default=1)
    p.add_argument("--cung-luc", type=int, default=3)
    a = p.parse_args()
    pool = Pool([TEN + "v-swift", TEN + "v-flash"])
    cho = asyncio.Semaphore(a.cung_luc)
    async with make_client(api_key=khoa(), base_url="https://api.genai.vnpt.vn/llm/v1") as client:
        kq = await asyncio.gather(*(mot(t, i, client, pool, cho) for i in range(1, a.lan + 1) for t in a.bai), return_exceptions=True)
    for e in kq:
        if isinstance(e, BaseException):
            print("HỎNG:", type(e).__name__, str(e)[:300])
    print("cổng:", [(x["sec"], x["model"][-7:], x["event"]) for x in pool.log])


asyncio.run(main())
