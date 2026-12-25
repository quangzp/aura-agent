# Thiết kế harness, Track 2 VNPT AI Hackathon 2026

Cập nhật 25/12/2026, viết theo code đang có (commit `670fd14`).

## 1. Tình trạng hiện tại

Đang có hai bản:

| | Harness chính | Bản nháp |
|---|---|---|
| Thư mục | `kit/harness/` | `harness-nhap/harness/` |
| Commit | `a8beb02` | `670fd14` |
| Đã dùng cho | batch `b0001`, đủ 100 bài, được **53 điểm** | chạy thử 4 bài màn hình, mỗi bài một lần |
| Tool `screen` | không có | có |
| Kiểm lại màn hình trước khi kết thúc | không có | có |
| Ghi nhật ký khi tệp đang bị chương trình khác giữ | lỗi, làm hỏng 2 bài ở `b0001` | thử lại rồi mới báo lỗi |

Các phần còn lại của hai bản giống hệt nhau. Bản nháp **chưa được đưa vào `kit/harness/`**. Phần nào chỉ có ở bản nháp được ghi **[nháp]**.

Số đo từ `b0001` (100 bài, 1 lượt):

| | Trung bình | Trung vị | Cao nhất |
|---|---|---|---|
| Số bước | 46 | 37 | 90 |
| Thời gian (giây) | 274 | 234 | 585 |
| Token đầu vào | 565 nghìn | 440 nghìn | 1,59 triệu |
| Token đầu ra | 13 nghìn | 10 nghìn | 70 nghìn |

- 70/100 bài kết thúc bằng `finish`. Trong 30 bài còn lại: 14 bài hết 90 bước, 13 bài hết giờ, 3 bài dừng vì lý do khác.
- 3 bài bị lỗi khi chạy: 2 bài lỗi ghi nhật ký, 1 bài quá giờ.
- 22/100 bài chạy quá mốc 480 giây.

## 2. Nguyên tắc

Vòng 2 quyết định thứ hạng, chấm trên đề ẩn: chính xác 70%, ổn định qua 3 lượt 20%, token 10%.

- **Một vòng lặp, một model.** Không chia nhiều agent, không có bước lập kế hoạch riêng.
- **Việc tính toán giao cho code.** Tính tiền, ngày tháng, lọc, sắp xếp, tạo tệp đều chạy bằng script trong container.
- **Đọc hết rồi mới ghi.** Đọc đề, quy chế, thư và dữ liệu trước khi thay đổi gì.
- **Không viết luật riêng cho từng bài.** Không cài sẵn đáp án, không viết theo bộ chấm.

## 3. Luồng chạy

```
đề bài
  |
  v
chụp dấu vân tay (sha1) các tệp trong /app/files, ghi tên sheet của tệp .xlsx
  |
  v
+--> rút gọn lịch sử nếu cần --> gọi v-swift --> chạy tool --> ghi trajectory.json --+
|                                                                                   |
+-----------------------------------------------------------------------------------+
  |
  v  model gọi finish
kiểm tra tệp bằng code ---- có vấn đề ----> trả lỗi về cho model sửa (tối đa 2 lần)
  |
  v
[nháp] bài màn hình: bắt xem lại màn hình một lần rồi mới cho kết thúc
  |
  v
kết thúc
```

Vòng lặp dừng khi `finish` được chấp nhận, khi model trả lời hai lần liền mà không gọi tool, hoặc khi hết giờ hay hết bước.

## 4. Các tool

| Tool | Việc | Giới hạn |
|---|---|---|
| `shell` | chạy lệnh bash trong container | mặc định 60 giây, tối đa 180 giây; kết quả cắt còn 8.000 ký tự, giữ đầu và cuối |
| `write_file` | ghi tệp UTF-8, tự tạo thư mục cha | |
| `view_image` | xem ảnh PNG, JPEG | 4 MB |
| `read_document` | đọc một tệp PDF hoặc mọi PDF trong thư mục, kể cả bản scan | xem mục 4.1 |
| `note` | sổ ghi chú, luôn nằm trong system prompt nên không bị rút gọn | 6.000 ký tự |
| `finish` | báo xong, kích hoạt kiểm tra ở mục 7 | |
| `screen` **[nháp]** | thao tác phần mềm trên màn hình X11 | chỉ bật cho bài màn hình, xem mục 4.2 |

