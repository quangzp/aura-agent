# Thiết kế harness bốn đơn vị (nhánh `dev-nguyen`)

File này ghi quyết định thiết kế và lý do. Tiến độ ở mục 11; chi tiết cài đặt nằm trong code.

## 1. Ý tưởng

Harness ở `main` dồn cả bài vào một hội thoại, dài quá thì rút gọn, nên model có thể mất quy định đã đọc. Bản này tách thành bốn đơn vị, mỗi đơn vị chỉ thấy phần mình cần.

| Đơn vị | Việc | Không làm | Chạy bằng |
|---|---|---|---|
| **Plan** | não phụ, như trợ lý: lên plan, chọn mức suy luận cho từng bước, theo dõi trạng thái, sửa plan khi đủ điều kiện | không giải nội dung của bước | `v-swift`, tắt suy luận |
| **Suy luận** | não chính: giải nội dung từng bước, phân tích bất thường | không lên plan, không gọi công cụ | `v-pro`, mức suy luận thay đổi theo bước |
| **Thực thi** | viết lệnh, chạy, bấm, báo cáo đúng những gì thấy | không đổi quyết định của đơn vị suy luận | `v-swift`; bài màn hình `v-flash` |
| **Memory** | giữ dữ liệu đã xử lý theo nhiều tầng, tự chọn đưa gì và chi tiết tới đâu | không kết luận về bài | code; `v-flash` bóc tách tài liệu và chọn dữ liệu khi code chưa đủ |

Nguyên tắc:

1. **Sửa plan là việc đắt.** Bước xong bình thường thì đi tiếp, không hỏi model. Chỉ xét sửa khi có điều kiện ở mục 5.
2. **Memory nằm ngoài context.** Chỉ map và gói dữ liệu của bước được đưa vào.
3. **Thiếu thì phải biết là thiếu.** Không cắt bớt dữ liệu trong im lặng.
4. **Suy luận vừa đủ.** Mặc định dùng mức thấp nhất làm được việc, chỉ tăng khi có lý do. Suy luận nhiều ở việc đơn giản chỉ làm rườm rà.
5. **Không viết luật riêng cho từng bài.**

## 2. Sơ đồ tổng thể

```mermaid
flowchart TD
    DE["Đề bài và môi trường task"] --> MEM
    MEM[("MEMORY<br/>map, tóm tắt, chi tiết, bản gốc")]
    PLAN["PLAN, não phụ<br/>v-swift"]
    SL["SUY LUẬN, não chính<br/>v-pro, nhiều mức"]
    TT["THỰC THI<br/>v-swift hoặc v-flash"]
    ENV["Container của task"]

    MEM -- "map, tóm tắt" --> PLAN
    PLAN -- "bước cần nghĩ, kèm mức suy luận" --> SL
    SL -- "chỉ dẫn" --> TT
    PLAN -- "bước cơ học" --> TT
    TT -- "báo cáo" --> PLAN
    TT -- "lệnh, thao tác" --> ENV
    ENV -- "kết quả" --> TT
    MEM -- "gói dữ liệu" --> SL
    MEM -- "gói dữ liệu" --> TT
    TT -- "dữ liệu mới, kết quả bước" --> MEM
```

## 3. Luồng xử lý một bài

```mermaid
flowchart TD
    A["Đọc đề, liệt kê nguồn dữ liệu"] --> B["Dựng memory và map"]
    B --> C["Plan: soạn plan,<br/>chọn mức suy luận từng bước"]
    C --> D{"Còn bước nào?"}
    D -- "còn" --> M["Memory chọn gói dữ liệu"]
    M --> E{"Bước cần suy luận?"}
    E -- "có" --> F["Suy luận giải trọn bước<br/>theo mức đã chọn"]
    E -- "không" --> G["Thực thi làm bước"]
    F --> G
    G --> H["Báo cáo, lưu kết quả vào memory"]
    H --> V{"Bước thao tác:<br/>phần mềm đã đổi đủ chưa?"}
    V -- "thiếu" --> G
    V -- "đủ" --> I{"Code kiểm:<br/>có điều kiện sửa plan?"}
    I -- "không" --> D
    I -- "có" --> J["Plan: xét plan"]
    J -- "giữ nguyên" --> D
    J -- "sửa các bước còn lại" --> D
    D -- "hết" --> K["Code kiểm tệp kết quả"]
    K -- "có lỗi, tối đa 2 lần" --> G
    K -- "ổn" --> L(["Kết thúc"])
```

