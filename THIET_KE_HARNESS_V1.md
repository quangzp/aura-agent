# Thiết kế harness, Track 2 VNPT AI Hackathon 2026

Cập nhật 25/12/2026, viết theo code trong `kit/harness/`.

## 1. Tình trạng hiện tại

Chỉ còn một bản harness, nằm ở `kit/harness/`. Bản nháp đã được tích hợp ngày 25/12.

| | Bản đã nộp `b0001` | Bản hiện tại |
|---|---|---|
| Commit | `a8beb02` | thay đổi ngày 25/12, chưa commit |
| Kết quả | đủ 100 bài, được **53 điểm** | mới thử trên một số bài, xem mục 10, **chưa chạy batch nào** |
| Tool `screen` | không có | có, cho cả bài X11 và bài qua HTTP |
| Khi gateway lỗi | bỏ cuộc sau vài lần | thử lại tới khi hết giờ, đổi sang model khác, giữ kết quả đã ghi |
| Kỹ năng theo loại bài, script dùng chung | không có | có, xem mục 4.4 |
| Đóng gói image nộp bài | chưa có | có, xem mục 14 |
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
        A1["Đọc PDF, bản scan"] --> T1["read_document"] --> U1["pdftotext, trang scan<br/>thì v-flash chép chữ"]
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
        C3["Bấm, gõ trong<br/>phần mềm"] --> T7["screen"] --> U7["đánh số ô, bấm và gõ<br/>bằng xdotool hoặc HTTP"]
        C4["Thao tác trang web<br/>của bài"] --> T8["shell"] --> U8["trang.py để đọc,<br/>gui.py để gửi"]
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
| Trước khi bắt đầu | ghi dấu vân tay tệp gốc và các thư mục đề cấm sửa để sau này biết có bị đổi không |
| Trước khi bắt đầu | xem đề và các tệp trong container để chọn kỹ năng, đưa script dùng chung vào `/tmp/cong_cu` |
| Trước mỗi lần gọi model | bỏ ảnh cũ, rút gọn kết quả cũ khi quá dài |
| Khi gateway lỗi hoặc hết lượt | chờ rồi gọi lại, model đang lỗi được nghỉ 60 giây và model khác làm thay |
| Khi model gõ tên công cụ như lệnh shell, hoặc gọi `read_file` | chuyển sang đúng công cụ, hoặc nhắc cách gọi |
| Khi sắp rút gọn lần đầu mà sổ chưa có mục `TIẾN ĐỘ` | nhắc ghi `note` quy định còn cần và việc đã xong, còn lại; hoãn rút gọn một lượt |
| Khi model lặp y hệt một lệnh | xóa bước lặp, nhắc đổi cách |
| Khi bấm hụt nhiều lần cùng chỗ | từ chối bấm tiếp, gửi ảnh mới |
| Khi sắp hết giờ (giây 480) | nhắc ghi kết quả ngay; tệp kết quả chưa có thì tạm khóa các công cụ khác, tối đa 3 lượt |
| Sau mỗi bước | ghi nhật ký |

**Chưa làm được:** không tự biết nội dung đáp án đúng hay sai; `v-pro` chỉ được dùng khi hai model kia đang lỗi hoặc khi kẹt ở một lỗi (xem 10.11).

### 3.2. Toàn bộ một bài

```mermaid
flowchart TD
    A["Chuẩn bị<br/>ghi dấu vân tay, nạp kỹ năng"] --> B["Rút gọn lịch sử nếu quá dài"]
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

Vòng lặp cũng dừng khi hết giờ, hết 150 bước, hoặc model hai lần liền trả lời mà không gọi tool. Từ giây 480 hoặc bước 146, harness nhắc model ghi kết quả ngay và bỏ qua hai bước kiểm tra sau `finish`.

### 3.3. Agent gọi tool như thế nào

Model không chạy lệnh. Nó chỉ trả về **tên tool và tham số**, harness đọc rồi làm thay:

```mermaid
sequenceDiagram
    participant M as Model
    participant H as Harness
    participant C as Container
    loop Tối đa 150 bước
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
| `read_document` | lấy chữ trong container; trang scan thì harness gọi thêm `v-flash` để chép chữ |
| `note` | trong harness, không vào container |
| `finish` | harness chạy script kiểm tra trong container rồi quyết định |

## 4. Các tool

| Tool | Việc | Giới hạn |
|---|---|---|
| `shell` | chạy lệnh bash trong container | mặc định 60 giây, tối đa 180 giây; kết quả cắt còn 8.000 ký tự, giữ đầu và cuối, kèm lời nhắc rằng phần giữa chưa được thấy. Lệnh có `view_image` hoặc `read_document` ở cuối thì chạy phần trước rồi đọc tệp luôn |
| `write_file` | ghi tệp UTF-8, tự tạo thư mục cha | |
| `view_image` | xem ảnh PNG, JPEG | 4 MB; nhắc ghi `note` ngay vì hội thoại chỉ giữ 6 ảnh gần nhất (bài màn hình: 2) |
| `read_document` | đọc một tệp PDF hoặc mọi PDF trong thư mục, kể cả bản scan | xem mục 4.1 |
| `note` | sổ ghi chú, luôn nằm trong system prompt nên không bị rút gọn | 6.000 ký tự; mục mở đầu bằng `TIẾN ĐỘ` chỉ giữ bản mới nhất |
| `finish` | báo xong, kích hoạt kiểm tra ở mục 7 | |
| `screen` | thao tác phần mềm trên màn hình | chỉ bật cho bài màn hình, xem mục 4.2 |