DOCX và XLSX không có tool riêng: model tự viết script đọc qua `shell`.

### 4.1. `read_document`

1. Mỗi trang thử lấy chữ bằng `pdftotext`. Trang có từ 20 ký tự trở lên thì dùng luôn.
2. Trang không có chữ được coi là bản scan: chuyển thành ảnh 100 dpi rồi nhờ `v-swift` chép lại nguyên văn. Mỗi lần gọi tối đa 10 trang, chạy tối đa 4 lần gọi song song.
3. Nếu bản chép bị cắt hoặc thiếu trang thì chia đôi nhóm trang và gọi lại.
4. Toàn bộ chữ được lưu ở `/tmp/doc_text/` trong container để model tìm bằng `grep`, `cat`.
5. Tài liệu ngắn (đến 6.000 ký tự) trả về nguyên văn. Dài hơn thì trả về danh sách tệp, số trang, dòng đầu và chỗ lưu bản chữ.

Trang đọc rồi được nhớ lại, không đọc hai lần. Trang không đọc được thì ghi rõ `[chưa đọc được]`, không để model đoán.

### 4.2. `screen` [nháp]

Bật khi đề bài có `DISPLAY=:` hoặc `xdotool` (12/100 bài public).

Bên dưới chỉ dùng `xdotool` và ImageMagick có sẵn trong image của BTC, không cài thêm gì:

1. Lần đầu: kiểm tra màn hình và chuột có chạy không. Màn hình tắt thì tự bật lại `Xvfb`. Không chạy được thì báo lỗi rõ.
2. Chạy một nhóm tối đa 8 thao tác: `click`, `double_click`, `right_click`, `type`, `key`, `scroll`, `wait`.
3. So ảnh trước và sau, báo cho model màn hình có đổi không và đổi ở vùng nào.
4. Tìm các ô chữ, nút, ô nhập trên ảnh, đóng khung và **đánh số**, phóng ảnh to 2 lần rồi gửi cho model.
5. Model chọn số (`mark`), code đổi số thành tọa độ giữa ô để bấm. Tọa độ `x, y` chỉ dùng cho chỗ không có số.

Phần chống lặp lỗi:

- Bấm 2 lần gần cùng một chỗ (12 pixel) mà màn hình không đổi thì lần thứ ba bị từ chối, kèm ảnh mới.
- Từ 3 lần bấm hụt liên tiếp thì nhắc đổi ô khác hoặc dùng bàn phím.
- Không đánh số được thì gửi ảnh gốc 1280x800.

Lý do chọn cách đánh số, đo trên 10 mục tiêu ở 2 ảnh chụp của một phần mềm:

| Cách | Bấm trúng |
|---|---|
| `v-swift` đoán tọa độ | 0/10 |
| `v-swift` đoán tọa độ, có phóng to | 3/10 |
| `v-pro` đoán tọa độ, có phóng to | 7/10 |
| `v-flash` đoán tọa độ, có phóng to | 7/10 |
| **`v-swift` chọn số** | **9/10** (trượt mũi tên nhỏ của ô chọn) |

Đổi lại, mỗi ảnh tốn khoảng 4.200 token thay vì 1.200.

### 4.3. Hai loại bài có giao diện

| | Màn hình X11 | Qua HTTP |
|---|---|---|
| Số bài public | 12 | 11 |
| Nhận biết | `DISPLAY=:99`, `xdotool` | `/app/.gui_token`, `http://gui.local:8000` |
| Hỗ trợ hiện tại | tool `screen` **[nháp]** | **chưa có tool riêng**, model tự gọi HTTP bằng `shell` và xem ảnh bằng `view_image` |

