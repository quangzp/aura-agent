# Bản nháp: `v-swift` và `v-pro` luân phiên (25/12/2026)

**Trạng thái: nháp, chưa áp dụng.** [doi-model.patch](doi-model.patch) chỉ chứa phần đổi model, vá lên `kit/harness` và `tests` ngày 25/12.

## Thay đổi

- Trước mỗi lượt gọi: mặc định `v-swift`; nếu token 60 giây qua cộng lượt sắp gọi vượt 80% hạn mức phút thì lượt đó sang `v-pro`, có chỗ lại thì quay về (`ModelPool.spread` trong `llm.py`).
- `v-flash` chỉ thay khi cả hai model kia đều đang nghỉ (`reserve_models` trong `agent.py`). Bài màn hình vẫn dùng `v-flash`.
- `kit/harness` hiện chỉ đổi sau khi đã bị từ chối, gặp lỗi hoặc bị cắt, theo thứ tự `v-flash` rồi `v-pro`.

## Kết quả đo

Đo với cùng cách đổi model này và các sửa đổi nay đã nằm trong `kit/harness`. Mỗi dòng là một lượt chạy, nên còn nhiễu.

| Lượt | Bài | Điểm |
|---|---|---|
| sp1 | d5.xep-lich-phong-van | 1,0 |
| sp2 | d3.chuyen-du-lieu-cu | 0,31 (`v-pro` quá giờ 2 lần, cùng lúc có việc khác gọi `v-pro`) |
| sp3 | d6.huy-doi-don | 1,0 |
| sp4 | d2.tra-nhieu-ma | 1,0 |
| sp5 | d4.tong-tien-hoa-don | 1,0 |
| sp6 | d5.xep-lich-phong-van | 1,0 |
| sp7 | d1.tra-cuu-doanh-so | 0,375 (câu q4 sai, bản nào cũng sai) |
| d3lai1 | d3.chuyen-du-lieu-cu, chạy một mình | 1,0, mất 548 giây |

## Cần xem trước khi áp dụng

- Có thể chậm hơn: `d3` mất 548 và 580 giây (giới hạn 585), còn 4 lượt chỉ dùng `v-swift` mất 287–506 giây.
- Vòng 2 tính token `v-pro` hệ số 4, `v-swift` hệ số 2, nên phần điểm tiết kiệm token có thể giảm.
- Hạn mức phút ghi trong bản vá là của khóa thử nghiệm; vòng 2 có hạn mức riêng, phải chỉnh lại.

## Cách áp dụng

Đứng ở thư mục gốc của dự án, chạy `git apply harness-nhap/doi-model.patch`, rồi chạy đủ 8 tệp trong `tests`. Đã vá thử lên bản sao: 8 tệp đều qua.

## Đã thử và bỏ

- `write_code` (giao `v-flash` viết script): đo thấy không hơn.
- `v-pro` soát script trước khi chạy: `d1` vẫn 0,375, tốn thêm khoảng 1 phút, còn nhận xét thừa.
- `v-pro` soát tệp kết quả: thử trên 10 lượt cũ, bắt 2/6 lượt sai, trượt cả 3 lượt `d1`, không báo nhầm lượt đúng. Chưa chạy trong lượt thật.
- Lời nhắc và quy trình 6 bước cụ thể hơn (26/12/2026): 6 bài mẫu điểm bằng nhau (`d1` 622 giây so với 272 giây); 4 bài public tự đối chiếu: hơn ở 2 bài, kém ở 2 bài. Mỗi bài một lượt. Lỗi lặp lại: tóm tắt đề vào sổ làm mất mẫu kết quả nên ghi sai loại mã. Người dùng quyết định bỏ.
