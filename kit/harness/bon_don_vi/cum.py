"""Cụm việc: gom phần đầu ra, phép tính, dữ liệu vào, tệp và quy định dính nhau thành phần việc trọn vẹn cho một agent.

Model lần ngược từ đầu ra và điền khung `viec`; code gom, nên cùng một khung luôn ra cùng một cách chia:
- chung phép tính hoặc quyết định thì chung cụm;
- nhiều việc cùng phải đọc hiểu một tệp thì phần đọc thành cụm riêng, làm một lần;
- chỉ chung quy định thì vẫn tách, mỗi cụm nhận một bản.
Thứ gì không việc nào nhận thì mọi cụm đều được báo.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from .boc_tach import goi_json
from .plan import PHAI_GAN, _chuoi, _du_lieu, co_phan_mem

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger
    from .memory import Memory, Nguon

MAX_CUM = 4
# Ít tệp phải đọc hiểu hơn mức này thì một agent đọc hết được, tách ra chỉ thêm request.
IT_TEP = 8
MAX_TOKENS = 4000
LOAI = ("doc", "tinh", "ghi")
_DUOI_DOC = (".pdf", ".png", ".jpg", ".jpeg", ".docx", ".txt", ".md", ".eml", ".html", ".htm")


@dataclass
class Ho:
    """Các tệp cùng thư mục, tên chỉ khác số thứ tự hoặc một chữ cái; model nhắc cả họ bằng một mã."""
    ma: str
    ten: str
    nguon: list[str]
    phai_doc: bool
    mo_ta: str = ""


@dataclass
class Viec:
    id: str
    loai: str
    lam: str
    tep: list[str] = field(default_factory=list)  # mã họ tệp
    dung: list[str] = field(default_factory=list)  # việc cho kết quả mà việc này cần
    quy_dinh: list[str] = field(default_factory=list)
    ra: list[str] = field(default_factory=list)


@dataclass
class Cum:
    id: str
    loai: str
    viec: list[Viec]
    tep: list[str]
    quy_dinh: list[str]
    ra: list[str]
    cho: list[str] = field(default_factory=list)  # cụm phải xong trước


@dataclass
class ChiaCum:
    cum: list[Cum]
    ho: dict[str, Ho]
    loi: list[str] = field(default_factory=list)
    chua_nhan: list[str] = field(default_factory=list)  # tệp, quy định, phần đầu ra không việc nào nhận
    khong_dung: dict[str, str] = field(default_factory=dict)

    def json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=1)

    def dot(self) -> list[list[str]]:
        """Các đợt chạy: cụm trong cùng một đợt không chờ nhau."""
        xong: set[str] = set()
        ra: list[list[str]] = []
        while con := [c for c in self.cum if c.id not in xong]:
            dot = [c.id for c in con if set(c.cho) <= xong]
            if not dot:
                raise ValueError("các cụm chờ nhau thành vòng")
            ra.append(dot)
            xong |= set(dot)
        return ra


LOI_NHAC = """Bạn tách một đề bài văn phòng thành các việc, để người khác chia cho nhiều người làm. Bạn không giải nội dung, không viết code.

Lần NGƯỢC từ kết quả phải nộp:
1. Kê mọi phần đầu ra: từng trường trong JSON phải nộp, từng tệp phải tạo, từng loại thao tác phải làm trên phần mềm.
2. Với mỗi phần: phải tính hoặc quyết định gì, cần dữ liệu nào, ở tệp nào, theo quy định nào.
3. Hai phần đầu ra cùng dựa vào một phép tính hay một quyết định thì là MỘT việc có nhiều `ra`. Kết quả trung gian nhiều việc cùng cần thì là một việc riêng, các việc kia trỏ tới nó trong `dung`.

Có ba loại việc:
- `doc`: đọc hiểu tài liệu, ảnh, thư rồi ghi thành bảng, mỗi tệp một dòng. Một bộ nhiều tệp cùng kiểu là một việc, không tách theo từng tệp.
- `tinh`: áp quy định vào dữ liệu để ra kết quả, gồm cả ghi tệp kết quả.
- `ghi`: thao tác làm thay đổi phần mềm (gửi thư, duyệt, sửa, hủy).

Thường có 2 tới 6 việc. Đừng tách những bước nhỏ nối tiếp nhau của cùng một phép tính.

