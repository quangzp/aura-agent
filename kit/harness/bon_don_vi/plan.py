"""Đơn vị plan: não phụ, sắp xếp công việc thành ít bước kiểm tra được. Không giải nội dung của bài.

Model soạn, code kiểm. Plan không đạt thì model được sửa đúng một lần; hỏng hẳn thì dùng plan dự phòng.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from . import kinh_nghiem
from .boc_tach import goi_json

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory

MAX_BUOC = 8
MAX_TOKENS = 3000
# doc: lấy dữ liệu từ nguồn chưa đọc. tinh: ra kết quả, kể cả ghi tệp. ghi: thao tác làm thay đổi phần mềm, thường không hoàn tác được.
LOAI = ("doc", "tinh", "ghi")
MUC = ("bo_qua", "tat", "thap", "vua")
# Loại mục mà bước nào đó phải nhận trách nhiệm khi memory lớn.
PHAI_GAN = {"quy_dinh", "ngoai_le", "dinh_nghia", "yeu_cau", "dinh_dang", "chua_phan_loai"}


@dataclass
class Buoc:
    id: str
    muc_tieu: str
    loai: str
    phu_thuoc: list[str] = field(default_factory=list)
    nguon: list[str] = field(default_factory=list)
    muc_suy_luan: str = "thap"
    ly_do_muc: str = ""
    can_biet: list[str] = field(default_factory=list)
    can_du_lieu: list[str] = field(default_factory=list)
    gia_dinh: list[str] = field(default_factory=list)
    tep: list[str] = field(default_factory=list)
    so_muc: int | None = None
    kiem: str = ""

    @property
    def re_nhanh(self) -> bool:
        """Vừa đọc xong nguồn chưa biết có gì thì plan nên được xét lại."""
        return self.loai == "doc"


@dataclass
class Plan:
    buoc: list[Buoc]
    khong_lien_quan: dict[str, str] = field(default_factory=dict)
    # Mã quy định mà model quên, code đã gắn vào mọi bước làm việc.
    gan_them: list[str] = field(default_factory=list)
    # Lỗi còn lại sau khi đã cho sửa; rỗng là đạt.
    loi: list[str] = field(default_factory=list)
    du_phong: bool = False

    def json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)


LOI_NHAC = """Bạn là trợ lý lập kế hoạch. Bạn chỉ sắp xếp công việc thành các bước; người khác sẽ giải nội dung và thực hiện. Không tự kết luận kết quả của bài, không viết code.

## Chia bước
- Một bước là một kết quả kiểm tra được. Gộp việc cùng loại, cùng quy định vào một bước (xét 20 phiếu là một bước). Không tách "đọc quy định" thành bước: quy định đã có trong memory và được cấp sẵn cho bước cần nó.
- Mỗi bước tốn thêm vài lượt gọi model, nên dùng ít bước nhất có thể: việc chỉ có tệp thường 1-2 bước, việc trên phần mềm thường 3-4, tối đa {max_buoc}. Bài dài có hai mảng quy định khác hẳn nhau và kết quả giữa chừng kiểm được riêng thì tách tại chỗ đó.
- Có ba loại bước:
  - `doc`: lấy dữ liệu từ nguồn ghi CHƯA ĐỌC trong map; ghi mã nguồn vào `nguon`. Lấy trọn những gì các bước sau cần, kể cả đối tượng được nhắc tới trong dữ liệu vừa đọc. Nguồn đã đọc thì không có bước `doc`: bước nào cần tự mở tệp.
  - `tinh`: áp quy định vào dữ liệu để ra kết quả hoặc quyết định, rồi ghi luôn tệp kết quả trong cùng bước.
  - `ghi`: thao tác làm thay đổi phần mềm (gửi, duyệt, sửa, hủy, đóng). Nhiều thao tác không hoàn tác được, nên phải tách riêng và phụ thuộc bước quyết định. Các thao tác cùng phần mềm gộp vào một bước.
- Tệp kết quả báo lại việc đã làm trên phần mềm thì ghi trong chính bước `ghi` cuối cùng, sau khi thao tác xong.

