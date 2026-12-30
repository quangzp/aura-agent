"""Memory của một bài: dữ liệu nhiều tầng nằm ngoài context, cấp gói vừa đủ cho từng bước.

Tầng 0 map, tầng 1 tóm tắt nguồn, tầng 2 mục nguyên văn có mã, tầng 3 bản gốc trong container.
Mã có dạng #Q01 (quy định), #Y01 (yêu cầu), #D01 (dữ liệu), #K01 (kết quả bước), #C01 (chưa phân loại);
dấu # để không lẫn với mã trong đề như YC-812.
"""
from __future__ import annotations

import asyncio
import base64
import json
import math
import re
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import documents
from .boc_tach import Cau, boc_tach, goi_json, tach_cau, tham_chieu

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger

_HERE = Path(__file__).resolve().parent
CONG_CU = "/tmp/cong_cu"
# Đo bằng usage của gateway trên 6 bài mẫu: 2,48 ký tự mỗi token; lấy thấp hơn một chút cho chắc.
KY_TU_MOI_TOKEN = 2.4
# Trần cả gói của từng đơn vị.
TRAN_GOI = {"thuc_thi": 18_000, "suy_luan": 18_000}
# Cả memory không quá chừng này thì đưa hết. Đưa thiếu thì agent mở lại từng tệp, mỗi tệp một lượt, tốn hơn nhiều và dễ hết giờ.
TRAN_DUA_HET = 16_000
TRAN_MAP = 1_200
# Số nguồn được model bóc tách và số ảnh được chép chữ lúc đầu; phần còn lại chỉ tách bằng code.
MAX_NGUON_MODEL = 8
MAX_ANH = 6
# Chữ của PDF và ảnh dạng tệp, để script đọc. CHU_CHEP ghi tệp nào là chữ chép từ bản scan.
THU_MUC_CHU = "/tmp/chu"
CHU_CHEP = "/tmp/chu_chep.json"
# Mọi tệp nhật ký đọc được, gộp thành một bảng (cong_cu/nhat_ky.py).
BANG_NHAT_KY = "/tmp/nhat_ky.csv"
# Nhiều ảnh hơn thế thì chép cả loạt, mỗi request vài ảnh, tới hạn này.
MAX_ANH_LOAT = 60
NHIEU_SCAN = 3
ANH_MOT_LUOT = 6
MAX_ANH_BYTE = 4_000_000
# Giờ chừa lại sau khi chép bản scan, đủ để bóc tách. Hạn của memory đã ngắn nên không dùng mức chừa mặc định của read_document (105 giây).
CHUA_BOC_TACH = 35.0
# Khớp từ khóa dưới mức này thì coi là chưa tìm thấy, phải nhờ model chọn.
NGUONG_KHOP = 0.6
MAX_MUC_MOI_Y = 3
# Chọn một quy định thì kèm các quy định cùng điều, nếu cả nhóm không quá chừng này token.
TRAN_CUNG_DIEU = 1_500
CHU_DAU = {"quy_dinh": "Q", "ngoai_le": "Q", "dinh_nghia": "Q", "yeu_cau": "Y", "dinh_dang": "Y", "du_lieu": "D", "boi_canh": "B", "ket_qua": "K", "chua_phan_loai": "C"}
# Những loại phải đưa nguyên văn, không được rút ngắn.
RANG_BUOC = {"quy_dinh", "ngoai_le", "dinh_nghia", "yeu_cau", "dinh_dang", "ket_qua", "chua_phan_loai"}
_DAU_MUC = re.compile(r"^(?:#+\s*)?(?:(?:Điều|Mục|Phần|Khoản|Chương)\s+)?(?:[\dIVXLC]+(?:\.\d+)*[.):]?\s+)?", re.I)
_RANG_BUOC = re.compile(r"\d|\b(trừ|không|phải|chỉ|nếu|riêng|tối đa|tối thiểu|mọi|chưa|must|not|only|except|unless|if)\b", re.I)
_TU = re.compile(r"[^\W_]+(?:[-_./:][^\W_]+)*")


def uoc_token(chu: str) -> int:
    return math.ceil(len(chu) / KY_TU_MOI_TOKEN)


def tu_khoa(chu: str) -> set[str]:
    """Từ đơn và cặp từ liền nhau, chữ thường: tiếng Việt cần cặp từ mới đủ nghĩa ("phép năm")."""
    tu = [t.lower() for t in _TU.findall(chu)]
    return set(tu) | {f"{a} {b}" for a, b in zip(tu, tu[1:])}