Từ giây 480, bỏ qua mọi bước xét plan: thực thi ghi kết quả đang có rồi kết thúc.

## 4. Plan

Đơn vị plan thấy đề, map, tóm tắt nguồn và danh sách `chua_phan_loai`. Nó chỉ sắp xếp công việc: chia bước, thứ tự, dữ liệu cần, mức suy luận. Nội dung như "đơn này có được duyệt không" thuộc về đơn vị suy luận.

### 4.1. Chia bước

Một bước ra **một kết quả dùng được ngay**. Việc nhỏ bên trong (đọc, lọc, tính, ghi tệp) là chuyện của thực thi, plan không chia hộ: chia nhỏ thì bước nào cũng đọc và tính lại từ đầu, mà bước đầu thường đã làm xong cả bài.

- **Bài chỉ có tệp: đúng một bước**, ra mọi tệp kết quả. Thực thi được xem nguyên đề.
- **Bài phần mềm chỉ tra cứu: cũng một bước**, và code chặn mọi lệnh gửi.
- **Bài phải sửa phần mềm: đọc → quyết định → thao tác**, mỗi loại một bước. Hai bước đầu cũng bị chặn gửi. Chỉ thêm khi phải thao tác xong mới có dữ liệu cho phần sau, **tối đa 6**.

Code ép quy tắc này: các bước cùng loại đứng liền nhau bị gộp, không trông vào model.

| Loại | Việc | Quy tắc |
|---|---|---|
| `doc` | lấy dữ liệu từ nguồn `CHƯA ĐỌC` | nguồn đã có trong memory thì không cần bước đọc |
| `tinh` | áp quy định, ra kết quả hoặc quyết định | ghi luôn tệp kết quả |
| `ghi` | thao tác làm thay đổi phần mềm | **luôn tách riêng**, chỉ chạy khi các bước quyết định đã xong, vì nhiều thao tác không hoàn tác được |

### 4.2. Nội dung một bước

```json
{
  "id": "B2",
  "muc_tieu": "Xét từng đơn, ra bảng quyết định",
  "loai": "doc | tinh | ghi",
  "phu_thuoc": ["B1"],
  "nguon": [],
  "muc_suy_luan": "bo_qua | tat | thap | vua",
  "ly_do_muc": "áp một bộ quy định rõ",
  "can_biet": ["quy định phép năm và ngoại lệ nghỉ ốm", "số ngày còn lại của từng người"],
  "can_du_lieu": ["#Q03", "#K01"],
  "gia_dinh": ["mỗi nhân viên có một dòng phép năm"],
  "tep": ["/tmp/quyet_dinh.json"],
  "so_muc": 20,
  "kiem": "đơn nào cũng có quyết định kèm mã quy định"
}
```

- `can_biet` nói nhu cầu bằng lời, `can_du_lieu` ghi các mã plan đã biết chắc. Memory lo phần còn lại (mục 6.3).
- `gia_dinh` chỉ ghi điều mà nếu sai thì phải đổi các bước.

- `viec_de` (của cả plan) kê mọi loại thao tác mà đề và quy định đòi trên phần mềm; loại nào cũng phải thuộc một bước `ghi`. Bước quyết định và bước thao tác đều nhận danh sách này.

**Model soạn, code sửa.** Lỗi hay gặp thì code tự sửa, không tốn lượt gọi: gộp bước chia vụn, gắn quy định bị quên vào mọi bước làm việc, bắt đối chiếu bản gốc khi nguồn có thể sai. Code không bao giờ gộp một bước có thể là thao tác vào bước quyết định. Lỗi khác thì model được sửa một lần; hỏng hẳn thì dùng plan dự phòng theo đúng cách chia ở 4.1.

### 4.3. Báo cáo của thực thi

```json
{
  "buoc": "B2",
  "trang_thai": "xong | chua_xong | bat_thuong",
  "ket_qua": "18 duyệt, 2 từ chối, lưu ở /tmp/quyet_dinh.json",
  "bang_chung": ["đếm được 20 mục trong tệp"],
  "gia_dinh_sai": [],
  "phat_hien_moi": []
}
```

Harness không tin riêng lời báo cáo: `tep` và `so_muc` do code tự kiểm.

## 5. Khi nào xét sửa plan

Code kiểm các điều kiện sau mỗi báo cáo, không tốn request. Không có điều kiện nào thì sang bước kế.

