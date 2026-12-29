"""Soi định dạng số định danh, số điện thoại, hộ chiếu bằng regex.

Đếm chữ số và so khoảng đầu số là việc model hay nhẩm sai, nên code làm. Ở đây chỉ nói một số ĐÚNG DẠNG hay không; số đúng dạng vẫn có thể
bị loại vì nhãn (mã số thuế), dấu gạch bỏ hoặc danh sách loại trừ, phần đó do agent xét theo quy định của đề.
"""
from __future__ import annotations

import re
from typing import NamedTuple

CCCD, SDT, HO_CHIEU = "CCCD", "SDT", "HO_CHIEU"
_NAMES = {
    CCCD: re.compile(r"cccd|căn cước|định danh cá nhân|can_cuoc", re.I),
    SDT: re.compile(r"\bsdt|sđt|điện thoại|di động|dien_thoai|di_dong", re.I),
    HO_CHIEU: re.compile(r"hộ chiếu|ho_?chieu|passport", re.I),
}
_PERSONAL_RE = re.compile(r"(?:dữ liệu|thông tin) cá nhân", re.I)
_FORMAT_RE = re.compile(r"\d+\s*(?:chữ\s*)?số\b|chữ số", re.I)  # có nói về độ dài, tức là đề phân loại theo dạng
_DATE_RE = re.compile(r"\b(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{4})\b")
_NUMBER_RE = re.compile(r"(?<![\w+])\+?\d(?:[ .\-]{0,3}\d){7,}(?!\w)")
_PASSPORT_RE = re.compile(r"(?<![^\W_])[A-Z]\d{7}(?![^\W_])")
_JOIN_RE = re.compile(r"(?<=\d)[ .\-]{1,3}(?=\d)")
# Lý do loại nói số sai dạng, trong khi regex đã xác nhận đúng dạng.
_DENY_RE = re.compile(
    r"không (?:phải |nằm |thuộc |ở |trong |là |khoảng |đầu |số |mã |tỉnh |hợp lệ |bắt |bằng |từ )*0\d\d"
    r"|không bắt đầu|(?:không (?:đúng|khớp)|sai) (?:định )?dạng|không (?:đủ|phải) (?:10|12)? ?(?:chữ )?số(?! (?:điện|di|định|căn|hộ|cá))",
    re.I,
)


class Found(NamedTuple):
    raw: str
    key: str  # chữ số viết liền, +84 đổi về 0; hộ chiếu giữ chữ cái
    kind: str | None  # None: không phải dạng nào trong ba loại
    note: str


def kinds(ask: str, rules: str) -> set[str]:
    """Các loại số mà việc này phải tìm theo dạng; rỗng thì không soi."""
    if not _FORMAT_RE.search(f"{ask}\n{rules}"):
        return set()
    source = f"{ask}\n{rules}" if _PERSONAL_RE.search(ask) else ask
    return {k for k, pattern in _NAMES.items() if pattern.search(source)}


def join(text: str) -> str:
    """Bỏ dấu tách nhóm giữa các chữ số, đổi +84 về 0, để so hai cách viết của cùng một số."""
    return re.sub(r"\+84(?=\d{9}(?!\d))", "0", _JOIN_RE.sub("", _DATE_RE.sub("|", text)))


def _classify(raw: str) -> Found:
    digits = re.sub(r"\D", "", raw)
    if raw.startswith("+84"):
        rest = digits[2:]
        ok = len(rest) == 9 and rest[0] in "35789"
        return Found(raw, "0" + rest, SDT if ok else None, f"+84 và {len(rest)} số, " + ("ĐÚNG dạng SDT di động" if ok else "không phải di động"))
    n = len(digits)
    if n == 12:
        ok = 1 <= int(digits[:3]) <= 96
        return Found(raw, digits, CCCD if ok else None, f"12 số, đầu {digits[:3]} " + ("nằm trong 001-096, ĐÚNG dạng CCCD" if ok else "ngoài 001-096, không phải dạng CCCD"))
    if n == 10 and digits[0] == "0" and digits[1] in "35789":
        return Found(raw, digits, SDT, f"10 số, đầu {digits[:2]}, ĐÚNG dạng SDT di động (mã số thuế 10 số cũng có dạng này: xem nhãn)")
    if n in (10, 11) and digits.startswith("02"):
        return Found(raw, digits, None, f"{n} số, đầu {digits[:3]}: số máy bàn")
    if 8 <= n <= 10 and digits[:4] in ("1800", "1900"):
        return Found(raw, digits, None, f"đầu {digits[:4]}: tổng đài")
    return Found(raw, digits, None, "")


def scan(text: str, wanted: set[str]) -> list[Found]:
    """Các số nhận ra được dạng trong văn bản, mỗi số một lần, theo thứ tự xuất hiện."""
    text = _DATE_RE.sub(lambda m: "|" * len(m[0]), text)
    out: dict[str, tuple[int, Found]] = {}
    for m in _NUMBER_RE.finditer(text):
        hit = _classify(m[0])
        # Hai số đứng cạnh nhau bị dính thành một: thử từng nhóm viết liền.
        for one in [hit] if hit.note else map(_classify, re.findall(r"\+?\d+", m[0])):
            if one.note:
                out.setdefault(one.key, (m.start(), one))
    if HO_CHIEU in wanted:
        for m in _PASSPORT_RE.finditer(text):
            out.setdefault(m[0], (m.start(), Found(m[0], m[0], HO_CHIEU, "1 chữ cái và 7 số, ĐÚNG dạng HO_CHIEU")))
    return [f for _, f in sorted(out.values(), key=lambda x: x[0]) if f.kind in wanted or (f.kind is None and wanted & {CCCD, SDT})]


def reported(kind: str, cells: str) -> bool:
    """Loại số này đã có trong các ô kết quả của tệp."""
    return bool(_NAMES[kind].search(cells))


def rejected(key: str, said: list[str]) -> bool:
    """Có nêu lý do loại số này, và lý do không phải là "sai dạng"."""
    ok = False
    for text in map(join, said):
        for m in re.finditer(rf"(?<!\d){re.escape(key)}(?!\d)", text):
            reason = re.split(r"\d{8,}", text[m.end():m.end() + 200])[0]
            if _DENY_RE.search(reason):
                return False
            ok = True
    return ok