@dataclass
class Muc:
    ma: str
    loai: str
    nguon: str
    mo_ta: str
    nguyen_van: str
    trang: int | None = None
    dieu: str | None = None
    can_doc: list[str] = field(default_factory=list)
    bi_thay_boi: str | None = None
    tep: str = ""  # tệp gốc, để script gọi đúng tên thay vì đoán theo mã nguồn

    def ten(self) -> str:
        dieu = f", {self.dieu if self.dieu.startswith('mục') else f'Điều {self.dieu}'}" if self.dieu else ""
        return f"{self.ma} [{self.nguon}{dieu}] {self.mo_ta}"

    def day_du(self) -> str:
        thay = f" (ĐÃ BỊ THAY BỞI {self.bi_thay_boi})" if self.bi_thay_boi else ""
        trang = f", trang {self.trang}" if self.trang else ""
        return f"{self.ma} [{self.loai}, {self.nguon}{f' {self.tep}' if self.tep else ''}{trang}]{thay}\n{self.nguyen_van}"


@dataclass
class Nguon:
    ma: str
    ten: str
    loai: str
    tom_tat: str = ""
    trang_thai: str = "đã đọc"
    nghi_ngo: str = ""


@dataclass
class Goi:
    """Gói dữ liệu của một bước."""
    chu: str
    ma: list[str]
    chua_dua: list[str]
    khong_thay: list[str]
    vuot_tran: bool
    dung_model: bool

    @property
    def token(self) -> int:
        return uoc_token(self.chu)