| Mã | Điều kiện | Cách nhận ra |
|---|---|---|
| DK1 | Bước vẫn chưa xong sau 2 lần làm | bộ đếm |
| DK2 | Báo xong nhưng không đạt tiêu chí | code kiểm tệp, số mục |
| DK3 | Một giả định của plan bị sai | `gia_dinh_sai` có nội dung |
| DK4 | Có nguồn hoặc quy định mới chạm tới bước chưa làm | mục mới trong memory, chưa thuộc bước nào |
| DK5 | Vừa đọc xong nguồn chưa biết có gì | bước loại `doc` |

```mermaid
flowchart TD
    A["Báo cáo của bước"] --> B{"Lỗi kỹ thuật nhỏ?<br/>cú pháp, mạng, bấm trượt"}
    B -- "có" --> C["Thực thi tự sửa<br/>tối đa 2 lần"]
    C --> A
    B -- "không" --> D{"Có DK1 đến DK5?"}
    D -- "không" --> E["Sang bước kế<br/>0 request"]
    D -- "có" --> F{"Còn lượt xét plan<br/>và còn giờ?"}
    F -- "không" --> G["Giữ plan, ghi lại vấn đề,<br/>làm tiếp phần làm được"]
    F -- "có" --> H["Plan xét lại<br/>1 request, v-swift"]
    H -- "giữ" --> E
    H -- "sửa" --> I["Chỉ thay các bước chưa làm"]
    I --> E
```

- Xét và sửa nằm trong **cùng một request**: đơn vị plan trả `giu`, hoặc chỉ phần thay đổi, không viết lại cả plan.
- Bước đã xong không bị sửa. Nếu kết quả cũ sai thì thêm bước khắc phục.
- Tối đa **3 lần xét** mỗi bài. Nhiều điều kiện cùng lúc thì gộp vào một lần.
- Bản sửa không qua phần code kiểm (mất tệp kết quả, sai thứ tự) thì bỏ, giữ plan cũ.
- DK4 chưa có code: điều mới phát hiện được ghi vào kết quả bước để bước sau thấy.
- Sắp hết giờ không phải điều kiện sửa plan: code tự bỏ các bước không bắt buộc và chuyển sang ghi kết quả.

**Điểm yếu đã biết:** bước cho kết quả sai nhưng trông bình thường sẽ không kích hoạt điều kiện nào. Cách giảm: tiêu chí xong phải cụ thể (số mục, tổng tiền), và phần giải bước `ghi` phải đối chiếu lại bảng quyết định với quy định.

## 6. Memory

### 6.1. Các tầng

```mermaid
flowchart TD
    T0["Tầng 0: MAP<br/>nguồn nào, quan hệ ra sao, cái nào ghi đè cái nào<br/>luôn trong context"]
    T1["Tầng 1: tóm tắt từng nguồn"]
    T2["Tầng 2: mục chi tiết có mã<br/>Q quy định, D dữ liệu, Y yêu cầu, K kết quả"]
    T3["Tầng 3: bản gốc<br/>chữ của tài liệu, bảng, ảnh"]
    T0 --> T1 --> T2 --> T3
    T2 -. "gói dữ liệu của bước" .-> P["Context của suy luận hoặc thực thi"]
    T0 -. "luôn kèm" .-> P
```

Ví dụ map:

```text
NGUỒN: N1 đề | N2 quy_che.pdf | N3 phu_luc.pdf | N4 don.xlsx (2 sheet) | N5 hộp thư (CHƯA ĐỌC)
QUAN HỆ: N3 sửa đổi N2 từ 01/11/2026 | N4.Don.ma_nv -> N4.NhanVien.ma_nv
ĐẦU RA: /app/output/answer.json
```

### 6.2. Bóc tách tài liệu

Code tách tài liệu thành câu có số. `v-flash` chỉ trả về **số câu** nào thuộc mục nào, kèm loại, một dòng mô tả và các mục phải đọc cùng. Code ghép nguyên văn lại từ số câu. Nhờ vậy model không chép sai chữ được, và câu bị bỏ sót lộ ra ngay.

```text
#Q17  loại: ngoai_le | nguồn: N2, trang 1, Điều 7 | phải đọc cùng: #Q07
mô tả:      báo cáo khách hàng chỉ xét Lẻ và Sỉ, bỏ Nội bộ        (model viết, chỉ để tra)
nguyên văn: Báo cáo về khách hàng chỉ xét khách hạng Lẻ và Sỉ; ... (code ghép từ bản gốc)
```

