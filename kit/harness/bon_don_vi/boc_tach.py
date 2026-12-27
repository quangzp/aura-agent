"""Biến tài liệu thành các mục có mã: code tách câu, v-flash chỉ gom câu và mô tả, code ghép lại nguyên văn.

Model không chép chữ nên không thể chép sai, và câu nào chưa được gom thì biết ngay.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import openai

from ..llm import ModelPool, is_refused
from . import kinh_nghiem

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..trajectory import TrajectoryLogger

# Mỗi lượt gọi đọc tối đa chừng này ký tự; dài hơn thì chia, chạy song song.
MAX_KY_TU_LUOT = 9_000
MAX_TOKENS = 4096
LOAI = ("quy_dinh", "ngoai_le", "dinh_nghia", "yeu_cau", "dinh_dang", "du_lieu", "boi_canh")

_DAU_DONG = re.compile(r"^(?:[-•+*–]\s|\(?\d{1,3}(?:\.\d{1,3})*[.)]\s|[a-zđ][.)]\s|#{1,6}\s|(?:Điều|Khoản|Mục|Chương|Phần|Phụ lục)\s+[\dIVXLC]+)", re.I)
_DIEU = re.compile(r"^(?:#{1,6}\s*)?(?:\*\*)?(?:(?:Điều|Mục|Phần)\s+(\d{1,3}|[IVXLC]+)\b|(\d{1,3})[.)]\s)", re.I)
_HET_CAU = re.compile(r"(?<=[.;!?])\s+(?=[\"“(`*]*[A-ZĐÀ-Ỹ])")
_KHONG_NGAT = re.compile(r"(?:^|\s)(?:\d{1,3}|TP|Tp|Q|P|vd|VD|TT|ThS|TS|Mr|Mrs|No|St|Điều \d+|[A-ZĐ])\.$")
_THAM_CHIEU = re.compile(r"\b(?:Điều|Mục|Khoản)\s+(\d{1,3}(?:\s*(?:,|và|hoặc)\s*(?:Điều\s+|Mục\s+)?\d{1,3})*)", re.I)


@dataclass
class Cau:
    so: int
    chu: str
    dieu: str | None = None
    trang: int | None = None
    bang: bool = False
    trang_cuoi: int | None = None


def _la_dong_bang(dong: str) -> bool:
    s = dong.strip()
    return s.startswith("|") or bool(re.search(r"\S {3,}\S", s)) or s.count(" | ") >= 2


def _so_cot(dong: str) -> int:
    return dong.strip().strip("|").count("|") + 1 if "|" in dong else len(re.split(r"\s{3,}", dong.strip()))


def _noi_trang(cuoi: Cau, bang: list[str], trang: int) -> bool:
    """`bang` ở đầu trang có phải phần tiếp của bảng nằm cuối trang trước không: cùng kiểu, cùng số cột."""
    if not cuoi.bang or cuoi.chu.startswith("```") or cuoi.trang_cuoi != trang - 1:
        return False
    dong = cuoi.chu.split("\n")
    if ("|" in dong[-1]) != ("|" in bang[0]) or (len(bang) > 1 and re.fullmatch(r"[|\s:-]+", bang[1])):
        return False
    # Dòng cuối của bảng có thể thiếu ô, nên so với vài dòng cuối.
    return _so_cot(bang[0]) in {_so_cot(d) for d in dong[-3:]}


def _ngat_cau(doan: str) -> list[str]:
    ra: list[str] = []
    for phan in _HET_CAU.split(doan):
        if ra and _KHONG_NGAT.search(ra[-1]):
            ra[-1] += " " + phan
        else:
            ra.append(phan)
    return ra


def tach_cau(trang: list[str]) -> list[Cau]:
    """Tách các trang thành câu đánh số từ 1. Bảng và khối mã giữ nguyên thành một câu."""
    ra: list[Cau] = []
    dieu: str | None = None
    doan: list[str] = []
    trang_doan = 1
    co_dieu = any((m := _DIEU.match(d.strip())) and m[1] for t in trang for d in t.split("\n"))

    def dong_doan() -> None:
        nonlocal doan
        if doan:
            for c in _ngat_cau(" ".join(doan)):
                ra.append(Cau(len(ra) + 1, c, dieu, trang_doan))
        doan = []

    for so_trang, chu in enumerate(trang, 1):
        bang: list[str] = []
        ma: list[str] | None = None
        dau_trang = len(ra)
        for dong in [*chu.split("\n"), None]:
            if ma is not None:
                if dong is not None:
                    ma.append(dong.rstrip())
                if dong is None or dong.strip().startswith("```"):
                    ra.append(Cau(len(ra) + 1, "\n".join(ma), dieu, so_trang, True))
                    ma = None
                continue
            la_ma = dong is not None and dong.strip().startswith("```")
            la_bang = dong is not None and not la_ma and _la_dong_bang(dong)
            if bang and not la_bang and (dong is None or la_ma or dong.strip()):
                if ra and len(ra) == dau_trang and _noi_trang(ra[-1], bang, so_trang):
                    ra[-1].chu += "\n" + "\n".join(bang)
                    ra[-1].trang_cuoi = so_trang
                else:
                    ra.append(Cau(len(ra) + 1, "\n".join(bang), dieu, so_trang, True, so_trang))
                bang = []
            if dong is None:
                continue
            if la_ma or la_bang:
                dong_doan()
                if la_ma:
                    ma = [dong.strip()]
                else:
                    bang.append(dong.strip())
                continue
            s = dong.strip()
            if not s:
                dong_doan()
                continue
            if _DAU_DONG.match(s):
                dong_doan()
                # Tài liệu đã chia "Điều N" thì "1." chỉ là mục con, vẫn thuộc điều đang đọc.
                if (m := _DIEU.match(s)) and (m[1] or not co_dieu):
                    dieu = m[1] or f"mục {m[2]}"
            if not doan:
                trang_doan = so_trang
            doan.append(s)
    dong_doan()
    return ra


def tham_chieu(chu: str) -> set[str]:
    """Các điều được nhắc tới. "Mục 3" có thể là "Mục 3" hoặc dòng đánh số "3."; "Điều 3" thì chỉ là Điều 3."""
    ra: set[str] = set()
    for m in _THAM_CHIEU.finditer(chu):
        so = re.findall(r"\d+", m[1])
        ra |= set(so) | ({f"mục {n}" for n in so} if m[0].lower().startswith("mục") else set())
    return ra


LOI_NHAC = """Bạn lập mục lục cho một tài liệu, để người khác tra lại mà không phải đọc hết. Tài liệu đã tách thành câu, mỗi câu có số trong ngoặc vuông.