11 bài qua HTTP gồm: `d1.duyet-phieu-chi-gui` (3), `d5.cap-nhat-thong-tin-khach` (2), `d5.chon-nha-cung-cap` (2), `d6.duyet-nghi-phep` (2), `d6.han-muc-cong-no` (2).

## 5. Model

Mọi lời gọi đều dùng `v-swift`, kể cả chép chữ từ bản scan.

- Vòng lặp chính: `temperature` 0.1, `max_tokens` 8192. Chép chữ: `temperature` 0.
- Biến `HARNESS_MODEL` đổi được model khi chạy thử để so sánh, không dùng khi nộp.
- `v-pro` và `v-flash` chưa được dùng trong harness.

## 6. Ngữ cảnh, thời gian, lỗi

**Ngữ cảnh**

- Chỉ giữ 2 ảnh gần nhất.
- Khi prompt vượt 24.000 token: rút gọn kết quả tool cũ, giữ nguyên 6 kết quả gần nhất và 4 kết quả `read_document` gần nhất. Tham số tool cũ dài hơn 1.000 ký tự cũng được rút gọn.
- Khi gateway báo quá dài: cắt mạnh hơn rồi gọi lại, tối đa 3 lần.
- Cặp `tool_calls` và `tool` luôn được giữ đi cùng nhau.

**Thời gian và số bước** (BTC cho 600 giây mỗi bài)

| Mốc | Xử lý |
|---|---|
| 480 giây hoặc bước 86 | nhắc model ghi kết quả ngay; từ đây `finish` không bị giữ lại nữa |
| 570 giây | không gọi model thêm |
| 585 giây | hạn chót cho mọi thao tác |
| 90 bước | dừng |

**Lỗi**

| Tình huống | Xử lý |
|---|---|
| Hết lượt gọi (429) | chờ 10, 20, 40, 60, 60, 60 giây, có lệch ngẫu nhiên |
| Mất kết nối, quá giờ, lỗi 5xx | thử lại sau 2, 5, 12 giây |
| Một lời gọi treo | cắt ở 90 giây |
| Hết cách | báo lỗi lên; `APITimeoutError` đổi thành `APIConnectionError` để được chạy lại |
| Lỗi gateway sau mốc 480 giây | dừng êm, giữ kết quả đã ghi |
| Lời gọi tool bị cắt vì quá dài | không thực hiện, nhắc chia nhỏ |
| Tham số tool sai | trả lỗi cho model sửa |
| Lặp y hệt lệnh và kết quả | xóa bước lặp khỏi lịch sử, nhắc đổi cách |
| Trả lời mà không gọi tool | nhắc một lần, lần hai liên tiếp thì dừng |

## 7. Kiểm tra trước khi kết thúc

Kiểm bằng code, không gọi model:

- tệp `/app/output/...` mà đề nêu tên có tồn tại không;
- có tệp đầu ra nào rỗng, JSON hỏng, XLSX hay DOCX không mở được không;
- tệp gốc trong `/app/files` có bị sửa hoặc xóa không;
- tệp XLSX đầu ra có giữ đúng danh sách sheet so với tệp gốc cùng tên không.

Có vấn đề thì trả về cho model, tối đa 2 lần. Nếu đề thực sự yêu cầu như vậy, model gọi `finish` lại và giải thích.

Phần này chỉ bắt lỗi hình thức. Nó **không biết nội dung đúng hay sai**.

**[nháp]** Với bài màn hình, lần `finish` đầu tiên bị giữ lại một lần để model xem lại màn hình. Ở 4 bài đã thử, model đều đã làm đúng từ trước, nên chưa biết bước này có cứu được bài sai không.

## 8. Nhật ký

`trajectory.json` được ghi lại sau mỗi bước: model, mã phản hồi, nội dung, lời gọi tool, kết quả (cắt còn 4.000 ký tự), token, thời gian. Các lần gọi phụ để chép chữ nằm trong `sub_calls`. Không ghi ảnh và không ghi API key.