Mã: `#Q` quy định, `#Y` yêu cầu, `#D` dữ liệu, `#K` kết quả bước, `#B` bối cảnh, `#C` chưa phân loại. Dấu `#` để không lẫn với mã trong đề như YC-812.

- Câu không thuộc mục nào thành `chua_phan_loai`, để đơn vị plan thấy.
- Câu viết "theo Điều 3" được code nối với Điều 3.
- Bảng do code đọc, không nhờ model.
- Nhật ký cũng do code đọc: mọi tệp gộp thành một bảng đã đổi về giờ Việt Nam, memory chỉ giữ mô tả bảng. Code không áp quy định nào. Dòng không hiểu, giờ thiếu múi giờ được nêu rõ; tệp không tách được thì đưa nguyên văn.
- Mục bị thay thế được đánh dấu, không xóa.
- Map ghi rõ nguồn nào có thể sai (chữ từ ảnh, bản scan) và nguồn nào `CHƯA ĐỌC`.
- Model hỏng thì code gom theo từng điều.

### 6.3. Ai chọn dữ liệu đưa vào context

**Memory chọn, không phải đơn vị suy luận.** Muốn chọn thì phải nhìn hết những gì đang có. Để đơn vị suy luận chọn thì phải đưa cả danh mục vào context của nó, đúng thứ cần tránh, lại tốn thêm lượt gọi model đắt nhất.

| Câu hỏi | Ai trả lời |
|---|---|
| Bước này **cần biết gì**? | plan, qua `can_biet` và `can_du_lieu` |
| Lấy **mục nào**? | memory |
| Nhận rồi, **đã đủ để kết luận chưa**? | đơn vị dùng dữ liệu (suy luận hoặc thực thi) |

Cách chọn:

1. **Cả memory không quá 2.500 token thì đưa hết**; bài web đã tải đủ thì 14.000. Chọn lúc này bớt chẳng bao nhiêu, mà tốn một lượt gọi và có thể thiếu quy định; ở bài web, đưa thừa vẫn rẻ hơn mở lại từng trang.
2. Lớn hơn thì **code** lấy các mã trong `can_du_lieu`, mục khớp từ khóa của `can_biet`, rồi kéo theo quy định cùng điều và mục phải đọc cùng.
3. Phần `can_biet` chưa khớp mục nào thì hỏi **`v-flash`** một lượt ngắn: nó xem danh mục và chỉ trả về mã.

Gói luôn kèm map, và cuối gói liệt kê những mục **chưa đưa vào**. Quy định luôn ở dạng nguyên văn; nghi ngờ thì đưa thừa.

| Đơn vị | Trần gói |
|---|---|
| Thực thi | 6.000 token |
| Suy luận | 12.000 token |
| Cả hai, bài web đã tải đủ | 18.000 token |

Hết chỗ thì dữ liệu và bối cảnh chỉ còn tên, không hạ quy định. Quy định vẫn không vừa thì báo plan tách bước.

Thiếu thì thực thi tự tra bằng `nho_xem(mã)`, `nho_tim(từ khóa)`. Đơn vị suy luận không gọi công cụ nên trả `thieu: [...]`; harness bổ sung rồi gọi lại, tối đa một lần mỗi bước. Mỗi lần xin thêm được ghi lại để biết memory chọn thiếu gì.

### 6.4. Bài mà dữ liệu nằm trong phần mềm

**Bài web: code thu đủ nguồn ngay từ đầu, không trông vào model nhớ mở từng thư, từng tệp kèm.** Bỏ sót một tệp kèm là quyết định sai mà không ai biết.

- Tải mọi trang của mọi danh sách và mọi trang chi tiết, chỉ bằng GET, tránh trang thoát, xóa, duyệt. Trang dựng bằng JavaScript thì đọc qua API mà chính trang đó gọi.
- Giữ cả chữ tự do trên trang (thân thư, nội dung yêu cầu) và tệp kèm. Bản scan, ảnh thì chép chữ, nhiều tệp chung một request, có đánh dấu là chữ chép.
- Gom thành các tập phẳng. Cả cột cùng một dạng thì mới đổi ra số hoặc ngày. Tập chỉ lặp lại tập khác thì bỏ, kẻo cộng hai lần.
- Memory giữ mô tả từng tập (cột, kiểu, chỗ trống, cột nào tra sang tập nào), từng tệp kèm và của mục nào. Tập nhỏ thì đưa nguyên. Tập lớn thì đưa riêng các mục dính tới mã mà đề và chứng từ nhắc tới, lần theo vài bước.
- Phần nào chưa tải được thì ghi rõ là thiếu, và không dùng cách làm ở mục 7.2.

