## Bảng tính
- Python đã có `openpyxl`. Xem nhanh bằng `python3 /tmp/cong_cu/doc.py TỆP`: hiện mọi sheet kể cả sheet ẩn, ô gộp, công thức, ghi chú, dòng ẩn và chữ gạch ngang.
- Đọc hết các sheet trước khi tính: ghi chú, lịch sử sửa đổi hay sheet phụ có thể đổi cách tính.
- Trước khi viết script tính chính, chạy một script khảo sát: in mọi giá trị khác nhau (kèm số dòng) của từng cột chữ như ghi chú, trạng thái, loại, mã, tháng; in dòng trống, dòng âm, dòng tổng. Ghi bằng `note` cách hiểu từng giá trị theo NGHĨA và theo đề (giá trị nào làm đổi cách tính của dòng đó hoặc dòng khác), kể cả các cách viết khác nhau của cùng một ý, rồi mới tính.
- Giá trị của vùng ô gộp chỉ nằm ở ô trên cùng bên trái. Số và ngày có thể đang lưu dạng chữ (`1.250.000 đ`, `05/03/2026`): chuẩn hóa bằng script, in ra những giá trị không chuẩn hóa được thay vì bỏ qua.
- Sửa tệp: mở bằng `openpyxl` (không `data_only`), chỉ đổi đúng ô cần đổi rồi lưu. Giữ nguyên tên sheet, số sheet, định dạng và các ô khác; không chuyển qua CSV hay LibreOffice rồi chuyển ngược lại. `openpyxl` làm mất ảnh và biểu đồ khi lưu: tệp gốc có những thứ này thì sửa thẳng XML trong tệp zip.
- Lưu xong mở lại tệp kết quả, so với tệp gốc để chắc chỉ có ô cần đổi là khác.
