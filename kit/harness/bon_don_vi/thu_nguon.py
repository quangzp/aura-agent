"""Thu đủ nguồn: code tải mọi thứ đọc được trong phần mềm web vào memory ngay từ đầu bài.

Không trông vào việc model nhớ mở từng thư, từng tệp kèm rồi nhớ ghi lại: nguồn nào cũng có tên trong memory, chưa đọc được thì nói rõ.
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..tools import _PYTHONPATH
from .memory import chep_nhieu

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory

DU_LIEU = "/tmp/du_lieu"
BANG_XET = "/tmp/bang_xet.json"  # quyết định của bước tính: `viec` phải làm và `ket_luan` phải nộp
GIAY_TAI = 75.0
# Bản scan và ảnh kèm theo: quá số này thì để thực thi tự đọc cái cần, không chép chữ trước. Tệp chép chung nhiều trang một request nên vẫn rẻ.
MAX_CHEP = 60
# Bài có phần mềm: memory gồm cả dữ liệu đã tải, đưa thừa vẫn rẻ hơn mở lại từng trang.
TRAN_NHO_WEB, TRAN_GOI_WEB = 14_000, 18_000
TRAN_CHU_TEP = 6_000
_CONG_CU = Path(__file__).resolve().parents[1] / "cong_cu"


def dia_chi(de: str) -> list[str]:
    """Địa chỉ web trong đề; bài màn hình thì không tải."""
    return [] if "DISPLAY=:" in de else list(dict.fromkeys(re.findall(r"https?://[\w.:/-]*[\w/]", de)))


async def chay(environment: BaseEnvironment, lenh: str, giay: float) -> str:
    r = await environment.exec(f"bash -c {shlex.quote(_PYTHONPATH + lenh)}", timeout_sec=max(1, int(giay)))
    if r.return_code != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[-600:])
    return r.stdout or ""


async def tai(environment: BaseEnvironment, de: str, deadline: float) -> dict[str, Any] | None:
    """Chạy bộ tải trong container; None nếu bài không có web hoặc không lấy được gì."""
    url = dia_chi(de)
    giay = min(GIAY_TAI, deadline - time.monotonic() - 40)
    if not url or giay < 10:
        return None
    try:
        await environment.exec("mkdir -p /tmp/cong_cu", timeout_sec=10)
        for ten in ("co_ban.py", "trang.py", "doc.py", "thu_web.py", "ap_quy_tac.py", "ap_bang_xet.py", "doi_chieu.py"):
            await asyncio.wait_for(environment.upload_file(_CONG_CU / ten, f"/tmp/cong_cu/{ten}"), 20)
        ra = await chay(environment, f"python3 /tmp/cong_cu/thu_web.py {DU_LIEU} {giay:.0f} {' '.join(map(shlex.quote, url))}", giay + 35)
        kq = json.loads(ra.strip().splitlines()[-1])
    except Exception:
        return None
    return kq if kq["tap"] or kq["tep"] else None


async def doi_chieu(environment: BaseEnvironment, de: str, nop: list[str], deadline: float) -> dict[str, Any] | None:
    """Tải lại phần mềm rồi so với lúc đầu bài và với việc phải làm; None nếu không đủ giờ hoặc không so được."""
    giay = min(40.0, deadline - time.monotonic() - 45)
    if giay < 10:
        return None
    ts = json.dumps({"bang_xet": BANG_XET, "nop": nop}, ensure_ascii=False)
    try:
        ra = await chay(environment, f"python3 /tmp/cong_cu/doi_chieu.py {DU_LIEU} {DU_LIEU}_sau {giay:.0f} {' '.join(map(shlex.quote, dia_chi(de)))} <<'__TS__'\n{ts}\n__TS__", giay + 30)
        return json.loads(ra.rsplit("KQ.", 1)[1].strip().splitlines()[0])
    except Exception:
        return None


async def ghi_som(environment: BaseEnvironment, nop: list[str], deadline: float) -> list[str]:
    """Ghi ngay kết luận đã xét ra các tệp kết quả JSON chưa có, để hết giờ giữa chừng vẫn còn kết quả. Trả về các tệp đã ghi."""
    lenh = f"python3 - {shlex.quote(json.dumps(nop))} <<'__GHI__'\n{_GHI_SOM}\n__GHI__"
    try:
        return (await chay(environment, lenh, min(15, deadline - time.monotonic()))).split()
    except Exception:
        return []


_GHI_SOM = f"""
import json, os, sys
kl = json.load(open({BANG_XET!r}, encoding="utf-8")).get("ket_luan")
nop = json.loads(sys.argv[1])
for p in nop:
    x = kl.get(p) if isinstance(kl, dict) and p in kl else kl if len(nop) == 1 else None
    if x and p.endswith(".json") and not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        json.dump(x, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(p)
"""


async def ghi(
    mem: Memory, kq: dict[str, Any] | None, *, de: str, environment: BaseEnvironment, client: AsyncOpenAI, pool: ModelPool, model: str,
    trajectory: TrajectoryLogger, deadline: float,
) -> None:
    """Đưa những gì đã tải vào memory: từng tập, từng tệp kèm, và các mục dính tới mã đề nhắc."""
    web = [n for n in mem.nguon.values() if n.loai == "phần mềm web"]
    if kq is None or not web:
        return
    mem.da_tai, mem.thieu = True, list(kq["thieu"])
    mem.tran_nho = TRAN_NHO_WEB
    mem.tran_goi = {**mem.tran_goi, "thuc_thi": TRAN_GOI_WEB, "suy_luan": TRAN_GOI_WEB}
    trong = [t for t in kq["tep"] if not t["chu"] and t["duong_dan"].lower().endswith((".pdf", ".png", ".jpg", ".jpeg"))]
    if 0 < len(trong) <= MAX_CHEP:
        chep = await chep_nhieu(environment, f"{DU_LIEU}/tep", [t["duong_dan"] for t in trong], client=client, pool=pool, model=model, trajectory=trajectory, deadline=deadline)
        for t in trong:
            t["chu"], t["chep"] = chep.get(t["duong_dan"], ""), t["duong_dan"] in chep
    for t in kq["tep"]:
        cua = f"tệp kèm của {', '.join(t['cua'][:5])}" if t["cua"] else "tệp trên phần mềm"
        n = mem.them_nguon(t["duong_dan"], "tệp kèm", tom_tat=cua, trang_thai="đã đọc" if t["chu"] else "CHƯA CÓ CHỮ, mở tệp bằng read_document hoặc view_image khi cần", nghi_ngo="chữ chép từ ảnh, có thể sai" if t.get("chep") else "")
        if t["chu"]:
            chu = t["chu"] if len(t["chu"]) <= TRAN_CHU_TEP else f"{t['chu'][:TRAN_CHU_TEP]}\n[CÒN {len(t['chu']) - TRAN_CHU_TEP} KÝ TỰ, mở {t['duong_dan']} để đọc đủ]"
            mem.them_muc("du_lieu", n.ma, f"{t['duong_dan'].rsplit('/', 1)[-1]}, {cua}", f"{t['duong_dan']} ({cua}):\n{chu}")
    if dinh := await _dinh(mem, de, environment, deadline):
        mem.them_muc("du_lieu", web[0].ma, "Các mục trong phần mềm dính tới mã mà đề và chứng từ nhắc tới", dinh)
    for ten, t in kq["tap"].items():
        mem.them_muc("du_lieu", web[0].ma, f"Dữ liệu web `{ten}`: {t['so_muc']} mục, tệp {DU_LIEU}/{ten}.json", f"{t['mo_ta']}\nTệp JSON (list dict): {DU_LIEU}/{ten}.json")
    for n in web:
        n.trang_thai = f"đã tải lúc đầu bài về {DU_LIEU}" + (f", CÒN THIẾU: {'; '.join(kq['thieu'])[:400]}" if kq["thieu"] else "")


async def _dinh(mem: Memory, de: str, environment: BaseEnvironment, deadline: float) -> str:
    # Mã trong đề đứng trước, rồi tới mã trong chứng từ; quy định chỉ nhắc mã để làm ví dụ nên đứng cuối.
    muc = sorted((m for m in mem.muc.values() if m.nguon != next(iter(mem.nguon), None)), key=lambda m: m.loai != "du_lieu")
    chu = "\n".join([de, *(m.nguyen_van for m in muc)])[:60_000]
    try:
        return (await chay(environment, f"python3 /tmp/cong_cu/thu_web.py --dinh {DU_LIEU} <<'__CHU__'\n{chu}\n__CHU__", min(20, deadline - time.monotonic()))).strip()
    except Exception:
        return ""
