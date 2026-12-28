<!-- playbook -->
## Hướng làm: xét nhiều mục theo quy định trên phần mềm web
Đề, quy định và dữ liệu thật luôn đúng hơn hướng làm này. Giả định: có phần mềm web, có tài liệu quy định, phải ra quyết định cho từng mục. Lượt 1–2 kiểm giả định; không khớp thì gọi `note` với dòng bắt đầu bằng `FALLBACK:` kèm lý do, rồi làm theo nguyên tắc chung.
- Chỉ đọc cho tới khi có kế hoạch: đọc hết quy định, `trang.py --het` lấy đủ mọi mục trong phạm vi và trang chi tiết của từng mục (kể cả đính kèm), chưa gửi gì.
- Lập bảng bằng script: mỗi mục một dòng gồm dữ liệu dùng tới, từng điều kiện đạt hay không kèm điều khoản, quyết định, số tiền hoặc số lượng, mã lý do. Điều kiện loại trừ xét trước. Mục ngoài phạm vi ghi rõ vì sao bỏ.
- Gửi từng mục đúng theo bảng bằng `gui.py`, xem lại trạng thái của mục đó rồi mới sang mục sau. Mục bị từ chối thì không đổi gì trên mục đó trừ khi đề yêu cầu.
- Tạo tệp kết quả từ bảng bằng script, rồi đối chiếu: số mục trong tệp bằng số mục trong phạm vi, trạng thái trên phần mềm khớp từng dòng.
<!-- vi_du -->
Ví dụ cách làm (bài khác, chỉ để xem trình tự; không chép tên trường hay mã): đề yêu cầu xét 3 phiếu mượn phòng lab theo nội quy PDF.
1. `read_document` nội quy → `note`: "Đ2: mượn quá 4 giờ phải có xác nhận → không có thì TU_CHOI mã THIEU_XAC_NHAN (noi_quy.pdf tr.1)".
2. `trang.py --het` danh sách + chi tiết từng phiếu → script in bảng: phiếu | giờ mượn | xác nhận | Đ2 | quyết định.
3. Bảng cho thấy phiếu L-3 có ghi chú "gia hạn bổ sung": đọc theo nghĩa thì đó là thêm giờ cho phiếu gốc, nên cộng giờ vào phiếu gốc rồi xét lại.
4. Ghi `/tmp/plan.json` từ bảng → gửi từng phiếu → mở lại thấy đã đổi → script ghi tệp kết quả → đếm 3/3.
<!-- /vi_du -->
<!-- /playbook -->