Đã tải đủ thì plan bỏ bước `doc`.

**Bài màn hình: ảnh cũng đổi thành chữ trong memory.** Model chỉ ra các ô cần mở, code mở lần lượt, cuộn hết trang, chụp từng đoạn rồi gửi cả loạt ảnh trong một request để chép chữ. Trang đầu tiên, và trang nào model bắt đầu cuộn để đọc, thì code tự đọc trọn luôn. Chữ nằm trong lời hệ thống tới cuối bài.

- Trước khi bấm ô kế tiếp, code so chỗ sắp bấm với ảnh mà model đã nhìn; xê dịch thì không bấm, trả về cho model chọn lại.
- Con trỏ chuột được đưa ra mép trước khi chụp, vì nó che mất chữ số.
- Chỉ đọc mới làm cả loạt. Duyệt, từ chối, gửi vẫn từng mục, nhìn ảnh rồi mới bấm.

### 6.5. Việc phải làm và hiện trạng

Bước quyết định ra hai phần: `viec` (từng thao tác) và `ket_luan` (nội dung tệp nộp). Kết luận được ghi ra tệp nộp ngay, trước khi thao tác. Mục nào có kết luận mà không có việc nào thì phải xem lại.

Bước thao tác báo xong thì code đối chiếu, không hỏi model "đã làm chưa":

- **Bài web:** tải lại phần mềm, so với bản tải lúc đầu bài. Phiếu bị từ chối và thư báo từ chối là hai việc, phải thấy hai dấu vết. Đủ hết và tệp đúng kết luận thì nhận luôn; thiếu thì đưa đúng danh sách còn thiếu để làm nốt.
- **Bài màn hình:** mỗi lần bấm nút ghi nhận, model khai mã mục và giá trị, thành một sổ thao tác. Trước khi kết thúc, code so sổ với mã trong tệp nộp. Bấm nút mà không khai thì code giữ lại một lần, bắt chỉ ra câu trong đề cho phép việc đó.

## 7. Đơn vị suy luận

| Yêu cầu | Khi nào | Trả về |
|---|---|---|
| `GIAI_BUOC` | đầu mỗi bước, trừ bước `bo_qua`; mặc định tắt | quyết định, cách làm, tiêu chí đúng cho **trọn bước** |
| `PHAN_TICH` | thực thi gặp nội dung khác dự kiến trong bước | chỉ dẫn mới cho bước đó, không đổi plan |

- Mỗi yêu cầu là một request độc lập, không kéo theo hội thoại cũ.
- `GIAI_BUOC` mặc định tắt vì chạy thử không tăng điểm mà thêm thời gian. Đơn vị này chỉ thấy phần đầu của tệp dữ liệu, nên có thể kết luận sai, và thực thi làm theo.
- Tính tiền, ngày, lọc dữ liệu: chỉ nêu công thức và quy định, để thực thi chạy bằng script.

### 7.1. Mức suy luận

| Mức | Gọi `v-pro` thế nào | Dùng cho |
|---|---|---|
| `bo_qua` | không gọi, thực thi làm thẳng theo plan | việc cơ học: tải tệp, liệt kê, đổi định dạng, ghi kết quả đã có |
| `tat` | không bật suy luận | không phải quyết định gì, chỉ cần chỉ dẫn thao tác; không dùng cho bước `tinh` |
| `thap` | `reasoning_effort: low` | áp quy định vào dữ liệu để ra quyết định |
| `vua` | `reasoning_effort: medium` | nhiều ngoại lệ chồng nhau, nguồn mâu thuẫn, đề mơ hồ |