class Memory:
    def __init__(self) -> None:
        self.nguon: dict[str, Nguon] = {}
        self.muc: dict[str, Muc] = {}
        self.quan_he: list[str] = []
        self.dau_ra: list[str] = []
        # Dữ liệu phần mềm đã được code tải sẵn (thu_nguon.py), và những chỗ chưa tải được.
        self.da_tai = False
        self.thieu: list[str] = []
        # Chữ đã chép trọn từ bản scan và ảnh, theo đường dẫn tệp gốc.
        self.chu_chep: dict[str, str] = {}
        # Chữ của tài liệu đọc được bằng code, để thư mục chữ có đủ mọi tài liệu chứ không chỉ bản scan.
        self.chu_code: dict[str, str] = {}
        self.tran_nho = TRAN_DUA_HET
        self.tran_goi = dict(TRAN_GOI)
        # Những lần đơn vị khác phải xin thêm, để biết gói chọn thiếu gì.
        self.nhat_ky: list[dict[str, Any]] = []
        self._dem: Counter[str] = Counter()
        self._tu: dict[str, set[str]] = {}

    # ---- ghi vào ----

    def them_nguon(self, ten: str, loai: str, **kw: Any) -> Nguon:
        n = Nguon(f"N{len(self.nguon) + 1}", ten, loai, **kw)
        self.nguon[n.ma] = n
        return n

    def them_muc(self, loai: str, nguon: str, mo_ta: str, nguyen_van: str, **kw: Any) -> Muc:
        dau = CHU_DAU[loai]
        self._dem[dau] += 1
        m = Muc(f"#{dau}{self._dem[dau]:02d}", loai, nguon, mo_ta or " ".join(nguyen_van.split())[:100], nguyen_van, **kw)
        if (n := self.nguon.get(nguon)) and n.ten.startswith("/app/"):
            m.tep = n.ten.removeprefix("/app/")
        self.muc[m.ma] = m
        self._tu[m.ma] = tu_khoa(f"{m.mo_ta} {m.nguyen_van[:4000]}")
        return m

    def them_ket_qua(self, buoc: str, mo_ta: str, noi_dung: str) -> Muc:
        """Kết quả của một bước. Làm lại cùng bước thì bản cũ được đánh dấu bị thay, không xóa."""
        cu = [m for m in self.muc.values() if m.loai == "ket_qua" and m.nguon == buoc and not m.bi_thay_boi]
        moi = self.them_muc("ket_qua", buoc, mo_ta, noi_dung)
        for m in cu:
            m.bi_thay_boi = moi.ma
        return moi

    def ghi_muc(self, nguon: Nguon, cau: list[Cau], tom_tat: str, muc: list[dict[str, Any]]) -> list[Muc]:
        """Ghép nguyên văn từ số câu, nối các mục phải đọc cùng, giữ riêng câu chưa được gom."""
        nguon.tom_tat = tom_tat or nguon.tom_tat
        theo_so = {c.so: c for c in cau}
        ra: list[Muc] = []
        for m in muc:
            cs = [theo_so[s] for s in m["cau"]]
            ra.append(self.them_muc(m["loai"], nguon.ma, m["mo_ta"], _ghep(cs), trang=cs[0].trang, dieu=cs[0].dieu))
        for m, moi in zip(muc, ra):
            moi.can_doc = [ra[k].ma for k in m["can_doc"]]
        da_gom = {s for m in muc for s in m["cau"]}
        du: list[Cau] = []
        for c in [*cau, None]:
            if c is not None and c.so not in da_gom and (not du or (du[-1].so + 1 == c.so and du[-1].dieu == c.dieu)):
                du.append(c)
                continue
            if du:
                chu = _ghep(du)
                ra.append(self.them_muc("boi_canh" if _la_tieu_de(chu) else "chua_phan_loai", nguon.ma, "", chu, trang=du[0].trang, dieu=du[0].dieu))
            du = [c] if c is not None and c.so not in da_gom else []
        # "Theo Điều 3" thì phải đọc Điều 3, dù model có nối hay không.
        for m in ra:
            for d in tham_chieu(m.nguyen_van) - {m.dieu}:
                m.can_doc += [x.ma for x in ra if x.dieu == d and x.loai != "boi_canh" and x.ma not in m.can_doc]
        return ra

    # ---- đọc ra ----

    def map(self) -> str:
        """Tầng 0. Quá dài thì bỏ bớt từ cuối và nói rõ đã bỏ bao nhiêu."""
        dong = ["NGUỒN:"]
        for n in self.nguon.values():
            them = "; ".join(x for x in (n.trang_thai if n.trang_thai != "đã đọc" else "", n.nghi_ngo) if x)
            dong.append(f"- {n.ma} {n.ten} ({n.loai}){f' [{them}]' if them else ''}: {n.tom_tat[:160]}".rstrip(": "))
        cuoi = ["QUAN HỆ:", *(f"- {q}" for q in self.quan_he[:15])] if self.quan_he else []
        if len(self.quan_he) > 15:
            cuoi.append(f"- (còn {len(self.quan_he) - 15} quan hệ chưa in)")
        if self.dau_ra:
            cuoi.append("ĐẦU RA: " + ", ".join(self.dau_ra))
        bo = 0
        while len(dong) > 3 and uoc_token("\n".join(dong + cuoi)) > TRAN_MAP:
            dong.pop()
            bo += 1
        if bo:
            dong.append(f"- (còn {bo} nguồn chưa in, tra bằng nho_tim)")
        return "\n".join(dong + cuoi)

    def tong_token(self) -> int:
        """Nguyên văn mọi mục còn hiệu lực."""
        return sum(uoc_token(m.day_du()) for m in self.muc.values() if not m.bi_thay_boi)

    def nho(self) -> bool:
        """Nhỏ tới mức bước nào cũng được cấp toàn bộ."""
        return self.tong_token() <= self.tran_nho

    def danh_muc(self, *, bo: set[str] = frozenset()) -> str:
        return "\n".join(m.ten() for m in self.muc.values() if m.ma not in bo and not m.bi_thay_boi)

    def chua_phan_loai(self) -> list[Muc]:
        return [m for m in self.muc.values() if m.loai == "chua_phan_loai"]

    def xem(self, ma: str, *, ghi: bool = True) -> str:
        ma = ma if ma.startswith("#") else f"#{ma}"
        if ghi:
            self.nhat_ky.append({"xem": ma, "co": ma in self.muc})
        return self.muc[ma].day_du() if ma in self.muc else f"Không có mục {ma}. Tra bằng nho_tim(từ khóa)."

    def tim(self, cum_tu: str, toi_da: int = 8, *, ghi: bool = True) -> str:
        kq = [ma for ma, d in self._xep_hang(cum_tu) if d > 0.2][:toi_da]
        if ghi:
            self.nhat_ky.append({"tim": cum_tu, "ra": kq})
        return "\n".join(self.muc[ma].ten() for ma in kq) or f"Không thấy mục nào khớp '{cum_tu}'."

    def _xep_hang(self, cum_tu: str) -> list[tuple[str, float]]:
        """Phần trọng số từ khóa của cụm từ có mặt trong từng mục; từ hiếm nặng hơn từ phổ biến."""
        tu = tu_khoa(cum_tu)
        n = len(self.muc) + 1
        nang = {t: math.log(n / (1 + sum(t in s for s in self._tu.values()))) + 0.1 for t in tu}
        tong = sum(nang.values()) or 1.0
        diem = [(ma, sum(nang[t] for t in tu & s) / tong) for ma, s in self._tu.items()]
        return sorted(diem, key=lambda x: -x[1])

    def _cung_dieu(self, m: Muc) -> list[str]:
        """Các quy định cùng điều: model hay chọn 2 trong 4 trường hợp của một điều rồi dừng."""
        if m.dieu is None or m.loai not in RANG_BUOC:
            return []
        nhom = [x for x in self.muc.values() if x.nguon == m.nguon and x.dieu == m.dieu and x.loai in RANG_BUOC]
        return [x.ma for x in nhom] if sum(uoc_token(x.day_du()) for x in nhom) <= TRAN_CUNG_DIEU else []

    def _mo_rong(self, ma: list[str]) -> list[str]:
        """Kèm các quy định cùng điều, mọi mục phải đọc cùng, và bản thay thế nếu mục đã cũ."""
        ra: dict[str, None] = {}
        # Chỉ kéo cùng điều cho mục được chọn trực tiếp, không lan tiếp từ mục kéo theo.
        cho = list(dict.fromkeys([*ma, *(x for k in ma for x in self._cung_dieu(self.muc[k]))]))
        while cho:
            m = self.muc.get(cho.pop(0))
            if m is None or m.ma in ra:
                continue
            if m.bi_thay_boi:
                cho.insert(0, m.bi_thay_boi)
                continue
            ra[m.ma] = None
            cho += m.can_doc
        return list(ra)

    async def chon_goi(
        self, *, can_biet: list[str], can_du_lieu: list[str] = (), don_vi: str = "thuc_thi", tran: int | None = None,
        client: AsyncOpenAI | None = None, pool: ModelPool | None = None, model: str = "", deadline: float = 0.0,
        trajectory: TrajectoryLogger | None = None, ca_bai: bool = False, rut: Callable[[str], str] = str,
    ) -> Goi:
        """Cấp dữ liệu cho một bước. Memory nhỏ thì đưa hết; lớn thì lấy mã đã biết, rồi khớp từ khóa, còn thiếu mới hỏi model.

        `ca_bai`: bước này làm trọn bài nên cần mọi thứ, miễn là vừa trần. `rut` rút gọn nguyên văn từng mục trước khi tính chỗ.
        """
        tran = tran or self.tran_goi[don_vi]
        ma_la = [m if m.startswith("#") else f"#{m}" for m in can_du_lieu]
        khong_thay = [m for m in ma_la if m not in self.muc]
        chon = [m for m in ma_la if m in self.muc]
        het = [m.ma for m in self.muc.values() if not m.bi_thay_boi]
        tong = sum(uoc_token(rut(self.muc[m].day_du())) for m in het)
        if (ca_bai or self.nho()) and self._phan_co_dinh() + tong <= tran:
            return self._dong_goi(het, khong_thay, tran, False, rut)
        thieu: list[str] = []
        for y in can_biet:
            hang = self._xep_hang(y)
            trung = [ma for ma, d in hang if d >= NGUONG_KHOP and not self.muc[ma].bi_thay_boi][:MAX_MUC_MOI_Y]
            if trung:
                chon += trung
            else:
                thieu.append(y)
        dung_model = False
        if thieu and client is not None and pool is not None:
            nhac = LOI_NHAC_CHON.format(can="\n".join(f"{i}. {y}" for i, y in enumerate(thieu, 1)), danh_muc=self.danh_muc(), nguon="\n".join(f"{n.ma} {n.ten}: {n.tom_tat[:120]}" for n in self.nguon.values()))
            data = await goi_json(
                client, pool=pool, model=model, deadline=min(deadline, time.monotonic() + 30), trajectory=trajectory, max_tokens=600, noi_dung=nhac,
            )
            if data is not None:
                dung_model = True
                con: list[str] = []
                for i, y in enumerate(thieu, 1):
                    ds = data.get(str(i))
                    ds = [m for m in ds if isinstance(m, str)][:8] if isinstance(ds, list) else []
                    # Mã nguồn (N2) nghĩa là cần mọi mục của nguồn đó.
                    co = [x for m in ds for x in ([m] if m in self.muc else [k.ma for k in self.muc.values() if k.nguon == m])]
                    chon += co
                    if not co:
                        con.append(y)
                thieu = con
        # Không tìm thấy thì vẫn đưa mục gần nhất, nhưng nói rõ là chưa chắc.
        khong_thay += thieu
        for y in thieu:
            chon += [ma for ma, d in self._xep_hang(y)[:2] if d > 0.2]
        return self._dong_goi(self._mo_rong(list(dict.fromkeys(chon))), khong_thay, tran, dung_model, rut)

    def _phan_co_dinh(self) -> int:
        """Token của map, tiêu đề các phần và danh sách mục không đưa vào."""
        return uoc_token(self.map()) + 300

    def _dong_goi(self, ma: list[str], khong_thay: list[str], tran: int, dung_model: bool, rut: Callable[[str], str] = str) -> Goi:
        # Ràng buộc trước, dữ liệu sau; hết chỗ thì dữ liệu và bối cảnh chỉ còn tên.
        thu_tu = sorted(ma, key=lambda m: self.muc[m].loai not in RANG_BUOC)
        than: list[str] = []
        ten: list[str] = []
        dung = self._phan_co_dinh()
        vuot = False
        for x in thu_tu:
            m = self.muc[x]
            chu = rut(m.day_du())
            if dung + uoc_token(chu) > tran:
                vuot = vuot or m.loai in RANG_BUOC
                ten.append(x)
                continue
            than.append(chu)
            dung += uoc_token(chu)
        ngoai = [m for m in self.muc if m not in ma and not self.muc[m].bi_thay_boi]
        phan = ["## Map", self.map(), "## Dữ liệu của bước", "\n\n".join(than) or "(không có)"]
        if ten:
            phan += ["## Liên quan nhưng chưa đưa nội dung vì hết chỗ (mở bằng nho_xem)", "\n".join(self.muc[m].ten() for m in ten)]
        if khong_thay:
            phan += ["## Bước cần nhưng memory CHƯA THẤY", "\n".join(f"- {x}" for x in khong_thay)]
        if ngoai:
            dong = [self.muc[m].ten()[:140] for m in ngoai[:25]]
            if len(ngoai) > 25:
                dong.append(f"(và {len(ngoai) - 25} mục nữa, tra bằng nho_tim)")
            phan += ["## Mục khác không đưa vào", "\n".join(dong)]
        return Goi("\n".join(phan), [x for x in thu_tu if x not in ten], ten + ngoai, khong_thay, vuot, dung_model)


