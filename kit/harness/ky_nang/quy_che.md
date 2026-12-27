## Xét duyệt theo quy chế
- Đọc hết quy chế trước khi xét mục nào. Ghi bằng `note` từng điều kiện: ngưỡng, hạn mức, thời hạn và cách đếm ngày (ngày nào là ngày thứ nhất, có tính thứ Bảy, Chủ nhật hay không), cách tính tiền, làm tròn, mã lý do và thứ tự ưu tiên khi một mục vi phạm nhiều điều.
- Không tính nhẩm. Với mọi mục, viết một script Python tính ngày bằng `datetime`, so hạn mức và cộng tiền. Script in một dòng cho mỗi mục: số liệu đầu vào, từng điều kiện đạt hay không, quyết định, số tiền, mã lý do. Ghi kết quả ra `/tmp/plan.json`.
- Xét điều kiện từ chối trước, rồi mới tính số tiền được duyệt. Mỗi mục bị từ chối chỉ có một mã, chọn theo thứ tự quy chế nêu.
- Thao tác trên phần mềm đúng theo `/tmp/plan.json`. Tạo tệp kết quả từ `/tmp/plan.json` bằng script, để báo cáo khớp với những gì đã làm.
