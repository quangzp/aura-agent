"""Nối bốn đơn vị thành một lượt làm bài: dựng memory, lên plan, rồi suy luận và thực thi từng bước.

Bước xong bình thường thì đi tiếp, không hỏi thêm model. Plan chỉ được xét lại khi code thấy đủ điều kiện.
"""
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .. import verify
from . import cum, plan as pl, quy_tac, suy_luan, thu_nguon, thuc_thi
from .memory import dung_memory
from .plan import Buoc, Plan

if TYPE_CHECKING:
    from harbor.environments.base import BaseEnvironment
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory
    from .suy_luan import ChiDan
    from .thuc_thi import BaoCao

# Mốc tính từ đầu bài, giây.
HAN_CHUNG = 575.0
HAN_XET_PLAN = 420.0
HAN_CHOT = 480.0
HAN_BUOC_CUOI = 545.0
# Các bước trước phải chừa cho mỗi bước sau chừng này giây.
CHUA_MOI_BUOC = 60.0
# Bước thao tác trên phần mềm phải viết script, gửi, rồi đối chiếu nên cần nhiều giờ hơn.
CHUA_BUOC_THAO_TAC = 140.0
TRAN_XET = 3
TRAN_LAM = 2
TRAN_SUA_CUOI = 1
# Bước chốt chỉ ghi kết quả đang có, không làm lại từ đầu.
LUOT_BUOC_CHOT = 8
TRAN_KET_QUA = 8_000
MOI_TRUONG_WEB = "Người thực hiện có dòng lệnh, Python và script xem trang, gửi biểu mẫu của phần mềm web."


