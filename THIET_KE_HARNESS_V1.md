# Thiết kế harness, Track 2 VNPT AI Hackathon 2026

Cập nhật 25/12/2026, viết theo code trong `kit/harness/`.

## 1. Tình trạng hiện tại

Chỉ còn một bản harness, nằm ở `kit/harness/`. Bản nháp đã được tích hợp ngày 25/12.

| | Bản đã nộp `b0001` | Bản hiện tại |
|---|---|---|
| Commit | `a8beb02` | commit "Tích hợp" ngày 25/12 |
| Kết quả | đủ 100 bài, được **53 điểm** | mới thử đủ 12 bài màn hình và 1 bài mẫu, **chưa chạy batch nào** |
| Tool `screen` | không có | có |
| Kiểm lại màn hình trước khi kết thúc | không có | có |
| Khi bỏ ảnh cũ khỏi lịch sử | mất cả dòng chữ đi kèm | giữ lại dòng chữ |
| Ghi nhật ký khi tệp đang bị chương trình khác giữ | lỗi, làm hỏng 2 bài | thử lại rồi mới báo lỗi |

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

Có ba bên tham gia:

- **Model** (`v-swift`, riêng bài màn hình là `v-flash`; ở máy chủ VNPT): đọc và quyết định bước tiếp theo. Nó không tự chạy được gì.
- **Harness** (code của đội, chạy ngoài container): nhận yêu cầu của model, chạy giúp, gửi kết quả lại.
- **Container** (Docker của bài): nơi có tệp và phần mềm, mọi lệnh đều chạy ở đây.

### 3.1. Harness có những khả năng gì

Bên trái là việc agent cần làm, ở giữa là tool nó gọi, bên phải là thứ thật sự chạy bên dưới.

```mermaid
flowchart TD
    subgraph G1["1. Đọc hiểu"]
        direction LR
        A1["Đọc PDF, bản scan"] --> T1["read_document"] --> U1["pdftotext, trang scan<br/>thì v-swift chép chữ"]
        A2["Xem ảnh"] --> T2["view_image"] --> U2["gửi ảnh cho model nhìn"]
        A3["Đọc Excel, Word,<br/>CSV, email"] --> T3["shell"] --> U3["bash, python<br/>trong container"]
    end
    subgraph G2["2. Ghi nhớ"]
        direction LR
        B1["Giữ quy định, số, mã"] --> T4["note"] --> U4["sổ ghi chú, luôn<br/>gửi kèm cho model"]
    end
    subgraph G3["3. Làm"]
        direction LR
        C1["Tính toán, lọc,<br/>sửa Excel"] --> T5["shell"] --> U5["bash, python<br/>trong container"]
        C2["Tạo tệp kết quả"] --> T6["write_file"] --> U6["ghi tệp vào container"]
        C3["Bấm, gõ trong<br/>phần mềm"] --> T7["screen"] --> U7["đánh số ô, dùng<br/>xdotool bấm và gõ"]
        C4["Thao tác trang web<br/>của bài"] -.-> T8["shell<br/>chưa có tool riêng"] -.-> U8["model tự viết<br/>lệnh gọi HTTP"]
    end
    subgraph G4["4. Kiểm tra"]
        direction LR
        D1["Báo xong"] --> T9["finish"] --> U9["code kiểm tra tệp, bài màn<br/>hình thì bắt xem lại"]
    end
    G1 --> G2 --> G3 --> G4
```

Bốn giai đoạn là thứ tự được dặn trong hướng dẫn, không phải code ép buộc. Model tự chọn tool ở mỗi bước và có thể quay lại giai đoạn trước.

**Những việc harness tự làm, model không cần gọi:**

| Lúc nào | Harness tự làm |
|---|---|
| Trước khi bắt đầu | ghi dấu vân tay tệp gốc để sau này biết có bị sửa không |
| Trước mỗi lần gọi model | bỏ ảnh cũ, rút gọn kết quả cũ khi quá dài |
| Khi gateway lỗi hoặc hết lượt | chờ rồi gọi lại |
| Khi model lặp y hệt một lệnh | xóa bước lặp, nhắc đổi cách |
| Khi bấm hụt nhiều lần cùng chỗ | từ chối bấm tiếp, gửi ảnh mới |
| Khi sắp hết giờ (giây 480) | nhắc ghi kết quả ngay |
| Sau mỗi bước | ghi nhật ký |

**Chưa làm được:** không có tool riêng cho 11 bài giao diện web, không tự biết nội dung đáp án đúng hay sai, không dùng `v-pro` để hỗ trợ khi kẹt.

### 3.2. Toàn bộ một bài