LOI_NHAC_CHON = """Dưới đây là danh mục các mục dữ liệu của một công việc. Với từng nhu cầu, chọn mã các mục phải đọc để đáp ứng, kể cả ngoại lệ liên quan. Phân vân thì chọn thêm, tối đa 8 mã mỗi nhu cầu. Không có mục nào phù hợp thì để mảng rỗng.

- Nhu cầu nhắc tới một bảng hay danh sách thì chọn cả mục chứa số liệu (#D) lẫn mục nói cách dùng nó.
- Nhu cầu cần toàn bộ nội dung một nguồn thì ghi mã nguồn, ví dụ "N2", thay cho từng mục.

Trả về đúng một JSON, khóa là số thứ tự của nhu cầu, ví dụ {{"1": ["#Q01", "#Q04"], "2": []}}

## Nhu cầu
{can}

## Nguồn
{nguon}

## Danh mục
{danh_muc}"""


def _la_tieu_de(chu: str) -> bool:
    """Chỉ tiêu đề ngắn mới được coi là bối cảnh; câu sót nào khác cũng phải báo cho đơn vị plan."""
    con = _DAU_MUC.sub("", chu.strip(), count=1)
    return "\n" not in con and len(con.split()) <= 8 and not _RANG_BUOC.search(con)