@dataclass
class DieuPhoi:
    mem: Memory
    plan: Plan
    de: str
    environment: BaseEnvironment
    client: AsyncOpenAI
    pool: ModelPool
    trajectory: TrajectoryLogger
    dau_vao: dict[str, Any]
    bat_dau: float
    model: str
    model_nhanh: str
    model_manh: str | None = None  # None: bỏ hẳn đơn vị suy luận
    # False: thực thi tự áp quy định, suy luận chỉ vào khi bước hỏng.
    giai_truoc: bool = False
    bao_cao: list[BaoCao] = field(default_factory=list)
    so_xet: int = 0

    def han(self, giay: float) -> float:
        return self.bat_dau + giay

    def con_som(self, giay: float) -> bool:
        return time.monotonic() < self.han(giay)

    async def _chi_dan(self, buoc: Buoc, han: float) -> ChiDan | None:
        if self.model_manh is None or not self.giai_truoc:
            return None
        return await suy_luan.giai_buoc(self.mem, self.plan, buoc, model=self.model_manh, moi_truong=self._moi_truong(), **self._chung(han))

    def _chung(self, han: float) -> dict[str, Any]:
        return {"client": self.client, "pool": self.pool, "model_chon": self.model_nhanh, "deadline": han, "trajectory": self.trajectory}

    def _moi_truong(self) -> str:
        return MOI_TRUONG_WEB if pl.co_phan_mem(self.mem) else ""

    async def _thuc_thi(self, buoc: Buoc, han: float, **kw: Any) -> BaoCao:
        bc = await thuc_thi.lam_buoc(
            self.mem, self.plan, buoc, de=self.de, environment=self.environment, model=self.model, model_so=self.model_manh, dau_vao=self.dau_vao, goc_gio=self.bat_dau, **self._chung(han), **kw,
        )
        self.bao_cao.append(bc)
        return bc

    async def _quy_tac(self, buoc: Buoc, han: float) -> BaoCao | None:
        """Bước quyết định có nhiều quy định: suy luận viết quy tắc, code áp. None thì làm theo cách thường."""
        if self.model_manh is None or not (kieu := quy_tac.kieu(self.mem, self.plan, buoc)):
            return None
        viec_sau = any(b.loai == "ghi" for b in self.plan.buoc[self.plan.buoc.index(buoc) + 1:])
        ra = await quy_tac.lam(
            self.mem, buoc, de=self.de, environment=self.environment, client=self.client, pool=self.pool, model=[self.model_manh, self.model_nhanh],
            trajectory=self.trajectory, deadline=han, dau_vao=self.dau_vao, goc_gio=self.bat_dau, kieu=kieu, viec_sau=viec_sau, viec_de=self.plan.viec_de,
        )
        if ra is None:
            return None
        bc = thuc_thi.BaoCao(buoc.id, "xong", ra[-TRAN_KET_QUA:], luot=1)
        da_ghi = await thu_nguon.ghi_som(self.environment, self.mem.dau_ra, han) if viec_sau else []
        dau = f"Quyết định, làm đủ `viec` ({quy_tac.BANG_XET}); tệp nộp theo `ket_luan`" + (f", code đã ghi sẵn {', '.join(da_ghi)}, chỉ sửa nếu có việc không làm được" if da_ghi else "") + ":\n"
        self.mem.them_ket_qua(buoc.id, f"Kết quả {buoc.id}: {buoc.muc_tieu[:80]}", (dau if viec_sau else "") + ra[-TRAN_KET_QUA:])
        self.bao_cao.append(bc)
        return bc

    async def lam_buoc(self, buoc: Buoc, con_sau: int, sau: list[Buoc] | None = None) -> tuple[BaoCao, int]:
        """Làm một bước, hỏng thì phân tích rồi làm lại một lần. Trả về báo cáo cuối và số lần đã làm."""
        # Bước cuối được dùng hết giờ còn lại: thao tác dở dang thì hại hơn là không còn giờ kiểm.
        han = self.han(HAN_CHOT - CHUA_MOI_BUOC * (con_sau - 1) if con_sau else HAN_BUOC_CUOI)
        if pl.co_phan_mem(self.mem) and any(b.loai == "ghi" for b in sau or []):
            han = min(han, self.han(HAN_BUOC_CUOI - CHUA_BUOC_THAO_TAC - CHUA_MOI_BUOC * (con_sau - 1)))
        # Bước trước lố giờ thì bước này vẫn được một khoảng ngắn.
        han = min(max(han, time.monotonic() + CHUA_MOI_BUOC), self.han(HAN_CHUNG))
        if (bc := await self._quy_tac(buoc, han)) is not None:
            return bc, 1
        chi_dan = await self._chi_dan(buoc, han)
        lam_lai = ""
        for lan in range(1, TRAN_LAM + 1):
            bc = await self._thuc_thi(buoc, han, chi_dan=chi_dan, lam_lai=lam_lai)
            if dat(bc, buoc) or lan == TRAN_LAM or han - time.monotonic() < CHUA_MOI_BUOC / 2:
                break
            lam_lai = "\n".join([f"[{bc.trang_thai}] {bc.ket_qua}", *bc.loi_kiem, *bc.gia_dinh_sai])
            if self.model_manh is not None:
                chi_dan = await suy_luan.phan_tich(
                    self.mem, self.plan, buoc, chi_dan=chi_dan, su_viec=lam_lai, muc=buoc.muc_suy_luan, model=self.model_manh, moi_truong=self._moi_truong(), **self._chung(han),
                ) or chi_dan
        return bc, lan

    async def chay(self) -> None:
        xong: list[Buoc] = []
        cho = list(self.plan.buoc)
        while cho and self.con_som(HAN_CHOT):
            buoc = cho.pop(0)
            bc, lan = await self.lam_buoc(buoc, len(cho), cho)
            xong.append(buoc)
            if dat(bc, buoc):
                for ma in buoc.nguon:
                    if (n := self.mem.nguon.get(ma)) and buoc.loai == "doc" and n.trang_thai.startswith("CHƯA ĐỌC"):
                        n.trang_thai = f"đã lấy ở bước {buoc.id}"
            ly_do = dieu_kien_xet(bc, buoc, lan, dat(bc, buoc))
            # Hết bước mà bước cuối vẫn hỏng thì plan được thêm bước khắc phục.
            if ly_do and (cho or not dat(bc, buoc)) and self.so_xet < TRAN_XET and self.con_som(HAN_XET_PLAN):
                self.so_xet += 1
                moi = await pl.xet_plan(
                    self.client, pool=self.pool, model=self.model, de=self.de, mem=self.mem, xong=xong, cho=cho, ly_do=ly_do, deadline=self.han(HAN_XET_PLAN), trajectory=self.trajectory,
                )
                if moi is not None:
                    cho = moi
                    self.plan.buoc[:] = [*xong, *moi]
        await self._chot()

    async def _chot(self) -> None:
        """Hết bước: tệp còn thiếu hoặc sai dạng thì cho sửa, miễn là còn giờ."""
        for _ in range(TRAN_SUA_CUOI):
            if not self.con_som(HAN_CHUNG - 25):
                return
            loi = await verify.check(self.environment, self.dau_vao, self.de, self.han(HAN_CHUNG))
            thieu = await verify.missing_outputs(self.environment, self.de, self.han(HAN_CHUNG))
            # Lỗi mà bước vừa rồi đã được báo và vẫn giữ kết quả thì không bắt sửa nữa.
            da_bao = set(self.bao_cao[-1].loi_kiem) if self.bao_cao else set()
            loi = [x for x in loi if x not in da_bao]
            if not loi and not thieu:
                return
            buoc = Buoc(
                "CHOT", "Hoàn tất tệp kết quả từ những gì các bước trước đã làm được; không làm lại từ đầu và không thao tác thêm lên phần mềm", "tinh",
                [b.id for b in self.plan.buoc], muc_suy_luan="bo_qua", tep=thieu or list(self.mem.dau_ra), can_du_lieu=[m.ma for m in self.mem.muc.values() if m.loai in pl.PHAI_GAN],
                kiem="; ".join([*loi, *(f"đã có {p}" for p in thieu)]),
            )
            self.plan.buoc.append(buoc)
            await self._thuc_thi(buoc, self.han(HAN_CHUNG), tran_luot=LUOT_BUOC_CHOT, thay_de=True)