DOCX và XLSX không có tool riêng: đọc bằng script `doc.py` hoặc `openpyxl` qua `shell`, xem mục 4.4.

### 4.1. `read_document`

1. Mỗi trang thử lấy chữ bằng `pdftotext`. Trang có từ 20 ký tự trở lên thì dùng luôn.
2. Trang không có chữ được coi là bản scan: chuyển thành ảnh 150 dpi rồi nhờ `v-flash` chép lại nguyên văn (xem 10.7). Mỗi lần gọi tối đa 10 trang, chạy tối đa 4 lần gọi song song.
3. Nếu bản chép bị cắt hoặc thiếu trang thì chia đôi nhóm trang và gọi lại.
4. Toàn bộ chữ được lưu ở `/tmp/doc_text/` trong container để model tìm bằng `grep`, `cat`.
5. Tài liệu ngắn (đến 6.000 ký tự) trả về nguyên văn. Dài hơn thì trả về danh sách tệp, số trang, dòng đầu và chỗ lưu bản chữ.
6. Kết quả có trang scan thì kèm một dòng nhắc số có thể sai và đường dẫn ảnh gốc của trang, để model mở lại bằng `view_image`.

Trang đọc rồi được nhớ lại, không đọc hai lần. Trang không đọc được thì ghi rõ `[chưa đọc được]`, không để model đoán.

### 4.2. `screen`

Bật khi đề bài có `DISPLAY=:`, `xdotool` (12/100 bài public) hoặc `gui.local`, `.gui_token` (11/100 bài).

Với bài X11, bên dưới chỉ dùng `xdotool` và ImageMagick có sẵn trong image của BTC, không cài thêm gì:

1. Lần đầu: kiểm tra màn hình và chuột có chạy không. Màn hình tắt thì tự bật lại `Xvfb`. Không chạy được thì báo lỗi rõ.
2. Chạy một nhóm tối đa 8 thao tác: `click`, `double_click`, `right_click`, `type`, `key`, `scroll`, `wait`.
3. So ảnh trước và sau, báo cho model màn hình có đổi không và đổi ở vùng nào.
4. Tìm các ô chữ, nút, ô nhập trên ảnh, đóng khung và **đánh số**, phóng ảnh to 2 lần rồi gửi cho model.
5. Model chọn số (`mark`), code đổi số thành tọa độ giữa ô để bấm. Tọa độ `x, y` chỉ dùng cho chỗ không có số, theo thang 0 tới 1000 vì cả ba model đều trả lời đúng nhất theo thang này.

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
| Tool | `screen`, bấm bằng `xdotool` | `screen`, bấm qua HTTP của màn hình ảo |

Bài qua HTTP chỉ được làm qua màn hình: `shell` và `write_file` từ chối mọi lệnh chạm tới địa chỉ `.local` hoặc token.

### 4.4. Kỹ năng theo loại bài và script dùng chung

Trước bước đầu tiên, `skills.py` xem đề và danh sách tệp trong container rồi chọn kỹ năng. Mỗi kỹ năng là một tệp ngắn trong `ky_nang/`, chỉ nối vào lời nhắc khi bài cần:

| Kỹ năng | Nạp khi |
|---|---|
| `web` | đề có địa chỉ `http://` và không phải bài màn hình |
| `bang_tinh` | có tệp XLSX, trong container hoặc được nhắc trong đề |
| `pdf` | có tệp PDF |
| `anh` | có ảnh PNG, JPEG và không phải bài màn hình |
| `nhieu_tep` | có từ 8 tệp trở lên |

Script nằm trong `cong_cu/`, được đưa vào `/tmp/cong_cu` của container. Cả hai chỉ đọc:

| Script | Việc |
|---|---|
| `doc.py` | đọc chữ của nhiều tệp trong một lần: TXT, CSV, XLSX (cả sheet ẩn, công thức, ghi chú, ô gộp), DOCX, EML, HTML, GZ, PDF có lớp chữ |
| `trang.py` | đọc trang web thành chữ, bảng, liên kết và các ô của biểu mẫu (ghi rõ ô nào tự điền, ô nào chọn từ danh sách); `--het` lấy đủ mọi trang của bảng ra tệp TSV; trang dài chỉ in phần đầu, phần còn lại lưu ra tệp và liệt kê các mục chưa in; tệp đính kèm trên web được in kèm lệnh tải về; trang dựng bằng JavaScript thì in các địa chỉ API và trường phải gửi, lấy từ mã của trang (xem 10.9) |
| `gui.py` | gửi một biểu mẫu hoặc một lời gọi API: tự gửi cookie, ô ẩn và ô không nêu, đúng kiểu dữ liệu; sai tên ô, sai lựa chọn hoặc nhầm trang thì báo trước khi gửi; chặn gửi trùng; trang hỏi xác nhận thì báo CHƯA XONG và gửi tiếp bằng `--tiep` |
| `thu_vien.zip` | thư viện `openpyxl` 3.1.5, vì container không cài sẵn |

Căn cứ từ `b0001`: 12 bài báo thiếu `openpyxl`, 8 bài gọi công cụ `read_file` không có, 7 bài gõ `view_image` trong shell, và khoảng 40 bài web phải tự lọc HTML bằng tay.

## 5. Model

Bài có màn hình: `v-flash` làm chính cả bài. Các bài khác: `v-swift`. Chép chữ từ bản scan dùng `v-flash`, model này đang lỗi hoặc hết hạn mức thì model khác làm thay.