**[nháp]** Khi tệp đang bị chương trình khác giữ: chờ tối đa 1 giây rồi bỏ qua lần ghi đó. Lần ghi cuối chờ tối đa 10 giây và báo lỗi nếu vẫn không ghi được.

## 9. Cấu trúc code

| Tệp | Việc |
|---|---|
| `agent.py` | lớp `VnptAgent`, đọc cấu hình, tạo client |
| `loop.py` | vòng lặp, mốc thời gian, chống lặp, giữ `finish` |
| `llm.py` | gọi gateway, thử lại |
| `context.py` | rút gọn lịch sử |
| `prompts.py` | system prompt và các câu nhắc |
| `tools.py` | khai báo tool, `shell`, `write_file`, `view_image`, `note`, `finish` |
| `documents.py` | `read_document` |
| `verify.py` | kiểm tra tệp trước khi kết thúc |
| `trajectory.py` | nhật ký |
| `screen.py` **[nháp]** | tool `screen` |

Kiểm tra nằm ở `harness-nhap/tests/`: `test_a` đến `test_d` (45 bài) và `test_screen` (7 nhóm). Tất cả đều qua ngày 25/12. Nên chạy từng bộ một vì chạy cùng lúc dễ hết bộ nhớ máy.

## 10. Kết quả thử bản nháp trên bài màn hình

| Bài | Thời gian | Kết quả lưu trong phần mềm |
|---|---|---|
| `d2.duyet-chi-quy.s0100` | 238 giây | khớp lời giải của muse |
| `d2.duyet-don-nghi-phep.s0100` | 260 giây | khớp lời giải của muse |
| `d4.xem-hop-dong.s0100` | 47 giây | đúng 3/3 trường so với tài liệu gốc |
| `d4.xem-bao-cao.s0100` | 255 giây | đúng 3/3 trường so với tài liệu gốc |

Đây là tự đối chiếu, không phải điểm của BTC. 8 bài màn hình còn lại chưa thử.

## 11. Điểm yếu đã biết

- **Agent làm sai nội dung** là phần mất điểm lớn nhất ở `b0001`, ước tính khoảng 34 điểm. Cổng nộp không cho biết điểm từng bài nên con số này chỉ là ước tính.
- Nhóm `d3` (khôi phục sao lưu, rà soát dữ liệu cá nhân, dọn thư mục chung) có vẻ yếu nhất.
- 11 bài giao diện qua HTTP chưa có tool riêng. Trong đó `d1.duyet-phieu-chi-gui` yếu.
- Chưa đo độ ổn định: chưa chạy lặp 3 lượt trên tập bài public.
- Token còn cao, trung bình 565 nghìn token đầu vào mỗi bài.
- `screen` hay trượt nút rất nhỏ như mũi tên của ô chọn, và mới thử trên vài phần mềm.

## 12. Việc tiếp theo

1. Soát lại code bản nháp, đưa vào `kit/harness/`, chạy batch `b0002` đủ 100 bài.
2. Tìm nguyên nhân và sửa nhóm `d3`.
3. Làm tool cho 11 bài giao diện qua HTTP, dùng lại cách đánh số ô.
4. Đo độ ổn định 3 lượt và giảm token.
5. Viết báo cáo kỹ thuật (tối đa 5 trang). Cổng nộp đóng ngày 30/12/2026.

## 13. Đã bỏ so với bản thiết kế ngày 22/12

| Ý ban đầu | Hiện tại |
|---|---|
| `v-pro` gỡ khi kẹt và tự kiểm | chưa làm, thay bằng kiểm tra bằng code |
| `v-flash` tóm tắt tệp dài | không cần, `read_document` lưu bản chữ ra tệp để tìm |
| Nén lịch sử thành bản tóm tắt ở 42.000 token | rút gọn kết quả cũ ở 24.000 token, kèm sổ `note` |
| Một tool `gui` cho cả hai loại giao diện | mới có `screen` cho X11 |
| `read_document` đọc cả XLSX và DOCX | chỉ đọc PDF, hai loại kia dùng script |