def dat(bc: BaoCao, buoc: Buoc) -> bool:
    """Bước dùng được: báo xong, hoặc hết lượt khi đang kiểm lại mà tệp đã đủ."""
    return bc.trang_thai == "xong" or (bc.trang_thai == "chua_xong" and bc.het_luot and bool(buoc.tep) and not bc.loi_kiem)


def dieu_kien_xet(bc: BaoCao, buoc: Buoc, lan: int, duoc: bool) -> list[str]:
    """Lý do phải xét lại plan; rỗng thì đi tiếp."""
    ra = []
    if not duoc:
        ra.append(f"{buoc.id} chưa xong sau {lan} lần làm: {bc.ket_qua[:400]}")
    elif bc.loi_kiem:
        ra.append(f"{buoc.id} báo xong nhưng code kiểm thấy: {'; '.join(bc.loi_kiem)}")
    if bc.gia_dinh_sai:
        ra.append(f"Giả định sai: {'; '.join(bc.gia_dinh_sai)}")
    if buoc.re_nhanh:
        ra.append(f"{buoc.id} vừa đọc xong nguồn trước đó chưa biết có gì")
    return ra


async def lam_bai(
    *, instruction: str, environment: BaseEnvironment, client: AsyncOpenAI, pool: ModelPool, trajectory: TrajectoryLogger,
    model: str, model_nhanh: str, model_manh: str | None, giai_truoc: bool = False,
) -> DieuPhoi | None:
    bat_dau = time.monotonic()
    han = bat_dau + HAN_CHUNG
    dau_vao = await verify.snapshot(environment, instruction, han)
    chung = {"client": client, "pool": pool, "trajectory": trajectory}
    # Tải phần mềm web chạy song song với đọc tài liệu nên hầu như không tốn thêm giờ.
    mem, kq = await asyncio.gather(dung_memory(environment, instruction, model=model_nhanh, deadline=bat_dau + 150, **chung), thu_nguon.tai(environment, instruction, bat_dau + 150))
    await thu_nguon.ghi(mem, kq, de=instruction, environment=environment, model=model_nhanh, deadline=bat_dau + 170, **chung)
    if os.environ.get("HARNESS_CUM") == "thu":
        # Chỉ để đo: lập cụm rồi dừng, không làm bài. Bản ghi nằm cạnh trajectory.
        chia = await cum.lap_cum(de=instruction, mem=mem, model=model, deadline=bat_dau + 260, **chung)
        (trajectory.path.parent / "cum.json").write_text(chia.json() if chia else "null", encoding="utf-8")
        return None
    plan = await pl.soan_plan(de=instruction, mem=mem, model=model, deadline=bat_dau + 210, **chung)
    d = DieuPhoi(mem, plan, instruction, environment, client, pool, trajectory, dau_vao, bat_dau, model, model_nhanh, model_manh, giai_truoc)
    await d.chay()
    return d