## Mức suy luận của bước (phân vân thì chọn mức thấp hơn; nghĩ nhiều ở việc đơn giản chỉ làm rườm rà)
- bo_qua: việc cơ học, làm thẳng: tải dữ liệu, liệt kê, đổi định dạng, ghi kết quả đã quyết ở bước trước.
- tat: không phải quyết định gì, chỉ cần chỉ dẫn thao tác gọn. Không dùng cho bước `tinh`.
- thap: áp quy định vào dữ liệu để ra quyết định.
- vua: nhiều ngoại lệ chồng nhau, nguồn mâu thuẫn, đề mơ hồ, bài toán tối ưu.

## Trả về đúng một JSON
{{"buoc": [{{
  "id": "B1",
  "muc_tieu": "một câu: làm gì, ra cái gì",
  "loai": "doc | tinh | ghi",
  "phu_thuoc": [],
  "nguon": ["N3"],
  "muc_suy_luan": "bo_qua | tat | thap | vua",
  "ly_do_muc": "dưới 15 từ",
  "can_biet": ["mỗi ý một nhu cầu thông tin, bằng từ ngữ của tài liệu"],
  "can_du_lieu": ["#Q03"],
  "gia_dinh": [],
  "tep": ["đường dẫn tệp bước này tạo ra; tệp trung gian đặt trong /tmp"],
  "so_muc": null,
  "kiem": "dấu hiệu cụ thể cho biết bước đã xong và đúng"
}}],
"khong_lien_quan": {{"#Q09": "lý do ngắn"}}}}

- `can_du_lieu`: chỉ dùng mã có trong danh sách dưới. {gan_ma}
- `gia_dinh`: điều chưa kiểm được mà nếu sai thì phải đổi các bước. Thường là []. Không ghi chuyện hiển nhiên như phiên còn hạn, thư mục tồn tại, dữ liệu đúng.
- `so_muc`: chỉ ghi khi bước tạo đúng một tệp và đề đã cho biết chắc tệp có bao nhiêu mục: số dòng dữ liệu của CSV, số phần tử của mảng JSON, số khóa ngoài cùng của đối tượng JSON. Không thì null.

## Đề bài
{de}

## Map
{map}

