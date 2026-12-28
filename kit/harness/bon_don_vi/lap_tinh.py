"""Công cụ `tinh`: một lượt gọi, nhưng script phải đi từng bước theo kiểu ghi sổ.

Viết thẳng thì model lọc tập này theo kỳ của tập kia, nên mục được quy định chuyển từ kỳ khác sang không bao giờ được nhìn tới.
Cho từng mục tự ghi vào sổ trước khi biết đề hỏi gì thì không sót. Code đánh số từng vế quy định để biết vế nào script chưa nhắc.
"""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .boc_tach import _la_dong_bang, _ngat_cau

if TYPE_CHECKING:
    from .memory import Memory

SCRIPT = "/tmp/tinh.py"
# Ít vế hơn thì áp thẳng được; nhiều hơn thì liệt kê từng vế dài hơn cả script nên chỉ đòi theo mục.
IT_VE = 6
# Xem dữ liệu chừng này lượt rồi thì lượt kế tiếp chỉ còn `tinh`. Bài web phải mở từng loại trang nên cần nhiều hơn.
LUOT_XEM, LUOT_XEM_WEB = 3, 7
TRAN_EP = 2
NHIEU_VE = 60
_LOAI = {"quy_dinh", "ngoai_le", "dinh_nghia"}

CONG_CU = {"type": "function", "function": {
    "name": "tinh",
    "description": f"Chạy script tính kết quả viết theo kiểu ghi sổ (ghi sổ, tra sổ, in và ghi tệp). Script được lưu ở {SCRIPT}. Trả về đầu ra của script và những vế quy định chưa được nhắc tới.",
    "parameters": {"type": "object", "properties": {"script": {"type": "string", "description": "Toàn bộ script Python, đủ ba phần."}}, "required": ["script"]},
}}

HUONG_DAN = f"""

## Ghi sổ trước, tra sổ sau
Bài này có nhiều quy định, nên kết quả phải ra từ công cụ `tinh`. Xem tên cột và vài dòng dữ liệu trước, chưa viết script tính. Rồi gọi `tinh` với MỘT script gồm ba phần theo thứ tự:

PHẦN 1 - GHI SỔ. `so = []`. Với MỖI tập dữ liệu gốc, một vòng lặp đi qua TẤT CẢ mục của tập, mỗi mục tự ghi vào sổ phần nó đóng góp: loại, kỳ (hoặc nhóm) nó thuộc về, các cột để lọc và nhóm về sau, số lượng hoặc số tiền (trừ thì ghi âm), mã mục gốc. Trên mỗi vòng lặp chép ngắn các vế quy định kèm mã (#Q05.2) quyết định: mục nào được ghi, ghi vào kỳ nào (đủ mọi nhánh), ghi bao nhiêu. Phần này CHƯA biết đề hỏi gì: không nhắc tháng, đơn vị, ngưỡng nào trong đề, không bỏ mục chỉ vì đề không cần nó; thứ chỉ loại ở một loại kết quả thì ghi thành cột để lọc sau. Cần thông tin từ tập khác thì tra theo mã.
PHẦN 2 - TRA SỔ. Mỗi kết quả chỉ lọc `so` theo các cột rồi cộng, đếm hoặc xếp, không quay lại dữ liệu gốc. Ghi chú vế nào áp cho riêng kết quả đó; quy định của loại kết quả này không áp cho loại khác.
PHẦN 3 - IN VÀ GHI. Với mỗi kết quả, in số dòng sổ đã dùng theo từng loại và vài dòng mẫu, rồi ghi tệp kết quả.

Ví dụ với quy định khác: "Công trực tính vào tháng của ngày trực nếu nộp phiếu trong tháng đó, nộp muộn thì tính vào tháng nộp."
for c in ca_truc:  # #Q02.1 đúng hạn: tháng trực; #Q02.2 nộp muộn: tháng nộp
    ky = c["truc"][:7] if c["nop"][:7] == c["truc"][:7] else c["nop"][:7]
    so.append({{"loai": "trực", "ky": ky, "nguoi": c["ma_nv"], "cong": c["cong"], "goc": c["ma"]}})
cong_thang_3 = sum(d["cong"] for d in so if d["loai"] == "trực" and d["ky"] == "2025-03")

Script lỗi hoặc sai chỗ nhỏ thì sửa thẳng {SCRIPT} rồi chạy lại, không viết lại từ đầu."""