## Trả về đúng một JSON
{{"viec": [{{"id": "V1", "loai": "doc | tinh | ghi", "lam": "một câu: làm gì, ra bảng hay kết quả gì",
  "tep": ["F2"], "dung": ["id việc cho kết quả mà việc này cần"], "quy_dinh": ["#Q01"], "ra": ["phần đầu ra, để [] nếu là kết quả trung gian"]}}],
"khong_dung": {{"F9": "vì sao chắc chắn không cần"}}}}

- `tep`: chỉ dùng mã F trong danh sách tệp. Tệp chứa quy định cũng ghi mã F của nó cho việc phải áp dụng.
- `quy_dinh`: mã mục trong phần dữ liệu. Một quy định dùng cho nhiều việc thì ghi ở mọi việc đó.
- `khong_dung`: chỉ ghi khi nội dung cho thấy rõ là không liên quan. Tên tệp nghe lạ chưa phải lý do; chưa chắc thì gắn cho việc gần nhất.

## Đề bài
{de}

## Danh sách tệp
{tep}

## Dữ liệu đã đọc
{du_lieu}"""


def gom_ho(mem: Memory) -> dict[str, Ho]:
    """Gọi tên cả bộ tệp bằng một mã, để đề 50 tệp vẫn kê được đủ trong vài dòng."""
    nhom: dict[tuple[str, str], list[Nguon]] = {}
    for n in list(mem.nguon.values())[1:]:  # nguồn đầu là chính đề bài
        thu_muc, _, ten = n.ten.rpartition("/")
        khuon = re.sub(r"\d+|(?<![^\W_])[a-zA-Z](?![^\W_])", "#", ten) if "." in ten and not n.ten.startswith("http") else n.ten
        nhom.setdefault((thu_muc, khuon), []).append(n)
    ra: dict[str, Ho] = {}
    for (thu_muc, khuon), ds in nhom.items():
        n = ds[0]
        phai_doc = n.loai in ("pdf", "ảnh") or (n.loai in ("văn bản", "tệp kèm") and n.ten.lower().endswith(_DUOI_DOC))
        chua = sum("CHƯA" in x.trang_thai for x in ds)
        mo_ta = "; ".join(x for x in (n.loai, f"{chua} tệp chưa có chữ" if chua else "", f"{'ví dụ ' if len(ds) > 1 else ''}{n.tom_tat[:160]}" if n.tom_tat else "") if x)
        ra[f"F{len(ra) + 1}"] = Ho(f"F{len(ra) + 1}", n.ten if len(ds) == 1 else f"{thu_muc}/{khuon}", [x.ma for x in ds], phai_doc, mo_ta)
    return ra


def in_ho(ho: dict[str, Ho]) -> str:
    return "\n".join(f"- {h.ma} {h.ten}{f' ({len(h.nguon)} tệp, # là phần khác nhau)' if len(h.nguon) > 1 else ''}: {h.mo_ta}" for h in ho.values())


def truong_json(de: str) -> list[str]:
    """Các khóa ngoài cùng của mẫu JSON trong đề. Mẫu có chỗ giữ như <số> nên không đọc bằng json.loads được."""
    ra: list[str] = []
    for khoi in re.findall(r"```(?:json)?\s*\n(.*?)```", de, re.S):
        if not khoi.lstrip().startswith("{"):
            continue
        sau = 0
        for m in re.finditer(r'"((?:[^"\\]|\\.)*)"(\s*:)?|[{}\[\]]', khoi):
            if m[0] in "{[":
                sau += 1
            elif m[0] in "}]":
                sau -= 1
            elif m[2] and sau == 1:
                ra.append(m[1])
    return list(dict.fromkeys(ra))


def doc_viec(data: dict[str, Any], mem: Memory, ho: dict[str, Ho], de: str) -> tuple[list[Viec], dict[str, str], list[str]]:
    """Khung model điền → (việc, thứ không dùng, lỗi). Chỗ trỏ sai thì bỏ và báo."""
    loi: list[str] = []
    viec: dict[str, Viec] = {}
    tho = [v for v in data.get("viec") or [] if isinstance(v, dict)] if isinstance(data.get("viec"), list) else []
    for i, v in enumerate(tho, 1):
        x = Viec(str(v.get("id") or f"V{i}"), str(v.get("loai")), " ".join(str(v.get("lam") or "").split()), _chuoi(v.get("tep")), _chuoi(v.get("dung")),
                 [q if q.startswith("#") else f"#{q}" for q in _chuoi(v.get("quy_dinh"))], _chuoi(v.get("ra")))
        if x.id in viec:
            loi.append(f"trùng id {x.id}")
            x.id = f"{x.id}_{i}"
        if not x.lam:
            loi.append(f"{x.id}: thiếu `lam`")
        if x.loai not in LOAI:
            loi.append(f"{x.id}: `loai` phải là một trong {', '.join(LOAI)}")
            x.loai = "tinh"
        viec[x.id] = x
    for x in viec.values():
        # Bài không có phần mềm thì "ghi" chỉ là ghi tệp kết quả.
        if x.loai == "ghi" and not co_phan_mem(mem):
            x.loai = "tinh"
        for ten, co in (("tep", ho), ("dung", viec), ("quy_dinh", mem.muc)):
            if la := [k for k in getattr(x, ten) if k not in co or k == x.id]:
                loi.append(f"{x.id}: `{ten}` có mã không tồn tại: {', '.join(la)}")
            setattr(x, ten, list(dict.fromkeys(k for k in getattr(x, ten) if k in co and k != x.id)))
        # Nhật ký, bảng, cấu hình do script đọc: không phải việc đọc hiểu, để chung với phần tính.
        if x.loai == "doc" and x.tep and not any(ho[f].phai_doc for f in x.tep):
            x.loai = "tinh"
    for x in viec.values():
        # Bảng số liệu không đi qua tay người đọc: chép lại có thể sai, phần tính mở thẳng tệp gốc.
        if x.loai == "doc" and (bang := [f for f in x.tep if not ho[f].phai_doc]):
            for y in viec.values():
                if y.loai == "tinh" and x.id in y.dung:
                    y.tep = list(dict.fromkeys([*y.tep, *bang]))
    ds = list(viec.values())
    if not ds:
        return [], {}, ["không có việc nào"]
    if _co_vong({x.id: set(x.dung) for x in ds}):
        loi.append("các việc cần kết quả của nhau thành vòng: `dung` chỉ được trỏ tới việc làm trước")
        truoc: set[str] = set()
        for x in ds:
            x.dung = [k for k in x.dung if k in truoc]
            truoc.add(x.id)
    ke = " ".join(r for x in ds for r in x.ra)
    if sot := [t for t in truong_json(de) if not re.search(rf"(?<!\w){re.escape(t)}(?!\w)", ke)]:
        loi.append(f"phần đầu ra chưa việc nào nhận trong `ra`: {', '.join(sot)}")
    bo = data.get("khong_dung")
    bo = {str(k): str(v) for k, v in bo.items() if k in ho} if isinstance(bo, dict) else {}
    # Chưa đọc thì không ai biết nó có liên quan hay không; lý do model đưa ra khi đó là đoán theo tên.
    return ds, {k: v for k, v in bo.items() if not chua_doc(ho[k], mem)}, loi


def chua_doc(h: Ho, mem: Memory) -> bool:
    return any("CHƯA" in mem.nguon[n].trang_thai for n in h.nguon)


def giao_tep_sot(viec: list[Viec], ho: dict[str, Ho], khong_dung: dict[str, str]) -> None:
    """Tệp phải đọc mà không việc nào nhận: giao cho việc đọc đang có, hoặc lập một việc đọc mà mọi phép tính đều chờ."""
    co = {f for x in viec for f in x.tep} | khong_dung.keys()
    if not (sot := [h.ma for h in ho.values() if h.phai_doc and h.ma not in co]):
        return
    doc = [x for x in viec if x.loai == "doc"]
    if doc:
        nhan = max(doc, key=lambda x: (not x.dung, len(x.tep)))
        nhan.tep += sot
    else:
        nhan = Viec("DS", "doc", "Đọc các tệp chưa rõ có liên quan không, ghi lại điều ảnh hưởng tới kết quả", sot)
        for x in viec:
            x.dung.append(nhan.id)
        viec.insert(0, nhan)


def _co_vong(cho: dict[str, set[str]]) -> bool:
    con = {k: v - {k} for k, v in cho.items()}
    while con:
        het = [k for k, v in con.items() if not v & con.keys()]
        if not het:
            return True
        for k in het:
            del con[k]
    return False


def tach_doc_chung(viec: list[Viec], ho: dict[str, Ho]) -> list[Viec]:
    """Tệp phải đọc hiểu mà nhiều việc cùng cần: chỉ một việc `doc` đọc, các việc kia lấy kết quả của nó."""
    ra = list(viec)
    for f in [h for h in ho.values() if h.phai_doc]:
        dung = [x for x in ra if f.ma in x.tep]
        nguoi_doc = [x for x in dung if x.loai == "doc"]
        if len(dung) < 2:
            continue
        if not nguoi_doc:
            if len(f.nguon) == 1:
                continue  # một tệp lẻ, thường là quy định: đưa mỗi việc một bản rẻ hơn là chờ người khác tóm lại
            moi = Viec(f"D{f.ma[1:]}", "doc", f"Đọc {f.ten}, ghi thành bảng, mỗi tệp một dòng, đủ dữ kiện cho: {'; '.join(x.lam for x in dung)}", [f.ma], quy_dinh=list(dict.fromkeys(q for x in dung for q in x.quy_dinh)))
            ra.insert(0, moi)
            nguoi_doc = [moi]
        for x in dung:
            if x.loai == "doc" or len(f.nguon) == 1:
                continue
            thu = {y.id: set(y.dung) | ({nguoi_doc[0].id} if y is x else set()) for y in ra}
            if not _co_vong(thu):
                x.tep.remove(f.ma)
                x.dung = list(dict.fromkeys([*x.dung, nguoi_doc[0].id]))
    return ra


def gom(viec: list[Viec], ho: dict[str, Ho], toi_da: int = MAX_CUM) -> list[Cum]:
    """Gom việc thành cụm. Không gộp thao tác phần mềm với phần quyết định, và không bao giờ để các cụm chờ nhau thành vòng."""
    theo_id = {x.id: x for x in viec}
    nhom = {x.id: [x.id] for x in viec}

    def cua(i: str) -> str:
        return next(k for k, ds in nhom.items() if i in ds)

    def cho(k: str) -> set[str]:
        return {cua(d) for i in nhom[k] for d in theo_id[i].dung} - {k}

    def loai(k: str) -> str:
        ds = {theo_id[i].loai for i in nhom[k]}
        return "ghi" if "ghi" in ds else "tinh" if "tinh" in ds else "doc"

    def tap(k: str, *ten: str) -> set[str]:
        return {v for i in nhom[k] for t in ten for v in getattr(theo_id[i], t)}

    def gop(a: str, b: str) -> bool:
        """Gộp `b` vào `a` nếu không sinh vòng."""
        if a == b or (loai(a) == "ghi") != (loai(b) == "ghi"):
            return False
        thu = {k: {a if d == b else d for d in cho(k)} for k in nhom if k != b}
        thu[a] |= {d for d in cho(b)}
        if _co_vong({k: v - {k} for k, v in thu.items()}):
            return False
        nhom[a] += nhom.pop(b)
        return True

    def gop_het(cap: Any) -> None:
        while any(gop(a, b) for a in list(nhom) for b in list(nhom) if a in nhom and b in nhom and a != b and cap(a, b)):
            pass

    ghi = lambda k: loai(k) == "ghi"
    gop_het(lambda a, b: ghi(a) and ghi(b))
    if sum(len(ho[f].nguon) for f in {f for x in viec for f in x.tep} if ho[f].phai_doc) < IT_TEP:
        gop_het(lambda a, b: not ghi(a) and not ghi(b))
    # Phép tính nối tiếp nhau hoặc cùng dựa vào một kết quả, một bộ tệp dữ liệu thì cùng một người tính.
    tinh2 = lambda a, b: loai(a) == loai(b) == "tinh"
    chung = lambda a, b: a in cho(b) or bool(cho(a) & cho(b)) or bool({f for f in tap(a, "tep") & tap(b, "tep") if not _quy_dinh_le(ho[f])})
    gop_het(lambda a, b: tinh2(a, b) and chung(a, b))
    while len(nhom) > toi_da:
        # Vẫn nhiều: gộp cặp dính nhau nhất, ưu tiên cùng loại; bằng nhau thì chọn cặp ít tệp để các cụm đều nhau.
        so_tep = lambda k: sum(len(ho[f].nguon) for f in tap(k, "tep"))
        cap = sorted(
            ((a, b) for a in nhom for b in nhom if a != b and not ghi(a) and not ghi(b)),
            key=lambda p: (loai(p[0]) != loai(p[1]), -len(tap(p[0], "tep", "quy_dinh") & tap(p[1], "tep", "quy_dinh")) - (p[0] in cho(p[1])), so_tep(p[0]) + so_tep(p[1])),
        )
        if not any(gop(a, b) for a, b in cap):
            break
    thu_tu, xong = [], set()
    while len(thu_tu) < len(nhom):
        for k in nhom:
            if k not in xong and cho(k) <= xong:
                thu_tu.append(k)
                xong.add(k)
    ten = {k: f"C{i}" for i, k in enumerate(thu_tu, 1)}
    noi = lambda k, t: list(dict.fromkeys(v for i in nhom[k] for v in getattr(theo_id[i], t)))
    return [Cum(ten[k], loai(k), [theo_id[i] for i in nhom[k]], noi(k, "tep"), noi(k, "quy_dinh"), noi(k, "ra"), sorted(ten[d] for d in cho(k))) for k in thu_tu]


def _quy_dinh_le(h: Ho) -> bool:
    """Tệp đọc đứng một mình thường là quy định hay bảng tra; chung nó không có nghĩa là chung phép tính."""
    return h.phai_doc and len(h.nguon) == 1


def chia(data: dict[str, Any], mem: Memory, de: str, ho: dict[str, Ho] | None = None) -> ChiaCum:
    ho = ho or gom_ho(mem)
    viec, khong_dung, loi = doc_viec(data, mem, ho, de)
    if viec:
        giao_tep_sot(viec, ho, khong_dung)
    co_tep = {f for x in viec for f in x.tep}
    co_qd = {q for x in viec for q in x.quy_dinh}
    ke = " ".join(r for x in viec for r in x.ra)
    # Tệp đã giao cho việc nào thì quy định bóc từ tệp đó coi như việc ấy đã nhận.
    nguon_co = {n for f in co_tep for n in ho[f].nguon}
    chua = [f for f in ho if f not in co_tep and f not in khong_dung]
    chua += [m.ma for m in mem.muc.values() if m.loai in PHAI_GAN and not m.bi_thay_boi and m.ma not in co_qd and m.nguon not in nguon_co]
    chua += [t for t in truong_json(de) if not re.search(rf"(?<!\w){re.escape(t)}(?!\w)", ke)]
    return ChiaCum(gom(tach_doc_chung(viec, ho), ho) if viec else [], ho, loi, chua, khong_dung)


async def lap_cum(
    client: AsyncOpenAI, *, pool: ModelPool, model: str, de: str, mem: Memory, deadline: float, trajectory: TrajectoryLogger | None = None,
) -> ChiaCum | None:
    """Một request điền khung, sai thì sửa một lần. None nếu không ra được việc nào: bài làm một mạch như thường."""
    ho = gom_ho(mem)
    nhac = LOI_NHAC.format(de=de, tep=in_ho(ho), du_lieu=_du_lieu(mem))
    goi = {"pool": pool, "model": model, "deadline": deadline, "trajectory": trajectory, "max_tokens": MAX_TOKENS}
    if (data := await goi_json(client, noi_dung=nhac, **goi)) is None:
        return None
    ra = chia(data, mem, de, ho)
    if can_sua := ra.loi + ([f"tệp chưa việc nào nhận: {', '.join(sot)}"] if (sot := [f for f in ra.chua_nhan if f in ho]) else []):
        sua = f"{nhac}\n\n## Bản bạn vừa tách\n{json.dumps(data, ensure_ascii=False)}\n\n## Phải sửa\n" + "\n".join(f"- {x}" for x in can_sua) + "\n\nTrả về lại toàn bộ JSON đã sửa, giữ nguyên phần không lỗi."
        if (moi := await goi_json(client, noi_dung=sua, **goi)) is not None:
            r2 = chia(moi, mem, de, ho)
            if r2.cum and (len(r2.loi), len(r2.chua_nhan)) <= (len(ra.loi), len(ra.chua_nhan)):
                ra = r2
    return ra if ra.cum else None
