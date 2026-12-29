"""Đơn vị plan: não phụ, sắp xếp công việc thành ít bước kiểm tra được. Không giải nội dung của bài.

Model soạn, code kiểm. Plan không đạt thì model được sửa đúng một lần; hỏng hẳn thì dùng plan dự phòng.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from .boc_tach import goi_json

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory

MAX_BUOC = 6
MAX_TOKENS = 3000
# doc: lấy dữ liệu từ nguồn chưa đọc. tinh: ra kết quả, kể cả ghi tệp. ghi: thao tác làm thay đổi phần mềm, thường không hoàn tác được.
LOAI = ("doc", "tinh", "ghi")
MUC = ("bo_qua", "tat", "thap", "vua")
# Loại nguồn mà thao tác lên nó có thể không hoàn tác được.
PHAN_MEM = ("phần mềm web", "màn hình")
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
    # Bài có thao tác làm thay đổi phần mềm. Không thì chẳng có gì phải tách bước.
    sua_phan_mem: bool = False
    # Từng loại thao tác mà đề hoặc quy định đòi làm trên phần mềm.
    viec_de: list[str] = field(default_factory=list)

    def json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)


LOI_NHAC = """Bạn là trợ lý lập kế hoạch. Bạn chỉ sắp xếp công việc thành các bước; người khác sẽ giải nội dung và thực hiện. Không tự kết luận kết quả của bài, không viết code.

## Chia bước
- Một bước ra một kết quả dùng được ngay. Người thực hiện tự lo mọi việc nhỏ bên trong (đọc, lọc, tính, ghi tệp): đừng liệt kê chúng thành bước.
- `sua_phan_mem`: true nếu đề yêu cầu làm thay đổi phần mềm (gửi thư, duyệt, hủy, sửa, đóng yêu cầu); false nếu chỉ xem, tra cứu rồi ghi tệp.
- Bài chỉ có tệp, hoặc `sua_phan_mem` là false: đúng MỘT bước `tinh`, tự lấy dữ liệu và tạo ra mọi tệp kết quả.
- Bài phải sửa phần mềm (web, màn hình): `tinh` quyết định, `ghi` thao tác; mỗi loại một bước. Chỉ khi map còn nguồn CHƯA ĐỌC mới có thêm bước `doc` ở đầu. Chỉ thêm bước khi phải thao tác xong mới có dữ liệu cho phần sau. Tối đa {max_buoc} bước.
- Có ba loại bước:
  - `doc`: lấy dữ liệu từ nguồn ghi CHƯA ĐỌC trong map; ghi mã nguồn vào `nguon`. Lấy trọn những gì các bước sau cần, kể cả đối tượng được nhắc tới trong dữ liệu vừa đọc.
  - `tinh`: áp quy định vào dữ liệu để ra kết quả hoặc quyết định, rồi ghi luôn tệp kết quả trong cùng bước.
  - `ghi`: thao tác làm thay đổi phần mềm (gửi, duyệt, sửa, hủy, đóng). Nhiều thao tác không hoàn tác được, nên phải tách riêng và phụ thuộc bước quyết định.
- Tệp kết quả báo lại việc đã làm trên phần mềm thì ghi trong chính bước `ghi` cuối cùng, sau khi thao tác xong.

## Mức suy luận của bước (phân vân thì chọn mức thấp hơn; nghĩ nhiều ở việc đơn giản chỉ làm rườm rà)
- bo_qua: việc cơ học, làm thẳng: tải dữ liệu, liệt kê, đổi định dạng, ghi kết quả đã quyết ở bước trước.
- tat: không phải quyết định gì, chỉ cần chỉ dẫn thao tác gọn. Không dùng cho bước `tinh`.
- thap: áp quy định vào dữ liệu để ra quyết định.
- vua: nhiều ngoại lệ chồng nhau, nguồn mâu thuẫn, đề mơ hồ, bài toán tối ưu.

