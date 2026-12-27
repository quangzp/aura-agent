"""Sinh plan thật (gọi gateway) cho 6 bài mẫu để đọc tay; không thực thi.

    kit/.venv/Scripts/python.exe do-dac/thu_plan.py [d1 d3 ...] [--lan 2] [--dung-lai]

Memory của từng bài được giữ ở do-dac/xem/memory/<bài>.pkl để không bóc tách lại; --dung-lai thì dựng mới.
Plan lưu ở do-dac/xem/plan/<bài>_<lần>.json.
"""
import argparse, asyncio, pickle, tempfile, time
from pathlib import Path

from thu_memory import GOC, PHAI_CO, RA, TEN, Env, Log, Pool, khoa, make_client, mm
from harness.bon_don_vi import plan as pl

RA_PLAN = GOC / "do-dac" / "xem" / "plan"


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("bai", nargs="*")
    p.add_argument("--lan", type=int, default=1)
    p.add_argument("--dung-lai", action="store_true")
    a = p.parse_args()
    ten = a.bai or list(PHAI_CO)
    pool = Pool([TEN + "v-flash", TEN + "v-swift"])
    RA_PLAN.mkdir(parents=True, exist_ok=True)
    RA.mkdir(parents=True, exist_ok=True)
    async with make_client(api_key=khoa(), base_url="https://api.genai.vnpt.vn/llm/v1") as client:
        async def nap(t):
            bai = next((GOC / "kit/tasks/examples").glob(t + ".*"))
            de = (bai / "instruction.md").read_text(encoding="utf-8")
            tep = RA / f"{t}.pkl"
            if a.dung_lai or not tep.exists():
                with tempfile.TemporaryDirectory() as d:
                    mem = await mm.dung_memory(Env(bai, Path(d)), de, client=client, pool=pool, model=TEN + "v-flash", trajectory=Log(), deadline=time.monotonic() + 150)
                tep.write_bytes(pickle.dumps(mem))
            return de, pickle.loads(tep.read_bytes())

        async def mot(t, lan, de, mem):
            log, t0 = Log(), time.monotonic()
            plan = await pl.soan_plan(client, pool=pool, model=TEN + "v-swift", de=de, mem=mem, deadline=t0 + 120, trajectory=log)
            (RA_PLAN / f"{t}_{lan}.json").write_text(plan.json(), encoding="utf-8")
            return t, lan, plan, log, time.monotonic() - t0

        du = dict(zip(ten, await asyncio.gather(*(nap(t) for t in ten))))
        kq = await asyncio.gather(*(mot(t, i, *du[t]) for t in ten for i in range(1, a.lan + 1)))
    for t, lan, plan, log, giay in kq:
        print(f"\n=== {t} lần {lan}: {len(plan.buoc)} bước, {log.luot} lượt gọi, {giay:.0f} s, token {log.vao}/{log.ra}{', DỰ PHÒNG' if plan.du_phong else ''}")
        for x in plan.loi:
            print("  LỖI:", x)
        if plan.gan_them:
            print("  code gắn thêm:", ", ".join(plan.gan_them))
        for b in plan.buoc:
            print(f"  {b.id} [{b.loai}, {b.muc_suy_luan}{', nguồn ' + ','.join(b.nguon) if b.loai == 'doc' else ''}] <- {','.join(b.phu_thuoc) or '-'}: {b.muc_tieu}\n      mức vì: {b.ly_do_muc} | tệp: {', '.join(b.tep) or '-'}{f' ({b.so_muc} mục)' if b.so_muc is not None else ''} | kiểm: {b.kiem}" + (f"\n      giả định: {'; '.join(b.gia_dinh)}" if b.gia_dinh else ""))
    print("\ncổng:", [(x["model"][-7:], x["event"]) for x in pool.log])


asyncio.run(main())
