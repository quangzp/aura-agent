# Thiết kế harness v1, Track 2 VNPT AI Hackathon 2026

Ngày 22/12/2026. Đây là bản thiết kế, chưa có code. Những chỗ ghi **[cần thử]** là giả định chưa kiểm chứng.

## 1. Mục tiêu và nguyên tắc

Vòng 2: chính xác 70%, ổn định 20% (đúng cả 3 lượt), token 10%.

- **Một vòng lặp gọi tool duy nhất**, không multi-agent. Ít bước trung gian, dễ đọc trajectory, ít token.
- **Việc tất định giao cho code**: tính toán, ngày tháng, lọc, sắp xếp, đổi mã hóa, ghi Excel/CSV/JSON đều chạy bằng script trong container, không để model tính nhẩm.
- **Đọc hết rồi mới ghi**: đọc đề, quy chế, thư, file trước khi thay đổi dữ liệu. Bộ chấm phạt tác động ngoài phạm vi.
- Không viết luật riêng cho từng task.

## 2. Luồng chạy

```
setup()   dò môi trường, chọn adapter GUI, ghi nhận checksum file đầu vào
run()     vòng lặp: model -> tool -> ghi trajectory
finish    kiểm bằng code -> (nếu có bất thường) 1 lượt tự kiểm -> kết thúc
```

## 3. Bộ tool

| Tool | Việc |
|---|---|
| `shell(command, timeout)` | `environment.exec`; cắt output quá khoảng 12 KB (giữ đầu và cuối) |
| `write_file(path, content)` | upload file UTF-8, tránh lỗi quote tiếng Việt |
| `read_document(path, pages, mode)` | PDF (text, hoặc render ảnh khi cần thấy dấu, chữ ký, ô tick), XLSX (ô gộp, công thức, gạch ngang), DOCX (bảng, chữ gạch ngang) |
| `view_image(path, crop, zoom)` | xem ảnh, cắt và phóng to vùng cần đọc |
| `gui(action, ...)` | chỉ khai báo khi task có GUI; trả về ảnh màn hình |
| `finish(summary)` | kích hoạt kiểm tra cuối |

### Hai loại GUI (23/100 task public)

| | `gui-desktop` (11 task) | `gui-service` (12 task) |
|---|---|---|
| Nhận biết | `/app/.gui_token` | socket X11, `DISPLAY=:99` |
| Màn hình | 1280x720 | 1280x800 |
| Điều khiển | HTTP `http://gui.local:8000/v1/screenshot`, `/v1/action` | `xdotool`, `import` |
| Gõ tiếng Việt | gõ thẳng UTF-8 (theo đề) | **[cần thử]** `xdotool type`, nếu lỗi thì dán qua clipboard |

Tool `gui` giữ một giao diện chung, bên dưới là hai adapter.

## 4. Chọn model

| Vai trò | Model | Suy luận |
|---|---|---|
| Vòng lặp chính | `v-swift` | tắt |
| Tổng hợp quy chế phức tạp, gỡ khi kẹt, tự kiểm | `v-pro` | `medium`, kẹt nữa thì `xhigh` |
| Tóm tắt file rất dài (hơn 64K) | `v-flash` | tắt |

- `temperature` 0.0 đến 0.2 **[cần thử]**; tài liệu gợi ý 0.7 khi tắt suy luận.
- Khi bật suy luận, `max_tokens` từ 8192.
- `v-pro` không có mức `high`.
- Phân vai model là giả thuyết, phải đo A/B trước khi chốt. **[cần thử]**

## 5. Ngữ cảnh, thời gian, lỗi

**Ngữ cảnh (64K)**
- Chỉ giữ 2 ảnh gần nhất trong lịch sử, ảnh cũ thay bằng một dòng mô tả.
- Khoảng 42K token thì nén các lượt giữa thành một tóm tắt (mã đã tìm được, quy tắc, việc còn lại), giữ nguyên cặp `tool_calls` và `tool`.
- Theo dõi bằng `usage.prompt_tokens`.

**Thời gian (600 giây)**
- Timeout một lời gọi: 90 giây (`v-swift`), 150 giây (`v-pro`), luôn nhỏ hơn thời gian còn lại.
- 480 giây: nhắc model ghi kết quả ngay. 540 giây: ngừng tìm hiểu thêm.

**Lỗi**
- JSON tool hỏng: trả lỗi về cho model sửa. Model trả chữ mà không gọi tool: nhắc một lần.
- Lỗi gateway: thử lại có giãn cách trong quỹ thời gian; lỗi 500 lặp lại thì bỏ tham số tùy chọn để loại trừ tham số sai.
- Hết cách thì để exception nổi lên đúng lớp. `APITimeoutError` nên đổi thành `APIConnectionError`, vì danh sách chạy lại của `track2` không có tên này **[cần thử]**.
- Lỗi của lệnh shell hay GUI: trả về cho model, không làm sập `run()`.

## 6. Kiểm tra trước khi kết thúc

Bằng code:
- file đầu ra mà đề yêu cầu có tồn tại, parse được;
- file đầu vào không bị sửa ngoài ý đề (so checksum từ `setup()`; đề yêu cầu sửa file nào thì bỏ qua file đó);
- thiếu dữ liệu thì dùng đúng chuỗi đề quy định (ví dụ `KHONG_DU_DU_LIEU`).

Lượt tự kiểm của `v-pro` chỉ đọc, chỉ được sửa khi nêu ra lỗi cụ thể.

## 7. Log

`trajectory.json` ghi sau **mỗi** bước: model, id response, nội dung, tool call, token. Không ghi ảnh base64 (gói nộp tối đa 200 MB) và không ghi API key.

## 8. Cấu trúc code

```
kit/harness/
  agent.py        lớp VnptAgent(BaseAgent)
  loop.py         vòng lặp, thời gian
  llm.py          AsyncOpenAI, định tuyến model, thử lại
  context.py      cắt và nén lịch sử
  trajectory.py
  tools/          shell.py, files.py, documents.py, gui.py
  prompts.py
```

## 9. Thứ tự làm

0. **Thử nghiệm nền**: `track2 doctor`; chạy `oracle`; xem `env-base` có sẵn gì (`openpyxl` có thể không có); thử từng tham số gateway và ảnh trong tin `tool`; thử gõ tiếng Việt trên hai GUI.
1. Lõi: `shell`, `write_file`, `finish`, trajectory, xử lý lỗi. Đo 6 task mẫu bằng `-k 3`, so với `terminus-2`.
2. Tài liệu và ảnh.
3. Hai adapter GUI.
4. Leo thang `v-pro` và lượt tự kiểm, giữ lại nếu đo thấy tốt hơn.

## 10. Đo khi task public không có bộ chấm

- 6 task mẫu với `-k 3`.
- Tự viết vài task có bộ chấm (GUI, ghi web app, Excel, hóa đơn), đặt **ngoài** `kit/tasks/`.
- Một tập khoảng 15 task public đại diện: xem lỗi, hết giờ, token, và 3 lượt có ra giống nhau không (giống nhau chưa chắc là đúng).
- Chỉ chạy đủ 100 task ở các mốc lớn, để giữ quota 150 triệu token.