## Dữ liệu trong memory
{du_lieu}"""


def _du_lieu(mem: Memory) -> str:
    """Memory nhỏ thì plan thấy nguyên văn, trừ mục của đề vì đề đã in đủ; lớn thì chỉ thấy danh mục."""
    if not mem.nho():
        return mem.danh_muc()
    ma_de = next(iter(mem.nguon), None)
    con = [m for m in mem.muc.values() if not m.bi_thay_boi]
    return "\n\n".join(["\n".join(m.ten() for m in con if m.nguon == ma_de), *(m.day_du() for m in con if m.nguon != ma_de)])


def _chuoi(v: Any) -> list[str]:
    v = [v] if isinstance(v, str) else v
    return [" ".join(x.split()) for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []


def doc_plan(data: dict[str, Any], mem: Memory) -> Plan:
    """Đổi JSON của model thành Plan và ghi mọi chỗ sai vào `loi`. Trường hỏng thì thay bằng giá trị an toàn."""
    loi: list[str] = []
    buoc: list[Buoc] = []
    ma = lambda ds: [x if x.startswith("#") else f"#{x}" for x in _chuoi(ds)]
    nguon = lambda ds: [x for x in (y.lstrip("#") for y in _chuoi(ds)) if x in mem.nguon]
    for i, b in enumerate(data.get("buoc") if isinstance(data.get("buoc"), list) else [], 1):
        if not isinstance(b, dict) or not str(b.get("muc_tieu") or "").strip():
            loi.append(f"bước thứ {i} thiếu `muc_tieu`")
            continue
        x = Buoc(
            id=str(b.get("id") or f"B{i}"), muc_tieu=" ".join(str(b["muc_tieu"]).split()), loai=str(b.get("loai")), phu_thuoc=_chuoi(b.get("phu_thuoc")), nguon=nguon(b.get("nguon")),
            muc_suy_luan=str(b.get("muc_suy_luan")), ly_do_muc=str(b.get("ly_do_muc") or ""), can_biet=_chuoi(b.get("can_biet")),
            can_du_lieu=ma(b.get("can_du_lieu")), gia_dinh=_chuoi(b.get("gia_dinh")), tep=_chuoi(b.get("tep")),
            so_muc=n if isinstance(n := b.get("so_muc"), int) and not isinstance(n, bool) and n >= 0 else None,
            kiem=" ".join(str(b.get("kiem") or "").split()),
        )
        if len(x.tep) != 1 or not x.tep[0].endswith((".csv", ".json")) or x.so_muc == 1:
            # Nhiều tệp hoặc định dạng khác thì không rõ số này đếm gì; 1 thường là model đếm "một tệp".
            x.so_muc = None
        # Ghi mã nguồn (N2) thay cho mã mục nghĩa là cần mọi mục của nguồn đó.
        x.can_du_lieu = list(dict.fromkeys(k for m in x.can_du_lieu for k in ([v.ma for v in mem.muc.values() if v.nguon == m[1:]] if m[1:] in mem.nguon else [m])))
        if x.loai not in LOAI:
            loi.append(f"{x.id}: `loai` phải là một trong {', '.join(LOAI)}")
            x.loai = "tinh"
        if x.muc_suy_luan not in MUC:
            loi.append(f"{x.id}: `muc_suy_luan` phải là một trong {', '.join(MUC)}")
            x.muc_suy_luan = "thap"
        if la := [m for m in x.can_du_lieu if m not in mem.muc]:
            if not mem.nho():  # memory nhỏ thì bước nào cũng được cấp hết, mã lạ không gây thiếu
                loi.append(f"{x.id}: mã không có trong memory: {', '.join(la)}")
            x.can_du_lieu = [m for m in x.can_du_lieu if m in mem.muc]
        truoc = {t.id for t in buoc}
        if x.id in truoc:
            loi.append(f"trùng id {x.id}")
            x.id = f"{x.id}_{i}"
        if la := [p for p in x.phu_thuoc if p not in truoc]:
            loi.append(f"{x.id}: `phu_thuoc` chỉ được trỏ tới bước đứng trước, sai: {', '.join(la)}")
            x.phu_thuoc = [p for p in x.phu_thuoc if p in truoc]
        buoc.append(x)
    klq = data.get("khong_lien_quan")
    plan = Plan(buoc, {(k if k in mem.nguon else ma([k])[0]): str(v) for k, v in klq.items() if k.strip()} if isinstance(klq, dict) else {}, loi=loi)
    chinh_plan(plan, mem)
    plan.loi += kiem_plan(plan, mem)
    return plan


def _chua_doc(mem: Memory) -> list[str]:
    return [n.ma for n in mem.nguon.values() if n.trang_thai.startswith("CHƯA ĐỌC")]


def chinh_plan(plan: Plan, mem: Memory) -> None:
    """Những chỗ code tự sửa được, khỏi tốn một lượt gọi model."""
    b = plan.buoc
    # Mở tệp đã có trong memory không phải là đọc nguồn mới, nên không được tính là bước rẽ nhánh.
    chua = set(_chua_doc(mem))
    for x in list(b):
        if x.loai != "doc" or chua & set(x.nguon):
            continue
        x.loai = "tinh"
        # Chỉ mở tệp, không phải nghĩ gì: dồn vào các bước dùng nó.
        sau = [y for y in b if x.id in y.phu_thuoc]
        if x.muc_suy_luan in ("bo_qua", "tat") and sau and not set(x.tep) & set(mem.dau_ra):
            for y in sau:
                y.muc_tieu = f"{x.muc_tieu.rstrip('.')}. Rồi: {y.muc_tieu}"
                y.phu_thuoc = list(dict.fromkeys(k for p in y.phu_thuoc for k in (x.phu_thuoc if p == x.id else [p])))
                for k in ("can_biet", "can_du_lieu", "gia_dinh"):
                    setattr(y, k, list(dict.fromkeys(getattr(x, k) + getattr(y, k))))
            b.remove(x)
    # Bước cuối chỉ chép kết quả ra tệp thì gộp vào bước trước. Có phần mềm trong bài thì chỉ gộp vào một bước `ghi`,
    # vì không chắc bước cuối có thao tác lên phần mềm hay không, và thao tác thì phải tách khỏi bước quyết định.
    while len(b) > 1 and (x := b[-1]).muc_suy_luan in (("bo_qua",) if chua else ("bo_qua", "tat")) and x.loai != "doc" and x.tep and set(x.tep) <= set(mem.dau_ra):
        t = b[-2]
        if x.phu_thuoc != [t.id] or t.loai == "doc" or (chua and t.loai != "ghi"):
            break
        t.tep = [k for k in t.tep if not k.startswith("/tmp/") and k not in x.tep] + x.tep
        t.so_muc = x.so_muc if len(t.tep) == 1 else None
        # Không chép câu của bước cuối: nó hay nói "chuyển từ tệp tạm sang", mà tệp tạm không còn nữa.
        t.muc_tieu = f"{t.muc_tieu.rstrip('.')}. Ghi kết quả ra {', '.join(x.tep)}."
        # Tệp tạm của bước trước không còn cần nữa, nên bỏ luôn câu kiểm nhắc tới nó.
        t.kiem = x.kiem if "/tmp/" in t.kiem or not t.kiem else f"{t.kiem.rstrip('.')}. {x.kiem}"
        for k in ("can_biet", "can_du_lieu", "gia_dinh"):
            setattr(t, k, list(dict.fromkeys(getattr(t, k) + getattr(x, k))))
        b.pop()
    lam = [x for x in b if x.loai != "doc"]
    if not lam:
        return
    # Không suy luận mà quyết theo quy định nhiều điều kiện thì hay sai: đã hỏi đơn vị suy luận thì phải bật suy luận.
    for x in lam:
        if x.loai == "tinh" and x.muc_suy_luan == "tat":
            x.muc_suy_luan = "thap"
    # Memory lớn: quy định chưa ai nhận thì đưa cho mọi bước làm việc. Thừa vài trăm token đỡ hại hơn thiếu một ngoại lệ.
    if not mem.nho():
        da = {m for x in b for m in x.can_du_lieu} | set(plan.khong_lien_quan)
        plan.gan_them = [m.ma for m in mem.muc.values() if m.loai in PHAI_GAN and not m.bi_thay_boi and m.ma not in da]
        for x in lam:
            x.can_du_lieu += plan.gan_them
    if nghi := [f"{n.ma} ({n.nghi_ngo})" for n in mem.nguon.values() if n.nghi_ngo]:
        lam[0].kiem = f"{lam[0].kiem.rstrip('.')}. Đã đối chiếu với bản gốc của {', '.join(nghi)}".lstrip(". ") if lam[0].kiem else ""


def kiem_plan(plan: Plan, mem: Memory) -> list[str]:
    """Những điều kiện của một plan dùng được mà code tự kiểm được."""
    b = plan.buoc
    if not b:
        return ["không có bước nào"]
    loi: list[str] = []
    if len(b) > MAX_BUOC:
        loi.append(f"có {len(b)} bước, tối đa {MAX_BUOC}: gộp các bước cùng loại")
    if thieu := [t for t in mem.dau_ra if not any(t in x.tep for x in b)]:
        loi.append(f"chưa có bước nào ghi các đường dẫn này vào `tep`: {', '.join(thieu)}")
    theo_id = {x.id: x for x in b}
    for x in b:
        if not x.kiem:
            loi.append(f"{x.id}: thiếu `kiem`")
        if x.loai == "ghi" and x.muc_suy_luan == "bo_qua" and not any(theo_id[k].muc_suy_luan != "bo_qua" for k in to_tien(x, theo_id)):
            loi.append(f"{x.id}: bước ghi mà không bước nào trước nó suy luận về nội dung; tăng `muc_suy_luan` hoặc thêm bước quyết định")
    chua = _chua_doc(mem)
    dau_ghi = next((i for i, x in enumerate(b) if x.loai == "ghi"), len(b))
    da_doc = {n for x in b[:dau_ghi] if x.loai == "doc" for n in x.nguon} | set(plan.khong_lien_quan)
    if sot := [n for n in chua if n not in da_doc]:
        loi.append(f"nguồn {', '.join(sot)} CHƯA ĐỌC: cần bước `doc` ghi mã đó trong `nguon`, trước mọi bước `ghi`; không cần đọc thì ghi vào `khong_lien_quan` kèm lý do")
    return loi


def to_tien(x: Buoc, theo_id: dict[str, Buoc]) -> set[str]:
    """Mọi bước mà `x` phụ thuộc, kể cả gián tiếp."""
    ra: set[str] = set()
    cho = list(x.phu_thuoc)
    while cho:
        if (k := cho.pop()) not in ra and k in theo_id:
            ra.add(k)
            cho += theo_id[k].phu_thuoc
    return ra


def plan_du_phong(mem: Memory) -> Plan:
    """Khi model không ra plan nào: đọc nguồn còn thiếu, quyết định, rồi ghi."""
    moi = [m.ma for m in mem.muc.values() if m.loai in PHAI_GAN and not m.bi_thay_boi]
    buoc: list[Buoc] = []
    if chua := [n for n in mem.nguon.values() if n.trang_thai.startswith("CHƯA ĐỌC")]:
        buoc.append(Buoc("B1", f"Lấy toàn bộ dữ liệu cần cho đề từ: {', '.join(n.ten for n in chua)}", "doc", [], [n.ma for n in chua], "bo_qua", kiem="đã lấy đủ mọi trang, mọi mục"))
    truoc = [x.id for x in buoc]
    buoc.append(Buoc(f"B{len(buoc) + 1}", "Áp quy định vào dữ liệu, ra kết quả cho từng yêu cầu của đề", "tinh", truoc, [], "vua", can_du_lieu=moi, kiem="mỗi yêu cầu của đề có một kết quả kèm căn cứ"))
    buoc.append(Buoc(f"B{len(buoc) + 1}", "Thực hiện và ghi kết quả đúng dạng đề yêu cầu", "ghi", [buoc[-1].id], [], "tat", can_du_lieu=moi, tep=list(mem.dau_ra), kiem="đọc lại thấy đủ mục, đúng dạng"))
    return Plan(buoc, du_phong=True)


async def soan_plan(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, de: str, mem: Memory, deadline: float, trajectory: TrajectoryLogger | None = None,
) -> Plan:
    gan_ma = (
        "Bước nào cũng được cấp toàn bộ memory, nên chỉ ghi các mã quan trọng nhất và để `khong_lien_quan` rỗng." if mem.nho()
        else "Mọi mã #Q, #Y, #C phải nằm trong `can_du_lieu` của ít nhất một bước, hoặc trong `khong_lien_quan` kèm lý do."
    )
    nhac = LOI_NHAC.format(max_buoc=MAX_BUOC, gan_ma=gan_ma, de=de, map=mem.map(), du_lieu=_du_lieu(mem))
    if luu_y := kinh_nghiem.lay("plan", nhac):
        nhac += f"\n\n{luu_y}"
    goi = {"pool": pool, "model": model, "deadline": deadline, "trajectory": trajectory, "max_tokens": MAX_TOKENS}
    data = await goi_json(client, noi_dung=nhac, **goi)
    if data is None:
        return plan_du_phong(mem)
    plan = doc_plan(data, mem)
    if plan.loi:
        sua = f"{nhac}\n\n## Kế hoạch bạn vừa soạn\n{json.dumps(data, ensure_ascii=False)}\n\n## Lỗi phải sửa\n" + "\n".join(f"- {x}" for x in plan.loi) + "\n\nTrả về lại toàn bộ JSON đã sửa, giữ nguyên phần không lỗi."
        if (moi := await goi_json(client, noi_dung=sua, **goi)) is not None and len((p2 := doc_plan(moi, mem)).loi) < len(plan.loi):
            plan = p2
    return plan if plan.buoc else plan_du_phong(mem)