- Plan chọn mức kèm một câu lý do. Phân vân giữa hai mức thì chọn mức thấp hơn.
- Không dùng `xhigh`: nó không trả lời kịp trong giới hạn 60 giây của một request.
- Harness chỉ tăng **một mức**, tối đa `vua`, khi bước không đạt tiêu chí hoặc phải `PHAN_TICH`. Phải `PHAN_TICH` thì ít nhất là `thap`. Bước sau trở về mức plan đã chọn.
- Trả lời bị cắt vì nghĩ quá dài thì hạ một mức, không hạ về `tat`: quyết định sai hại hơn không có chỉ dẫn.
- Điều chưa biết (như tệp dùng bảng mã nào) thì chỉ dẫn phải bảo thử riêng từng khả năng và nêu dấu hiệu nhận ra cái đúng.
- Câu trả lời theo mẫu ngắn: quyết định, căn cứ (mã quy định), việc phải làm. Không yêu cầu trình bày dài.
- Bước `ghi` không hoàn tác được thì không để `bo_qua`, trừ khi quyết định đã có sẵn từ bước trước.

### 7.2. Bài nhiều quy định: suy luận viết quy tắc, code áp

```mermaid
flowchart LR
    A["Memory đã đủ nguồn"] --> B{"Kết quả là<br/>số liệu theo kỳ?"}
    B -- "phải" --> S["GHI SỔ<br/>mỗi mục một phần đóng góp"]
    B -- "không" --> X["BẢNG XÉT<br/>mỗi đối tượng một dòng,<br/>mỗi điều kiện một cột"]
    S --> C["Code áp lên mọi mục, kiểm"]
    X --> C
    C -- "lỗi, tối đa 2 lần" --> D["v-pro sửa hàm sai"]
    D --> C
    C -- "có chỗ đáng ngờ, 1 lần" --> R["v-pro xem lại,<br/>trích câu quy định rồi mới sửa"]
    R --> C
    C -- "đạt" --> K(["Tệp kết quả,<br/>hoặc danh sách việc cho bước thao tác"])
    C -. "vẫn hỏng" .-> E["Thực thi làm như thường"]
```

- Dùng khi bài web đã tải đủ và có nhiều quy định. Bài một nguồn, ít điều kiện thì không cần.
- `v-pro` viết quy tắc trong **một request**, chia hai hàm: hàm lập sổ hoặc bảng, và hàm ra kết quả **chỉ được nhìn sổ hoặc bảng**. Liệt kê đủ dữ kiện trước, quyết sau, nên không thể lọc sẵn theo kết quả mong muốn.
- Bảng xét ghi giá trị thật rồi mới tới đúng/sai, và giữ cả đối tượng bị loại. Bảng trong tệp của bài được đổi thành tập cùng kho với dữ liệu web.
- **Lời văn thì model đọc rồi điền, không viết code tách chữ.** Số, ngày, phép đếm thì ngược lại, luôn do code.
- Còn bước thao tác phía sau thì kết quả là danh sách việc đủ giá trị phải điền, để thực thi không phải đọc lại quy định.
- **Kiểm nguồn chưa dùng.** Nguồn có trong memory mà quy tắc không đụng tới thì phải nêu lý do. Cùng một lần nhắc đó còn hỏi về cột trống ở mọi dòng, việc thiếu thông tin, nhóm mục bị loại hẳn khỏi sổ (hay do áp quy định của một loại kết quả cho tất cả).
- Code chỉ thấy dấu hiệu bỏ sót, không biết quy tắc đúng hay sai về nghĩa.
- `v-pro` hết hạn mức thì chờ, lâu quá mới nhờ `v-flash`. Không dùng `v-swift`.

## 8. Đơn vị thực thi

