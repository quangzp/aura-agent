# Harness Track 2 The Builder

Harness là một agent gọi công cụ, viết trên lớp `BaseAgent` của Harbor 0.27.0. Mỗi task chạy một vòng lặp: mô hình chọn công cụ, harness thực hiện trong môi trường task rồi trả kết quả lại cho mô hình, tới khi xong việc hoặc gần hết giờ.

## Các tệp

- `submission.json`: lớp agent, `harness.agent:VnptAgent`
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
  -c "from harness.agent import VnptAgent; print('OK', VnptAgent.name())"
```

## Mô hình

Harness lấy địa chỉ và key từ `self.model_connection`, lấy tên mô hình từ `VNPTAI_MODELS` và chọn theo tên, không theo thứ tự:

- `v-swift`: task thường, và chép chữ từ trang PDF dạng ảnh
- `v-flash`: task làm qua màn hình
- `v-pro`: dự phòng khi hai mô hình trên lỗi

Khi chạy, harness chỉ kết nối tới gateway mô hình. Nhật ký từng bước được ghi vào `trajectory.json` trong `self.logs_dir`.