```mermaid
flowchart TD
    A["Chuẩn bị<br/>ghi dấu vân tay các tệp gốc"] --> B["Rút gọn lịch sử nếu quá dài"]
    B --> C["Gọi model<br/>gửi lịch sử + danh sách tool"]
    C --> D{"Model có<br/>gọi tool không?"}
    D -- "không" --> E["Nhắc gọi tool<br/>lần 2 liên tiếp thì dừng"]
    E --> B
    D -- "có" --> F["Harness chạy tool<br/>ghi trajectory.json"]
    F --> G{"Tool đó là<br/>finish?"}
    G -- "không" --> B
    G -- "có" --> H{"Tệp kết quả<br/>có lỗi?"}
    H -- "có, tối đa 2 lần" --> I["Trả danh sách lỗi<br/>cho model sửa"]
    I --> B
    H -- "không" --> J{"Bài màn hình và<br/>chưa xem lại?"}
    J -- "có, 1 lần" --> K["Bắt model xem lại<br/>màn hình"]
    K --> B
    J -- "không" --> L(["Kết thúc"])
```

Vòng lặp cũng dừng khi hết giờ, hết 90 bước, hoặc model hai lần liền trả lời mà không gọi tool. Từ giây 480 hoặc bước 86, harness nhắc model ghi kết quả ngay và bỏ qua hai bước kiểm tra sau `finish`.

### 3.3. Agent gọi tool như thế nào

Model không chạy lệnh. Nó chỉ trả về **tên tool và tham số**, harness đọc rồi làm thay:

```mermaid
sequenceDiagram
    participant M as Model
    participant H as Harness
    participant C as Container
    loop Tối đa 90 bước
        H->>M: Lịch sử + danh sách tool
        M->>H: Gọi tool X với tham số Y
        alt Tham số sai
            H->>M: Báo lỗi để model sửa
        else Tham số đúng
            H->>C: Chạy lệnh
            C->>H: Kết quả
            H->>H: Cắt bớt nếu quá dài, ghi nhật ký
            H->>M: Kết quả của tool
        end
    end
    M->>H: finish
    H->>C: Kiểm tra tệp kết quả
    C->>H: Ổn
    H->>H: Kết thúc
```

Một lượt model có thể gọi nhiều tool. Harness chạy lần lượt từng cái theo thứ tự.

### 3.4. Ví dụ thật: bài duyệt chi quỹ

Trích từ lần chạy `d2.duyet-chi-quy.s0100` (22 bước, 238 giây):

| Bước | Model yêu cầu | Harness làm | Model nhận lại |
|---|---|---|---|
| 1 | `read_document(quy_che_chi_tien_mat.pdf)` | lấy chữ từ PDF | nội dung quy chế |
| 2 | `note("Hạn mức 1 phiếu = 15.000.000 đ ...")` | ghi vào sổ, gắn vào hướng dẫn | đã ghi |
| 3 | `screen(actions=[])` | chụp màn hình, đánh số từng ô | ảnh có số |
| 5 | `screen(click, mark=17)` | đổi số 17 thành tọa độ (49, 86) rồi bấm | "màn hình đổi" + ảnh mới |
| 10 | `screen(click, mark=22)` | đổi số 22 thành tọa độ (1075, 84) rồi bấm | "màn hình đổi" + ảnh mới |
| 19 | `write_file(answer.json)` | ghi tệp vào container | đã ghi 50 byte |
| 20 | `finish(...)` | kiểm tra tệp: ổn; bài màn hình nên giữ lại | "hãy xem lại màn hình" |
| 21 | `screen(actions=[])` | chụp màn hình | ảnh có số |
| 22 | `finish(...)` | chấp nhận | kết thúc |

### 3.5. Mỗi tool đi tới đâu

| Tool | Chạy ở đâu |
|---|---|
| `shell`, `write_file`, `view_image`, `screen` | trong container |
| `read_document` | lấy chữ trong container; trang scan thì harness gọi thêm `v-swift` để chép chữ |
| `note` | trong harness, không vào container |
| `finish` | harness chạy script kiểm tra trong container rồi quyết định |

## 4. Các tool

| Tool | Việc | Giới hạn |
|---|---|---|
| `shell` | chạy lệnh bash trong container | mặc định 60 giây, tối đa 180 giây; kết quả cắt còn 8.000 ký tự, giữ đầu và cuối |
| `write_file` | ghi tệp UTF-8, tự tạo thư mục cha | |
| `view_image` | xem ảnh PNG, JPEG | 4 MB |
| `read_document` | đọc một tệp PDF hoặc mọi PDF trong thư mục, kể cả bản scan | xem mục 4.1 |
| `note` | sổ ghi chú, luôn nằm trong system prompt nên không bị rút gọn | 6.000 ký tự |
| `finish` | báo xong, kích hoạt kiểm tra ở mục 7 | |
| `screen` | thao tác phần mềm trên màn hình X11 | chỉ bật cho bài màn hình, xem mục 4.2 |