def _ghep(cau: list[Cau]) -> str:
    ra = ""
    for truoc, c in zip([None, *cau], cau):
        noi = "" if truoc is None else "\n" if c.bang or truoc.bang else " " if c.so == truoc.so + 1 else "\n[...]\n"
        ra += noi + c.chu
    return ra


def mo_ta_bang(b: dict[str, Any], duong_dan: str) -> tuple[str, str]:
    """(mô tả ngắn, nội dung) của một bảng, từ kết quả của quet.py."""
    cot = b["cot"]
    ten = f"sheet {b['ten']} {b.get('vung', '')}".strip() if b["ten"] else ""
    mo_ta = f"Bảng {duong_dan.rsplit('/', 1)[-1]}{f' ({ten})' if ten else ''}: {b['so_dong']} dòng, cột {', '.join(c['ten'] for c in cot[:12])}"
    dong = [f"Tệp {duong_dan}{f', {ten}' if ten else ''}; {b['so_dong']} dòng dữ liệu; " + (f"tiêu đề ở dòng {b['dong_tieu_de']}" if b["dong_tieu_de"] else "KHÔNG có dòng tiêu đề")]
    dong += [f"Chữ phía trên bảng: {x}" for x in b["phia_tren"]] + [f"CHÚ Ý: {x}" for x in b.get("canh_bao", [])]
    if b["dong"] is not None:
        dong.append("Đủ mọi dòng (số đầu là số dòng trong tệp): " + " | ".join(["dòng", *(c["ten"] for c in cot)]))
        dong += [" | ".join(map(str, d)) for d in b["dong"]]
    else:
        for c in cot[:40]:
            gia_tri = ("các giá trị: " if c["khac_nhau"] <= 12 else f"{c['khac_nhau']} giá trị khác nhau, ví dụ: ") + "; ".join(c["gia_tri"])
            dong.append(f"- {c['ten']} ({c['kieu']}{', không trùng' if c['khoa'] else ''}{f', {c['rong']} ô trống' if c['rong'] else ''}): {gia_tri}")
        if len(cot) > 40:
            dong.append(f"(còn {len(cot) - 40} cột chưa in)")
    return mo_ta, "\n".join(dong)


async def _quet(environment: BaseEnvironment, deadline: float) -> dict[str, Any]:
    het = max(1, min(60, int(deadline - time.monotonic())))
    await environment.exec(f"mkdir -p {CONG_CU}", timeout_sec=10)
    for p in (_HERE / "quet.py", _HERE.parent / "cong_cu" / "doc.py", _HERE.parent / "cong_cu" / "tep_that.py", _HERE.parent / "cong_cu" / "co_ban.py", _HERE.parent / "cong_cu" / "nhat_ky.py", _HERE.parent / "cong_cu" / "thu_vien.zip"):
        await asyncio.wait_for(environment.upload_file(p, f"{CONG_CU}/{p.name}"), het)
    res = await environment.exec(f"python3 {CONG_CU}/quet.py /app --nhat-ky {BANG_NHAT_KY}", timeout_sec=het)
    if res.return_code:  # hỏng ở phần nhật ký thì vẫn phải có phần còn lại
        res = await environment.exec(f"python3 {CONG_CU}/quet.py /app", timeout_sec=max(1, min(60, int(deadline - time.monotonic()))))
    if res.return_code:
        raise RuntimeError((res.stderr or res.stdout or "").strip()[-300:])
    return json.loads(res.stdout)


