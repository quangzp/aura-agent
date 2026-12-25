## Tài liệu PDF
- Đọc bằng `read_document`, đưa cả thư mục nếu có nhiều tệp PDF. Công cụ này đọc được trang dạng ảnh và lưu chữ ra tệp .txt để xử lý bằng script.
- Đọc đủ mọi trang và phụ lục đề nhắc tới. Có nhiều phiên bản của một quy định thì xem ngày hiệu lực và bản nào thay bản nào.
- Trang scan có chỗ nhỏ khó đọc thì xuất ảnh lớn hơn rồi xem bằng `view_image`: `pdftoppm -r 200 -png -f 3 -l 3 tệp.pdf /tmp/trang` (ở đây là trang 3).