DOCX và XLSX không có tool riêng: model tự viết script đọc qua `shell`.

### 4.1. `read_document`

1. Mỗi trang thử lấy chữ bằng `pdftotext`. Trang có từ 20 ký tự trở lên thì dùng luôn.
2. Trang không có chữ được coi là bản scan: chuyển thành ảnh 100 dpi rồi nhờ `v-swift` chép lại nguyên văn. Mỗi lần gọi tối đa 10 trang, chạy tối đa 4 lần gọi song song.
3. Nếu bản chép bị cắt hoặc thiếu trang thì chia đôi nhóm trang và gọi lại.
4. Toàn bộ chữ được lưu ở `/tmp/doc_text/` trong container để model tìm bằng `grep`, `cat`.
5. Tài liệu ngắn (đến 6.000 ký tự) trả về nguyên văn. Dài hơn thì trả về danh sách tệp, số trang, dòng đầu và chỗ lưu bản chữ.

Trang đọc rồi được nhớ lại, không đọc hai lần. Trang không đọc được thì ghi rõ `[chưa đọc được]`, không để model đoán.

### 4.2. `screen`

Bật khi đề bài có `DISPLAY=:` hoặc `xdotool` (12/100 bài public).

Bên dưới chỉ dùng `xdotool` và ImageMagick có sẵn trong image của BTC, không cài thêm gì:

1. Lần đầu: kiểm tra màn hình và chuột có chạy không. Màn hình tắt thì tự bật lại `Xvfb`. Không chạy được thì báo lỗi rõ.
2. Chạy một nhóm tối đa 8 thao tác: `click`, `double_click`, `right_click`, `type`, `key`, `scroll`, `wait`.
3. So ảnh trước và sau, báo cho model màn hình có đổi không và đổi ở vùng nào.
4. Tìm các ô chữ, nút, ô nhập trên ảnh, đóng khung và **đánh số**, phóng ảnh to 2 lần rồi gửi cho model.
5. Model chọn số (`mark`), code đổi số thành tọa độ giữa ô để bấm. Tọa độ `x, y` chỉ dùng cho chỗ không có số.

Các lỗi khi gõ đã xử lý, thử trên ô nhập Tk trong image của BTC:

- `Ctrl+A` không chọn hết chữ trong ô, nên gõ lại sẽ dính chữ cũ với chữ mới. `type` có thêm `clear: true` để xóa sạch ô rồi mới gõ.
- `type` nhận `mark` của ô nhập: tự bấm vào ô, xóa chữ cũ rồi gõ. Trước đó phải bấm rồi gõ thành hai lệnh, có lần bấm trượt và gõ nhầm sang ô khác.
- `xdotool type` gõ các chữ hoa `À, Ê, Ý`... thành chữ thường. Harness gõ riêng những chữ này kèm phím Shift.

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
| **`v-swift` chọn số** | **9/10** ở lần đo đầu, **7/10** ở lần đo thứ hai |
| **`v-flash` chọn số** | **10/10** (đo một lần) |

Đổi lại, mỗi ảnh tốn khoảng 4.200 token thay vì 1.200.

### 4.3. Hai loại bài có giao diện

| | Màn hình X11 | Qua HTTP |
|---|---|---|
| Số bài public | 12 | 11 |
| Nhận biết | `DISPLAY=:99`, `xdotool` | `/app/.gui_token`, `http://gui.local:8000` |
| Hỗ trợ hiện tại | tool `screen` | **chưa có tool riêng**, model tự gọi HTTP bằng `shell` và xem ảnh bằng `view_image` |

11 bài qua HTTP gồm: `d1.duyet-phieu-chi-gui` (3), `d5.cap-nhat-thong-tin-khach` (2), `d5.chon-nha-cung-cap` (2), `d6.duyet-nghi-phep` (2), `d6.han-muc-cong-no` (2).

## 5. Model

Bài có màn hình: `v-flash` làm chính cả bài. Các bài khác: `v-swift`. Chép chữ từ bản scan luôn dùng `v-swift`.

- Vòng lặp chính: `temperature` 0.1, `max_tokens` 8192. Chép chữ: `temperature` 0.
- Biến `HARNESS_MODEL` đổi được model khi chạy thử để so sánh, không dùng khi nộp.
- `v-pro` chưa được dùng trong harness.
- Suy luận (`enable_thinking`) đang tắt. Biến `HARNESS_THINKING=1` bật khi chạy thử để so sánh.

## 6. Ngữ cảnh, thời gian, lỗi

**Ngữ cảnh**

- Chỉ giữ 2 ảnh gần nhất. Ảnh cũ hơn bị bỏ, dòng chữ đi kèm (đã bấm gì, màn hình đổi ở đâu) được giữ lại.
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
| Một lời gọi treo | cắt ở 60 giây rồi gọi lại |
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

