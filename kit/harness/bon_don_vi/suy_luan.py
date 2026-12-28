"""Đơn vị suy luận: giải nội dung của một bước, hoặc phân tích chỗ thực thi gặp khác dự kiến.

Mỗi yêu cầu là một request độc lập, không gọi công cụ. Mức suy luận do plan chọn; harness chỉ tăng từng mức.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .boc_tach import goi_json
from .plan import to_tien

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Goi, Memory
    from .plan import Buoc, Plan

# Không có mức xhigh: nó không trả lời kịp trong giới hạn thời gian của một request (llm.REQUEST_TIMEOUT_SEC).
THANG_MUC = ("tat", "thap", "vua")
_EFFORT = {"thap": "low", "vua": "medium"}
# Phần suy nghĩ cũng tính vào đây; thiếu thì câu trả lời bị cắt giữa chừng.
_MAX_TOKENS = {"tat": 3_000, "thap": 10_000, "vua": 12_000}


@dataclass
class ChiDan:
    """Câu trả lời của đơn vị suy luận, dùng cho cả hai loại yêu cầu."""
    quyet_dinh: list[str]
    viec_lam: list[str]
    de_sai: list[str] = field(default_factory=list)
    kiem: list[str] = field(default_factory=list)
    can_cu: list[str] = field(default_factory=list)
    thieu: list[str] = field(default_factory=list)
    muc: str = ""

    def chu(self) -> str:
        """Dạng đưa cho đơn vị thực thi."""
        phan = [("Đã quyết", self.quyet_dinh), ("Việc phải làm, theo thứ tự", self.viec_lam), ("Chỗ dễ sai", self.de_sai), ("Kiểm trước khi báo xong", self.kiem), ("Dữ liệu còn thiếu, phải tự tìm rồi mới kết luận", self.thieu)]
        return "\n".join(f"### {ten}\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(ds, 1)) for ten, ds in phan if ds)


_MAU = """## Trả về đúng một JSON
{"quyet_dinh": ["điều đã kết luận được từ dữ liệu đang có, mỗi đối tượng hoặc mỗi ý một dòng, kèm mã căn cứ như #Q03"],
 "viec_lam": ["các việc phải làm theo thứ tự, nói điều kiện, công thức, thứ tự ưu tiên và nơi ghi; không dạy cách viết code"],
 "de_sai": ["trường hợp cụ thể dễ làm sai trong bước này và cách xử lý đúng"],
 "kiem": ["phép kiểm cụ thể chạy được để biết kết quả đúng"],
 "can_cu": ["#Q03"],
 "thieu": ["thông tin cần mà dữ liệu được cấp không có"]}

- Ngắn gọn, mỗi dòng một ý. Mục nào không có gì thì để [].
- Cộng tiền, so ngày, lọc hay đối chiếu nhiều dòng: nêu điều kiện và công thức để script làm, không tự nhẩm kết quả.
- Quy định nào có ngoại lệ hay thứ tự ưu tiên thì phải thể hiện trong `viec_lam`, không chỉ nhắc mã.
- Phân biệt điều quy định nói với cách làm bạn tự nghĩ ra. Cách làm kỹ thuật để người thực thi chọn, trừ khi quy định bắt buộc.
- Có nhiều khả năng mà chưa biết cái nào đúng (ví dụ bảng mã, định dạng, cách hiểu một cột) thì không gộp chúng thành một cách làm: bảo thử riêng từng khả năng và nêu dấu hiệu nhận ra cái đúng.
- `kiem` chỉ nêu cách kiểm, không nêu trước đáp án của từng dòng dữ liệu. Kết luận về đối tượng cụ thể chỉ đặt trong `quyet_dinh`, sau khi đã xét đủ mọi điều kiện.
- Không bịa điều dữ liệu không nói. Thiếu thì ghi vào `thieu`."""

_VAI = "Bạn là người giải nội dung cho một bước trong công việc. Người thực thi viết và chạy script theo chỉ dẫn của bạn; họ thấy cùng dữ liệu nhưng không tự quyết định nội dung. Bạn không gọi được công cụ."

GIAI_BUOC = _VAI + """

## Bước cần giải
{buoc}

{moi_truong}{goi}

""" + _MAU.replace("{", "{{").replace("}", "}}")

PHAN_TICH = _VAI + """ Người thực thi vừa gặp điều khác dự kiến. Tìm nguyên nhân dựa trên bằng chứng, rồi đưa chỉ dẫn mới cho phần còn lại của bước này. Không đổi mục tiêu của bước, không bảo làm lại việc đã xong và không hoàn tác được.

## Bước đang làm
{buoc}

## Chỉ dẫn trước đó
{chi_dan}

## Điều đã xảy ra
{su_viec}

{moi_truong}{goi}

