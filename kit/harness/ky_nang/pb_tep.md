<!-- playbook -->
## Hướng làm: thao tác tệp, thư mục, cấu hình, nhật ký
Đề, quy định và dữ liệu thật luôn đúng hơn hướng làm này. Không khớp thì `note` dòng `FALLBACK: <lý do>` rồi làm theo nguyên tắc chung.
- Kiểm kê trước: script liệt kê mọi tệp nguồn (đường dẫn, kích thước, loại thật theo nội dung), đọc chữ bằng `doc.py`; nén, ảnh, PDF scan cũng phải đọc.
- Phân loại và quyết định theo NỘI DUNG và quy định, không theo tên tệp. Script in bảng: tệp | dấu hiệu tìm thấy (trích đoạn) | quy tắc áp dụng | việc sẽ làm.
- Dấu hiệu dạng mẫu (số định danh, điện thoại, email, ngày giờ, mã) tìm bằng regex trên toàn bộ chữ; in cả các trường hợp gần giống để xét tay.
- Nhật ký: chuẩn hóa múi giờ đúng như đề, sắp theo thời gian, tính khoảng bằng script.
- Sửa cấu hình: chỉ đổi đúng khóa cần đổi, giữ nguyên định dạng và thứ tự, so sánh trước và sau.
- Cuối cùng đếm: số tệp nguồn, số tệp kết quả theo từng nhóm, khớp với bảng và với tệp báo cáo.
<!-- /playbook -->