- Vòng lặp chính: `temperature` 0.1, `max_tokens` 8192. Chép chữ: `temperature` 0.
- Biến `HARNESS_MODEL` đổi được model khi chạy thử để so sánh, không dùng khi nộp.
- Khi model chính đang lỗi, model khác làm thay theo thứ tự `v-swift`, `v-flash`, `v-pro`. `v-pro` để cuối vì vòng 2 tính mỗi token `v-pro` bằng 4 token `v-flash`.
- Suy luận (`enable_thinking`) đang tắt. Biến `HARNESS_THINKING=1` bật khi chạy thử để so sánh.

## 6. Ngữ cảnh, thời gian, lỗi

**Ngữ cảnh**

- Bài màn hình giữ 2 ảnh gần nhất, bài khác giữ 6. Ảnh cũ hơn bị bỏ, dòng chữ đi kèm (đã bấm gì, màn hình đổi ở đâu) được giữ lại.
- Ảnh của đề (ngoài `/tmp`) sắp bị bỏ thì `v-swift` chép chữ, lưu vào `/tmp/doc_text/` và đặt tối đa 1.500 ký tự vào đúng chỗ của ảnh. Chép lỗi thì ảnh bị bỏ như cũ.
- Mở lại đúng ảnh đang có trong hội thoại thì chỉ giữ bản mới nhất.
- Khi prompt vượt 24.000 token (48.000 nếu lượt sắp gọi dùng `v-flash`): rút gọn kết quả tool cũ, giữ nguyên 6 kết quả gần nhất và 4 kết quả `read_document` gần nhất.
  - Kết quả `shell` dài hơn 800 ký tự được thay bằng một dòng `[RUT_GON: shell | exit=… | số dòng | đọc lại: tệp]` kèm 2 dòng đầu và 8 dòng cuối, tối đa 800 ký tự. Kết quả ngắn hơn để nguyên.
  - Tham số dài hơn 1.000 ký tự giữ mọi khóa và giá trị ngắn, chỉ thay phần ruột bằng số dòng, tên hàm và nơi đọc lại.
  - Trước khi rút, lệnh và kết quả đầy đủ được lưu vào `/tmp/shell_out/`. Lưu hỏng thì đoạn thay thế không ghi đường dẫn.
  - `write_file` và `shell` từ chối nội dung có dấu `[RUT_GON:`, để model không ghi đè tệp thật bằng đoạn thay thế.
- Khi gateway báo quá dài: cắt mạnh hơn rồi gọi lại, tối đa 3 lần.
- Cặp `tool_calls` và `tool` luôn được giữ đi cùng nhau.

**Thời gian và số bước** (BTC cho 600 giây mỗi bài)

| Mốc | Xử lý |
|---|---|
| 480 giây hoặc bước 146 | nhắc model ghi kết quả ngay; từ đây `finish` không bị giữ lại nữa |
| 570 giây | không gọi model thêm |
| 585 giây | hạn chót cho mọi thao tác |
| 150 bước (trước 26/12 là 90) | dừng |

**Lỗi**

| Tình huống | Xử lý |
|---|---|
| Hết hạn mức (429) | model đó nghỉ 20 giây (hoặc theo số giây gateway yêu cầu), model khác làm thay ngay. Cả ba đều 429 thì đó là hạn mức request chung: chờ 10 giây rồi gọi lại đúng model đang làm |
| Mất kết nối, quá giờ, lỗi 5xx | thử lại sau 2, 5, 10, 20, 30 giây rồi lặp lại 30 |
| Một model lỗi 2 lần liền, hoặc quá giờ 1 lần | cho model đó nghỉ 60 giây, model khác làm thay |
| Gateway từ chối hẳn một model (401, 403, 404) | bỏ model đó trong bài này |
| Một lời gọi treo | quá 35 giây (bài màn hình 9 giây) **và** quá gấp đôi thời gian trả lời thường gặp của 7 lượt gần nhất thì gửi thêm một lượt giống hệt, lấy lượt xong trước; cắt ở 60 giây. Đã gửi từ 15 lượt trong 60 giây thì không gửi thêm |
| Nhiều lời gọi cùng lúc | tối đa 5, đúng hạn mức vòng 2 |
| Hết giờ mà gateway vẫn lỗi | dừng êm, giữ kết quả đã ghi; chỉ báo lỗi khi chưa làm được bước nào |
| Tới giây 592 | harness tự dừng, vì tới giây 600 sẽ bị tính là lỗi |
| Lời gọi tool bị cắt vì quá dài | không thực hiện, nhắc chia nhỏ; bị cắt một lần thì model khác làm lượt sau |
| Tham số tool sai | trả lỗi cho model sửa |
| Lặp y hệt lệnh và kết quả | xóa bước lặp khỏi lịch sử, nhắc đổi cách |
| Trả lời mà không gọi tool | nhắc một lần, lần hai liên tiếp thì dừng |

**Hạn mức** (FAQ ngày 25/12)

| | Vòng 1, cả đội | Vòng 2, mỗi bài |
|---|---|---|
| Request/phút, chung ba model | 20 | 30 |
| Token/phút `v-flash`, `v-swift`, `v-pro` | 80.000, 66.700, 53.300 | 120.000, 100.000, 80.000 |
| Request đồng thời | không nêu | 5 |

Thử cổng ngày 25/12 bằng khoảng 140.000 token:

- 429 trả về sau 0,2 giây, không kèm số giây cần chờ. Vì vậy harness thử rồi đổi model, không tự hãm trước.
- Cổng có chặn 20 request/phút, tính chung ba model, mở lại theo từng phút.
- Cổng cho qua 136.000 token `v-swift` gửi cùng lúc, cao hơn mức ghi trong tài liệu. Vòng 2 có chặn theo model hay không thì chưa biết.
- Có lúc máy chủ giữ mọi lượt khoảng 10 giây, kể cả câu hỏi rất ngắn. Khi đó gửi thêm lượt trùng không nhanh hơn.

Ngưỡng rút gọn hội thoại giữ 24.000 token để agent không mất ngữ cảnh, riêng `v-flash` là 48.000. Bản nháp cho `v-swift` và `v-pro` luân phiên nằm ở `harness-nhap/`, chưa áp dụng.

## 7. Kiểm tra trước khi kết thúc

Kiểm bằng code, không gọi model:

- tệp `/app/output/...` mà đề nêu tên có tồn tại không;
- có tệp đầu ra nào rỗng, JSON hỏng, XLSX hay DOCX không mở được không;
- tệp gốc trong `/app/files` và các thư mục đề cấm thay đổi có bị sửa, xóa không; thư mục bị cấm có tệp mới không;
- trường JSON mà đề liệt kê hết giá trị có đúng một trong các giá trị đó không;
- tệp XLSX đầu ra có giữ đúng danh sách sheet so với tệp gốc cùng tên không.

Có vấn đề thì trả về cho model, tối đa 2 lần. Nếu đề thực sự yêu cầu như vậy, model gọi `finish` lại và giải thích.

Phần này chỉ bắt lỗi hình thức. Nó **không biết nội dung đúng hay sai**.

Với bài màn hình, lần `finish` đầu tiên bị giữ lại một lần để model xem lại màn hình. Ở 4 bài đã thử, model đều đã làm đúng từ trước, nên chưa biết bước này có cứu được bài sai không.

## 8. Nhật ký

`trajectory.json` được ghi lại sau mỗi bước: model, mã phản hồi, nội dung, lời gọi tool, kết quả (cắt còn 4.000 ký tự), token, thời gian. Các lần gọi phụ để chép chữ nằm trong `sub_calls`. Mọi lỗi cổng và lượt gửi trùng nằm trong `gateway`. Không ghi ảnh và không ghi API key.

Khi tệp đang bị chương trình khác giữ: chờ tối đa 1 giây rồi bỏ qua lần ghi đó. Lần ghi cuối chờ tối đa 10 giây và báo lỗi nếu vẫn không ghi được.

Xem lại các lượt chạy bằng `python do-dac/xem_trajectory.py <thư mục job> ...`. Script gom mọi lượt thành một tệp `do-dac/xem/trajectory.html`, mở thẳng bằng trình duyệt: bảng lọc theo job, nhóm, kết quả, dấu hiệu lỗi; từng bước của một lượt; so hai lượt cạnh nhau. Tệp có dữ liệu đề thi nên nằm trong `.gitignore`, không đưa lên mạng.

## 9. Cấu trúc code

| Tệp | Việc |
|---|---|
| `agent.py` | lớp `VnptAgent`, đọc cấu hình, tạo client |
| `loop.py` | vòng lặp, mốc thời gian, chống lặp, giữ `finish` |
| `llm.py` | gọi gateway, thử lại, đổi model |
| `context.py` | rút gọn lịch sử |
| `prompts.py` | system prompt và các câu nhắc |
| `tools.py` | khai báo tool, `shell`, `write_file`, `view_image`, `note`, `finish` |
| `documents.py` | `read_document` |
| `verify.py` | kiểm tra tệp trước khi kết thúc |
| `trajectory.py` | nhật ký |
| `screen.py` | tool `screen` |
| `skills.py` | chọn kỹ năng, đưa script vào container |
| `ky_nang/` | nội dung từng kỹ năng |
| `cong_cu/` | script và thư viện dùng chung |

Kiểm tra nằm ở `tests/`: `test_a` đến `test_d` (45 bài), `test_screen`, `test_screen_http`, `test_gateway` và `test_skills`. Script và số liệu đo độ chính xác khi bấm nằm ở `do-dac/`. Tất cả đều qua ngày 25/12. Nên chạy từng bộ một vì chạy cùng lúc dễ hết bộ nhớ máy.

## 10. Kết quả thử

### 10.1. Bài màn hình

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

### 10.2. Sau bước 2 và 4 (25/12)

Sáu bài mẫu có bộ chấm: trung bình 0,777 trước, 0,896 sau; token đầu vào 2,30 triệu xuống 1,54 triệu. Mỗi bài một lượt nên còn nhiễu: phần tăng gần như chỉ do `d5.xep-lich` (0,286 lên 1,0), mà bài này từng đạt 1,0 với code cũ. `d1.tra-cuu-doanh-so` vẫn 0,375. Lượt đo này chạy trước ba sửa đổi cuối (model bị cắt hai lượt liền, `trang.py` với trang dài, chạy lệnh rồi `view_image`).

Bài public, tự đối chiếu với dữ liệu nguồn, không phải điểm của BTC. Mỗi bài một lượt:

| Bài | Lúc chạy | Kết quả |
|---|---|---|
| `d1.dieu-chinh-ton-kho.s0103` | trước ba sửa đổi cuối | **sai**: không thấy phần bảng bị cắt nên đoán số tồn |
| `d5.don-hang-b2b.s0100` | trước ba sửa đổi cuối | **sai**: tạo đơn cho khách đã xin hoãn |
| `d3.phan-tich-nhat-ky.s0100` | trước ba sửa đổi cuối | **không có tệp kết quả** |
| `d4.hoa-don-viet-tay.s0102` | trước ba sửa đổi cuối | **sai 1/15 trường**: ngày 09/02 đọc thành 03/02 |
| `d1.dieu-chinh-ton-kho.s0103` | code cuối, chạy lại | đúng, 315 giây |
| `d3.phan-tich-nhat-ky.s0100` | code cuối, chạy lại | **sai**: có tệp nhưng script đọc sai nhật ký, hết giờ trước khi sửa |
| `d4.hoa-don-viet-tay.s0100` | code cuối, bài mới | đúng, 40 giây |
| `d2.dien-gia-tri.s0101` | code cuối, bài mới | đúng 14/14 ô đổi, 158 giây |
| `d5.tra-cuu-bao-hanh.s0102` | code cuối, bài mới | đúng, 151 giây |

Bài chưa dùng để chỉnh: 0/4 rồi 3/3. Ba bài sau nhẹ hơn bốn bài đầu nên không so trực tiếp hai con số này được. Hai bài chạy lại không còn là bài lạ.

### 10.3. Sau khi điều tiết hạn mức token (25/12)

Mỗi dòng là một lượt; "bản đầu" là bản điều tiết đầu tiên, "bản cuối" thêm phần nhận biết giới hạn chung của ba model và nhãn ô tự điền trong `trang.py`. Không bài nào hỏng vì lỗi 429.

| Bài | Bản đầu | Bản cuối |
|---|---|---|
| `d1.tra-cuu-doanh-so.s0001` | 0,375 | chưa chạy lại |
| `d2.tra-nhieu-ma.s0004` | 1,0 | chưa chạy lại |
| `d3.chuyen-du-lieu-cu.s0004` | 1,0 (346 giây, 934 nghìn token quy đổi) | 1,0 (496 giây, 1.472 nghìn) |
| `d4.tong-tien-hoa-don.s0008` | 1,0 | chưa chạy lại |
| `d5.xep-lich-phong-van.s0001` | 1,0 (755 nghìn) | 1,0 (645 nghìn) |
| `d6.huy-doi-don.s0002` | 0,333 | 1,0 và 1,0 |
| `d5.cap-nhat-thong-tin-khach.s0102` (tự đối chiếu) | hết giờ, thiếu thư trả lời KH-602 | hết giờ, thiếu đúng thư đó |
| `d2.duyet-chi-quy.s0100` (tự đối chiếu) | sai mã lý do một phiếu | sai đúng phiếu đó |

Hai bài cuối dùng `screen` và từng đúng ở lượt trước đó. `d2.duyet-chi-quy`: agent bấm nút từ chối khi ô mã lý do còn ở giá trị mặc định, rồi mới chọn mã đúng và tưởng là đã sửa. `d5.cap-nhat-thong-tin-khach`: mỗi bước mất trung vị 11 giây thay vì 8, và phải điền lại biểu mẫu nhiều lần sau khi cuộn.

### 10.4. So sánh `v-flash` và `v-swift` khi đọc ảnh (25/12)

Cùng ảnh, cùng câu lệnh chép chữ và tham số của `read_document`. Chỗ hai model khác nhau được phân xử bằng cách nhìn ảnh gốc, nên chỗ cả hai cùng sai giống nhau có thể bị sót. Không tính khác biệt về dấu phân cách số tiền, dấu gạch và thứ tự tên ký.

| Loại ảnh | `v-flash` | `v-swift` |
|---|---|---|
| 8 phiếu viết tay, 72 trường, hai lượt | đúng 63 và 64 | đúng 62 và 62 |
| 11 hóa đơn chụp | 0 chỗ sai | 5 chỗ sai dấu tiếng Việt |
| 9 bảng biểu (33/33 số viết tay đúng ở cả hai) | 2 chỗ sai | 2 chỗ sai |
| 6 trang scan dày chữ | **37 chỗ sai** | **9 chỗ sai** |

Các trang scan ít chữ còn lại gần như giống nhau. Ở trang dày chữ, `v-flash` thay từ bằng từ khác nghĩa ("ngân sách" thành "nguồn sách") và chép sai tên tệp (`phieu_` thành `phiieu_`). Số token cho cùng một ảnh bằng nhau, nên khi quy đổi `v-flash` rẻ bằng nửa; nhưng chép scan chỉ chiếm 0.7% token của `b0001`. Kết luận lúc đó: giữ `v-swift` cho `read_document`. Lần đo này dùng ảnh 100 dpi; ngày 26/12 đo lại ở 150 dpi và đổi sang `v-flash` (xem 10.7).

Ở phiếu viết tay, hai model thường sai ở chỗ khác nhau: chỉ một trường bị cả hai đọc sai giống nhau. Cho hai model cùng đọc rồi xem lại chỗ lệch có thể bắt được phần lớn lỗi; chưa làm.

### 10.5. Sửa lỗi bấm nút và lỗi mở lại ảnh (25/12)

**Bấm nút.** `screen` có thêm mục `commit`: trước khi bấm nút ghi nhận, agent chép giá trị đang hiện và giá trị cần có của từng ô đi kèm. Hai giá trị khác nhau thì công cụ không bấm.

| Bài (tự đối chiếu) | Chỉ sửa prompt | Thêm `commit` |
|---|---|---|
| `d2.duyet-chi-quy.s0100`, 3 lượt | đúng 2/3 | đúng 3/3, cả 3 lượt đều bị chặn đúng một lần ở phiếu hay sai |
| `d2.duyet-don-nghi-phep.s0100` (chưa từng chạy) | | đúng |
| `d1.duyet-phieu-chi-gui.s0105` | | đúng, nhưng agent để trống `commit` lúc bấm từ chối |

