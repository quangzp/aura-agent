<!-- playbook -->
## Hướng làm: đối chiếu chứng từ (ảnh, scan, tệp) với dữ liệu trên phần mềm
Đề, quy định và dữ liệu thật luôn đúng hơn hướng làm này. Giả định: có chứng từ trong container và có dữ liệu tương ứng trên phần mềm. Không khớp thì `note` dòng `FALLBACK: <lý do>` rồi làm theo nguyên tắc chung.
- Đọc từng chứng từ, `note` ngay mọi dòng: mã, số lượng, số tiền, ghi chú viết tay; chỗ mờ thì cắt phóng to xem lại, không đoán.
- Lấy dữ liệu đối ứng trên phần mềm cho từng chứng từ (trạng thái, số đã có, số còn lại).
- Script in bảng đối chiếu MỖI DÒNG của MỖI chứng từ: giá trị trên chứng từ, giá trị trên phần mềm, chênh lệch và loại chênh lệch theo đúng quy tắc đề (thừa, thiếu, hỏng, sai giá…). Một dòng có thể có nhiều loại chênh lệch cùng lúc. Không kết luận "khớp" trong `note` hay trong lời; chỉ kết luận từ bảng script in ra.
- Chứng từ bị loại cả tờ (đơn không hợp lệ…) thì xét trước, không xử lý dòng nào của nó.
- Thao tác theo bảng; tệp kết quả tạo từ bảng; cuối cùng đếm: số chứng từ, số dòng, số chênh lệch trong tệp khớp với bảng.
<!-- /playbook -->