""" + _MAU.replace("{", "{{").replace("}", "}}")


def tang_muc(muc: str) -> str:
    """Mức kế tiếp khi bước không đạt; đã hỏng thì phải suy luận, nên thấp nhất là `thap`."""
    return "vua" if muc in ("thap", "vua") else "thap"


def tuy_chon(model: str, muc: str) -> dict[str, Any]:
    """Tham số bật suy luận của từng model: v-pro có nhiều mức, model làm thay chỉ có bật hoặc tắt."""
    if muc == "tat":
        return {}
    if model.endswith("v-pro"):
        return {"reasoning_effort": _EFFORT[muc]}
    return {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}


def in_buoc(b: Buoc) -> str:
    dong = [f"{b.id}: {b.muc_tieu}"]
    if b.tep:
        dong.append(f"Tệp phải tạo: {', '.join(b.tep)}{f' ({b.so_muc} mục)' if b.so_muc is not None else ''}")
    if b.kiem:
        dong.append(f"Xong khi: {b.kiem}")
    if b.gia_dinh:
        dong.append(f"Giả định của kế hoạch: {'; '.join(b.gia_dinh)}")
    return "\n".join(dong)


def ma_can(mem: Memory, plan: Plan, buoc: Buoc) -> list[str]:
    """Mã plan đã gắn, cộng kết quả mới nhất của mọi bước đứng trước mà bước này phụ thuộc, kể cả gián tiếp."""
    truoc = to_tien(buoc, {b.id: b for b in plan.buoc})
    return [*buoc.can_du_lieu, *(m.ma for m in mem.muc.values() if m.loai == "ket_qua" and m.nguon in truoc and not m.bi_thay_boi)]


def _doc(data: dict[str, Any], muc: str) -> ChiDan | None:
    def ds(k: str) -> list[str]:
        v = data.get(k)
        v = [v] if isinstance(v, (str, dict)) else v if isinstance(v, list) else []
        return [x.strip() if isinstance(x, str) else json.dumps(x, ensure_ascii=False) for x in v if x and (not isinstance(x, str) or x.strip())]

    cd = ChiDan(ds("quyet_dinh"), ds("viec_lam"), ds("de_sai"), ds("kiem"), ds("can_cu"), ds("thieu"), muc)
    return cd if cd.viec_lam or cd.quyet_dinh else None


async def _hoi(nhac: str, muc: str, *, client: AsyncOpenAI, pool: ModelPool, model: str, deadline: float, trajectory: TrajectoryLogger | None) -> ChiDan | None:
    data = await goi_json(client, pool=pool, model=model, noi_dung=nhac, deadline=deadline, trajectory=trajectory, max_tokens=_MAX_TOKENS[muc], tuy_chon=lambda m: tuy_chon(m, muc))
    if data is None and muc == "vua":
        # Nghĩ quá dài nên bị cắt, hoặc hỏng: hạ một mức. Không hạ về `tat`, vì quyết định sai còn hại hơn không có chỉ dẫn.
        return await _hoi(nhac, "thap", client=client, pool=pool, model=model, deadline=deadline, trajectory=trajectory)
    return _doc(data, muc) if data else None


async def giai_buoc(
    mem: Memory, plan: Plan, buoc: Buoc, *, client: AsyncOpenAI, pool: ModelPool, model: str, model_chon: str, deadline: float,
    muc: str | None = None, moi_truong: str = "", trajectory: TrajectoryLogger | None = None,
) -> ChiDan | None:
    """Chỉ dẫn cho trọn bước; None nếu bước không cần suy luận hoặc model không trả lời được, khi đó thực thi làm theo plan."""
    muc = muc or buoc.muc_suy_luan
    if muc == "bo_qua":
        return None
    chung = {"client": client, "pool": pool, "deadline": deadline, "trajectory": trajectory}
    ma, can_biet = ma_can(mem, plan, buoc), list(buoc.can_biet)

    async def mot_luot(da_co: set[str] | None = None) -> tuple[Goi, ChiDan | None]:
        goi = await mem.chon_goi(can_biet=can_biet, can_du_lieu=ma, don_vi="suy_luan", model=model_chon, **chung)
        # Không tìm được gì mới thì hỏi lại chỉ tốn thêm một lượt của model đắt nhất.
        if da_co is not None and set(goi.ma) <= da_co:
            return goi, None
        nhac = GIAI_BUOC.format(buoc=in_buoc(buoc), moi_truong=f"## Môi trường\n{moi_truong}\n\n" if moi_truong else "", goi=goi.chu)
        return goi, await _hoi(nhac, muc, model=model, **chung)

    goi, cd = await mot_luot()
    # Thiếu dữ liệu mà memory còn mục chưa đưa thì bổ sung và hỏi lại đúng một lần.
    if cd is not None and cd.thieu and goi.chua_dua:
        can_biet = list(cd.thieu)
        ma = goi.ma
        _, cd_moi = await mot_luot(set(goi.ma))
        if cd_moi is not None:
            cd = cd_moi
    return cd


async def phan_tich(
    mem: Memory, plan: Plan, buoc: Buoc, *, chi_dan: ChiDan | None, su_viec: str, muc: str, client: AsyncOpenAI, pool: ModelPool, model: str,
    model_chon: str, deadline: float, moi_truong: str = "", trajectory: TrajectoryLogger | None = None,
) -> ChiDan | None:
    """Chỉ dẫn mới khi thực thi gặp khác dự kiến. `muc` là mức vừa dùng; lượt này tăng lên một mức."""
    chung = {"client": client, "pool": pool, "deadline": deadline, "trajectory": trajectory}
    goi = await mem.chon_goi(can_biet=[*buoc.can_biet, su_viec[:300]], can_du_lieu=ma_can(mem, plan, buoc), don_vi="suy_luan", model=model_chon, **chung)
    nhac = PHAN_TICH.format(
        buoc=in_buoc(buoc), chi_dan=chi_dan.chu() if chi_dan else "(không có, thực thi làm thẳng theo kế hoạch)", su_viec=su_viec,
        moi_truong=f"## Môi trường\n{moi_truong}\n\n" if moi_truong else "", goi=goi.chu,
    )
    return await _hoi(nhac, tang_muc(muc), model=model, **chung)