**Mở lại ảnh.** Lỗi mở lại 37 và 39 lần có ở `b0001` và lượt `q4`. Chạy lại bằng code ngay trước bản sửa này thì không còn (2 lượt, 0 lần), nhiều khả năng nhờ dòng nhắc ghi `note` thêm trước đó. Phần chép chữ đã chạy đúng ở `d4.tong-theo-cua-hang.s0104` (7 ảnh, 1 lượt, đúng), nhưng chưa có lượt đối chứng cho bài này.

**Đọc sai chữ viết tay.** `d4.hoa-don-viet-tay.s0102` vẫn sai cả 4 lượt, code cũ lẫn mới: `v-swift` đọc ngày 09 thành 03 (cả 4 lượt) và số 0319 thành 0318 (3 lượt).

**Số trang mỗi lượt quét.** 19 trang dày chữ, nhiều trang gần trùng nội dung: gộp 10 trang có 18 chỗ sai, từng trang một có 11, không chỗ khác nhau nào là chữ số. Từng trang tốn 19 lượt gọi thay cho 2. Ở `b0001` mỗi lượt quét chỉ có 1 đến 5 trang nên giữ nguyên.

### 10.6. Đường dẫn ảnh trang scan và quy tắc đối chiếu số (25/12)

Hai thay đổi: `read_document` cho biết ảnh gốc của trang scan (mục 4.1); prompt dặn đối chiếu số bằng script (các dòng với dòng tổng, số tiền bằng số với bằng chữ), lệch thì mở lại ảnh. Mỗi bài một lượt, tự đối chiếu.

| Bài | Code trước | Code mới |
|---|---|---|
| `d4.tim-hoa-don.s0100` (dòng tổng bị mờ) | đúng | đúng, vẫn ghi `không đọc được` |
| `d4.tong-theo-cua-hang.s0104` | đúng | đúng |
| `d4.hoa-don-viet-tay.s0104` | sai 2 trường | sai 2 trường |
| `d5.doi-chieu-ba-ben.s0102` (4 đơn mua là scan) | chưa chạy lại | sai |

**Chưa thấy lợi ích.** Trong 4 lượt code mới, agent không lần nào mở lại ảnh và không lần nào dùng script để đối chiếu số đọc từ ảnh.

- `d4.hoa-don-viet-tay.s0104`: agent chép đúng chữ "sáu trăm năm mươi nghìn" nhưng tự nhẩm thành 30.500.000, thấy lệch với 30.650.000 rồi ghi luôn số sai.
- `d5.doi-chieu-ba-ben.s0102`: dòng nhắc hiện đủ ở 4 tệp scan và cả 4 đều được chép đúng, nên lỗi không do đọc ảnh. Script đầu so nhầm hóa đơn với `con_lai`; agent từ chối hai phiếu rồi mới viết script thứ hai cho kết quả đúng, sau đó tự biện giải để giữ kết quả sai.

### 10.7. Chuyển đọc trang scan sang `v-flash`, 150 dpi (26/12)

Đọc 40 trang scan lấy từ 10 loại bài, mỗi cách một lượt. Mốc so là bản chép của `v-swift` ở 200 dpi, sửa một chỗ theo ảnh gốc, nên lỗi mà cả hai cùng mắc có thể bị sót.

| Cách đọc | Trang lệch | Token vào |
|---|---|---|
| `v-swift`, 100 dpi (cách cũ) | 4 | 16.978 |
| `v-flash`, 100 dpi | 7, ba trang công văn sai nhiều từ | 16.978 |
| **`v-flash`, 150 dpi** | **2** | 37.569 |
| `v-flash`, 200 dpi | 8, phần lớn ghi ✗ thành X | 65.599 |

Đọc thêm 20 trang dày chữ khác: `v-flash` 150 dpi đọc `TRU_SO` thành `TRU_S0` (`v-swift` đọc đúng), `KHHDon` thành `KHDDon` và `phieu_bo_sung` thành `phiem_bo_sung` (`v-swift` cũng sai hai chỗ này, theo cách khác).

Chạy hai bài có đúng các trang đó, mỗi bài một lượt, tự đối chiếu: `d5.doi-chieu-ba-ben.s0101` ra cùng quyết định với lượt dùng `v-swift`; `d5.don-hang-b2b.s0101` sai tổng tiền một đơn do suy luận nhầm bước hủy điều chỉnh, không do đọc scan (agent tự ghi lại đúng `TRU_SO`).

Chất lượng hai cách gần ngang nhau. Chọn `v-flash` vì hạn mức token mỗi phút tính riêng từng model, nên đọc scan không còn lấy phần của `v-swift`. Số token quy đổi ở vòng 2 gần bằng nhau.

Cũng đã thử `markitdown-ocr` với `v-swift` trên 40 trang này: sai chữ ở 9 trang, mất cấu trúc bảng ở 2 trang, tốn 40 lượt gọi thay vì 4, nên không dùng.

### 10.8. Rút gọn hội thoại có chỉ dẫn mở lại (26/12)

Trước đây tham số dài bị thay bằng `{"_compacted": true}` và kết quả `shell` cũ bị thay bằng một câu chung. Ở b0002, model chép lại `_compacted` 3 lần trong `d2.max-theo-nhom.s0100`, lần nào cũng lỗi.