- Mỗi bước là một hội thoại mới: đề bài (để biết dạng kết quả), gói dữ liệu, chỉ dẫn nếu có, và công cụ `shell`, `write_file`, `view_image`, `read_document`, `bao_cao`; bài màn hình thêm `screen`. Chỉ có `nho_tim`, `nho_xem` khi gói chưa đưa hết memory.
- **Mặc định thực thi tự áp quy định.** Đơn vị suy luận chỉ được gọi khi bước hỏng (`PHAN_TICH`), rồi thực thi làm lại một lần. Bật `HARNESS_SUY_LUAN=1` thì có thêm `GIAI_BUOC` trước mỗi bước.
- Việc cơ học mà code làm chắc chắn được thì không để model làm: liệt kê tệp, tách chữ PDF, tách bảng `khóa = giá trị`. Bảng không chắc đủ cặp thì bỏ, vì bảng thiếu hại hơn không có. Bảng đã tách thì script lấy từ tệp, không in lại trong context.
- Script của model gọi thư viện `co_ban`: đọc, đổi kiểu, làm tròn, ghi tệp. Bài web có thêm hàm tải trang ra sẵn bảng, để model khỏi tự tách HTML. Thư viện chỉ có hàm mà kết quả đoán trước được; gặp giá trị không rõ thì báo lỗi, không tự chọn. Việc phải suy nghĩ (chọn bảng mã, hiểu ghi chú, áp quy định) vẫn do model viết. Là thư viện chứ không phải công cụ rời, vì mỗi lần gọi công cụ tốn một lượt.
- **Bài tệp nhiều quy định, và bài web mà mục 7.2 không làm được, vẫn ghi sổ trước, tra sổ sau**, qua công cụ `tinh`: một script, cùng cách nghĩ như mục 7.2 nhưng do thực thi tự viết. Script ghi kết quả mà không có sổ thì bị trả lại, kèm nguyên văn các vế quy định; lượt viết lại giao cho `v-pro`. Bài ít quy định hoặc phải sửa phần mềm thì không bật.
- **Hướng dẫn dùng công cụ theo loại tệp** (bảng tính, PDF, ảnh, nhiều tệp, web): code nhìn loại tệp của bài rồi chỉ nạp phần cần, không tốn lượt gọi model. Chỉ nói cách dùng công cụ, không nói cách giải bài.
- `v-swift` hay mở mỗi tệp một lượt dù đã có nội dung, nên lần đầu nó mở một tệp thì kèm luôn mọi tệp chữ nhỏ.
- Chưa tin lời báo "xong": code kiểm tệp, rồi so với phần mềm (mục 6.5). Chỗ nào code không so được thì model nhìn lại nội dung tệp một lần.
- **Bài ghi sổ thì đối chiếu từng quy định thay cho tự soi**, vì agent tự soi chỉ thấy điều nó đã nghĩ tới. Trong một request, model điền: mỗi vế chi phối kết quả nào, dòng nào của script làm việc đó cho chính kết quả ấy. Code kiểm dòng được dẫn là code thật và có ảnh hưởng tới kết quả đó, bằng cách lần ngược các biến từ chỗ ghi kết quả. Chỗ không khớp thì trả lại kèm nguyên văn quy định; khớp hết thì nhận luôn. Agent được giữ nguyên script nếu nêu lý do.
- Nhiều thao tác cùng loại thì thử một mục, đúng rồi gửi các mục còn lại trong một lần chạy script.
- Tối đa 18 lượt mỗi bước, bài web 30; mấy lượt cuối khóa công cụ đọc, lượt cuối chỉ để báo cáo.
- Lỗi kỹ thuật thì tự sửa. Quy định hoặc dữ liệu mâu thuẫn thì báo `bat_thuong`, không tự quyết.

## 9. Ngân sách

Vòng 2, mỗi bài: 600 giây, 30 request/phút, 300.000 token/phút, 5 request cùng lúc. Đội từng đo mỗi bước mất khoảng 8–11 giây, nên thời gian chạm trước số request.

| Việc | Request, bài 5 bước (ước tính) |
|---|---|
| Bóc tách tài liệu, chạy song song | 3–5 |
| Soạn plan | 1 |
| Memory chọn dữ liệu bằng `v-flash`, khi code chưa đủ | 0–3 |
| Giải bước, trừ bước `bo_qua` | 3–5 |
| Thực thi, 4–6 mỗi bước đơn giản | 20–30 |
| Xét plan, chỉ khi có điều kiện | 0–3 |
| **Tổng** | **27–47** |

Báo cáo đi kèm lượt thực thi cuối của bước nên không tốn request riêng.

| Mốc (giây) | Xử lý |
|---|---|
| khoảng 90 | nên có plan |
| 420 | thôi xét plan |
| 480 | không mở bước mới. Mỗi bước trước đó phải chừa 60 giây cho từng bước sau |
| 545 | hết giờ của bước cuối. Nó được dùng nhiều giờ nhất vì thao tác dở dang là hỏng cả bài |
| 575 | dừng hẳn. Còn thiếu tệp thì khoảng cuối này dành cho một bước chốt, chỉ ghi lại những gì đã có |

Token: ghi chú của đội nói vòng 2 tính `v-flash` ×1, `v-swift` ×2, `v-pro` ×4. Phần tăng do `v-pro` có thể được bù bởi context mỗi bước ngắn hơn; phải đo.

## 10. Cấu trúc code

Đặt trong gói con để script đóng gói lấy theo và không sửa luồng của `main`:

| Tệp trong `kit/harness/bon_don_vi/` | Việc |
|---|---|
| `agent.py` | lớp agent riêng, chọn model theo tên |
| `dieu_phoi.py` | luồng ở mục 3, mốc thời gian |
| `plan.py` | gọi model lên plan và xét plan, giữ trạng thái, code kiểm DK1–DK5 |
| `memory.py` | dựng các tầng, cấp gói dữ liệu, tra thêm |
| `boc_tach.py` | tách câu, gom câu thành mục |
| `quet.py` | chạy trong container: liệt kê tệp, lấy chữ, tả bảng |
| `suy_luan.py` | `GIAI_BUOC`, `PHAN_TICH`, mức suy luận |
| `thuc_thi.py` | vòng gọi công cụ trong một bước |
| `huong_dan.py` | hướng dẫn dùng công cụ theo loại tệp |
| `lap_tinh.py` | công cụ `tinh`: ghi sổ rồi tra sổ |
| `thu_nguon.py` | luồng ở mục 6.4 |
| `quy_tac.py` | luồng ở mục 7.2 |
| `../screen_doc.py` | đọc cả loạt màn hình, memory và sổ thao tác của bài màn hình |
| `../cong_cu/doi_chieu.py`, `gui.py` | chạy trong container: so việc phải làm với hiện trạng; gửi biểu mẫu, một hay nhiều mục |
| `../cong_cu/thu_web.py`, `tach_bang.py` | chạy trong container: tải phần mềm web; đổi bảng trong tệp thành tập |
| `../cong_cu/ap_quy_tac.py`, `ap_bang_xet.py` | chạy trong container: áp quy tắc và kiểm sổ, kiểm bảng xét |
| `doi_soat.py` | đối chiếu từng vế quy định với script khi thực thi báo xong |
| `../cong_cu/nhat_ky.py` | chạy trong container: đọc các tệp nhật ký thành một bảng |
| `../cong_cu/co_ban.py` | thư viện cho script của model trong container |

Dùng lại `llm.py` (thử lại, đổi model), `tools.py`, `documents.py`, `screen.py`, `verify.py`, `trajectory.py`. Mọi request của cả bốn đơn vị phải có trong `trajectory.json`.

## 11. Thứ tự làm

1. **Memory**, phần dữ liệu của bài. *Đã có code, thử riêng trên tài liệu của 6 bài mẫu, đã nối.* Còn yếu ở bài có memory lớn: gói đôi khi thiếu.
2. **Plan**, chỉ sinh plan và đọc tay. Sau đó tới **suy luận**. *Cả hai đã nối.*
3. **Thực thi** cho bài tệp, rồi bài web. *Đã nối, chạy trọn cả hai loại với bộ chấm của BTC.*
4. **Bài màn hình.** *Vòng gọi công cụ của `main`, thêm memory và sổ thao tác; chưa có plan.*
5. **So với `main`**: 6 bài mẫu, mỗi bài 3 lượt, so điểm, độ ổn định, thời gian, token.

Bài chỉ được nộp trong ngày 31/12/2026. Nếu tới tối 30/12 bản này chưa hơn `main` thì đội nộp bản `main`.

## 12. Rủi ro

| Rủi ro | Cách giảm |
|---|---|
| Memory bóc tách sai thì mọi bước đều sai | code ghép nguyên văn, báo câu bị sót |
| Gói dữ liệu thiếu | memory nhỏ thì đưa hết; lớn thì kèm danh sách mục chưa đưa vào để xin thêm |
| `v-swift` lên plan kém vì không suy luận | code kiểm và sửa plan (mục 4.2) |
| Chọn mức suy luận quá thấp | code không cho bước `tinh` dùng `tat`; tự tăng một mức khi không đạt tiêu chí |
| Kết quả sai mà trông bình thường | tiêu chí xong cụ thể, đối chiếu trước bước ghi |
| `v-pro` chậm hoặc bị 429 | ít request; lỗi thì dùng `v-swift` bật suy luận |
| Bài đơn giản bị chậm thêm | bài chỉ có tệp chỉ một bước |
| Bài tệp nặng không xong trong 18 lượt của một bước | chưa đo; nếu gặp thì tăng số lượt, không chia bước |
| Bài màn hình cần nhiều lượt | đọc cả loạt trong một lần gọi (mục 6.4) |
| Chép chữ từ ảnh sai số | chỉ dùng để đọc và xét; trước khi bấm vẫn nhìn ảnh thật |
