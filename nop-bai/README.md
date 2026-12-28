# Harness Track 2 The Builder

Harness là một agent gọi công cụ, viết trên lớp `BaseAgent` của Harbor 0.27.0. Mỗi task đi qua bốn đơn vị: memory gom và giữ dữ liệu của bài, plan chia bước, suy luận viết quy tắc cho bài nhiều quy định, thực thi gọi công cụ trong môi trường task. Task làm qua màn hình chạy một vòng lặp gọi công cụ duy nhất.

## Các tệp

- `submission.json`: lớp agent, `harness.bon_don_vi.agent:BonDonViAgent`
- `harness/`: mã nguồn harness, trùng từng tệp với `/harness/harness` trong image
- `requirements.txt`, `Dockerfile`: thư viện và cách dựng image

## Dựng image

Chạy trong thư mục chứa tệp này:

```bash
docker build --platform linux/amd64 -t vnptai-harness:v1 .
```

## Kiểm tra

```bash
docker run --rm --network none --read-only --user 65534:65534 \
  --tmpfs /tmp:size=1g --tmpfs /work:size=1g -e HOME=/work \
  --cap-drop ALL --security-opt no-new-privileges --memory 4g --cpus 2 \
  -e LITELLM_LOCAL_MODEL_COST_MAP=True --entrypoint python vnptai-harness:v1 \
  -c "from harness.bon_don_vi.agent import BonDonViAgent; print('OK', BonDonViAgent.name())"
```

## Mô hình

Harness lấy địa chỉ và key từ `self.model_connection`, lấy tên mô hình từ `VNPTAI_MODELS` và chọn theo tên, không theo thứ tự:

- `v-swift`: lên plan, thực thi, và chép chữ từ trang PDF dạng ảnh
- `v-flash`: bóc tách tài liệu, task làm qua màn hình, dự phòng cho thực thi
- `v-pro`: viết quy tắc cho bài nhiều quy định, dự phòng cuối

Khi chạy, harness chỉ kết nối tới gateway mô hình. Nhật ký từng bước được ghi vào `trajectory.json` trong `self.logs_dir`.