CHUA_LAP = "Error: chưa chạy. Kết quả của bài này phải ra từ `tinh`: viết lại script theo ba phần ghi sổ, tra sổ, in và ghi."
EP_LAP = "Đã xem đủ dữ liệu, lượt này không chạy công cụ khác. Gọi `tinh` với script đủ ba phần: ghi sổ, tra sổ, in và ghi. Chưa chắc tên cột nào thì cho script in ra; chạy xong vẫn được xem và sửa tiếp."
SOI_THEM = "\nĐối chiếu thêm: mọi mục của mọi tập đã được ghi sổ chưa, kỳ ghi sổ có đủ các nhánh của quy định không, có kết quả nào lọc theo quy định của loại kết quả khác không."


def tach_ve(chu: str) -> list[str]:
    """Các vế của một quy định: từng câu, tách tiếp ở dấu chấm phẩy. Bảng thì không có vế nào."""
    if any(_la_dong_bang(d) for d in chu.split("\n")):
        return []
    ra = [v.strip() for c in _ngat_cau(" ".join(chu.split())) for v in re.split(r"(?<=;)\s+", c) if v.strip()]
    # Câu đầu chỉ là tên điều thì nhập vào câu sau.
    if len(ra) > 1 and len(ra[0]) < 80 and re.match(r"(Điều|Mục|Khoản|Phần) \d+[.:]", ra[0]):
        ra[:2] = [f"{ra[0]} {ra[1]}"]
    return ra


def cac_ve(mem: Memory) -> dict[str, list[str]]:
    """{mã mục: các vế} của quy định trong tài liệu; không tính lời đề vì đề luôn ở ngay trước mắt model."""
    de = {n.ma for n in mem.nguon.values() if n.loai == "đề"}
    ra = {m.ma: tach_ve(m.nguyen_van) for m in mem.muc.values() if m.loai in _LOAI and m.nguon not in de and not m.bi_thay_boi}
    if sum(map(len, ra.values())) > NHIEU_VE:
        ra = {k: [" ".join(v)] for k, v in ra.items() if v}
    return {k: v for k, v in ra.items() if v}


def can_lap(ve: dict[str, list[str]]) -> bool:
    return sum(map(len, ve.values())) >= IT_VE


def danh_so(chu: str, ve: dict[str, list[str]]) -> str:
    """Đánh số các vế trong nguyên văn một mục (`Muc.day_du()`)."""
    dau, _, _ = chu.partition("\n")
    ds = ve.get(dau.split(" ", 1)[0], [])
    return dau + "\n" + " ".join(f"[{i}] {v}" for i, v in enumerate(ds, 1)) if len(ds) > 1 else chu


def ma_ve(chu: str, ve: dict[str, list[str]]) -> set[tuple[str, int]]:
    """Các vế được nhắc trong `chu`: #Q02.1, "#Q02.1, 2", "#Q02.1-3"; chỉ ghi #Q02 là cả mục."""
    co: set[tuple[str, int]] = set()
    for m in re.finditer(r"#?\b([QYC]\d+)((?:\.\d+(?:\s*[-–,]\s*\.?\d+(?![\d.]))*)?)", chu):
        so = [int(x) for x in re.findall(r"\d+", m[2])]
        if re.search(r"\d\s*[-–]\s*\.?\d", m[2]) and len(so) == 2:
            so = list(range(so[0], so[1] + 1))
        co |= {(f"#{m[1]}", i) for i in so or range(1, len(ve.get(f"#{m[1]}", [])) + 1)}
    return co


def con_sot(script: str, ve: dict[str, list[str]], ma: list[str]) -> list[str]:
    """Vế của các mục `ma` (đã đưa cho model) mà script không nhắc mã."""
    co = ma_ve(script, ve)
    return [f"{k}.{i}: {v}" for k in ma for i, v in enumerate(ve.get(k, []), 1) if (k, i) not in co]


def nhan_xet(sot: list[str]) -> str:
    """Các vế chưa thấy trong script, nối vào đầu ra của nó."""
    if not sot:
        return ""
    return "\n\n[Code kiểm] Vế quy định chưa thấy nhắc trong script:\n" + "\n".join(f"- {x[:300]}" for x in sot[:15]) + "\nXét từng vế xem nó thêm, bớt gì ở kết quả nào; có mà script chưa làm thì sửa, không thì bỏ qua."
