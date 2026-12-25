## Nhiều tệp
- Đọc cả thư mục một lần bằng `python3 /tmp/cong_cu/doc.py THƯ_MỤC` (txt, csv, xlsx, docx, eml, html, gz, PDF có lớp chữ), không mở từng tệp. Chữ của từng tệp được lưu trong `/tmp/doc_chu/` để tìm bằng `grep` hoặc script.
- PDF dạng ảnh thì đưa cả thư mục vào `read_document`; ảnh thì xem bằng `view_image`.
- Tên tệp không cho biết nội dung: phân loại theo nội dung. Sao chép, đổi tên hàng loạt bằng một script, rồi đếm lại số tệp nguồn và số tệp kết quả.