Gom câu thành mục: mỗi mục là một ý dùng được riêng (một điều kiện, một ngoại lệ, một định nghĩa, một yêu cầu). Trả về đúng một JSON:
{{"tom_tat": "1-2 câu: tài liệu nói về gì, dùng khi nào",
 "muc": [{{"cau": [3, 4], "loai": "...", "mo_ta": "dưới 20 từ, nêu điều kiện và từ khóa để tra", "can_doc": [1]}}],
 "quan_he": [{{"nguon": "tên nguồn khác", "kieu": "sua_doi | thay_the | ap_dung_cho | tham_chieu", "ghi_chu": "ngắn"}}]}}

- `loai`: quy_dinh (điều phải theo), ngoai_le (trường hợp riêng, "trừ", "riêng", "không tính"), dinh_nghia (cách hiểu, cách tính), yeu_cau (việc phải làm), dinh_dang (dạng kết quả phải ghi), du_lieu (số liệu, danh sách), boi_canh (không ràng buộc gì).
- Tách ngoại lệ thành mục riêng, không gộp vào quy định chung.
- `can_doc`: thứ tự (từ 1) của các mục khác trong danh sách `muc` phải đọc cùng thì mới áp dụng đúng mục này. Không có thì [].
- Mọi câu phải thuộc ít nhất một mục. Không chép lại nội dung câu, không thêm điều tài liệu không nói.
- `quan_he`: chỉ ghi khi tài liệu nhắc tới nguồn đó. Các nguồn khác: {nguon_khac}

