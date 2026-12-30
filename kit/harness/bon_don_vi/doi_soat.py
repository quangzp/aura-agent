"""Đối chiếu từng vế quy định với script tính, thay cho việc agent tự soi lại kết quả của mình.

Tự soi thì agent chỉ thấy điều nó đã nghĩ tới. Ở đây model chỉ điền: vế này chi phối kết quả nào, dòng nào của script làm việc đó.
Code kiểm dòng được dẫn có thật là code không, và có ảnh hưởng tới đúng kết quả đó không.
"""
from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .boc_tach import goi_json

if TYPE_CHECKING:
    from openai import AsyncOpenAI

    from ..llm import ModelPool
    from ..trajectory import TrajectoryLogger

# Đối chiếu lần đầu, và một lần nữa nếu script đã sửa.
TRAN_DOI = 2
GIAY = 60.0
TRAN_SCRIPT = 24_000
TRAN_TOKEN = 4_000
TRAN_BANG = 6_000
LOAI = {"quy_dinh", "ngoai_le", "dinh_nghia", "chua_phan_loai"}
_THEM_VAO = {"append", "add", "extend", "update", "insert", "setdefault", "remove", "discard", "pop", "sort"}

NHAC = """Dưới đây là các quy định của một công việc và script đã tính ra kết quả. Với TỪNG vế quy định, chỉ ra dòng nào của script thực hiện nó.

Cách làm cho mỗi vế:
1. `nghia`: vế này đòi gì, dưới 15 từ.
2. `ap`: nếu bỏ vế này đi thì những kết quả nào phải tính khác? Một vế có thể chi phối nhiều kết quả thì ghi đủ, nhưng đừng kê kết quả mà vế không đụng tới: vế nói về cách tìm khoảng trống không chi phối tổng tiền. Với mỗi kết quả, ghi số các dòng thực hiện vế này KHI TÍNH CHÍNH KẾT QUẢ ĐÓ. Script có áp vế này cho kết quả khác nhưng quên ở kết quả này thì ghi mảng rỗng [].
3. Vế không chi phối con số hay danh sách nào (mô tả định dạng tệp nguồn, dặn giữ nguyên tệp gốc...), hoặc đã làm xong ở tệp trung gian mà script đọc vào, thì bỏ `ap` và ghi `khong_ap`: lý do ngắn.

Chỉ dẫn dòng code thật sự làm việc đó, không dẫn chú thích hay lệnh in. Đừng tin chú thích trong script: xem code làm gì. Không thấy thì ghi [], đừng dẫn dòng gần giống.

Trả về đúng một JSON, đủ mọi mã vế, ví dụ:
{{"#Q01.1": {{"nghia": "đơn hủy không tính doanh thu", "ap": {{"doanh_thu": [41], "so_don": []}}}}, "#Q02.1": {{"nghia": "tệp có hai kiểu dòng", "khong_ap": "mô tả định dạng"}}}}

## Đề bài
{de}

## Các kết quả
{ket_qua}

## Các vế quy định
{ve}
{bang}
## Script
{script}"""

# Bảng ở lượt trước hay kê thừa kết quả, nên hỏi riêng từng nghi vấn trước khi bắt agent sửa.
XAC_NHAN = """Quy định của một công việc và các kết quả phải tính ở dưới. Với TỪNG câu hỏi, trả lời theo đúng lời văn của quy định, không cần biết script đang làm gì.

Câu hỏi có dạng: vế X có chi phối trực tiếp cách tính kết quả K không? Có, khi lời văn của X hoặc của quy định về K nói tới việc đó. Không, khi X chỉ nói về kết quả khác, hoặc K chỉ đổi theo vì lấy từ kết quả khác.

## Đề bài
{de}

## Các vế quy định
{ve}

## Câu hỏi
{hoi}

Trả về đúng một JSON, đủ mọi số thứ tự, ví dụ: {{"1": {{"ly_do": "Điều 5 nói số đơn cũng bỏ đơn hủy", "co": true}}, "2": {{"ly_do": "vế này chỉ nói về doanh thu", "co": false}}}}"""