Với bài màn hình, lần `finish` đầu tiên bị giữ lại một lần để model xem lại màn hình. Ở 4 bài đã thử, model đều đã làm đúng từ trước, nên chưa biết bước này có cứu được bài sai không.

## 8. Nhật ký

`trajectory.json` được ghi lại sau mỗi bước: model, mã phản hồi, nội dung, lời gọi tool, kết quả (cắt còn 4.000 ký tự), token, thời gian. Các lần gọi phụ để chép chữ nằm trong `sub_calls`. Không ghi ảnh và không ghi API key.

Khi tệp đang bị chương trình khác giữ: chờ tối đa 1 giây rồi bỏ qua lần ghi đó. Lần ghi cuối chờ tối đa 10 giây và báo lỗi nếu vẫn không ghi được.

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
| `screen.py` | tool `screen` |

Kiểm tra nằm ở `tests/`: `test_a` đến `test_d` (45 bài) và `test_screen` (9 nhóm). Script và số liệu đo độ chính xác khi bấm nằm ở `do-dac/`. Tất cả đều qua ngày 25/12. Nên chạy từng bộ một vì chạy cùng lúc dễ hết bộ nhớ máy.

## 10. Kết quả thử trên bài màn hình

| Bài | Thời gian | Kết quả lưu trong phần mềm |
|---|---|---|
| `d2.duyet-chi-quy.s0100` | 238 giây | khớp lời giải của muse |
| `d2.duyet-don-nghi-phep.s0100` | 260 giây | khớp lời giải của muse |
| `d4.xem-hop-dong.s0100` | 47 giây | đúng 3/3 trường so với tài liệu gốc |
| `d4.xem-bao-cao.s0100` | 255 giây | đúng 3/3 trường so với tài liệu gốc |
| `d4.doi-chieu-nhap-kho.s0102` | 73 giây | đúng 3/3 trường so với tài liệu gốc |
| `d4.xem-tim-hoa-don.s0100` | 256 giây | đúng 4/4 trường so với ảnh gốc |
| `d4.xem-tim-hoa-don.s0103` | 161 giây | đúng 4/4 trường, riêng tên cửa hàng bị gõ `NHà` thay vì `NHÀ` |

Đây là tự đối chiếu, không phải điểm của BTC. Bảy bài trên chạy bằng `v-swift`, bốn bài đầu chạy trước khi tích hợp.

Chạy bằng `v-flash`:

| Bài | Thời gian | Kết quả lưu trong phần mềm |
|---|---|---|
| `d2.duyet-chi-quy.s0100` | 108 giây | khớp lời giải của muse |
| `d2.duyet-chi-quy.s0101` | 230 giây | khớp lời giải của muse |
| `d2.duyet-don-nghi-phep.s0106` | 94 giây | khớp lời giải của muse |
| `d4.xem-tim-hoa-don.s0103` | 150 giây | đúng 4/4 trường |
| `d4.xem-bao-cao.s0101` | 154 giây | đúng 3/3 trường |
| `d4.xem-hop-dong.s0101` | 59 giây | đúng 2/2 trường |
| `d4.doi-chieu-nhap-kho.s0100` | 283 giây | **sai 1/3 trường**: tên hàng lưu thành `Đường cát trắng4` do gõ nhầm ô |

Lỗi gõ nhầm ô được sửa sau lần chạy này (`type` nhận `mark`), chưa chạy lại cả bài.

Bài mẫu có bộ chấm `d4.tong-tien-hoa-don.s0008` đạt 1.0 (12 giây).

## 11. Điểm yếu đã biết

- **Agent làm sai nội dung** là phần mất điểm lớn nhất ở `b0001`, ước tính khoảng 34 điểm. Cổng nộp không cho biết điểm từng bài nên con số này chỉ là ước tính.
- Nhóm `d3` (khôi phục sao lưu, rà soát dữ liệu cá nhân, dọn thư mục chung) có vẻ yếu nhất.
- 11 bài giao diện qua HTTP chưa có tool riêng. Trong đó `d1.duyet-phieu-chi-gui` yếu.
- Chưa đo độ ổn định: chưa chạy lặp 3 lượt trên tập bài public.
- Token còn cao, trung bình 565 nghìn token đầu vào mỗi bài.
- `screen` hay trượt nút rất nhỏ như mũi tên của ô chọn, và mới thử trên vài phần mềm.
- Nhiều thao tác trong một nhóm dùng chung một ảnh. Thao tác trước làm đổi bố cục thì số ô của thao tác sau có thể sai; hiện chỉ dặn trong prompt.

## 12. Việc tiếp theo

1. Chạy batch `b0002` đủ 100 bài bằng bản hiện tại.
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