## Trả về đúng một JSON
{{"sua_phan_mem": true,
"buoc": [{{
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
"viec_de": [{{"viec": "một loại thao tác phải làm trên phần mềm", "buoc": "B2"}}],
"khong_lien_quan": {{"#Q09": "lý do ngắn"}}}}

- `viec_de`: rà lại đề và quy định, kê đủ mọi loại thao tác bắt buộc trên phần mềm, mỗi loại một phần tử, cả việc dành cho mục được chấp nhận lẫn mục bị từ chối (duyệt, từ chối kèm lý do, gửi thư báo, đóng yêu cầu...); `buoc` là bước `ghi` sẽ làm việc đó. Đề chỉ cho phép chứ không bắt thì ghi thêm "(được phép)". `sua_phan_mem` là false thì để [].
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


def doc_plan(data: dict[str, Any], mem: Memory, dau_ra: list[str] | None = None) -> Plan:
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
    plan = Plan(buoc, {(k if k in mem.nguon else ma([k])[0]): str(v) for k, v in klq.items() if k.strip()} if isinstance(klq, dict) else {}, loi=loi, sua_phan_mem=co_phan_mem(mem) and (dau_ra is not None or data.get("sua_phan_mem") is not False))
    if plan.sua_phan_mem and dau_ra is None:
        la_ghi = {x.id for x in buoc if x.loai == "ghi"}
        ke_viec = [v for v in data.get("viec_de") or [] if isinstance(v, dict) and str(v.get("viec") or "").strip()] if isinstance(data.get("viec_de"), list) else []
        plan.viec_de = [" ".join(str(v["viec"]).split()) for v in ke_viec]
        if not la_ghi:
            plan.loi.append("đề đòi thay đổi phần mềm mà không có bước `ghi` nào thao tác")
        elif sot := [str(v["viec"]) for v in ke_viec if str(v.get("buoc")) not in la_ghi]:
            plan.loi.append(f"việc chưa thuộc bước `ghi` nào: {'; '.join(sot)}")
        if plan.viec_de and (cuoi := next((x for x in reversed(buoc) if x.loai == "ghi"), None)):
            cuoi.kiem = f"{cuoi.kiem.rstrip('. ;')}; đã làm đủ mọi mục thuộc từng loại việc: {'; '.join(plan.viec_de)}".lstrip("; ")
    chinh_plan(plan, mem)
    plan.loi += kiem_plan(plan, mem, dau_ra, sua_giua_chung=dau_ra is not None)
    return plan


def _chua_doc(mem: Memory) -> list[str]:
    return [n.ma for n in mem.nguon.values() if n.trang_thai.startswith("CHƯA ĐỌC")]


def co_phan_mem(mem: Memory) -> bool:
    return any(n.loai in PHAN_MEM for n in mem.nguon.values())


def _gop(ds: list[Buoc]) -> Buoc:
    """Dồn các bước liền nhau thành một. Tệp tạm chỉ giữ của bước cuối: tệp tạm ở giữa là chuyện nội bộ."""
    if len(ds) == 1:
        return ds[0]
    cuoi, ids = ds[-1], {x.id for x in ds}
    noi = lambda k: list(dict.fromkeys(v for x in ds for v in getattr(x, k)))
    tep = [t for t in noi("tep") if not t.startswith("/tmp/") or t in cuoi.tep]
    bo = [t for t in noi("tep") if t not in tep]
    nang = max(ds, key=lambda x: MUC.index(x.muc_suy_luan))
    dem = [x.so_muc for x in ds if x.tep == tep and x.so_muc is not None]
    return Buoc(
        ds[0].id, "; ".join(dict.fromkeys(x.muc_tieu.rstrip(". ;") for x in ds)), cuoi.loai, [p for p in noi("phu_thuoc") if p not in ids], noi("nguon"),
        nang.muc_suy_luan, nang.ly_do_muc, noi("can_biet"), noi("can_du_lieu"), noi("gia_dinh"), tep, dem[-1] if len(tep) == 1 and dem else None,
        # Câu kiểm nhắc tới tệp tạm đã bỏ thì không còn nghĩa.
        "; ".join(dict.fromkeys(x.kiem.rstrip(". ;") for x in ds if x.kiem and not any(t in x.kiem for t in bo))) or cuoi.kiem,
    )


def _gop_buoc(b: list[Buoc], web: bool) -> list[Buoc]:
    """Chỉ giữ ranh giới có lý do: đọc phần mềm, quyết định, thao tác lên phần mềm. Bài chỉ có tệp thì làm một bước ra kết quả luôn."""
    nhom: list[list[Buoc]] = []
    for x in b:
        t = nhom[-1] if nhom else None
        # Việc cơ học ngay sau thao tác, như ghi tệp báo lại, thuộc luôn bước thao tác.
        if t and (not web or x.loai == t[-1].loai or (t[-1].loai == "ghi" and x.loai == "tinh" and x.muc_suy_luan == "bo_qua")):
            x.loai = t[-1].loai if web else "tinh"
            t.append(x)
        else:
            nhom.append([x])
    ra = [_gop(ds) for ds in nhom]
    moi = {x.id: y.id for ds, y in zip(nhom, ra) for x in ds}
    for y in ra:
        y.phu_thuoc = list(dict.fromkeys(moi.get(p, p) for p in y.phu_thuoc))
    if not web:
        for y in ra:
            y.loai = "tinh"
            if any(not t.startswith("/tmp/") for t in y.tep):
                y.tep = [t for t in y.tep if not t.startswith("/tmp/")]
    return ra


def chinh_plan(plan: Plan, mem: Memory) -> None:
    """Những chỗ code tự sửa được, khỏi tốn một lượt gọi model."""
    b = plan.buoc
    # Mở tệp đã có trong memory không phải là đọc nguồn mới, nên không được tính là bước rẽ nhánh.
    chua = set(_chua_doc(mem))
    for x in list(b):
        if x.loai != "doc" or chua & set(x.nguon):
            continue
        x.loai = "tinh"
        # Chỉ mở tệp, không phải nghĩ gì: bỏ bước, các bước dùng nó tự mở.
        sau = [y for y in b if x.id in y.phu_thuoc]
        if x.muc_suy_luan in ("bo_qua", "tat") and sau and not set(x.tep) & set(mem.dau_ra):
            for y in sau:
                y.phu_thuoc = list(dict.fromkeys(k for p in y.phu_thuoc for k in (x.phu_thuoc if p == x.id else [p])))
                for k in ("can_biet", "can_du_lieu", "gia_dinh"):
                    setattr(y, k, list(dict.fromkeys(getattr(x, k) + getattr(y, k))))
            b.remove(x)
    b[:] = _gop_buoc(b, plan.sua_phan_mem)
    for x in b:  # model hay bày thêm tệp nộp mà đề không đòi
        if mem.dau_ra:
            x.tep = [t for t in x.tep if not t.startswith("/app/output/") or any(t == d or t.startswith(d.rstrip("/") + "/") for d in mem.dau_ra)]
    if len(b) == 1 and not plan.sua_phan_mem:
        b[0].tep = list(dict.fromkeys(b[0].tep + mem.dau_ra))
        b[0].so_muc = b[0].so_muc if len(b[0].tep) == 1 else None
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


def kiem_plan(plan: Plan, mem: Memory, dau_ra: list[str] | None = None, *, sua_giua_chung: bool = False) -> list[str]:
    """Những điều kiện của một plan dùng được mà code tự kiểm được."""
    b = plan.buoc
    if not b:
        return ["không có bước nào"]
    loi: list[str] = []
    if len(b) > MAX_BUOC:
        loi.append(f"có {len(b)} bước, tối đa {MAX_BUOC}: gộp các bước cùng loại")
    if thieu := [t for t in (mem.dau_ra if dau_ra is None else dau_ra) if not any(t in x.tep for x in b)]:
        loi.append(f"chưa có bước nào ghi các đường dẫn này vào `tep`: {', '.join(thieu)}")
    theo_id = {x.id: x for x in b}
    for x in b:
        if not x.kiem:
            loi.append(f"{x.id}: thiếu `kiem`")
        if not sua_giua_chung and x.loai == "ghi" and x.muc_suy_luan == "bo_qua" and not any(theo_id[k].muc_suy_luan != "bo_qua" for k in to_tien(x, theo_id)):
            loi.append(f"{x.id}: bước ghi mà không bước nào trước nó suy luận về nội dung; tăng `muc_suy_luan` hoặc thêm bước quyết định")
    chua = _chua_doc(mem)
    dau_ghi = next((i for i, x in enumerate(b) if x.loai == "ghi"), len(b))
    da_doc = {n for x in b[:dau_ghi] if x.loai == "doc" for n in x.nguon} | set(plan.khong_lien_quan)
    # Chỉ có một bước thì bước đó tự mở nguồn chưa đọc.
    if plan.sua_phan_mem and (sot := [n for n in chua if n not in da_doc]):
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
    if not co_phan_mem(mem):
        return Plan([Buoc("B1", "Làm trọn yêu cầu của đề, ghi đủ tệp kết quả", "tinh", [], [], "vua", can_du_lieu=moi, tep=list(mem.dau_ra), kiem="mỗi yêu cầu của đề có kết quả, đúng dạng")], du_phong=True)
    buoc: list[Buoc] = []
    if chua := [n for n in mem.nguon.values() if n.trang_thai.startswith("CHƯA ĐỌC")]:
        buoc.append(Buoc("B1", f"Lấy toàn bộ dữ liệu cần cho đề từ: {', '.join(n.ten for n in chua)}", "doc", [], [n.ma for n in chua], "bo_qua", kiem="đã lấy đủ mọi trang, mọi mục"))
    truoc = [x.id for x in buoc]
    buoc.append(Buoc(f"B{len(buoc) + 1}", "Áp quy định vào dữ liệu, ra kết quả cho từng yêu cầu của đề", "tinh", truoc, [], "vua", can_du_lieu=moi, kiem="mỗi yêu cầu của đề có một kết quả kèm căn cứ"))
    buoc.append(Buoc(f"B{len(buoc) + 1}", "Thực hiện và ghi kết quả đúng dạng đề yêu cầu", "ghi", [buoc[-1].id], [], "tat", can_du_lieu=moi, tep=list(mem.dau_ra), kiem="đọc lại thấy đủ mục, đúng dạng"))
    return Plan(buoc, du_phong=True, sua_phan_mem=True)


XET_PLAN = """Bạn là trợ lý lập kế hoạch. Công việc đang làm dở; hãy xem các bước CÒN LẠI có phải đổi không. Bạn không giải nội dung và không viết code.

- Mặc định là giữ. Chỉ đổi khi các bước còn lại không thể ra đúng kết quả của đề: thiếu dữ liệu mà bước sau cần, thiếu việc đề yêu cầu, hoặc thứ tự sai. Không đổi để viết lại cho hay hơn, không chia nhỏ thêm.
- Bước đã xong không sửa được. Kết quả của nó sai hoặc thiếu thì thêm bước khắc phục, đặt trước các bước còn lại.
- `doc` lấy dữ liệu, `tinh` quyết định, `ghi` thao tác lên phần mềm.

## Trả về đúng một JSON
Giữ nguyên: {{"giu": true, "ly_do": "dưới 20 từ"}}
Đổi: {{"giu": false, "ly_do": "...", "buoc": [toàn bộ các bước còn lại, cùng dạng và đủ trường như dưới]}}

## Vì sao phải xem lại
{ly_do}

## Đề bài
{de}

## Map
{map}

## Các bước đã làm
{xong}

## Các bước còn lại
{cho}"""


async def xet_plan(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, de: str, mem: Memory, xong: list[Buoc], cho: list[Buoc], ly_do: list[str],
    deadline: float, trajectory: TrajectoryLogger | None = None,
) -> list[Buoc] | None:
    """Các bước còn lại sau khi xét; None là giữ nguyên. Bản sửa không đạt thì cũng giữ nguyên."""
    ket_qua = {m.nguon: m.nguyen_van for m in mem.muc.values() if m.loai == "ket_qua" and not m.bi_thay_boi}
    nhac = XET_PLAN.format(
        ly_do="\n".join(f"- {x}" for x in ly_do), de=de, map=mem.map(), cho=json.dumps([asdict(x) for x in cho], ensure_ascii=False),
        xong="\n".join(f"### {x.id} [{x.loai}] {x.muc_tieu}\n{ket_qua.get(x.id, '')[:2500]}" for x in xong),
    )
    data = await goi_json(client, pool=pool, model=model, noi_dung=nhac, deadline=deadline, trajectory=trajectory, max_tokens=MAX_TOKENS)
    if data is None or data.get("giu") is not False:
        return None
    da_co = {x.id for x in xong}
    ds = [b for b in data.get("buoc") or [] if isinstance(b, dict)] if isinstance(data.get("buoc"), list) else []
    # Bước mới trùng tên bước đã xong thì đổi tên, kể cả chỗ trỏ tới nó.
    doi = {str(b.get("id")): f"{b.get('id')}s" for b in ds if str(b.get("id")) in da_co}
    truoc: set[str] = set()
    tro_xong: dict[str, list[str]] = {}
    for b in ds:
        cu = str(b.get("id"))
        b["id"] = doi.get(cu, cu)
        pt = _chuoi(b.get("phu_thuoc"))
        tro_xong[b["id"]] = [p for p in pt if p in da_co and p not in truoc]
        b["phu_thuoc"] = [doi.get(p, p) for p in pt if p in truoc or p not in da_co]
        truoc.add(cu)
    con_thieu = [p for p in mem.dau_ra if any(p in x.tep for x in cho)]
    moi = doc_plan({**data, "buoc": ds}, mem, dau_ra=con_thieu)
    if moi.loi or len(moi.buoc) + len(xong) > MAX_BUOC + 1:
        return None
    for x in moi.buoc:
        # Không rõ bước mới dựa vào đâu thì cho dựa vào mọi bước đã xong, để nhận được kết quả của chúng.
        x.phu_thuoc = [*(tro_xong.get(x.id) or [y.id for y in xong]), *x.phu_thuoc]
    return moi.buoc


async def soan_plan(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, de: str, mem: Memory, deadline: float, trajectory: TrajectoryLogger | None = None,
) -> Plan:
    gan_ma = (
        "Bước nào cũng được cấp toàn bộ memory, nên chỉ ghi các mã quan trọng nhất và để `khong_lien_quan` rỗng." if mem.nho()
        else "Mọi mã #Q, #Y, #C phải nằm trong `can_du_lieu` của ít nhất một bước, hoặc trong `khong_lien_quan` kèm lý do."
    )
    nhac = LOI_NHAC.format(max_buoc=MAX_BUOC, gan_ma=gan_ma, de=de, map=mem.map(), du_lieu=_du_lieu(mem))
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
