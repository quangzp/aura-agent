"""Công cụ `tinh`: một lượt gọi, nhưng script phải đi từng bước theo kiểu ghi sổ.

Viết thẳng thì model lọc tập này theo kỳ của tập kia, nên mục được quy định chuyển từ kỳ khác sang không bao giờ được nhìn tới.
Cho từng mục tự ghi vào sổ trước khi biết đề hỏi gì thì không sót.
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
# Xem dữ liệu chừng này lượt rồi thì lượt kế tiếp chỉ còn `tinh`. Bài web còn phải tải dữ liệu về nên chỉ nhắc.
LUOT_XEM, LUOT_XEM_WEB = 3, 6
TRAN_EP = 2
# Số lần trả lại script ghi kết quả mà không có sổ.
TRAN_CHAN = 3
NHIEU_VE = 60
_LOAI = {"quy_dinh", "ngoai_le", "dinh_nghia"}

CONG_CU = {"type": "function", "function": {
    "name": "tinh",
    "description": f"Chạy script tính kết quả viết theo kiểu ghi sổ (ghi sổ, tra sổ, in và ghi tệp). Script được lưu ở {SCRIPT}. Trả về đầu ra của script.",
    "parameters": {"type": "object", "properties": {"script": {"type": "string", "description": "Toàn bộ script Python, đủ ba phần."}}, "required": ["script"]},
}}

BA_PHAN = """PHẦN 1 - GHI SỔ. `so = []`. Với MỖI tập dữ liệu gốc, một vòng lặp đi qua TẤT CẢ mục của tập, mỗi mục tự ghi vào sổ phần nó đóng góp: loại, kỳ (hoặc nhóm) nó thuộc về, các cột để lọc và nhóm về sau, số lượng hoặc số tiền (trừ thì ghi âm), mã mục gốc. Trên mỗi vòng lặp chép ngắn các vế quy định kèm mã (#Q05.2) quyết định: mục nào được ghi, ghi vào kỳ nào (đủ mọi nhánh), ghi bao nhiêu. Phần này CHƯA biết đề hỏi gì: không nhắc tháng, đơn vị, ngưỡng nào trong đề, không bỏ mục chỉ vì đề không cần nó; thứ chỉ loại ở một loại kết quả thì ghi thành cột để lọc sau. Mỗi chứng từ có ngày riêng là một dòng sổ riêng, không cộng gộp vào chứng từ cha rồi mới ghi. Cần thông tin từ tập khác thì tra theo mã.
PHẦN 2 - TRA SỔ. Mỗi kết quả chỉ lọc `so` theo các cột rồi cộng, đếm hoặc xếp, không quay lại dữ liệu gốc. Ghi chú vế nào áp cho riêng kết quả đó; quy định của loại kết quả này không áp cho loại khác.
PHẦN 3 - IN VÀ GHI. Với mỗi kết quả, in số dòng sổ đã dùng theo từng loại và vài dòng mẫu, rồi ghi tệp kết quả."""

HUONG_DAN = f"""

## Ghi sổ trước, tra sổ sau
Bài này có nhiều quy định, nên kết quả phải ra từ công cụ `tinh`. Xem tên cột và vài dòng dữ liệu trước. Dữ liệu nằm trên web thì tải ĐỦ mọi mục của mọi tập (cả trang chi tiết nếu cần) về tệp JSON trong /tmp bằng một script (`doc_nhieu_trang`), không chọn trước theo điều đề hỏi. Rồi gọi `tinh` với MỘT script gồm ba phần theo thứ tự:

{BA_PHAN}

Ví dụ với quy định khác: "Công trực tính vào tháng của ngày trực nếu nộp phiếu trong tháng đó, nộp muộn thì tính vào tháng nộp."
for c in ca_truc:  # #Q02.1 đúng hạn: tháng trực; #Q02.2 nộp muộn: tháng nộp
    ky = c["truc"][:7] if c["nop"][:7] == c["truc"][:7] else c["nop"][:7]
    so.append({{"loai": "trực", "ky": ky, "nguoi": c["ma_nv"], "cong": c["cong"], "goc": c["ma"]}})
cong_thang_3 = sum(d["cong"] for d in so if d["loai"] == "trực" and d["ky"] == "2025-03")

Script lỗi hoặc sai chỗ nhỏ thì sửa thẳng {SCRIPT} rồi chạy lại, không viết lại từ đầu."""

# Nối vào cuối script của model: in các loại dòng sổ, báo dòng sổ nhét mục của tập khác vào trong.
KIEM_SO = '''

# --- code kiểm sổ ---
def _kiem_so(so):
    if not isinstance(so, list) or not so or not all(isinstance(d, dict) for d in so):
        return print("[Kiểm sổ] CHƯA ĐẠT: biến `so` không phải list các dict, hoặc rỗng.")
    dem, long = {}, {}
    for d in so:
        k = str(d.get("loai"))
        dem[k] = dem.get(k, 0) + 1
        for c, v in d.items():
            if isinstance(v, (list, dict, tuple, set)) and v:
                long.setdefault(k, set()).add(c)
    print("[Kiểm sổ] số dòng từng loại:", dem)
    for k, c in long.items():
        print(f"[Kiểm sổ] CHƯA ĐẠT: dòng loại {k!r} chứa danh sách {sorted(c)}. Mỗi mục trong đó phải là một dòng sổ riêng, với kỳ của riêng nó; ghi lại sổ rồi tra lại mọi kết quả.")
_kiem_so(globals().get("so"))
'''

CHUA_LAP = "Error: chưa chạy, vì kết quả chưa ra từ sổ. Gọi `tinh` với MỘT script đủ ba phần dưới đây."
EP_LAP = "Đã xem đủ dữ liệu, lượt này không chạy công cụ khác. Gọi `tinh` với script đủ ba phần: ghi sổ, tra sổ, in và ghi. Chưa chắc tên cột nào thì cho script in ra; chạy xong vẫn được xem và sửa tiếp."
CHUA_DAT = "CHƯA ĐẠT"
GHI_LAI = "\n\n[Sổ chưa đạt nên kết quả trên chưa tin được. Gửi lại `tinh` với sổ ghi đúng: mỗi tập dữ liệu gốc một loại dòng riêng, mỗi mục một dòng.]"
MOI_XEM = "\n\n[Script này mới xem dữ liệu, chưa ghi tệp kết quả. Giờ gọi `tinh` với script đủ ba phần: ghi sổ, tra sổ, in và ghi.]"
NHAC_WEB = "Đã xem vài loại trang. Giờ viết MỘT script gửi qua `tinh`: tải đủ mọi mục của mọi tập bằng `doc_trang(url, het=True)` và `doc_nhieu_trang(list địa chỉ)`, lưu vào /tmp để lần sau khỏi tải lại, rồi làm luôn ba phần dưới đây. Chỉ khi còn loại trang chưa biết cấu trúc mới xem thêm."
XONG = "\n\n[Mỗi tập dữ liệu gốc phải có loại dòng sổ riêng. Đủ loại, số dòng và mẫu hợp lý thì gọi `bao_cao` luôn. Chỉ xem lại khi có số lạ: 0 dòng, thiếu loại, script báo lỗi, sổ chưa đạt.]"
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


def co_so(script: str) -> bool:
    return bool(re.search(r"\bso\w*\.append\(", script))


def tu_ghi(chu: str) -> bool:
    """Có phải script tự ghi tệp, không phải chỉ mở ra xem."""
    return bool(re.search(r"json\.dump\(|ghi_(?:csv|xlsx|json)\(|\.save\(|write(?:row|rows|_text)?\(|open\([^)]*,\s*\\*['\"][wa]", chu))


def nhac(dau: str, ve: dict[str, list[str]]) -> str:
    """Lời nhắc viết sổ, kèm lại cách làm và các vế: lúc cần viết thì hướng dẫn đầu bài đã nằm rất xa."""
    return f"{dau}\n\n{BA_PHAN}\n\nCác vế quy định:\n" + "\n".join(f"{k}.{i}: {v}" for k, ds in ve.items() for i, v in enumerate(ds, 1))