TRA_LAI = """Chưa kết thúc. Đối chiếu từng quy định với script thì thấy chỗ chưa khớp:

{loi}

Với từng chỗ, đọc lại nguyên văn quy định rồi xem script tính KẾT QUẢ ĐÓ ra sao:
- Quy định đúng là chi phối kết quả đó mà script chưa làm: sửa thẳng script, chạy lại, xem kết quả đổi thế nào.
- Script đã làm ở chỗ khác, hoặc quy định không chi phối kết quả đó: giữ nguyên, nói lý do trong `ket_qua`. Đừng sửa cho có.
Xong thì gọi `bao_cao` lại."""


def cac_ket_qua(tep: dict[str, str]) -> list[str]:
    """Tên từng kết quả trong các tệp: khóa của JSON. Tệp khác JSON thì lấy tên tệp."""
    ra: list[str] = []
    for ten, chu in tep.items():
        khoa: list[str] = []
        try:
            v = json.loads(chu)
            if isinstance(v, list) and v and isinstance(v[0], dict):
                v = v[0]
            khoa = [str(k) for k in v] if isinstance(v, dict) else []
        except ValueError:
            pass
        ra += khoa if 0 < len(khoa) <= 25 else [ten.rsplit("/", 1)[-1]]
    return list(dict.fromkeys(ra))