async def _chep_anh(environment: BaseEnvironment, duong_dan: str, **kw: Any) -> str | None:
    with tempfile.TemporaryDirectory() as d:
        tep = Path(d) / "anh"
        await environment.download_file(duong_dan, tep)
        data = tep.read_bytes()
    chu, ket = await documents._call_vision(kw["client"], kw["model"], kw["trajectory"], kw["deadline"], [base64.b64encode(data).decode("ascii")], kw["pool"])
    if not chu or ket == "length":
        return None
    return documents._MARKER_RE.sub("", chu).strip() or None


async def chep_chu(environment: BaseEnvironment, duong_dan: str, **kw: Any) -> str | None:
    """Chữ của một ảnh hoặc PDF scan, chép bằng model nhìn ảnh; None nếu không đọc được trọn."""
    if not duong_dan.lower().endswith(".pdf"):
        return await _chep_anh(environment, duong_dan, **kw)
    cache: dict[tuple[str, int], str] = {}
    await documents.read_document({"path": duong_dan}, environment, kw["deadline"], client=kw["client"], model=kw["model"], trajectory=kw["trajectory"], cache=cache, page_counts={}, pool=kw["pool"], reserve=5.0)
    chu = "\n".join(cache[k] for k in sorted(cache))
    return chu if chu.strip() and documents.UNREAD_MARKER not in chu else None


async def chep_nhieu(environment: BaseEnvironment, thu_muc: str, duong_dan: list[str], **kw: Any) -> dict[str, str]:
    """Chữ của nhiều bản scan và ảnh, mỗi request chép cả loạt trang của nhiều tệp. Tệp không chép được trọn thì không có trong kết quả."""
    chung = {"client": kw["client"], "model": kw["model"], "trajectory": kw["trajectory"], "pool": kw["pool"]}
    cache: dict[tuple[str, int], str] = {}
    so_trang: dict[str, int] = {}
    anh = [(p, 1, p) for p in duong_dan if not p.lower().endswith(".pdf")]
    sem = asyncio.Semaphore(documents.MAX_CONCURRENT_PAGES)
    lo = [anh[i:i + ANH_MOT_LUOT] for i in range(0, len(anh), ANH_MOT_LUOT)]
    viec = [documents._transcribe_batch(sem, environment, kw["client"], kw["model"], kw["trajectory"], kw["deadline"], x, kw["pool"]) for x in lo]
    if len(anh) < len(duong_dan):
        viec.append(documents.read_document({"path": thu_muc}, environment, kw["deadline"], cache=cache, page_counts=so_trang, reserve=5.0, **chung))
    for k in await asyncio.gather(*viec, return_exceptions=True):
        if isinstance(k, dict):
            cache.update(k)
    ra = {}
    for p in duong_dan:
        trang = [cache.get((p, i), documents.UNREAD_MARKER) for i in range(1, so_trang.get(p, 1) + 1)]
        if "".join(trang).strip() and documents.UNREAD_MARKER not in trang:
            ra[p] = "\n".join(trang)
    return ra


def tep_chu(duong_dan: str) -> str:
    """Tệp chữ ứng với một PDF hay ảnh trong /app."""
    return f"{THU_MUC_CHU}/{duong_dan.removeprefix('/app/').strip('/').replace('/', '_')}.txt"


async def _ghi_chu_chep(environment: BaseEnvironment, chu_chep: dict[str, str], deadline: float, chu_code: dict[str, str] | None = None) -> None:
    """Ghi chữ của mọi tài liệu, nhất là chữ đã chép từ bản scan và ảnh, thành tệp, để script tra được mà không phải đọc lại bằng model."""
    if not chu_chep and not chu_code:
        return
    muc = {p: [tep_chu(p), chu, "chữ đã tách"] for p, chu in (chu_code or {}).items()} | {p: [tep_chu(p), chu, "chữ chép từ bản scan"] for p, chu in chu_chep.items()}
    with tempfile.TemporaryDirectory() as d:
        goc = Path(d) / "chu_chep.json"
        goc.write_text(json.dumps(muc, ensure_ascii=False), encoding="utf-8")
        try:
            await environment.exec(f"mkdir -p {THU_MUC_CHU}", timeout_sec=10)
            await asyncio.wait_for(environment.upload_file(goc, CHU_CHEP), max(5, min(20, deadline - time.monotonic())))
            await environment.exec(f"python3 -c 'import json\nfor r, c, _ in json.load(open(\"{CHU_CHEP}\", encoding=\"utf-8\")).values(): open(r, \"w\", encoding=\"utf-8\").write(c)'", timeout_sec=15)
        except Exception:
            pass  # không ghi được thì thực thi tự đọc bằng công cụ


