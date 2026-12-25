## Phần mềm web
- Xem trang bằng `python3 /tmp/cong_cu/trang.py URL [URL...]`: tự gửi cookie trong `/app/.session`, in chữ, bảng, liên kết và các ô của biểu mẫu. Xem nhiều trang thì đưa mọi URL vào một lần gọi. Đặt URL trong nháy đơn vì có dấu `&`.
- Bảng có nhiều trang: thêm `--het` để lấy đủ và lưu ra tệp TSV, rồi lọc, đếm, cộng bằng script trên tệp đó. Không kết luận từ trang đầu.
- Trang dài chỉ in phần đầu, đủ chữ nằm ở tệp ghi trong kết quả: tìm mã cần xem trong tệp đó bằng `grep`. Số liệu nào chưa nhìn thấy thì phải tra, không điền theo trí nhớ.
- Mở trang chi tiết của từng mục phải xử lý, kể cả ảnh và tệp đính kèm.
- Gửi biểu mẫu bằng `curl -b "$(cat /app/.session)"` (viết `-b /app/.session` thì `curl` không gửi cookie và trang báo chưa đăng nhập): gửi đủ mọi ô, kể cả ô ẩn, tới đúng `action`; mỗi ô một `--data-urlencode 'tên=giá trị'`. Nội dung nhiều dòng: ghi ra tệp rồi gửi bằng `--data-urlencode 'tên@/tmp/noi_dung.txt'`, vì `\n` gõ trong lệnh sẽ bị gửi thành hai ký tự chứ không xuống dòng. Giữ nguyên dấu tiếng Việt, xuống dòng và nhãn như đề ghi.
- Trước khi gửi, xem lại đúng mục và đúng giá trị. Mỗi biểu mẫu chỉ gửi một lần; gửi xong mở lại trang để thấy thay đổi. Chưa rõ đã được hay chưa thì xem lại trước, không gửi lại ngay. Đã gửi thử một mục thì script gửi các mục còn lại phải bỏ mục đó ra.
- Chỉ đổi những mục đề yêu cầu.
