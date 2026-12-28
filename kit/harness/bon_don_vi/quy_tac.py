"""Bài tính số liệu trên phần mềm web, nhiều quy định: code tải dữ liệu, `v-pro` viết quy tắc thành hàm, code áp lên mọi mục.

Model không chọn mục nào thuộc kỳ nào; nó chỉ viết quy tắc cho một mục bất kỳ. Hỏng thì trả None, bước được làm theo cách thường
với dữ liệu đã tải sẵn.
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import openai

from .. import verify
from ..tools import _PYTHONPATH
from . import lap_tinh

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory
    from .plan import Buoc, Plan

DU_LIEU, SCRIPT = "/tmp/du_lieu", "/tmp/quy_tac.py"
GIAY_TAI = 90.0
# Còn ít giờ hơn thế này thì không kịp viết và chạy.
GIAY_TOI_THIEU = 60.0
# `v-pro` hết hạn mức thì chờ chừng này rồi mới nhờ model khác; model nhỏ viết sổ sai nhiều hơn hẳn.
CHO_MODEL = 75.0
NHIP_CHO = 6.0
LAN_VIET = 3
MA_GOI = "ap_quy_tac"
MAX_TOKENS = 8192
_CONG_CU = Path(__file__).resolve().parents[1] / "cong_cu"

LOI_NHAC = """Viết một module Python định nghĩa quy tắc tính. Code khác đã tải đủ dữ liệu, sẽ gọi hai hàm của bạn trên TOÀN BỘ dữ liệu, kiểm sổ rồi ghi tệp kết quả. Đúng khung này:

```python
KHONG_DUNG = {{}}  # {{"tên tập": "lý do"}}. Các tập: {tap}. Tập nào không dùng tới (ví dụ số tổng hợp sẵn tính khác quy định) thì PHẢI khai ở đây

def ghi_so(dl):
    so = []
    # với MỖI tập: các vế quy định (mã) quyết định mục nào được ghi, thuộc kỳ nào, góp bao nhiêu
    # for x in dl["tên tập"]: so.append({{"tap": "tên tập", "goc": mã mục, "ky": ..., ...}})
    return so

def tra_so(so):
    ...
    return {{{tep}}}
```

`ghi_so(dl)`: `dl` là dict {{tên tập: list dict}} đúng như phần Dữ liệu. Trả về một list dict phẳng.
- Với mỗi tập, một vòng lặp đi qua TẤT CẢ mục của tập, mỗi mục tự ghi vào sổ phần nó đóng góp, kèm các cột để lọc và nhóm về sau, số lượng, số tiền (trừ thì ghi âm). Mỗi chứng từ có ngày riêng là một dòng riêng, không gộp vào chứng từ cha. Tập chỉ để tra cứu thông tin theo mã thì không cần dòng sổ.
- Kết quả đếm chứng từ thì đếm dòng có `tap` là tập của chính loại chứng từ đó, không suy từ dòng hàng hay phiếu đi kèm; vậy tập ấy cũng phải có dòng sổ.
- `ky` là kỳ của chính mục đó, xét đủ mọi nhánh "nếu ... thì", kể cả mục bị chuyển sang kỳ khác.
- Hàm này CHƯA biết đề hỏi gì: không nhắc tháng, đơn vị hay ngưỡng nào trong đề, không bỏ mục chỉ vì đề không cần nó. Thứ chỉ loại ở một loại kết quả thì ghi thành cột để lọc sau. Mọi dòng có cùng bộ cột, bắt buộc có `tap`.

`tra_so(so)`: chỉ được dùng `so`. Mỗi kết quả chỉ lọc `so` theo cột rồi cộng, đếm hoặc xếp. Ghi chú mã vế áp cho riêng kết quả đó; quy định của loại kết quả này không áp cho loại khác. In số dòng sổ đã dùng cho từng kết quả. Trả về nội dung từng tệp kết quả: đối tượng JSON với tệp .json, list dict với .csv và .xlsx.

