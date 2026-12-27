## Xét duyệt theo quy chế
- Đọc hết quy chế trước khi xét mục nào. Ghi bằng `note` từng điều kiện: ngưỡng, hạn mức, thời hạn và cách đếm ngày (ngày nào là ngày thứ nhất, có tính thứ Bảy, Chủ nhật hay không), cách tính tiền, làm tròn, mã lý do và thứ tự ưu tiên khi một mục vi phạm nhiều điều.
- Đề có chỗ hiểu được nhiều cách (phạm vi phòng ban, trạng thái, khoảng ngày, "đang chờ" là trạng thái nào…): không có ai để hỏi, nên tự làm rõ bằng câu chữ của đề, quy chế và dữ liệu, rồi ghi lại cách hiểu đã chọn và căn cứ.
- Không tính nhẩm. Viết một script Python tính ngày bằng `datetime`, so hạn mức, cộng tiền cho mọi mục, rồi ghi `/tmp/plan.json`:
  `{"cach_hieu_de": {"pham_vi": "...", "diem_mo_ho": [{"cau": "...", "cach_hieu": "...", "can_cu": "..."}]}, "thong_ke": {"tong_dong_goc": 0, "trong_pham_vi": 0, "ngoai_pham_vi": {"<mã>": "<lý do>"}}, "muc": [{"ma": "...", "dau_vao": {...}, "dieu_kien": {"<điều>": "đạt/không, vì ..."}, "quyet_dinh": "...", "so_tien": 0, "ma_ly_do": null}]}`
- Kế hoạch được một người duyệt đọc một lần ngay sau khi ghi `/tmp/plan.json`: chạy script ghi tệp trong lệnh có nhắc đường dẫn này. Lần ghi đầu tiên lên phần mềm mà chưa có kế hoạch thì bị chặn một lần.
- Xét điều kiện từ chối trước, rồi mới tính số tiền được duyệt. Mỗi mục bị từ chối chỉ có một mã, chọn theo thứ tự quy chế nêu.
- Thao tác trên phần mềm đúng theo `/tmp/plan.json`. Tạo tệp kết quả từ `/tmp/plan.json` bằng script, để báo cáo khớp với những gì đã làm.