Phát lại 40 bài vượt ngưỡng của b0002 qua mã mới, không gọi model:

| | Bản cũ | Bản mới |
|---|---|---|
| Lượng chữ hội thoại gửi đi | 70,2 triệu ký tự | 78,3 triệu ký tự (tăng 11,5%) |
| JSON tham số hỏng | 0 | 0 |

Chưa chạy thật với model nên chưa biết số bước và số bài xong thay đổi ra sao. Khi chạy thật cần đếm: số lần bị chặn vì dấu `[RUT_GON:`, và số lần model mở hoặc viết lại script của mình (mốc ở b0002: 5 lần mở lại trong `d5.tra-cuu-bao-hanh.s0101`).

**Ghi tiến độ trước khi rút.** Trước đây chỉ bài đã đọc PDF mà sổ còn trống mới được nhắc ghi chú. Nay bài nào sắp rút gọn lần đầu cũng được nhắc một lần, ghi riêng quy định còn cần và mục `TIẾN ĐỘ` (đã xong, còn lại, tệp đang dùng). Ở b0002, 40/100 bài vượt 24.000 token; lần vượt đầu cao nhất 29.015 token và mỗi lượt tăng nhiều nhất 6.206 token, nên hoãn một lượt không chạm mức 64K. Chưa chạy thật: cần xem model có ghi đúng mục này và có cập nhật về sau không.

### 10.9. Trang dựng bằng JavaScript (27/12)

Đề của 39 bài web chỉ cho địa chỉ trang và cookie, không nhắc tới API. Khoảng 10 bài là trang dựng bằng JavaScript: `trang.py` cũ chỉ in "Đang tải ứng dụng…", agent phải đoán địa chỉ rồi tự đọc mã trang. Ở b0002, nhóm này tốn 146 bước dò API.

Nay khi trang có mã JavaScript mà gần như không có chữ, bảng hay biểu mẫu, `trang.py` đọc các tệp mã cùng máy chủ và in ra địa chỉ đọc, địa chỉ ghi kèm trường phải gửi, tham số truy vấn, và lệnh gọi mẫu. Script nhận theo cú pháp chung (`fetch`, `.post(...)`, hàm bọc có gửi POST), không dựa vào tên tệp hay tiền tố riêng. Trường nào không xác định được thì ghi "chưa rõ trường" thay vì đoán. Script chỉ gửi GET. Tệp JSON được in thẳng nội dung thay vì chỉ báo chỗ lưu.

Kiểm thử có ba kiểu gọi API. Đã thử trên trang thật của 4 bài (`d1`, `d5`, hai bài `d6`): ra đủ địa chỉ đọc và ghi, chỉ `products/{sku}/price` ghi "chưa rõ trường". Chưa chạy thật với model.

### 10.10 Gửi dữ liệu bằng script cố định (27/12/2026)

Trước đây chỉ phần đọc trang có script, còn gửi thì model tự viết `curl` theo hướng dẫn. Cookie gửi sai kiểu khoảng 45 bước ở b0002 và 33 bước ở b0003. Nay `gui.py` lo phần cố định, model chỉ nêu trang, nơi gửi và giá trị. `trang.py` in sẵn lệnh `gui.py` cho từng trang.

Script không tự gửi lại khi mất kết nối và không tự bấm xác nhận: trang xác nhận được in ra để model kiểm tra, rồi model gọi `--tiep`. Đã thử trên trang thật của 4 bài (biểu mẫu thường, bảng sửa hàng loạt, trang có bước xác nhận, API JSON). Thử với model ở 3 bài trước khi chạy `q0004`: model dùng `gui.py`, không tự viết `curl` lần nào.

Lượt thử đó lộ ra một chỗ hụt: `trang.py` bỏ qua biểu mẫu chỉ có nút bấm, nên ở `d6.huy-doi-don.s0002` agent mất khoảng 12 bước mới tìm ra chỗ gửi của nút "Đóng yêu cầu". Nay biểu mẫu loại này được in kèm chữ trên nút và lệnh `gui.py`, biểu mẫu có ô cũng ghi tên nút. `q0004` chạy bản trước khi sửa chỗ này.

### 10.11. Nhận ra khi kẹt ở cùng một lỗi (27/12/2026)

Trước đây harness chỉ nhận ra khi lệnh lặp lại y hệt. Ở b0002 có 3 bài mỗi lần sửa lệnh một chút nhưng gặp mãi một lỗi (`d5.don-hang-b2b.s0100` 56 lần), tốn khoảng 2,5 triệu token đầu vào sau thời điểm lẽ ra phải nhắc. Ở bài không có màn hình, cờ kẹt cũng không đổi model.

Nay `errors.py` lấy dòng lỗi từ kết quả gốc của từng bước, bỏ số và mã, rồi đếm. Cùng một lỗi ở 4 trong 6 bước gần nhất thì nhắc, sau đó im 6 bước. Ba mức: đọc lại cách làm; bắt buộc đối chiếu với nguồn; tạm gác, để nguyên mục đang lỗi. Mức nào cũng cấm đổi sang thao tác nghiệp vụ khác để né lỗi. Bài không có màn hình đổi sang `v-pro` trong 3 lượt. Bài màn hình giữ lời nhắc lặp thao tác và cách đổi model đang có; lời nhắc lỗi chỉ dùng khi chưa có lời nhắc nào khác. Đang ở giai đoạn thu dọn cuối giờ thì không nhắc.