def _ten(nut: ast.AST) -> set[str]:
    """Các biến bên ngoài mà biểu thức đọc tới; biến riêng của comprehension và lambda thì không tính."""
    if isinstance(nut, ast.Name):
        return {nut.id}
    ra = set().union(*map(_ten, ast.iter_child_nodes(nut)))
    if isinstance(nut, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        rieng = set().union(*(_ten(g.target) for g in nut.generators))
        return (ra - rieng) | _ten(nut.generators[0].iter)
    if isinstance(nut, ast.Lambda):
        return ra - {a.arg for a in nut.args.args}
    return ra


def _goc(nut: ast.AST) -> str | None:
    while isinstance(nut, (ast.Subscript, ast.Attribute, ast.Starred, ast.Call)):
        nut = nut.func if isinstance(nut, ast.Call) else nut.value
    return nut.id if isinstance(nut, ast.Name) else None


def _dich(nut: ast.AST) -> set[str]:
    if isinstance(nut, (ast.Tuple, ast.List)):
        return set().union(*map(_dich, nut.elts)) if nut.elts else set()
    return {g} if (g := _goc(nut)) else set()


_TINH = (ast.Call, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_HAM = (ast.FunctionDef, ast.AsyncFunctionDef)


def _nhay_ra(x: ast.AST, trong_lap: bool = False) -> list[ast.AST]:
    """Các lệnh continue, break, return, raise trong `x` làm bỏ qua lệnh đứng sau `x`."""
    if isinstance(x, (*_HAM, ast.ClassDef, ast.Lambda)):
        return []
    if isinstance(x, (ast.Return, ast.Raise)) or (isinstance(x, (ast.Continue, ast.Break)) and not trong_lap):
        return [x]
    trong_lap = trong_lap or isinstance(x, (ast.For, ast.AsyncFor, ast.While))
    return [n for con in ast.iter_child_nodes(x) for n in _nhay_ra(con, trong_lap)]


@dataclass(frozen=True)
class _Cho:
    """Một chỗ trong script: dòng và chuỗi khối lồng nhau chứa nó. Khối là (số, kiểu), kiểu là lap | ham | khac."""
    dong: int
    khoi: tuple[tuple[int, str], ...] = ()

    @property
    def ham(self) -> int | None:
        return next((n for n, k in reversed(self.khoi) if k == "ham"), None)

    def trong(self, x: _Cho) -> bool:
        return self.khoi[: len(x.khoi)] == x.khoi

    def cung_lap(self, x: _Cho) -> tuple[tuple[int, str], ...] | None:
        """Vòng lặp ngoài cùng chứa cả hai chỗ."""
        for i, (a, b) in enumerate(zip(self.khoi, x.khoi)):
            if a != b:
                return None
            if a[1] == "lap":
                return self.khoi[: i + 1]
        return None


# Tên đọc ở một chỗ, và một lần gán hay sửa tên đó.
_Doc = set[tuple[str, _Cho]]


@dataclass
class _Sinh:
    cho: _Cho
    thay: bool  # gán mới hẳn, xóa giá trị cũ
    dong: set[int]
    dua: _Doc


class _Lat:
    """Những dòng của script có thể ảnh hưởng tới một kết quả: lần ngược từ chỗ ghi kết quả theo các lần gán còn hiệu lực.

    Chỗ nào không chắc thì tính là có ảnh hưởng, để không báo oan.
    """

    def __init__(self, script: str) -> None:
        cay = ast.parse(script)
        self.so_khoi = 0
        self.kq_tinh: set[str] = set()  # kết quả mà chính biểu thức ghi đã có tính toán
        # Dòng có gọi hàm, lặp hay gom dữ liệu; kết quả không đi qua dòng nào như vậy là hằng số.
        self.tinh = {n.lineno for n in ast.walk(cay) if isinstance(n, (*_TINH, ast.For, ast.While))}
        self.sinh: dict[str, list[_Sinh]] = {}
        self.goc_kq: dict[str, list[tuple[set[int], _Doc]]] = {}
        self.ham = {n.name: n for n in ast.walk(cay) if isinstance(n, _HAM)}
        self.than: dict[str, _Cho] = {}
        self.goi: list[tuple[str, set[int], _Doc]] = []
        self._khoi(cay.body, _Cho(0), "khac", set(), set())
        for ten, d, u in self.goi:
            if ten in self.than:
                a = self.ham[ten].args
                for x in (*a.posonlyargs, *a.args, *a.kwonlyargs, *(y for y in (a.vararg, a.kwarg) if y)):
                    self._them({x.arg}, self.than[ten], True, d, u)

    def _them(self, ten: set[str], cho: _Cho, thay: bool, dong: set[int], dua: _Doc) -> None:
        for t in ten:
            self.sinh.setdefault(t, []).append(_Sinh(cho, thay, dong, dua))

    def _khoi(self, lenh: list[ast.stmt], ngoai: _Cho, kieu: str, dn: set[int], un: _Doc) -> _Cho:
        self.so_khoi += 1
        khoi = (*ngoai.khoi, (self.so_khoi, kieu))
        self._than(lenh, khoi, dn, un)
        return _Cho(ngoai.dong, khoi)

    def _than(self, lenh: list[ast.stmt], khoi: tuple[tuple[int, str], ...], dn: set[int], un: _Doc) -> None:
        # `if ...: continue` quyết định mọi lệnh cùng khối đứng sau nó.
        dn, un = set(dn), set(un)
        for x in lenh:
            self._lenh(x, _Cho(x.lineno, khoi), dn, un)
            for n in ast.walk(x):
                if isinstance(n, (ast.If, ast.While)) and (nhay := _nhay_ra(n)):
                    if n is x or any(m in nhay for m in _nhay_ra(x)):
                        dn |= self._dong(n.test) | {n.lineno} | {m.lineno for m in nhay}
                        un |= self._doc(n.test, _Cho(n.lineno, khoi))

    @staticmethod
    def _dong(n: ast.AST) -> set[int]:
        return set(range(n.lineno, (n.end_lineno or n.lineno) + 1)) if hasattr(n, "lineno") else set()

    @staticmethod
    def _doc(n: ast.AST | None, cho: _Cho) -> _Doc:
        return {(t, cho) for t in _ten(n)} if n is not None else set()

    def _lenh(self, x: ast.stmt, cho: _Cho, dn: set[int], un: _Doc) -> None:
        if isinstance(x, _HAM):
            than = self._khoi(x.body, cho, "ham", dn, un)
            self.than[x.name] = _Cho(x.lineno, than.khoi)
            # Gọi hàm là dùng cả thân hàm.
            dua = set().union(*(self._doc(y, _Cho(y.lineno, than.khoi)) for y in ast.walk(x) if isinstance(y, ast.stmt) and y is not x))
            self._them({x.name}, cho, True, self._dong(x), dua)
            return
        if isinstance(x, ast.ClassDef):
            self._them({x.name}, cho, True, self._dong(x), self._doc(x, cho))
            return
        if isinstance(x, (ast.For, ast.AsyncFor, ast.While, ast.If, ast.With, ast.AsyncWith, ast.Try, ast.Match)):
            lap = isinstance(x, (ast.For, ast.AsyncFor, ast.While))
            dau = [x.iter] if isinstance(x, (ast.For, ast.AsyncFor)) else [x.test] if isinstance(x, (ast.While, ast.If)) else [i.context_expr for i in x.items] if isinstance(x, (ast.With, ast.AsyncWith)) else [x.subject] if isinstance(x, ast.Match) else []
            d, u = dn | {x.lineno}, set(un)
            for n in dau:
                self._bieu_thuc(n, cho, dn, un)
                d |= self._dong(n)
                u |= self._doc(n, cho)
            for ten in ("body", "orelse", "finalbody"):
                if lenh := getattr(x, ten, None):
                    self.so_khoi += 1
                    khoi = (*cho.khoi, (self.so_khoi, "lap" if lap and ten == "body" else "khac"))
                    if ten == "body":
                        if isinstance(x, (ast.For, ast.AsyncFor)):
                            self._them(_dich(x.target), _Cho(x.lineno, khoi), True, d, u)
                            self._them(_dich(x.target), cho, False, d, u)  # còn dùng được sau vòng lặp
                        elif isinstance(x, (ast.With, ast.AsyncWith)):
                            for i in x.items:
                                if i.optional_vars is not None:
                                    self._them(_dich(i.optional_vars), cho, True, d, u)
                    # Lệnh trong `with` chạy chắc chắn, không phải điều kiện.
                    self._than(lenh, cho.khoi if isinstance(x, (ast.With, ast.AsyncWith)) else khoi, d, u)
            for h in [*getattr(x, "handlers", []), *getattr(x, "cases", [])]:
                self._khoi(h.body, cho, "khac", d, u)
            return
        if isinstance(x, (ast.Import, ast.ImportFrom)):
            return
        if isinstance(x, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            for t in x.targets if isinstance(x, ast.Assign) else [x.target]:
                don = not isinstance(x, ast.AugAssign) and all(isinstance(e, (ast.Name, ast.Starred)) for e in (t.elts if isinstance(t, (ast.Tuple, ast.List)) else [t]))
                self._them(_dich(t), cho, don, dn | self._dong(x), un | self._doc(x.value, cho) | (set() if don else self._doc(t, cho)))
                if isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str) and x.value is not None:
                    self.goc_kq.setdefault(t.slice.value, []).append((dn | self._dong(x), un | self._doc(x.value, cho)))
        self._bieu_thuc(x, cho, dn, un)

    def _bieu_thuc(self, x: ast.AST, cho: _Cho, dn: set[int], un: _Doc) -> None:
        d, u = dn | self._dong(x), un | self._doc(x, cho)
        for n in ast.walk(x):
            if isinstance(n, ast.NamedExpr):
                self._them(_dich(n.target), cho, False, d, u)
            elif isinstance(n, ast.Call):
                if isinstance(n.func, ast.Attribute) and n.func.attr in _THEM_VAO and (g := _goc(n.func.value)):
                    self._them({g}, cho, False, d, u)
                elif isinstance(n.func, ast.Name) and n.func.id in self.ham:
                    self.goi.append((n.func.id, d, u))
                    # Hàm tự viết có thể sửa thẳng tham số.
                    self._them(set().union(*map(_dich, n.args)), cho, False, d, u)
                for k in n.keywords:
                    if k.arg:
                        self.goc_kq.setdefault(k.arg, []).append((dn | self._dong(k.value), un | self._doc(k.value, cho)))
            elif isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        if any(isinstance(m, _TINH) for m in ast.walk(v)):
                            self.kq_tinh.add(k.value)
                        self.goc_kq.setdefault(k.value, []).append((dn | self._dong(v), un | self._doc(v, cho)))

    def _hieu_luc(self, ten: str, cho: _Cho) -> list[_Sinh]:
        """Các lần gán hay sửa `ten` mà giá trị còn tới được `cho`."""
        moi = self.sinh.get(ten, [])
        rieng = {s.cho.ham for s in moi if s.thay and s.cho.ham is not None}  # những hàm coi đây là biến riêng
        if cho.ham in rieng:
            ds = [s for s in moi if s.cho.ham == cho.ham]
        else:
            ds = [s for s in moi if s.cho.ham not in rieng]
            if cho.ham is not None or any(s.cho.ham is not None for s in ds):
                return ds  # đọc hoặc sửa biến chung từ trong hàm: không biết hàm chạy lúc nào
        moc = max((s.cho for s in ds if s.thay and s.cho.dong < cho.dong and cho.trong(s.cho)), key=lambda c: c.dong, default=None)
        ra = []
        for s in ds:
            if s.cho.dong < cho.dong or (s.cho.dong == cho.dong and s.cho.khoi != cho.khoi and cho.trong(s.cho)):
                if moc is None or s.cho.dong >= moc.dong:
                    ra.append(s)
                    continue
            # Giá trị của vòng lặp trước mang sang, trừ khi mỗi vòng đều gán mới trước khi đọc.
            if (lap := cho.cung_lap(s.cho)) and not (moc is not None and moc.khoi[: len(lap)] == lap):
                ra.append(s)
        return ra

    def hang(self, ket_qua: str) -> bool:
        """Kết quả này chỉ là hằng số viết sẵn trong script?"""
        return ket_qua in self.goc_kq and ket_qua not in self.kq_tinh and not self._lan(ket_qua)[1] & self.tinh

    def dong(self, ket_qua: str) -> set[int] | None:
        """None nếu không tìm ra chỗ script ghi kết quả này."""
        if ket_qua not in self.goc_kq:
            return None
        goc, sinh = self._lan(ket_qua)
        return goc | sinh

    def _lan(self, ket_qua: str) -> tuple[set[int], set[int]]:
        """(dòng ghi kết quả, dòng sinh ra các giá trị dùng ở đó)."""
        goc: set[int] = set()
        ra: set[int] = set()
        cho: _Doc = set()
        for d, u in self.goc_kq[ket_qua]:
            goc |= d
            cho |= u
        xong: _Doc = set()
        while cho:
            x = cho.pop()
            if x in xong:
                continue
            xong.add(x)
            for s in self._hieu_luc(*x):
                ra |= s.dong
                cho |= s.dua - xong
        return goc, ra


def _la_code(dong: str) -> bool:
    s = dong.strip()
    return bool(s) and not s.startswith("#") and not re.match(r"(?:print|import|from)\b", s) and bool(re.search(r"\w", s))


def bien_doi(script: str, ket_qua: list[str]) -> list[str]:
    """Bỏ các kết quả script ghi bằng hằng số (ngày báo cáo, tên đơn vị): không quy định nào làm chúng đổi."""
    try:
        lat = _Lat(script)
    except (SyntaxError, RecursionError, ValueError):
        return ket_qua
    return [k for k in ket_qua if not lat.hang(k)] or ket_qua


@dataclass
class Nghi:
    """Một chỗ nghi script chưa làm vế `ma` cho kết quả `kq`."""
    ma: str
    kq: str
    chu: str
    chac: bool  # không cần hỏi lại vẫn đáng báo


def kiem(tra: dict[str, Any], ve: dict[str, str], ket_qua: list[str], script: str) -> list[Nghi]:
    dong = script.split("\n")
    try:
        lat: Callable[[str], set[int] | None] = _Lat(script).dong
    except (SyntaxError, RecursionError, ValueError):
        lat = lambda _: None  # noqa: E731
    ra = []
    for ma in ve:
        x = tra.get(ma)
        if not isinstance(x, dict) or x.get("khong_ap") or not isinstance(x.get("ap"), dict):
            continue  # model bỏ trống thì không biết gì, không coi là lỗi của script
        nghi, co_lam = [], False
        for kq, ds in x["ap"].items():
            if kq not in ket_qua:
                continue
            that = [n for n in (ds if isinstance(ds, list) else [ds]) if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= len(dong) and _la_code(dong[n - 1])]
            if not that:
                nghi.append(Nghi(ma, kq, f"`{kq}`: không thấy dòng nào của script làm việc này", False))
                continue
            co_lam = True
            if (co := lat(kq)) is not None and not co & set(that):
                nghi.append(Nghi(ma, kq, f"`{kq}`: script có làm ở dòng {', '.join(map(str, that[:4]))} (`{dong[that[0] - 1].strip()[:90]}`) nhưng dòng đó không ảnh hưởng gì tới `{kq}`", True))
        for n in nghi:
            n.chac = n.chac or not co_lam
        ra += nghi
    return ra


def viet_loi(nghi: list[Nghi], ve: dict[str, str]) -> list[str]:
    """Mỗi vế một đoạn, cho agent đọc."""
    return [f"- {ma}: \"{ve[ma]}\"\n" + "\n".join(f"  + {n.chu}" for n in nghi if n.ma == ma) for ma in dict.fromkeys(n.ma for n in nghi)]


async def doi_soat(
    script: str, ve: dict[str, list[str]], tep: dict[str, str], *, de: str, bang: str = "", client: AsyncOpenAI, pool: ModelPool, model: str,
    deadline: float, trajectory: TrajectoryLogger | None = None,
) -> list[str] | None:
    """Danh sách chỗ chưa khớp; None nếu không đối chiếu được."""
    if not script.strip() or len(script) > TRAN_SCRIPT:
        return None
    phang = {f"{k}.{i}": v for k, ds in ve.items() for i, v in enumerate(ds, 1)}
    ket_qua = bien_doi(script, cac_ket_qua(tep))
    tra = await goi_json(
        client, pool=pool, model=model, deadline=deadline, trajectory=trajectory, max_tokens=TRAN_TOKEN,
        noi_dung=NHAC.format(
            de=de.strip(), ket_qua=", ".join(ket_qua), ve="\n".join(f"{k}: {v}" for k, v in phang.items()),
            bang=f"\n## Bảng đi kèm quy định\n{bang}\n" if bang else "", script="\n".join(f"{i}| {d}" for i, d in enumerate(script.split("\n"), 1)),
        ),
    )
    # Trả lời thiếu quá nửa số vế thì không đủ để kết luận là script đạt.
    if tra is None or sum(isinstance(tra.get(k), dict) for k in phang) * 2 < len(phang):
        return None
    nghi = kiem(tra, phang, ket_qua, script)
    if not nghi:
        return []
    xn = await goi_json(
        client, pool=pool, model=model, deadline=deadline, trajectory=trajectory, max_tokens=TRAN_TOKEN,
        noi_dung=XAC_NHAN.format(
            de=de.strip(), ve="\n".join(f"{k}: {v}" for k, v in phang.items()),
            hoi="\n".join(f"{i}. Vế {n.ma} có chi phối `{n.kq}` không?" for i, n in enumerate(nghi, 1)),
        ),
    )
    if xn is None:
        nghi = [n for n in nghi if n.chac]
    else:
        nghi = [n for i, n in enumerate(nghi, 1) if isinstance(x := xn.get(str(i)), dict) and x.get("co") is True]
    return viet_loi(nghi, phang)
