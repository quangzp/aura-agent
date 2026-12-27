"""So các mức suy luận trên một quyết định thuần suy luận: phiếu hiệu chỉnh nào còn hiệu lực, ô nào thành giá trị gì.

    kit/.venv/Scripts/python.exe do-dac/thu_muc.py --bo 4 --muc tat thap vua

Quy chế lấy nguyên văn từ memory của d3; sổ duyệt và phiếu sinh ngẫu nhiên theo hạt giống cố định, đáp án do code tính.
"""
import argparse, asyncio, pickle, random, re, time

from thu_memory import RA, TEN, Log, Pool, khoa, make_client
from harness.bon_don_vi import memory as mm, plan as pl, suy_luan as sl

CHOT = "2026-08-09"


def sinh(hat: int):
    r = random.Random(hat)
    phieu, so = [], []
    cap = [(c, s) for c in ("HOI_SO", "CN-BAC", "CN-NAM") for s in r.sample(["777", "839", "512"], 2)]
    for cn, sp in cap:
        for ban in r.sample([1, 2, 3], r.choice([1, 2, 2])):
            for _ in range(r.choice([1, 1, 2])):
                phieu.append((cn, sp, ban, f"KH-10{r.randint(1, 3)}", r.choice(["nhom", "don_vi"]), r.choice("ABCDEFGH") + str(r.randint(10, 99))))
    phieu = list({(p[0], p[1], p[2], p[3], p[4]): p for p in phieu}.values())
    stt = r.sample(range(980, 1030), 14)
    for cn, sp in cap:
        bans = sorted({p[2] for p in phieu if p[:2] == (cn, sp)})
        for _ in range(2):
            tv = r.choice(["DUYET", "DUYET", "DUYET", "RUT"])
            so.append((stt.pop(), r.choice(["2026-08-07", "2026-08-09", "2026-08-10"]) if r.random() < 0.5 else "2026-08-08", r.choice(["2026-08-08", "2026-08-09", "2026-08-10"]), cn, sp, r.choice(bans) if tv == "DUYET" else "", tv))
    r.shuffle(so)
    r.shuffle(phieu)
    cuoi = {}
    for e in so:
        if e[1] <= CHOT and e[2] <= CHOT and e[0] > cuoi.get(e[3:5], (0,))[0]:
            cuoi[e[3:5]] = e
    dung = {}
    for e in sorted((e for e in cuoi.values() if e[6] == "DUYET"), key=lambda e: (e[3] == "HOI_SO", e[0])):
        for p in phieu:
            if p[:3] == (e[3], e[4], e[5]):
                dung[f"{p[3]}.{p[4]}"] = p[5]
    return phieu, so, dung


def bang(ten, cot, dong):
    return f"Tệp /app/files/{ten}; {len(dong)} dòng dữ liệu; tiêu đề ở dòng 1\n" + "\n".join(" | ".join(map(str, d)) for d in [("dòng", *cot), *((i, *d) for i, d in enumerate(dong, 2))])


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bo", type=int, default=4)
    p.add_argument("--tu", type=int, default=1)
    p.add_argument("--muc", nargs="+", default=["tat", "thap", "vua"])
    p.add_argument("--han", type=int, default=150, help="giây tối đa cho một lần hỏi")
    a = p.parse_args()
    goc = pickle.loads((RA / "d3.pkl").read_bytes())
    quy_che = [m for m in goc.muc.values() if goc.nguon[m.nguon].ten.endswith("quy_che_chot_so.pdf")]
    pool, cho = Pool([TEN + "v-pro"]), asyncio.Semaphore(3)

    async def mot(client, hat, muc):
        phieu, so, dung = sinh(hat)
        mem = mm.Memory()
        n = mem.them_nguon("/app/files/quy_che_chot_so.pdf", "pdf")
        for m in quy_che:
            mem.them_muc(m.loai, n.ma, m.mo_ta, m.nguyen_van)
        mem.them_muc("du_lieu", mem.them_nguon("/app/files/phieu_hieu_chinh.csv", "bảng").ma, "phiếu", bang("phieu_hieu_chinh.csv", ("chi_nhanh", "so_phieu", "ban", "ma_kh", "truong", "gia_tri"), phieu))
        mem.them_muc("du_lieu", mem.them_nguon("/app/files/so_duyet.csv", "bảng").ma, "sổ duyệt", bang("so_duyet.csv", ("stt_so", "ghi_so", "hieu_luc", "chi_nhanh", "so_phieu", "ban", "tac_vu"), so))
        b = pl.Buoc("B1", "Bảng nhỏ nên kết luận luôn, không cần script: sau khi áp mọi phiếu còn hiệu lực, ô nào bị sửa và giá trị cuối cùng là gì. Mọi khách đều có trong dữ liệu nguồn. Trong `quyet_dinh`, mỗi ô bị sửa ghi đúng một dòng dạng `KH-101.nhom=A10`, không ghi giá trị đã bị ghi đè.", "tinh")
        log = Log()
        async with cho:
            t0 = time.monotonic()
            cd = await sl.giai_buoc(mem, pl.Plan([b]), b, client=client, pool=pool, model=TEN + "v-pro", model_chon=TEN + "v-flash", muc=muc, deadline=t0 + a.han, trajectory=log)
        co = dict(re.findall(r"(KH-\d+\.\w+)\s*=\s*([A-H]\d\d)", "\n".join(cd.quyet_dinh))) if cd else {}
        print(f"  bộ {hat} {muc}: {'ĐÚNG' if co == dung else 'sai'} {time.monotonic() - t0:.0f} s, {log.luot} lượt, ra {log.ra}, mức thật {cd.muc if cd else 'HỎNG'}, cổng {[x['event'] for x in pool.log]}", flush=True)
        return hat, muc, co == dung, sum(co.get(k) == v for k, v in dung.items()), len(dung), len(set(co) - set(dung)), time.monotonic() - t0, log, cd.muc if cd else "HỎNG"

    async with make_client(api_key=khoa(), base_url="https://api.genai.vnpt.vn/llm/v1") as client:
        kq = await asyncio.gather(*(mot(client, h, m) for h in range(a.tu, a.tu + a.bo) for m in a.muc))
    for m in a.muc:
        r = [k for k in kq if k[1] == m]
        print(f"{m:5} đúng hẳn {sum(k[2] for k in r)}/{len(r)} bộ, ô đúng {sum(k[3] for k in r)}/{sum(k[4] for k in r)}, ô thừa {sum(k[5] for k in r)}; {sorted(round(k[6]) for k in r)} s; token ra {[k[7].ra for k in r]}; mức thật {[k[8] for k in r]}")
    print("cổng:", [(x["sec"], x["event"]) for x in pool.log])


if __name__ == "__main__":
    asyncio.run(main())