## Tài liệu: {ten}
{cau}"""


def _in_cau(c: Cau) -> str:
    chu = c.chu
    if c.bang and len(chu) > 600:
        dong = chu.split("\n")
        chu = "\n".join(dong[:4])[:600] + f"\n... (bảng còn {max(0, len(dong) - 4)} dòng)"
    return f"[{c.so}] {chu}"


def chia_luot(cau: list[Cau]) -> list[list[Cau]]:
    """Chia câu thành các lượt, không cắt giữa một điều nếu điều đó vừa một lượt."""
    luot: list[list[Cau]] = [[]]
    dai = 0
    i = 0
    while i < len(cau):
        j = i + 1
        while j < len(cau) and cau[j].dieu is not None and cau[j].dieu == cau[i].dieu:
            j += 1
        nhom = cau[i:j]
        n = sum(len(_in_cau(c)) for c in nhom)
        if n > MAX_KY_TU_LUOT:
            nhom, n = [cau[i]], len(_in_cau(cau[i]))
        if luot[-1] and dai + n > MAX_KY_TU_LUOT:
            luot.append([])
            dai = 0
        luot[-1] += nhom
        dai += n
        i += len(nhom)
    return [x for x in luot if x]


async def goi_json(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, noi_dung: str, deadline: float,
    trajectory: TrajectoryLogger | None = None, max_tokens: int = MAX_TOKENS,
    tuy_chon: Callable[[str], dict[str, Any]] = lambda model: {},
) -> dict[str, Any] | None:
    """Gọi model lấy một JSON; None nếu hết giờ, bị từ chối, bị cắt vì quá dài, hoặc hai lần liền không ra JSON.

    `tuy_chon(model)` là tham số riêng của model sắp gọi, vì mỗi model bật suy luận một kiểu.
    """
    lan = hong = 0
    while deadline - time.monotonic() > 1:
        used = pool.pick(model)
        bat_dau = time.monotonic()
        try:
            res = await pool.send(
                client, used, deadline=deadline, messages=[{"role": "user", "content": noi_dung}],
                temperature=0, max_tokens=max_tokens, stream=False, response_format={"type": "json_object"}, **tuy_chon(used),
            )
        except (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError) as exc:
            pool.failed(used, exc)
            cho = pool.delay(exc, lan)
            lan += 1
            if deadline - time.monotonic() <= cho:
                return None
            await asyncio.sleep(cho)
            continue
        except openai.APIStatusError as exc:
            if is_refused(exc) and pool.drop(used):
                continue
            return None
        pool.succeeded(used)
        if trajectory is not None:
            trajectory.record_response(step=0, model=used, response=res, tool_calls=[], elapsed_sec=time.monotonic() - bat_dau)
        chon = res.choices[0] if getattr(res, "choices", None) else None
        chu = (chon.message.content or "") if chon is not None else ""
        if chon is not None and chon.finish_reason == "length":
            return None  # nhiệt độ 0: gọi lại y hệt thì vẫn bị cắt
        try:
            data = json.loads(re.sub(r"^\s*```(?:json)?|```\s*$", "", chu.strip()))
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
        hong += 1
        if hong >= 2:
            return None
    return None


def _so(v: Any) -> list[int]:
    return [x for x in v if isinstance(x, int) and not isinstance(x, bool)] if isinstance(v, list) else []


def _tach_bang(so: list[int], theo_so: dict[int, Cau]) -> list[list[int]]:
    """Mục chứa nhiều bảng khác tên thì tách mỗi bảng một phần, kèm câu đứng trước nó; còn lại giữ nguyên."""
    phan: list[list[int]] = [[]]
    ten: list[str] = []
    for s in so:
        c = theo_so[s]
        if c.bang and not c.chu.startswith("```"):
            truoc = theo_so.get(s - 1)
            tua = truoc.chu if truoc is not None and not truoc.bang else ""
            # Không có tên riêng, hoặc tên lặp lại ở mỗi trang, thì vẫn là bảng trước.
            if ten and tua and tua not in ten:
                moi = [s]
                if phan[-1][-1] == s - 1:
                    phan[-1].pop()
                    moi = [s - 1, s]
                phan.append(moi)
            else:
                phan[-1].append(s)
            ten.append(tua)
        else:
            phan[-1].append(s)
    return phan


def kiem_ket_qua(data: dict[str, Any], cau: list[Cau]) -> tuple[str, list[dict[str, Any]], list[dict[str, str]]]:
    """Lọc câu trả lời của model: bỏ số câu bịa, mục rỗng; đổi `can_doc` sang chỉ số trong danh sách còn lại."""
    co = {c.so: c for c in cau}
    muc: list[dict[str, Any]] = []
    vi_tri: dict[int, list[int]] = {}
    for i, m in enumerate(data.get("muc") if isinstance(data.get("muc"), list) else [], 1):
        if not isinstance(m, dict) or not (so := sorted({s for s in _so(m.get("cau")) if s in co})):
            continue
        # Nhiều mục cùng trỏ một câu (thường là một bảng) thì gộp, để không đưa nguyên văn lặp lại.
        if (cu := next((k for k, x in enumerate(muc) if x["cau"] == so), None)) is not None:
            vi_tri[i] = [cu]
            muc[cu]["mo_ta"] = f"{muc[cu]['mo_ta']}; {' '.join(str(m.get('mo_ta') or '').split())}"[:300]
            muc[cu]["can_doc"] += _so(m.get("can_doc"))
            continue
        phan = _tach_bang(so, co)
        vi_tri[i] = list(range(len(muc), len(muc) + len(phan)))
        mo_ta = " ".join(str(m.get("mo_ta") or "").split())
        for p in phan:
            # Mô tả của model nói về cả mục gộp, nên thêm tên bảng để tra được từng phần.
            ten = next((co[s - 1].chu for s in p if co[s].bang and s - 1 in co), "") if len(phan) > 1 else ""
            muc.append({
                "cau": p, "loai": m.get("loai") if m.get("loai") in LOAI else "quy_dinh",
                "mo_ta": (f"{ten[:80]}: {mo_ta}" if ten else mo_ta)[:200], "can_doc": _so(m.get("can_doc")),
            })
    for i, m in enumerate(muc):
        m["can_doc"] = sorted({v for k in m["can_doc"] for v in vi_tri.get(k, []) if v != i})
    quan_he = [
        {"nguon": str(q["nguon"]), "kieu": str(q.get("kieu") or "tham_chieu"), "ghi_chu": " ".join(str(q.get("ghi_chu") or "").split())[:120]}
        for q in (data.get("quan_he") if isinstance(data.get("quan_he"), list) else []) if isinstance(q, dict) and q.get("nguon")
    ]
    return " ".join(str(data.get("tom_tat") or "").split())[:400], muc, quan_he


async def boc_tach(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, ten: str, cau: list[Cau], nguon_khac: list[str],
    deadline: float, trajectory: TrajectoryLogger | None = None,
) -> tuple[str, list[dict[str, Any]], list[dict[str, str]]]:
    """Trả về (tóm tắt, các mục, quan hệ). Lượt nào hỏng thì câu của lượt đó không thuộc mục nào."""
    async def mot_luot(phan: list[Cau]) -> tuple[str, list[dict[str, Any]], list[dict[str, str]]]:
        nhac = LOI_NHAC.format(nguon_khac=", ".join(nguon_khac[:30]) or "không có", ten=ten, cau="\n".join(map(_in_cau, phan)))
        if luu_y := kinh_nghiem.lay("memory", nhac):
            nhac += f"\n\n{luu_y}"
        data = await goi_json(client, pool=pool, model=model, noi_dung=nhac, deadline=deadline, trajectory=trajectory)
        return kiem_ket_qua(data, phan) if data else ("", [], [])

    tom_tat: list[str] = []
    muc: list[dict[str, Any]] = []
    quan_he: list[dict[str, str]] = []
    for t, m, q in await asyncio.gather(*(mot_luot(p) for p in chia_luot(cau))):
        lech = len(muc)
        muc += [{**x, "can_doc": [k + lech for k in x["can_doc"]]} for x in m]
        quan_he += q
        if t:
            tom_tat.append(t)
    return " ".join(tom_tat)[:400], muc, quan_he
