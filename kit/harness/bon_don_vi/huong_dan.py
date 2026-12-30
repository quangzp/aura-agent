"""Hướng dẫn dùng công cụ theo loại tệp của bài. Code chọn, chỉ nạp phần cần, không tốn lượt gọi model.

Khác `ky_nang/` của luồng một vòng lặp: ở đây chữ PDF, bảng tra đã tách sẵn, đã có thư viện `co_ban` và không có `note`.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

# Từ chừng này tệp trở lên thì đọc từng tệp là quá tốn lượt.
NHIEU_TEP = 8
_ANH = {"png", "jpg", "jpeg"}

BANG_TINH = """## Bảng tính
- `python3 /tmp/cong_cu/doc.py TỆP` hiện mọi sheet kể cả sheet ẩn, ô gộp, công thức, ghi chú, dòng ẩn, chữ gạch ngang. Xem hết các sheet trước khi tính: ghi chú, lịch sử sửa hay sheet phụ có thể đổi cách tính.
- Tiêu đề không phải lúc nào cũng ở dòng 1: nhìn bằng `doc.py` rồi truyền `vung` cho `doc_xlsx`, bắt đầu từ đúng dòng tiêu đề. Vùng ô gộp chỉ có giá trị ở ô trên cùng bên trái.
- Số và ngày có thể lưu dạng chữ: đổi bằng `doi_tien`, `doi_ngay`, `doi_thang`; giá trị không đổi được thì in ra, không bỏ qua.
- Sửa tệp có sẵn thì dùng `sua_xlsx`, chỉ đổi đúng ô cần đổi. Không chuyển qua CSV hay LibreOffice rồi nộp bản chuyển.
- Muốn biết công thức vừa ghi ra bao nhiêu: `soffice --headless --convert-to xlsx --outdir /tmp/tinh TỆP` rồi đọc bản trong /tmp/tinh; bản này chỉ để xem."""

PDF = """## Tài liệu PDF
- Chữ của PDF, kể cả bản scan đã chép, nằm trong /tmp/chu như danh sách tệp ghi: script đọc ở đó, không chạy pdftotext và không đọc lại từng tệp. Chỉ tệp ghi là chưa có chữ mới dùng `read_document`, nhiều tệp thì đưa cả thư mục.
- Đọc đủ các trang và phụ lục đề nhắc tới. Có nhiều phiên bản của một quy định thì xem ngày hiệu lực và bản nào thay bản nào.
- Trang scan có chỗ khó đọc thì xuất ảnh lớn hơn rồi xem bằng `view_image`: `pdftoppm -r 200 -png -f 3 -l 3 TỆP /tmp/trang` (ở đây là trang 3)."""

ANH = """## Ảnh
- Ảnh PNG, JPEG chỉ xem bằng `view_image`, không dùng `read_document`. Chữ nhỏ hoặc mờ thì cắt và phóng to bằng `convert` rồi xem lại.
- Chữ chép từ ảnh trong phần dữ liệu có thể sai. Số, mã, tên dùng để ra kết quả thì tự nhìn lại ảnh, đọc rõ từng ký tự; số tiền bằng số và bằng chữ phải khớp nhau. Không đoán chỗ không đọc được."""

NHIEU = """## Nhiều tệp
- Xử lý cả loạt bằng một script, không mở từng tệp. Cần đọc cả thư mục thì `python3 /tmp/cong_cu/doc.py THƯ_MỤC`, chữ từng tệp được lưu trong /tmp/doc_chu.
- Tên tệp không cho biết nội dung: phân loại theo nội dung. Làm xong đếm lại số tệp nguồn và số tệp kết quả.
- Tệp nào script tìm không thấy mã, dấu hay ngày cần tìm thì in tên tệp đó ra và xem lại; không ngầm coi là đạt."""


SAO_LUU = """## Sao lưu, phiên bản
- Trạng thái tại một mốc = MỘT bản toàn phần hợp lệ mới nhất trước mốc, cộng lần lượt các gói gia tăng nối tiếp chính bản đó. Bản toàn phần mới thay hết những gì có trước nó: không chồng nhiều bản toàn phần hay gói của chuỗi khác lên nhau.
- Vì vậy script phải theo đúng khung này, và chỉ mở các gói trong `ap_dung`:
  goc = max((g for g in goi if g là toàn phần, hợp lệ, ngày <= mốc), key=ngày)   # đúng MỘT gói
  ap_dung = [goc]; rồi lặp: gói hợp lệ, ngày <= mốc, có cha là ap_dung[-1] thì thêm vào, không còn thì dừng
  print("ÁP DỤNG:", ap_dung)   # có hai bản toàn phần trong này là sai
- Một mắt xích bị loại thì mọi gói nối sau nó trong chuỗi cũng bị loại."""


NHAT_KY = """## Tệp nhật ký
- `doc_nhat_ky(tệp | list | thư mục, mui_gio=7)` trong `co_ban` -> list dict theo thứ tự thời gian: `gio` (datetime đã đổi sang giờ Việt Nam), `muc` ("ERROR"...), `dich_vu` (tên nguyên văn trong log), `ma_loi` hoặc None, `chu`, `phu` (các dòng stack trace đi kèm), `_tep`, `_dong`. Đọc cả .gz, cả tệp lẫn nhiều kiểu dòng. Đừng tự viết regex tách dòng, đừng mở từng tệp log ra xem.
- Dòng nào không hiểu thì báo ValueError kèm nguyên văn: tự tách đúng những dòng đó, hoặc truyền bo_dong_la=True nếu chúng không phải bản ghi. Giờ không ghi múi giờ thì phải truyền `mui_goc`.
- Hàm chỉ tách dữ liệu: đổi tên dịch vụ (`doi_ten`), lọc ngày, bảo trì, nhãn loại trừ vẫn do script làm theo quy định. In số bản ghi theo từng tên dịch vụ và từng mức để thấy không sót."""


def nhat_ky(de: str, tep: Iterable[str] = ()) -> str:
    return NHAT_KY if re.search(r"\.log\b|/logs?/", " ".join([de, *tep]), re.I) else ""


def theo_nghe(de: str) -> str:
    """Kiến thức nghề mà quy định thường coi là hiển nhiên nên không viết rõ; nhắc cả lúc làm và lúc soi lại kết quả."""
    return SAO_LUU if re.search(r"sao lưu|backup", de, re.I) else ""


def chon(de: str, tep: Iterable[str]) -> list[str]:
    """Các đoạn hướng dẫn hợp với bài. `tep`: tệp đầu vào có trong container; tệp kết quả hay tệp trên web thì lấy theo lời đề."""
    tep = list(tep)
    duoi = {p.rsplit(".", 1)[-1].lower() for p in tep if "." in p.rsplit("/", 1)[-1]}
    duoi |= {d.lower() for d in re.findall(r"\.(xlsx|pdf|png|jpe?g)\b", de, re.I)}
    return [
        doan for doan, can in ((BANG_TINH, "xlsx" in duoi), (PDF, "pdf" in duoi), (ANH, bool(duoi & _ANH)), (NHIEU, len(tep) >= NHIEU_TEP), (nhat_ky(de, tep), bool(nhat_ky(de, tep))), (theo_nghe(de), bool(theo_nghe(de)))) if can
    ]