async def dung_memory(
    environment: BaseEnvironment, instruction: str, *, client: AsyncOpenAI, pool: ModelPool, model: str,
    trajectory: TrajectoryLogger, deadline: float,
) -> Memory:
    """Dựng memory lúc đầu bài. Nguồn nào hỏng thì ghi rõ trong map, không làm hỏng cả bài."""
    mem = Memory()
    goi = {"client": client, "pool": pool, "model": model, "trajectory": trajectory, "deadline": deadline}
    can_boc: list[tuple[Nguon, list[Cau]]] = [(mem.them_nguon("đề bài", "đề"), tach_cau([instruction]))]
    mem.dau_ra = list(dict.fromkeys(re.findall(r"/app/output/[\w./-]*[\w-]", instruction)))
    try:
        quet = await _quet(environment, deadline)
    except Exception as exc:
        quet = {"tep": [], "bo_qua": 0}
        mem.them_nguon("/app", "thư mục", trang_thai=f"CHƯA ĐỌC, quét lỗi: {type(exc).__name__}")

    async def mot_tep(t: dict[str, Any], chep: bool) -> tuple[Nguon, list[Cau]] | None:
        dd, loai = t["duong_dan"], t["loai"]
        n = nguon_tep[dd]
        if t.get("bi_cat"):
            n.nghi_ngo = f"chỉ đọc phần đầu, cả tệp có {t['bi_cat']} ký tự"
        if loai == "pdf":
            trang = t["trang"]
            if t["trang_anh"]:
                cache = cache_scan
                if any((dd, i) not in cache for i in t["trang_anh"]):
                    await documents.read_document({"path": dd}, environment, deadline, client=client, model=model, trajectory=trajectory, cache=cache, page_counts={}, pool=pool, reserve=CHUA_BOC_TACH)
                trang = [cache.get((dd, i), documents.UNREAD_MARKER) if i in t["trang_anh"] else x for i, x in enumerate(trang, 1)]
                hong = [i for i in t["trang_anh"] if documents.UNREAD_MARKER in trang[i - 1]]
                n.nghi_ngo = "chữ chép từ bản scan, có thể sai"
                if hong:
                    n.trang_thai = f"CHƯA ĐỌC trang {', '.join(map(str, hong))}"
                else:
                    mem.chu_chep[dd] = "\n\f".join(trang)
            elif not t.get("bi_cat"):
                mem.chu_code[dd] = "\n\f".join(trang)
            return n, tach_cau(trang)
        if loai == "van_ban":
            if not t.get("bi_cat"):
                mem.chu_code[dd] = t["chu"]
            return n, tach_cau([t["chu"]])
        if loai == "anh":
            if not (chu := chu_anh.get(dd) or (await _chep_anh(environment, dd, **goi) if chep and t["kich_thuoc"] <= MAX_ANH_BYTE else None)):
                n.trang_thai = "CHƯA ĐỌC"
                return None
            n.nghi_ngo = "chữ chép từ ảnh, có thể sai"
            mem.chu_chep[dd] = chu
            return n, tach_cau([chu])
        return None

    tep = quet["tep"]
    # Nhiều bản scan thì chép chung một loạt: mỗi tệp một request là chạm trần số request mỗi phút.
    cache_scan: dict[tuple[str, int], str] = {}
    if sum(1 for t in tep if t["loai"] == "pdf" and t["trang_anh"]) >= NHIEU_SCAN:
        try:
            await documents.read_document({"path": "/app"}, environment, deadline, client=client, model=model, trajectory=trajectory, cache=cache_scan, page_counts={}, pool=pool, reserve=CHUA_BOC_TACH)
        except Exception:
            pass  # tệp nào chưa có chữ thì đọc riêng ở dưới
    nguon_tep: dict[str, Nguon] = {}
    for t in tep:
        n = nguon_tep[t["duong_dan"]] = mem.them_nguon(t["duong_dan"], {"van_ban": "văn bản", "nhat_ky": "nhật ký", "bang": "bảng", "anh": "ảnh", "khac": "tệp khác"}.get(t["loai"], t["loai"]))
        if t["loai"] == "khac":
            n.trang_thai = f"CHƯA ĐỌC{f', lỗi {t['loi']}' if t.get('loi') else ''}"
        if t["loai"] == "nhat_ky":
            n.tom_tat = f"{t['so']} bản ghi đã có trong {BANG_NHAT_KY}{f', {t['la']} dòng chưa hiểu' if t['la'] else ''}"
        if t.get("nhat_ky_loi"):
            n.nghi_ngo = f"nhật ký CHƯA tách được thành bảng nên script phải tự tách: {t['nhat_ky_loi']}"
    if nk := quet.get("nhat_ky"):
        n = mem.them_nguon(BANG_NHAT_KY, "nhật ký", tom_tat=nk["mo_ta"])
        mem.them_muc("du_lieu", n.ma, nk["mo_ta"], nk["noi_dung"])
    if quet["bo_qua"]:
        mem.quan_he.append(f"còn {quet['bo_qua']} tệp chưa liệt kê")
    for url in dict.fromkeys(re.findall(r"https?://[\w.:/-]*[\w/]", instruction)):
        mem.them_nguon(url, "phần mềm web", trang_thai="CHƯA ĐỌC")
    if "DISPLAY=:" in instruction:
        mem.them_nguon("phần mềm trên màn hình ảo", "màn hình", trang_thai="CHƯA ĐỌC")

    cot_bang: dict[str, list[str]] = {}
    for t in tep:
        for b in t.get("bang", []):
            n = nguon_tep[t["duong_dan"]]
            mo_ta, noi_dung = mo_ta_bang(b, t["duong_dan"])
            n.tom_tat = "; ".join(x for x in (n.tom_tat, mo_ta) if x)
            m = mem.them_muc("du_lieu", n.ma, mo_ta, noi_dung)
            if b["dong_tieu_de"]:
                cot_bang[m.ma] = [c["ten"] for c in b["cot"]]
    chung: dict[str, list[str]] = {}
    for ma, cot in cot_bang.items():
        for c in cot:
            chung.setdefault(c.lower(), []).append(ma)
    theo_nhom: dict[tuple[str, ...], list[str]] = {}
    for c, ds in chung.items():
        if len(ds) > 1:
            theo_nhom.setdefault(tuple(ds), []).append(c)
    mem.quan_he += [f"{', '.join(ds[:8])}{f' và {len(ds) - 8} bảng nữa' if len(ds) > 8 else ''} cùng có cột {', '.join(c)}" for ds, c in theo_nhom.items()]

    anh = [t["duong_dan"] for t in tep if t["loai"] == "anh" and t["kich_thuoc"] <= MAX_ANH_BYTE]
    chu_anh: dict[str, str] = {}
    if len(anh) > MAX_ANH:
        try:
            chu_anh = await chep_nhieu(environment, "/app", anh[:MAX_ANH_LOAT], **goi)
        except Exception:
            pass  # ảnh nào chưa có chữ thì chép riêng ở dưới, tới MAX_ANH
        anh = [p for p in anh if p not in chu_anh]
    anh = anh[:MAX_ANH]
    ket = await asyncio.gather(*(mot_tep(t, t["duong_dan"] in anh) for t in tep if t["loai"] not in ("bang", "nhat_ky")), return_exceptions=True)
    for t, k in zip([t for t in tep if t["loai"] not in ("bang", "nhat_ky")], ket):
        if isinstance(k, BaseException):
            nguon_tep[t["duong_dan"]].trang_thai = f"CHƯA ĐỌC, lỗi {type(k).__name__}"
        elif k is not None and k[1]:
            can_boc.append(k)

    await _ghi_chu_chep(environment, mem.chu_chep, deadline, mem.chu_code)

    async def mot_nguon(i: int, n: Nguon, cau: list[Cau]) -> tuple[str, list[dict[str, Any]], list[dict[str, str]]]:
        if i >= MAX_NGUON_MODEL:
            return "", [], []
        khac = [x.ten for x in mem.nguon.values() if x.ma != n.ma]
        return await boc_tach(client, pool=pool, model=model, ten=n.ten, cau=cau, nguon_khac=khac, deadline=deadline, trajectory=trajectory)

    boc = await asyncio.gather(*(mot_nguon(i, n, cau) for i, (n, cau) in enumerate(can_boc)))
    for (n, cau), (tom_tat, muc, quan_he) in zip(can_boc, boc):
        if not muc:
            tom_tat, muc = tom_tat or cau[0].chu[:120], _gom_theo_dieu(cau)
        mem.ghi_muc(n, cau, tom_tat, muc)
        for q in quan_he:
            dich = next((x for x in mem.nguon.values() if x.ma != n.ma and (x.ten == q["nguon"] or x.ten.rsplit("/", 1)[-1] == q["nguon"].rsplit("/", 1)[-1])), None)
            if dich is not None:
                mem.quan_he.append(f"{n.ma} {q['kieu']} {dich.ma}{f': {q['ghi_chu']}' if q['ghi_chu'] else ''}")
    mem.quan_he = list(dict.fromkeys(mem.quan_he))
    return mem


def _gom_theo_dieu(cau: list[Cau]) -> list[dict[str, Any]]:
    """Khi không có model: mỗi điều một mục, loại 'quy_dinh' để không bị coi là bối cảnh."""
    nhom: list[list[Cau]] = []
    for c in cau:
        if nhom and c.dieu is not None and nhom[-1][-1].dieu == c.dieu:
            nhom[-1].append(c)
        elif c.dieu is not None:
            nhom.append([c])
    return [{"cau": [c.so for c in g], "loai": "quy_dinh", "mo_ta": " ".join(g[0].chu.split())[:120], "can_doc": []} for g in nhom]