Chỉ dùng thư viện chuẩn, thêm được `from co_ban import lam_tron` (lam_tron(x, don_vi=1), nửa thì lên). Cột có ghi "mục trống" thì phải xử lý chỗ trống. Ghi chú trong code ngắn, không viết lời suy nghĩ. Chỉ trả về một khối ```python.

## Đề bài
{de}

## Quy định
{quy_dinh}

## Dữ liệu
{du_lieu}"""

SUA = """Module vừa rồi:
```python
{script}
```

Chạy xong, code kiểm thấy:
{loi}

Sửa rồi trả về lại TOÀN BỘ module trong một khối ```python."""


def hop(mem: Memory, plan: Plan, buoc: Buoc) -> bool:
    """Chỉ dùng khi bài tra cứu trên web, mọi việc nằm trong một bước tính và có nhiều quy định."""
    return bool(
        not plan.sua_phan_mem and len(plan.buoc) == 1 and buoc.loai == "tinh" and buoc.tep
        and any(n.loai == "phần mềm web" for n in mem.nguon.values())
        and not any(n.loai in ("màn hình", "bảng") for n in mem.nguon.values())
        and lap_tinh.can_lap(lap_tinh.cac_ve(mem))
    )


async def _chay(environment: BaseEnvironment, lenh: str, giay: float) -> str:
    r = await environment.exec(f"bash -c {shlex.quote(_PYTHONPATH + lenh)}", timeout_sec=max(1, int(giay)))
    if r.return_code != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip()[-600:])
    return r.stdout or ""


async def tai_du_lieu(mem: Memory, environment: BaseEnvironment, deadline: float) -> bool:
    """Tải mọi bảng của phần mềm web về DU_LIEU và ghi mô tả vào memory. True nếu tải đủ."""
    web = [n for n in mem.nguon.values() if n.loai == "phần mềm web"]
    giay = min(GIAY_TAI, deadline - time.monotonic() - GIAY_TOI_THIEU)
    if giay < 10:
        return False
    try:
        await environment.exec("mkdir -p /tmp/cong_cu", timeout_sec=10)
        for ten in ("co_ban.py", "trang.py", "thu_web.py", "ap_quy_tac.py"):
            await asyncio.wait_for(environment.upload_file(_CONG_CU / ten, f"/tmp/cong_cu/{ten}"), 20)
        ra = await _chay(environment, f"python3 /tmp/cong_cu/thu_web.py {DU_LIEU} {giay:.0f} {' '.join(shlex.quote(n.ten) for n in web)}", giay + 25)
        kq = json.loads(ra.strip().splitlines()[-1])
    except Exception:
        return False
    if not kq["tap"]:
        return False
    for ten, t in kq["tap"].items():
        mem.them_muc("du_lieu", web[0].ma, f"Dữ liệu web `{ten}`: {t['so_muc']} mục, tệp {DU_LIEU}/{ten}.json", f"{t['mo_ta']}\nTệp JSON (list dict): {DU_LIEU}/{ten}.json")
    for n in web:
        n.trang_thai = f"đã tải các bảng về {DU_LIEU}" + (f", CÒN THIẾU: {'; '.join(kq['thieu'])[:400]}" if kq["thieu"] else "")
    return not kq["thieu"]


def loi_nhac(mem: Memory, de: str, tep: list[str]) -> str:
    ma_de = next(iter(mem.nguon), None)
    con = [m for m in mem.muc.values() if not m.bi_thay_boi and m.nguon != ma_de]
    dl = [m for m in con if m.loai == "du_lieu"]
    return LOI_NHAC.format(
        tap=", ".join(t for m in dl for t in re.findall(r"^Tập (`[^`]+`)", m.nguyen_van)),
        tep=", ".join(f"{json.dumps(p, ensure_ascii=False)}: ..." for p in tep), de=de.strip(), quy_dinh="\n\n".join(m.day_du() for m in con if m.loai != "du_lieu"), du_lieu="\n\n".join(m.nguyen_van for m in dl),
    )


def lay_script(chu: str) -> str | None:
    khoi = re.findall(r"```(?:python)?\s*\n(.*?)```", chu, re.S)
    s = khoi[-1] if khoi else chu
    return s if "def ghi_so(" in s and "def tra_so(" in s else None


async def viet(tin: list[dict[str, Any]], *, client: AsyncOpenAI, pool: ModelPool, model: list[str], trajectory: TrajectoryLogger, deadline: float, goc_gio: float | None = None) -> str | None:
    """Một request viết module. Chờ `model[0]` khi hết hạn mức thay vì đổi ngay sang model yếu hơn như phần còn lại của harness."""
    bat_dau = time.monotonic()
    con = list(model)
    while con and deadline - time.monotonic() > 10:
        if len(con) > 1 and time.monotonic() - bat_dau > CHO_MODEL:
            con.pop(0)
        try:
            res = await pool.send(client, con[0], deadline=deadline, messages=tin, temperature=0.2, max_tokens=MAX_TOKENS, stream=False)
        except openai.RateLimitError:
            await asyncio.sleep(min(NHIP_CHO, max(0.0, deadline - time.monotonic())))
            continue
        except (openai.APIConnectionError, openai.InternalServerError):
            if len(con) > 1:
                con.pop(0)
            else:
                await asyncio.sleep(2)
            continue
        except openai.APIStatusError:
            con.pop(0)
            continue
        script = lay_script(res.choices[0].message.content or "") if res.choices else None
        # Module coi như một lời gọi công cụ, để log có cả đầu ra khi áp nó.
        trajectory.record_response(step=len(trajectory.steps) + 1, model=con[0], response=res, tool_calls=[{"id": MA_GOI, "name": "ap_quy_tac", "arguments": "{}"}] if script else [], elapsed_sec=time.monotonic() - (goc_gio or bat_dau))
        if script:
            return script
        if len(con) > 1:
            con.pop(0)
        else:
            return None
    return None


async def lam(
    mem: Memory, buoc: Buoc, *, de: str, environment: BaseEnvironment, client: AsyncOpenAI, pool: ModelPool, model: list[str],
    trajectory: TrajectoryLogger, deadline: float, dau_vao: dict[str, Any] | None = None, goc_gio: float | None = None,
) -> str | None:
    """Kết quả của bước (đầu ra của code áp quy tắc) nếu mọi phép kiểm đều đạt, None nếu không làm được cách này."""
    if not await tai_du_lieu(mem, environment, deadline):
        return None
    tin = [{"role": "user", "content": loi_nhac(mem, de, buoc.tep)}]
    for _ in range(LAN_VIET):
        if deadline - time.monotonic() < GIAY_TOI_THIEU:
            return None
        script = await viet(tin, client=client, pool=pool, model=model, trajectory=trajectory, deadline=deadline, goc_gio=goc_gio)
        if script is None:
            return None
        ra, loi = await ap(script, buoc, environment, deadline)
        loi += await verify.check(environment, dau_vao, de, deadline) if not loi else []
        trajectory.record_tool_results([{"tool_call_id": MA_GOI, "name": "ap_quy_tac", "output": "\n".join(dict.fromkeys([ra, *loi]))}], elapsed_sec=time.monotonic() - (goc_gio or 0))
        if not loi:
            return ra
        tin = [tin[0], {"role": "user", "content": SUA.format(script=script, loi="\n".join(loi)[:4000])}]
    return None


async def ap(script: str, buoc: Buoc, environment: BaseEnvironment, deadline: float) -> tuple[str, list[str]]:
    """Chạy module trên dữ liệu đã tải. Trả về (đầu ra, các lỗi)."""
    giay = min(60.0, deadline - time.monotonic())
    tep = " ".join(shlex.quote(p) for p in buoc.tep)
    # Xóa kết quả của lần trước, kẻo lần này không ghi mà vẫn tưởng là có.
    lenh = f"rm -f {tep}; cat > {SCRIPT} <<'__QUY_TAC__'\n{script}\n__QUY_TAC__\ntimeout {max(5, int(giay) - 3)} python3 /tmp/cong_cu/ap_quy_tac.py {SCRIPT} {DU_LIEU} {tep} 2>&1; for p in {tep}; do [ -s \"$p\" ] || echo \"CHƯA ĐẠT: chưa ghi tệp $p\"; done"
    try:
        ra = await _chay(environment, lenh, giay)
    except Exception as exc:
        return "", [f"không chạy được: {exc}"]
    i = ra.find("CHƯA ĐẠT: ")
    return ra, [] if i < 0 else [ra[i:]]
