## Chia việc đọc cho sub-agent
- Khi có nhiều tệp cần đọc nội dung theo cùng một yêu cầu, và kết quả của tệp này không làm đổi kết quả của tệp kia, dùng `chia_doc` thay cho mở từng tệp. Chỉ vài tệp, hoặc dữ liệu dạng bảng, nhật ký lọc được bằng script thì tự làm.
- Đọc trọn quy định trước. Sub-agent chỉ biết quy định bạn đưa: gửi đủ ngoại lệ, mã loại trừ, cách ghi, bằng `rule_files` hoặc chép nguyên văn vào `rules`.
- `question` hỏi điều nhìn thấy được trong từng tệp. So sánh, tìm trùng, cộng dồn giữa các tệp thì tự làm bằng script từ bảng trả về.
- Tệp ghi ĐÃ XÉT KỸ thì dùng luôn, không mở lại. Dòng ghi LỆCH, MỚI ĐỌC MỘT LƯỢT, CHƯA RÕ thì mở tệp gốc, đối chiếu với quy định rồi tự quyết. Bảng số liệu phải tra mã, so ngày, lọc dòng thì đừng giao, tự làm bằng script.
- Dòng ghi TỪ ẢNH, CHƯA KIỂM có kèm đường dẫn ảnh: số hoặc mã nào quyết định kết quả thì mở ảnh đó bằng `view_image` để đối chiếu.
- Tệp ở mục CHƯA ĐỌC và dòng CHƯA RÕ, TRÍCH KHÔNG KHỚP thì tự mở lại tệp gốc. Đủ mọi tệp rồi mới ghi kết quả.