Lỗi được nhận theo dấu hiệu rõ (JSON có `error`, HTTP 4xx/5xx, traceback, mã thoát); từ ngữ chỉ xét khi đầu ra rất ngắn, trang HTML thì bỏ CSS, JavaScript và thẻ trước. `grep`, `diff` trả mã 1 không tính là lỗi.

Chạy lại trên log: b0002 nhắc ở 3 bài, đều kẹt thật; b0003 nhắc ở 1 bài, hơi thừa. Không lọc lỗi thì sẽ nhắc oan khoảng 40 bài mỗi đợt. Chưa chạy với model, và chưa có số đo cho thấy `v-pro` gỡ kẹt tốt hơn `v-swift`.

## 11. Điểm yếu đã biết

- Chữ viết tay: agent chỉ đọc một lần bằng một model, đọc sai thì không có gì phát hiện.
- **Agent làm sai nội dung** là phần mất điểm lớn nhất ở `b0001`, ước tính khoảng 34 điểm. Cổng nộp không cho biết điểm từng bài nên con số này chỉ là ước tính.
- Nhóm `d3` (khôi phục sao lưu, rà soát dữ liệu cá nhân, dọn thư mục chung) có vẻ yếu nhất.
- Bài phải đọc nhiều tệp bị chậm: `d3.phan-tich-nhat-ky` đọc lần lượt 13 ảnh và 18 PDF, mỗi lượt một tệp, tới giây 478 mới bắt đầu viết script. Nên cho đọc nhiều tệp trong một lượt.
- Với `screen`, agent có thể bấm nút không hoàn tác được trước khi chọn giá trị đi kèm (mã lý do, ô chọn), rồi báo là đã đúng. Mục `commit` của `screen` chặn được khi agent khai đúng giá trị đang hiện; agent bỏ trống hoặc chép sai thì không chặn được (xem 10.5).
- Bài `screen` nhiều biểu mẫu dễ hết giờ khi cổng chậm: `d5.cap-nhat-thong-tin-khach.s0102` hết giờ hai lượt liền.
- Agent có thể bỏ qua một thư đến sau làm thay đổi yêu cầu trước (`d5.don-hang-b2b.s0100`).
- Chưa đo độ ổn định: chưa chạy lặp 3 lượt trên tập bài public.
- Token còn cao, trung bình 565 nghìn token đầu vào mỗi bài.
- `screen` hay trượt nút rất nhỏ như mũi tên của ô chọn, và mới thử trên vài phần mềm.
- Nhiều thao tác trong một nhóm dùng chung một ảnh. Thao tác trước làm đổi bố cục thì số ô của thao tác sau có thể sai; hiện chỉ dặn trong prompt.
- `openpyxl` làm mất ảnh và biểu đồ khi lưu lại tệp Excel; kỹ năng bảng tính có dặn, chưa có bài nào để thử.

- Chép scan có thể sai một ký tự trong mã hoặc tên tệp (`TRU_SO` thành `TRU_S0`); dòng nhắc kèm ảnh gốc là cách phòng duy nhất (xem 10.7).
- Quy tắc trong prompt về đối chiếu số bằng script không được `v-swift` làm theo (xem 10.6).
- Agent có thể bấm duyệt, từ chối khi chưa kiểm lại script; khi thấy kết quả sau mâu thuẫn với việc đã làm thì bảo vệ việc đã làm.
- `v-swift` có lúc viết lặp tới khi chạm `max_tokens` (8 lần trong 191 lượt đã lưu, ở 2 lượt chạy). Harness cắt bớt đoạn lặp trong hội thoại và cho model khác làm lượt sau, nhưng lượt bị lặp vẫn tốn thời gian.

## 12. Việc tiếp theo

1. Giảm token, rồi chạy batch `b0002` đủ 100 bài bằng bản hiện tại.
2. Đo độ ổn định 3 lượt.
3. Viết báo cáo kỹ thuật (tối đa 5 trang) và đóng gói lại. Vòng 2 chỉ nhận bài trong ngày 31/12/2026, tối đa 3 lần, lấy lần cuối.

## 13. Đã bỏ so với bản thiết kế ngày 22/12

| Ý ban đầu | Hiện tại |
|---|---|
| `v-pro` gỡ khi kẹt và tự kiểm | chỉ làm thay khi model khác lỗi; kiểm tra bằng code |
| `v-flash` tóm tắt tệp dài | không cần, `read_document` lưu bản chữ ra tệp để tìm |
| Nén lịch sử thành bản tóm tắt ở 42.000 token | rút gọn kết quả cũ ở 24.000 token, kèm sổ `note` |
| Một tool `gui` cho cả hai loại giao diện | có, là `screen` |
| `read_document` đọc cả XLSX và DOCX | chỉ đọc PDF, hai loại kia dùng `doc.py` |

## 14. Đóng gói nộp vòng 2

Tất cả nằm trong `nop-bai/`. Chạy từ thư mục gốc của dự án: `kit/.venv/Scripts/python.exe nop-bai/dong_goi.py`.

Script gom mã, dò key, dựng image `linux/amd64`, kiểm cấu hình image, kiểm import theo lệnh của BTC, chạy thử harness trong image với cổng model giả (không mạng, chỉ đọc, 2 CPU, 4 GB, người dùng 65534), so từng tệp trong image với mã nguồn, rồi xuất `code.zip`, `image.tar.gz` và `sha256.txt` vào `nop-bai/out/`.

Khi chưa có `nop-bai/bao_cao_ky_thuat.pdf`, tệp zip được đặt tên `code-THIEU-BAO-CAO.zip` và script báo chưa nộp được.
